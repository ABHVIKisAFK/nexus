import shutil
import subprocess
from pathlib import Path

DEFAULT_REPO = Path.cwd()

def _run_git(args: list[str], repo_dir: str | None = None, timeout: int = 15) -> dict:
    if not shutil.which("git"):
        return {"ok": False, "error": "git is not installed in PATH."}
    cwd = Path(repo_dir).expanduser() if repo_dir else DEFAULT_REPO
    if not cwd.exists():
        return {"ok": False, "error": f"Repository path does not exist: {cwd}"}
    try:
        res = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        return {
            "ok": res.returncode == 0,
            "returncode": res.returncode,
            "stdout": out[:6000],
            "stderr": err[:2000],
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "git command timed out."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:300]}

def git_status(repo_dir: str | None = None) -> dict:
    return _run_git(["status", "--short", "--branch"], repo_dir=repo_dir)

def git_branch(repo_dir: str | None = None) -> dict:
    return _run_git(["branch", "-a"], repo_dir=repo_dir)

def git_log(limit: int = 8, repo_dir: str | None = None) -> dict:
    n = max(1, min(int(limit or 8), 50))
    return _run_git(["log", f"-n{n}", "--oneline", "--decorate"], repo_dir=repo_dir)

def git_diff(staged: bool = False, repo_dir: str | None = None) -> dict:
    args = ["diff", "--stat"]
    if staged:
        args.insert(1, "--cached")
    return _run_git(args, repo_dir=repo_dir)

def git_commit(message: str, stage_all: bool = False, confirm: bool = False, repo_dir: str | None = None) -> dict:
    msg = (message or "").strip()
    if not msg:
        return {"ok": False, "error": "Commit message is required."}
    if not confirm:
        return {
            "ok": False,
            "requires_confirmation": True,
            "error": "Set confirm=True to create a git commit.",
            "proposed_message": msg,
        }
    if stage_all:
        add_res = _run_git(["add", "-A"], repo_dir=repo_dir)
        if not add_res.get("ok"):
            return add_res
    return _run_git(["commit", "-m", msg], repo_dir=repo_dir)

def manage_git(args: dict) -> dict:
    action = (args.get("action") or "status").strip().lower()
    repo_dir = args.get("repo_dir")
    if action == "status":
        return git_status(repo_dir=repo_dir)
    if action == "branch":
        return git_branch(repo_dir=repo_dir)
    if action == "log":
        return git_log(limit=int(args.get("limit", 8)), repo_dir=repo_dir)
    if action == "diff":
        return git_diff(staged=bool(args.get("staged", False)), repo_dir=repo_dir)
    if action == "commit":
        return git_commit(
            message=args.get("message", ""),
            stage_all=bool(args.get("stage_all", False)),
            confirm=bool(args.get("confirm", False)),
            repo_dir=repo_dir,
        )
    return {"ok": False, "error": f"Unknown git action: {action}"}

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "manage_git",
            "description": "Inspect git status, branches, commit log, or diff stat, and create commits only when confirm=True.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "branch", "log", "diff", "commit"],
                    },
                    "repo_dir": {"type": "string"},
                    "limit": {"type": "integer"},
                    "staged": {"type": "boolean"},
                    "message": {"type": "string"},
                    "stage_all": {"type": "boolean"},
                    "confirm": {"type": "boolean"},
                },
                "required": ["action"],
            },
        },
    }
]

TOOLS = {
    "manage_git": manage_git,
}
