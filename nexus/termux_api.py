"""Termux:API helpers for NEXUS (battery, clipboard, notifications, TTS)."""
import argparse
import json
import shutil
import subprocess
from nexus import fileops as fo


def _need_cmd(cmd: str) -> tuple[bool, str | None]:
    if shutil.which(cmd):
        return True, None
    return False, (
        f"'{cmd}' is not installed. Install the Termux:API Android app and run: "
        "pkg install termux-api"
    )


def _run_api(args: list[str], input_text: str | None = None, timeout: int = 20) -> dict:
    ok, err = _need_cmd(args[0])
    if not ok:
        return {"error": err}
    try:
        proc = subprocess.run(
            args,
            input=input_text,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"error": f"'{args[0]}' timed out after {timeout}s."}
    except OSError as e:
        return {"error": f"Failed to run '{args[0]}': {e}"}

    if proc.returncode != 0:
        return {
            "error": (proc.stderr or proc.stdout or f"'{args[0]}' exited with {proc.returncode}").strip()[:200]
        }
    raw = (proc.stdout or "").strip()
    try:
        parsed = json.loads(raw) if raw else {}
        return {"ok": True, "data": parsed}
    except ValueError:
        return {"ok": True, "text": raw}


def battery_status() -> dict:
    return _run_api(["termux-battery-status"])


def clipboard_get() -> dict:
    res = _run_api(["termux-clipboard-get"])
    if "text" in res:
        res["text"] = res["text"][:4000]
    return res


def clipboard_set(text: str) -> dict:
    if not isinstance(text, str) or not text:
        return {"error": "text is required to set clipboard."}
    if len(text.encode("utf-8")) > 16384:
        return {"error": "Clipboard text too large (max 16 KB)."}
    stop = fo._gate(
        "NEXUS wants to OVERWRITE your Android clipboard with:",
        [text[:120] + ("..." if len(text) > 120 else "")],
    )
    if stop:
        return stop
    return _run_api(["termux-clipboard-set"], input_text=text)


def notify(title: str, content: str) -> dict:
    t = (title or "NEXUS").strip()[:100]
    c = (content or "").strip()[:500]
    if not c:
        return {"error": "content is required for a notification."}
    return _run_api(["termux-notification", "-t", t, "-c", c])


def speak(text: str) -> dict:
    txt = (text or "").strip()[:1000]
    if not txt:
        return {"error": "text is required for speech output."}
    return _run_api(["termux-tts-speak"], input_text=txt, timeout=45)


def _tool_battery(a: dict) -> dict:
    return battery_status()


def _tool_clipboard(a: dict) -> dict:
    action = (a.get("action") or "get").lower()
    if action == "get":
        return clipboard_get()
    if action == "set":
        return clipboard_set(a.get("text") or "")
    return {"error": "action must be 'get' or 'set'."}


def _tool_notify(a: dict) -> dict:
    return notify(a.get("title") or "NEXUS", a.get("content") or "")


def _tool_speak(a: dict) -> dict:
    return speak(a.get("text") or "")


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
    _schema("battery_status", "Read Android battery level, health, status, and temperature via Termux:API.", {}),
    _schema(
        "clipboard",
        "Read (action=get) or set (action=set, asks user approval) the Android clipboard via Termux:API.",
        {
            "action": {"type": "string", "enum": ["get", "set"]},
            "text": {"type": "string", "description": "Text to write when action=set"},
        },
        ("action",),
    ),
    _schema(
        "send_notification",
        "Show an Android notification via Termux:API.",
        {
            "title": {"type": "string"},
            "content": {"type": "string"},
        },
        ("content",),
    ),
    _schema(
        "speak_text",
        "Speak text aloud using Android text-to-speech via Termux:API.",
        {"text": {"type": "string"}},
        ("text",),
    ),
]

TOOLS = {
    "battery_status": _tool_battery,
    "clipboard": _tool_clipboard,
    "send_notification": _tool_notify,
    "speak_text": _tool_speak,
}


def main() -> None:
    p = argparse.ArgumentParser(prog="nexus.termux_api")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("battery")
    sub.add_parser("clip-get")
    p_cs = sub.add_parser("clip-set")
    p_cs.add_argument("text")
    p_n = sub.add_parser("notify")
    p_n.add_argument("content")
    p_n.add_argument("--title", default="NEXUS")
    p_s = sub.add_parser("speak")
    p_s.add_argument("text")

    args = p.parse_args()
    if args.cmd == "battery":
        print(json.dumps(battery_status(), indent=2))
    elif args.cmd == "clip-get":
        print(json.dumps(clipboard_get(), indent=2))
    elif args.cmd == "clip-set":
        print(json.dumps(clipboard_set(args.text), indent=2))
    elif args.cmd == "notify":
        print(json.dumps(notify(args.title, args.content), indent=2))
    elif args.cmd == "speak":
        print(json.dumps(speak(args.text), indent=2))


if __name__ == "__main__":
    main()
