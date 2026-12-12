"""Universal Android app discovery and launching for NEXUS."""
import json
import re
import shlex
import shutil
import subprocess
from functools import lru_cache

ALIASES = {
    "youtube": "com.google.android.youtube",
    "youtube music": "com.google.android.apps.youtube.music",
    "whatsapp": "com.whatsapp",
    "instagram": "com.instagram.android",
    "chrome": "com.android.chrome",
    "gmail": "com.google.android.gm",
    "google maps": "com.google.android.apps.maps",
    "maps": "com.google.android.apps.maps",
    "photos": "com.google.android.apps.photos",
    "spotify": "com.spotify.music",
    "settings": "com.android.settings",
    "play store": "com.android.vending",
    "google drive": "com.google.android.apps.docs",
    "calendar": "com.google.android.calendar",
}


def _run(cmd, timeout=15):
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        )
        return {
            "ok": p.returncode == 0,
            "stdout": (p.stdout or "").strip(),
            "stderr": (p.stderr or "").strip(),
        }
    except Exception as e:
        return {"ok": False, "stdout": "", "stderr": str(e)}


def _valid_package(value):
    return bool(re.fullmatch(
        r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+", value
    ))


def _android(cmd):
    attempts = []

    direct = shutil.which(cmd[0])
    if direct:
        r = _run([direct, *cmd[1:]])
        if r["ok"]:
            return {**r, "method": "termux"}
        attempts.append(r["stderr"])

    rish = shutil.which("rish")
    if rish:
        r = _run([rish, "-c", shlex.join(cmd)])
        if r["ok"]:
            return {**r, "method": "shizuku"}
        attempts.append(r["stderr"])

    adb = shutil.which("adb")
    if adb:
        r = _run([adb, "shell", *cmd])
        if r["ok"]:
            return {**r, "method": "adb"}
        attempts.append(r["stderr"])

    return {
        "ok": False,
        "stderr": next((x for x in attempts if x),
                       "No working Android command route. Configure Shizuku or ADB.")
    }


def _normalise(value):
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _parse_api_apps(raw):
    try:
        data = json.loads(raw)
    except Exception:
        return []

    if isinstance(data, dict):
        for key in ("apps", "applications", "data"):
            if isinstance(data.get(key), list):
                data = data[key]
                break

    if not isinstance(data, list):
        return []

    apps = []
    for item in data:
        if not isinstance(item, dict):
            continue
        package = (
            item.get("packageName") or item.get("package_name")
            or item.get("package") or item.get("pkg")
        )
        name = (
            item.get("appName") or item.get("app_name")
            or item.get("label") or item.get("name")
        )
        if package and _valid_package(str(package)):
            apps.append({
                "name": str(name or package),
                "package": str(package)
            })
    return apps


@lru_cache(maxsize=1)
def _installed_apps():
    api = shutil.which("termux-app-list")
    if api:
        r = _run([api], timeout=20)
        if r["ok"]:
            apps = _parse_api_apps(r["stdout"])
            if apps:
                return apps, "termux-app-list"

    r = _android(["pm", "list", "packages", "-3"])
    if not r["ok"]:
        return [], None

    packages = sorted({
        line.strip().removeprefix("package:")
        for line in r["stdout"].splitlines()
        if line.strip().startswith("package:")
    })

    return [
        {"name": p, "package": p} for p in packages
    ], r.get("method")


def list_apps(args=None):
    args = args or {}

    if args.get("refresh"):
        _installed_apps.cache_clear()

    apps, method = _installed_apps()

    if not apps:
        return {
            "ok": False,
            "error": "Couldn't retrieve installed apps.",
            "hint": "Install Termux:API or configure Shizuku/ADB."
        }

    query = _normalise(args.get("query", ""))
    if query:
        apps = [
            a for a in apps
            if query in _normalise(a["name"])
            or query in _normalise(a["package"])
        ]

    limit = max(1, min(int(args.get("limit", 100)), 300))

    return {
        "ok": True,
        "count": len(apps),
        "shown": min(len(apps), limit),
        "apps": apps[:limit],
        "truncated": len(apps) > limit,
        "method": method,
        "note": (
            "Names are available through Termux:API."
            if method == "termux-app-list"
            else "Only package IDs were available."
        )
    }


def _resolve(query):
    query = query.strip()

    if not query:
        return None, [], "Provide an app name or package ID."

    alias = ALIASES.get(query.lower())
    if alias:
        return alias, [], None

    if _valid_package(query):
        return query, [], None

    apps, _ = _installed_apps()
    wanted = _normalise(query)

    exact = [
        a for a in apps
        if _normalise(a["name"]) == wanted
        or _normalise(a["package"]) == wanted
    ]

    if len(exact) == 1:
        return exact[0]["package"], [], None

    partial = [
        a for a in apps
        if wanted in _normalise(a["name"])
        or wanted in _normalise(a["package"])
    ]

    if len(partial) == 1:
        return partial[0]["package"], [], None

    if len(exact) > 1:
        return None, exact[:10], None

    if len(partial) > 1:
        return None, partial[:10], None

    return None, [], "No installed app matched that name."


def launch_app(args):
    requested = str(
        args.get("app", args.get("package", ""))
    ).strip()

    package, matches, error = _resolve(requested)

    if matches:
        return {
            "ok": False,
            "ambiguous": True,
            "matches": matches,
            "note": "Ask which matching app the user means."
        }

    if error:
        return {"ok": False, "error": error}

    if not _valid_package(package):
        return {"ok": False, "error": "Invalid package ID."}

    r = _android([
        "monkey", "-p", package,
        "-c", "android.intent.category.LAUNCHER", "1"
    ])

    output = (r.get("stdout", "") + " " + r.get("stderr", "")).lower()
    failed = (
        not r["ok"]
        or "no activities found" in output
        or "error:" in output
        or "exception" in output
    )

    if failed:
        r = _android([
            "am", "start",
            "-a", "android.intent.action.MAIN",
            "-c", "android.intent.category.LAUNCHER",
            "-p", package
        ])

        output = (r.get("stdout", "") + " " + r.get("stderr", "")).lower()
        failed = (
            not r["ok"]
            or "error:" in output
            or "exception" in output
            or "unable to resolve" in output
        )

    if failed:
        return {
            "ok": False,
            "package": package,
            "error": r.get("stderr") or r.get("stdout"),
            "hint": "Check app installation and Shizuku/ADB permissions."
        }

    return {
        "ok": True,
        "package": package,
        "method": r.get("method"),
        "note": "Android accepted the launch request."
    }


SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_apps",
            "description": "Discover installed Android apps and search by name or package ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                    "refresh": {"type": "boolean"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "launch_app",
            "description": "Launch any installed Android app by name or package ID. Resolve ambiguous names before launching.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {"type": "string"},
                    "package": {"type": "string"}
                }
            }
        }
    }
]

TOOLS = {
    "list_apps": list_apps,
    "launch_app": launch_app
}
