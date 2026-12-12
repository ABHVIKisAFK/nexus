"""Voice input helper via Termux:API for NEXUS."""
import argparse
import json
import shutil
import subprocess
from nexus import termux_api


def listen_once(timeout: int = 25) -> dict:
    cmd = "termux-speech-to-text"
    if not shutil.which(cmd):
        return {
            "error": "'termux-speech-to-text' is not installed. Install the Termux:API Android app and run: pkg install termux-api"
        }
    lim = max(5, min(int(timeout or 25), 90))
    try:
        proc = subprocess.run([cmd], capture_output=True, text=True, errors="replace", timeout=lim)
    except subprocess.TimeoutExpired:
        return {"error": f"Speech recognition timed out after {lim}s."}
    except OSError as e:
        return {"error": f"Failed to run '{cmd}': {e}"}

    if proc.returncode != 0:
        return {"error": (proc.stderr or proc.stdout or f"'{cmd}' exited with {proc.returncode}").strip()[:200]}

    transcript = " ".join((proc.stdout or "").split()).strip()
    if not transcript:
        return {"ok": False, "transcript": "", "note": "No speech captured."}
    return {"ok": True, "transcript": transcript}


SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "listen_speech",
            "description": "Capture a spoken phrase using Android speech-to-text via Termux:API and return the transcript.",
            "parameters": {
                "type": "object",
                "properties": {
                    "timeout": {"type": "integer", "description": "Listen timeout in seconds (5-90, default 25)"},
                },
            },
        },
    }
]

TOOLS = {
    "listen_speech": lambda a: listen_once(timeout=int(a.get("timeout") or 25)),
    "speak_aloud": lambda a: termux_api.speak(a.get("text") or ""),
}
SCHEMAS.append(
    {
        "type": "function",
        "function": {
            "name": "speak_aloud",
            "description": "Speak a short response aloud using Android TTS via Termux:API.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    }
)


def main() -> None:
    p = argparse.ArgumentParser(prog="nexus.voice")
    sub = p.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("listen"); ls.add_argument("--timeout", type=int, default=25)
    sp = sub.add_parser("say"); sp.add_argument("text")
    a = p.parse_args()
    if a.cmd == "listen":
        print(json.dumps(listen_once(a.timeout), indent=2, ensure_ascii=False))
    else:
        print(json.dumps(termux_api.speak(a.text), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
