import shutil
import subprocess

ALLOWED_PACKAGES = {
    "com.android.settings",
    "com.android.chrome",
    "com.termux",
}

def android_action(
    action: str = "status",
    package: str | None = None,
    adb_cmd: str | None = None,
    shizuku_cmd: str | None = None,
    dry_run: bool = True,
    confirm: bool = False,
) -> dict:
    act = (action or "status").strip().lower()
    has_adb = bool(shutil.which("adb"))
    has_rish = bool(shutil.which("rish"))

    if act == "status":
        return {
            "ok": True,
            "adb_available": has_adb,
            "shizuku_rish_available": has_rish,
            "allowed_packages": sorted(ALLOWED_PACKAGES),
        }

    if act == "launch_app":
        pkg = (package or "").strip()
        if pkg not in ALLOWED_PACKAGES:
            return {
                "ok": False,
                "action": "launch_app",
                "error": "Package not in ALLOWED_PACKAGES.",
                "allowed_packages": sorted(ALLOWED_PACKAGES),
            }
        cmd = (
            ["rish", "-c", f"monkey -p {pkg} -c android.intent.category.LAUNCHER 1"]
            if has_rish
            else ["adb", "shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"]
        )
        if dry_run or not confirm:
            return {
                "ok": True,
                "action": "launch_app",
                "package": pkg,
                "dry_run": bool(dry_run),
                "confirm_required": not bool(confirm),
                "command": cmd,
            }
        if not shutil.which(cmd[0]):
            return {"ok": False, "action": "launch_app", "error": f"{cmd[0]} not available."}
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return {
            "ok": proc.returncode == 0,
            "action": "launch_app",
            "package": pkg,
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip()[:500],
            "stderr": (proc.stderr or "").strip()[:500],
        }

    if act == "adb_exec":
        raw = (adb_cmd or "").strip()
        allowed_adb = {"devices", "get-state"}
        parts = raw.split()
        if not parts or parts[0] not in allowed_adb:
            return {
                "ok": False,
                "action": "adb_exec",
                "error": "Only read-only adb subcommands (devices, get-state) are allowed here.",
            }
        cmd = ["adb", *parts]
        if dry_run or not confirm:
            return {"ok": True, "action": "adb_exec", "dry_run": bool(dry_run), "confirm_required": not bool(confirm), "command": cmd}
        if not has_adb:
            return {"ok": False, "action": "adb_exec", "error": "adb not available."}
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return {
            "ok": proc.returncode == 0,
            "action": "adb_exec",
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip()[:500],
            "stderr": (proc.stderr or "").strip()[:500],
        }

    if act == "shizuku_exec":
        raw = (shizuku_cmd or "").strip()
        allowed_shizuku = {"id", "pm list packages -3", "dumpsys battery"}
        if raw not in allowed_shizuku:
            return {
                "ok": False,
                "action": "shizuku_exec",
                "error": "Shizuku command not in allowlist.",
                "allowed_commands": sorted(allowed_shizuku),
            }
        cmd = ["rish", "-c", raw]
        if dry_run or not confirm:
            return {"ok": True, "action": "shizuku_exec", "dry_run": bool(dry_run), "confirm_required": not bool(confirm), "command": cmd}
        if not has_rish:
            return {"ok": False, "action": "shizuku_exec", "error": "rish not available in PATH."}
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return {
            "ok": proc.returncode == 0,
            "action": "shizuku_exec",
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip()[:1000],
            "stderr": (proc.stderr or "").strip()[:500],
        }

    return {"ok": False, "error": f"Unknown action: {act}"}

def _tool_android_action(args: dict) -> dict:
    return android_action(
        action=args.get("action", "status"),
        package=args.get("package"),
        adb_cmd=args.get("adb_cmd"),
        shizuku_cmd=args.get("shizuku_cmd"),
        dry_run=bool(args.get("dry_run", True)),
        confirm=bool(args.get("confirm", False)),
    )

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "android_action",
            "description": "Check ADB/Shizuku status or run guarded allowlisted app launch, adb, or shizuku commands.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string"},
                    "package": {"type": "string"},
                    "adb_cmd": {"type": "string"},
                    "shizuku_cmd": {"type": "string"},
                    "dry_run": {"type": "boolean"},
                    "confirm": {"type": "boolean"},
                },
                "required": [],
            },
        },
    }
]

TOOLS = {
    "android_action": _tool_android_action,
}

import re as _re

_PKG_RE = _re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z0-9_]+)+$")

def manage_app_allowlist(action: str = "list", package: str | None = None) -> dict:
    act = (action or "list").strip().lower()
    if act == "list":
        return {"ok": True, "action": "list", "allowed_packages": sorted(ALLOWED_PACKAGES)}

    pkg = (package or "").strip()
    if not _PKG_RE.match(pkg):
        return {
            "ok": False,
            "action": act,
            "error": "Invalid package name. Expected format like com.example.app.",
        }

    if act == "add":
        ALLOWED_PACKAGES.add(pkg)
        return {"ok": True, "action": "add", "package": pkg, "allowed_packages": sorted(ALLOWED_PACKAGES)}

    if act == "remove":
        existed = pkg in ALLOWED_PACKAGES
        ALLOWED_PACKAGES.discard(pkg)
        return {
            "ok": True,
            "action": "remove",
            "package": pkg,
            "removed": existed,
            "allowed_packages": sorted(ALLOWED_PACKAGES),
        }

    return {"ok": False, "error": f"Unknown allowlist action: {act}. Use list, add, or remove."}

def _tool_manage_app_allowlist(args: dict) -> dict:
    return manage_app_allowlist(
        action=args.get("action", "list"),
        package=args.get("package"),
    )

SCHEMAS.append(
    {
        "type": "function",
        "function": {
            "name": "manage_app_allowlist",
            "description": "List, add, or remove allowed Android package names for guarded launch_app actions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string"},
                    "package": {"type": "string"},
                },
                "required": [],
            },
        },
    }
)

TOOLS["manage_app_allowlist"] = _tool_manage_app_allowlist
