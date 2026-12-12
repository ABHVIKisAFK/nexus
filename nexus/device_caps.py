import os
import shutil
import subprocess
from pathlib import Path

def _cmd_info(name: str) -> dict:
    path = shutil.which(name)
    return {"available": bool(path), "path": path}

def _probe_pm_packages() -> dict:
    if not shutil.which("pm"):
        return {"permitted": False, "reason": "pm command not found"}
    try:
        res = subprocess.run(
            ["pm", "list", "packages"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        if res.returncode == 0 and out:
            lines = [ln.replace("package:", "", 1).strip() for ln in out.splitlines() if ln.strip()]
            return {"permitted": True, "sample_count": len(lines)}
        return {"permitted": False, "reason": (err or out or f"exit={res.returncode}")[:200]}
    except Exception as e:
        return {"permitted": False, "reason": str(e)[:200]}

def detect_capabilities() -> dict:
    storage_roots = [
        Path.home() / "storage" / "shared",
        Path("/sdcard"),
    ]
    linked_storage = next((str(p) for p in storage_roots if p.exists() and os.access(p, os.R_OK)), None)

    termux_cmds = [
        "termux-open",
        "termux-share",
        "termux-notification",
        "termux-notification-list",
        "termux-battery-status",
        "termux-clipboard-get",
        "termux-clipboard-set",
        "termux-tts-speak",
        "termux-speech-to-text",
    ]
    cmds = {c: _cmd_info(c) for c in termux_cmds}
    bridges = {
        "adb": _cmd_info("adb"),
        "rish_shizuku": _cmd_info("rish"),
    }
    pm_status = _probe_pm_packages()

    has_termux_api = any(
        cmds[k]["available"]
        for k in ("termux-battery-status", "termux-clipboard-get", "termux-tts-speak", "termux-speech-to-text")
    )
    has_bridge = bridges["adb"]["available"] or bridges["rish_shizuku"]["available"]

    if has_bridge and pm_status.get("permitted"):
        tier = "privileged_bridge"
    elif has_termux_api or linked_storage:
        tier = "termux_standard"
    else:
        tier = "base_cli"

    hints = []
    if not linked_storage:
        hints.append("Run termux-setup-storage and grant storage permission to access /sdcard folders.")
    if not has_termux_api:
        hints.append("Install Termux:API app and 'pkg install termux-api' for battery, clipboard, TTS, STT, and notifications.")
    if not pm_status.get("permitted") and not has_bridge:
        hints.append("Direct pm/am package queries are restricted on standard Android; optionally configure Wireless ADB (android-tools) or Shizuku (rish) for advanced device control.")

    return {
        "tier": tier,
        "shared_storage": {"accessible": bool(linked_storage), "path": linked_storage},
        "termux_commands": cmds,
        "bridges": bridges,
        "pm_packages": pm_status,
        "setup_hints": hints,
    }

def _tool_device_capabilities(_args: dict) -> dict:
    return detect_capabilities()

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "device_capabilities",
            "description": "Detect Android/Termux capabilities, storage access, Termux:API availability, and ADB/Shizuku bridge status across any Android phone.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    }
]

TOOLS = {
    "device_capabilities": _tool_device_capabilities,
}
