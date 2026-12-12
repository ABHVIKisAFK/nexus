"""System diagnostics and health checks for NEXUS."""
import argparse
import importlib
import json
import os
import shutil
import sqlite3
import urllib.error
import urllib.request

HOME = os.path.expanduser("~")
NEXUS_DIR = os.path.join(HOME, ".nexus")
ENV_FILE = os.path.join(NEXUS_DIR, ".env")
MEMORY_DB = os.path.join(NEXUS_DIR, "memory.db")


def _read_env_keys() -> dict[str, bool]:
    keys = {"GROQ_API_KEY": False, "GEMINI_API_KEY": False, "OPENAI_API_KEY": False, "ANTHROPIC_API_KEY": False}
    for path in (ENV_FILE, os.path.join(HOME, ".nexus_tavily_key")):
        if os.path.isfile(path):
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        s = line.strip()
                        for k in list(keys.keys()):
                            if s.startswith(k + "="):
                                val = s.split("=", 1)[1].strip().strip('"').strip("'")
                                if val:
                                    keys[k] = True
            except OSError:
                pass
    for k in list(keys.keys()):
        if os.environ.get(k, "").strip():
            keys[k] = True
    return keys


def _check_binaries() -> dict[str, dict]:
    bins = {
        "python": "Required runtime",
        "bash": "Shell execution",
        "git": "Repository status/diffs (pkg install git)",
        "tesseract": "OCR on images/PDFs (pkg install tesseract)",
        "pdftoppm": "PDF rendering for OCR (pkg install poppler)",
        "pdftotext": "PDF text extraction (pkg install poppler)",
        "pdfinfo": "PDF page metadata (pkg install poppler)",
        "ffmpeg": "Image resizing/encoding (pkg install ffmpeg)",
        "termux-open": "Open files/intents (pkg install termux-tools)",
        "termux-battery-status": "Termux:API battery info (pkg install termux-api)",
        "termux-clipboard-get": "Termux:API clipboard read (pkg install termux-api)",
        "termux-tts-speak": "Termux:API text-to-speech (pkg install termux-api)",
    }
    out = {}
    for b, note in bins.items():
        found = shutil.which(b)
        out[b] = {"installed": bool(found), "path": found, "note": note}
    return out


def _check_python_modules() -> dict[str, bool]:
    mods = [
        "requests",
        "bs4",
        "nexus.config",
        "nexus.provider",
        "nexus.tools",
        "nexus.cli",
        "nexus.ocr",
        "nexus.vision",
        "nexus.fileops",
        "nexus.filetools",
        "nexus.webfiles",
        "nexus.memory",
        "nexus.shell",
        "nexus.termux_api",
    ]
    res = {}
    for m in mods:
        try:
            importlib.import_module(m)
            res[m] = True
        except Exception:
            res[m] = False
    return res


def _check_storage_and_db() -> dict:
    shared = os.path.join(HOME, "storage", "shared")
    db_ok = False
    db_err = None
    if os.path.isfile(MEMORY_DB):
        try:
            conn = sqlite3.connect(MEMORY_DB, timeout=5)
            conn.execute("PRAGMA integrity_check;").fetchone()
            conn.close()
            db_ok = True
        except Exception as e:
            db_err = str(e)[:120]
    else:
        db_ok = True  # Not created yet is fine before first use

    return {
        "nexus_dir_exists": os.path.isdir(NEXUS_DIR),
        "shared_storage_linked": os.path.isdir(shared),
        "memory_db_path": MEMORY_DB,
        "memory_db_healthy": db_ok,
        "memory_db_error": db_err,
    }


def _check_network(check_net: bool = False) -> dict:
    if not check_net:
        return {"checked": False, "note": "Pass check_network=true to test outbound reachability."}
    targets = {
        "groq_api": "https://api.groq.com/openai/v1/models",
        "f_droid": "https://f-droid.org/",
    }
    results = {}
    for name, url in targets.items():
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "NEXUS-Doctor/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                results[name] = {"reachable": True, "status": resp.status}
        except urllib.error.HTTPError as e:
            results[name] = {"reachable": True, "status": e.code}
        except Exception as e:
            results[name] = {"reachable": False, "error": str(e)[:120]}
    return {"checked": True, "endpoints": results}


def run_diagnostics(check_network: bool = False) -> dict:
    bins = _check_binaries()
    mods = _check_python_modules()
    storage = _check_storage_and_db()
    keys = _read_env_keys()
    net = _check_network(check_network)

    missing_mods = [k for k, v in mods.items() if not v]
    missing_bins = [k for k, v in bins.items() if not v["installed"]]
    configured_keys = [k for k, v in keys.items() if v]

    suggestions = []
    if not storage["shared_storage_linked"]:
        suggestions.append("Run termux-setup-storage and grant storage permission.")
    if not configured_keys:
        suggestions.append("Set at least one provider API key (e.g., GROQ_API_KEY) in ~/.nexus/.env.")
    if missing_mods:
        suggestions.append("Check import errors on missing modules: " + ", ".join(missing_mods))
    if not bins["tesseract"]["installed"] or not bins["pdftoppm"]["installed"]:
        suggestions.append("Install OCR/PDF tools with: pkg install tesseract poppler")
    if not bins["termux-battery-status"]["installed"]:
        suggestions.append("For Android hardware/TTS/clipboard tools, install Termux:API app + pkg install termux-api")

    return {
        "healthy_core": not missing_mods and storage["memory_db_healthy"],
        "configured_api_keys": configured_keys,
        "missing_binaries": missing_bins,
        "missing_modules": missing_mods,
        "storage_and_db": storage,
        "binaries": bins,
        "modules": mods,
        "network": net,
        "suggestions": suggestions,
    }


def _tool_doctor(a: dict) -> dict:
    return run_diagnostics(check_network=bool(a.get("check_network")))


SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "run_diagnostics",
            "description": "Run a system health check across NEXUS modules, Termux binaries, storage/SQLite DB, API key presence, and optional network reachability.",
            "parameters": {
                "type": "object",
                "properties": {
                    "check_network": {"type": "boolean", "description": "Whether to test live outbound HTTPS reachability"},
                },
            },
        },
    }
]

TOOLS = {"run_diagnostics": _tool_doctor}


def main() -> None:
    p = argparse.ArgumentParser(prog="nexus.doctor")
    p.add_argument("--net", action="store_true", help="Check live network reachability")
    args = p.parse_args()
    print(json.dumps(run_diagnostics(check_network=args.net), indent=2))


if __name__ == "__main__":
    main()
