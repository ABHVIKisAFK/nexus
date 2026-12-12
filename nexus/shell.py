"""Permission-gated shell and Python execution subsystem for NEXUS.

Executes shell commands and Python code in Termux with stdout/stderr capture,
timeouts, command history logging, and human approval for risky/destructive
operations.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from nexus import fileops as fo

LOG_DIR = os.path.expanduser("~/.nexus")
SHELL_LOG = os.path.join(LOG_DIR, "shell_history.jsonl")
DEFAULT_TIMEOUT = 30
MAX_TIMEOUT = 180
MAX_OUTPUT = 12000

# Commands that can wipe data, alter system state, or expose credentials.
_HIGH_RISK_PATTERNS = (
    re.compile(r"(?i)\brm\s+-[a-z]*r[a-z]*f|rm\s+-rf\b"),
    re.compile(r"(?i)\b(mkfs|dd|fdisk|parted|wipefs|shutdown|reboot|poweroff)\b"),
    re.compile(r"(?i)\b(chmod\s+-R\s+777|chown\s+-R)\b"),
    re.compile(r"(?i)\b(curl|wget)\b.*\|\s*(sh|bash|zsh|python|python3)\b"),
    re.compile(r"(?i)(^|[;&|]\s*)(sudo|su)\b"),
    re.compile(r"(?i)\b(git\s+push\s+.*--force|git\s+reset\s+--hard|git\s+clean\s+-fd)\b"),
    re.compile(r"(?i)\b(pkg|apt)\s+(remove|uninstall|purge|autoremove)\b"),
)

_SECRET_ACCESS_PATTERNS = (
    re.compile(r"(\.nexus(/|\\)(env|\.env|memory\.db)|\.nexus_tavily_key|\.ssh/|\.gnupg/|\.termux/)"),
)


class ShellError(Exception):
    pass


def _clamp_timeout(raw) -> int:
    try:
        val = int(raw if raw is not None else DEFAULT_TIMEOUT)
    except (ValueError, TypeError):
        val = DEFAULT_TIMEOUT
    return max(5, min(val, MAX_TIMEOUT))


def _resolve_cwd(cwd: str | None) -> tuple[str | None, str | None]:
    if not cwd:
        base = fo.PROJECT if os.path.isdir(fo.PROJECT) else os.path.expanduser("~")
        return base, None
    exp = os.path.expanduser(str(cwd).strip())
    if not os.path.isabs(exp):
        exp = os.path.join(fo.PROJECT, exp)
    real = os.path.realpath(exp)
    if not os.path.isdir(real):
        return None, f"Working directory does not exist: {cwd}"
    return real, None


def _trim(text: str, limit: int = MAX_OUTPUT) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    half = limit // 2
    return text[:half] + "\n\n... [output truncated] ...\n\n" + text[-half:], True


def _log_run(kind: str, target: str, cwd: str, rc: int, duration: float, approved: bool) -> None:
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        rec = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
            "target": target[:500],
            "cwd": cwd,
            "returncode": rc,
            "duration_sec": round(duration, 2),
            "approved": approved,
        }
        with open(SHELL_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass


def _check_command_risk(cmd: str) -> tuple[bool, str | None]:
    """Returns (needs_confirmation, block_reason)."""
    c = (cmd or "").strip()
    if not c:
        return False, "Command cannot be empty."
    if any(p.search(c) for p in _SECRET_ACCESS_PATTERNS):
        return False, "Refused: command references protected NEXUS secrets or system config."
    for pat in _HIGH_RISK_PATTERNS:
        if pat.search(c):
            return True, None
    # Any command mutating files outside project/allowed roots or writing with redirections asks.
    if re.search(r"(^|\s)(rm|rmdir|mv|cp|truncate|kill|pkill)\b", c):
        return True, None
    return False, None


def run_shell(command: str, cwd: str | None = None, timeout: int = DEFAULT_TIMEOUT,
              auto_approve: bool = False) -> dict:
    cmd = (command or "").strip()
    needs_ask, reason = _check_command_risk(cmd)
    if reason:
        return {"error": reason}

    work_dir, cwd_err = _resolve_cwd(cwd)
    if cwd_err:
        return {"error": cwd_err}

    secs = _clamp_timeout(timeout)
    if needs_ask and not auto_approve:
        stop = fo._gate(
            "NEXUS wants to RUN a potentially impactful shell command:",
            [f"command: {cmd}", f"in: {work_dir}"],
        )
        if stop:
            _log_run("shell", cmd, work_dir, -1, 0.0, False)
            return stop

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            ["bash", "-c", cmd],
            cwd=work_dir,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=secs,
        )
        dt = time.monotonic() - t0
    except subprocess.TimeoutExpired as e:
        dt = time.monotonic() - t0
        out_s, _ = _trim((e.stdout or "") if isinstance(e.stdout, str) else "")
        err_s, _ = _trim((e.stderr or "") if isinstance(e.stderr, str) else "")
        _log_run("shell", cmd, work_dir, 124, dt, True)
        return {
            "command": cmd,
            "cwd": work_dir,
            "timed_out": True,
            "timeout_sec": secs,
            "returncode": 124,
            "stdout": out_s,
            "stderr": err_s,
            "verified": False,
        }
    except OSError as e:
        dt = time.monotonic() - t0
        _log_run("shell", cmd, work_dir, 1, dt, True)
        return {"error": f"Failed to execute command: {e}"}

    out_s, out_trunc = _trim(proc.stdout or "")
    err_s, err_trunc = _trim(proc.stderr or "")
    _log_run("shell", cmd, work_dir, proc.returncode, dt, True)
    return {
        "command": cmd,
        "cwd": work_dir,
        "returncode": proc.returncode,
        "success": proc.returncode == 0,
        "duration_sec": round(dt, 2),
        "stdout": out_s,
        "stderr": err_s,
        "truncated": out_trunc or err_trunc,
    }


def run_python(code: str | None = None, script_path: str | None = None,
               args: list[str] | None = None, cwd: str | None = None,
               timeout: int = DEFAULT_TIMEOUT) -> dict:
    work_dir, cwd_err = _resolve_cwd(cwd)
    if cwd_err:
        return {"error": cwd_err}

    secs = _clamp_timeout(timeout)
    clean_args = [str(x) for x in (args or [])]

    tmp_file = None
    try:
        if script_path:
            sp = os.path.expanduser(str(script_path).strip())
            if not os.path.isabs(sp):
                sp = os.path.join(work_dir, sp)
            real_sp = os.path.realpath(sp)
            if not os.path.isfile(real_sp):
                return {"error": f"Python script not found: {script_path}"}
            if any(p.search(real_sp) for p in _SECRET_ACCESS_PATTERNS):
                return {"error": "Refused: cannot run script inside protected config/secrets."}
            target_label = real_sp
            py_cmd = [sys.executable, real_sp] + clean_args
        else:
            snippet = code if isinstance(code, str) else ""
            if not snippet.strip():
                return {"error": "Provide either code or script_path."}
            if len(snippet.encode("utf-8")) > 64 * 1024:
                return {"error": "Python snippet too large (max 64 KB)."}
            fd, tmp_file = tempfile.mkstemp(prefix="nexus_run_", suffix=".py", dir=work_dir)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(snippet)
            target_label = f"<inline:{os.path.basename(tmp_file)}>"
            py_cmd = [sys.executable, tmp_file] + clean_args

        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                py_cmd,
                cwd=work_dir,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=secs,
            )
            dt = time.monotonic() - t0
        except subprocess.TimeoutExpired:
            dt = time.monotonic() - t0
            _log_run("python", target_label, work_dir, 124, dt, True)
            return {
                "target": target_label,
                "cwd": work_dir,
                "timed_out": True,
                "timeout_sec": secs,
                "returncode": 124,
                "success": False,
            }

        out_s, out_trunc = _trim(proc.stdout or "")
        err_s, err_trunc = _trim(proc.stderr or "")
        _log_run("python", target_label, work_dir, proc.returncode, dt, True)
        return {
            "target": target_label,
            "cwd": work_dir,
            "returncode": proc.returncode,
            "success": proc.returncode == 0,
            "duration_sec": round(dt, 2),
            "stdout": out_s,
            "stderr": err_s,
            "truncated": out_trunc or err_trunc,
        }
    finally:
        if tmp_file and os.path.exists(tmp_file):
            try:
                os.remove(tmp_file)
            except OSError:
                pass


def shell_history(limit: int = 20) -> dict:
    lim = max(1, min(int(limit or 20), 100))
    rows = []
    try:
        with open(SHELL_LOG, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    recent = rows[-lim:]
    return {"count": len(recent), "entries": recent}


def _tool_run_shell(a: dict) -> dict:
    return run_shell(
        command=a.get("command") or "",
        cwd=a.get("cwd"),
        timeout=a.get("timeout"),
    )


def _tool_run_python(a: dict) -> dict:
    return run_python(
        code=a.get("code"),
        script_path=a.get("script_path"),
        args=a.get("args"),
        cwd=a.get("cwd"),
        timeout=a.get("timeout"),
    )


def _tool_shell_history(a: dict) -> dict:
    return shell_history(limit=a.get("limit") or 20)


def _schema(name: str, desc: str, props: dict, required: tuple = ()) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {"type": "object", "properties": props, "required": list(required)},
        },
    }


SCHEMAS = [
    _schema(
        "run_shell",
        "Execute a bash shell command in Termux and return returncode, stdout, and stderr. Destructive/high-risk commands ask the user on screen first; protected secret paths are blocked.",
        {
            "command": {"type": "string", "description": "Shell command to run"},
            "cwd": {"type": "string", "description": "Optional working directory"},
            "timeout": {"type": "integer", "description": "Timeout in seconds (5-180, default 30)"},
        },
        ("command",),
    ),
    _schema(
        "run_python",
        "Run a Python code snippet or existing .py script file and return returncode, stdout, stderr, and any traceback.",
        {
            "code": {"type": "string", "description": "Inline Python source code to execute"},
            "script_path": {"type": "string", "description": "Path to an existing .py file to run"},
            "args": {"type": "array", "items": {"type": "string"}, "description": "CLI arguments when running a script"},
            "cwd": {"type": "string", "description": "Optional working directory"},
            "timeout": {"type": "integer", "description": "Timeout in seconds (5-180, default 30)"},
        },
    ),
    _schema(
        "shell_history",
        "View recent shell and Python execution history logs.",
        {"limit": {"type": "integer", "description": "Number of recent entries (1-100, default 20)"}},
    ),
]

TOOLS = {
    "run_shell": _tool_run_shell,
    "run_python": _tool_run_python,
    "shell_history": _tool_shell_history,
}


def main() -> None:
    p = argparse.ArgumentParser(prog="nexus.shell")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_sh = sub.add_parser("exec")
    p_sh.add_argument("command")
    p_sh.add_argument("--cwd", default=None)
    p_sh.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)

    p_py = sub.add_parser("py")
    p_py.add_argument("code")
    p_py.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)

    p_h = sub.add_parser("history")
    p_h.add_argument("--limit", type=int, default=15)

    args = p.parse_args()
    if args.cmd == "exec":
        print(json.dumps(run_shell(args.command, cwd=args.cwd, timeout=args.timeout), indent=2))
    elif args.cmd == "py":
        print(json.dumps(run_python(code=args.code, timeout=args.timeout), indent=2))
    elif args.cmd == "history":
        print(json.dumps(shell_history(args.limit), indent=2))


if __name__ == "__main__":
    main()
