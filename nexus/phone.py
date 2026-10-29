import os
import re
import shutil
import subprocess

SHARED = os.path.expanduser("~/storage/shared")
STAGING = os.path.expanduser("~/nexus_downloads")
DEFAULT_BASE = os.path.join(SHARED, "Documents")
SKIP_TOP = ("android", "lost.dir")


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _inside(path, root):
    p = os.path.realpath(path)
    r = os.path.realpath(root)
    return p == r or p.startswith(r + os.sep)


def _storage_error():
    if not os.path.isdir(SHARED):
        return ("Phone storage is not linked. Run termux-setup-storage "
                "in Termux and tap Allow.")
    if not os.access(SHARED, os.W_OK):
        return "Termux has no write access to phone storage."
    return None


def _show(path):
    rel = os.path.relpath(os.path.realpath(path), os.path.realpath(SHARED))
    return "Internal storage/" + rel


def _find_dirs(name, depth=3):
    want = _norm(name)
    out = []

    def walk(d, lvl):
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            if e.name.startswith(".") or not e.is_dir(follow_symlinks=False):
                continue
            if lvl == 0 and e.name.lower() in SKIP_TOP:
                continue
            if _norm(e.name) == want:
                out.append(e.path)
            if lvl + 1 < depth:
                walk(e.path, lvl + 1)

    walk(SHARED, 0)
    return out


def _find_files(name, depth=5):
    want = name.lower()
    out = []

    def walk(d, lvl):
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            if e.name.startswith("."):
                continue
            if e.is_dir(follow_symlinks=False):
                if lvl == 0 and e.name.lower() in SKIP_TOP:
                    continue
                if lvl + 1 < depth:
                    walk(e.path, lvl + 1)
            elif e.is_file(follow_symlinks=False):
                n = e.name.lower()
                if n == want or n == want + ".pdf":
                    out.append(e.path)

    walk(SHARED, 0)
    return out[:20]


def _dest(folder):
    f = (folder or "").strip()
    if f.startswith(("/", "~")):
        p = os.path.expanduser(f)
        if _inside(p, SHARED):
            return p, None, None
        return None, None, "Folder must be inside phone storage."
    name = re.sub(r'[\\/:*?"<>|]+', " ", f).strip(" .")[:60]
    if not name:
        return None, None, "folder name is required"
    hits = _find_dirs(name)
    if len(hits) > 1:
        return None, hits, None
    if hits:
        return hits[0], None, None
    return os.path.join(DEFAULT_BASE, name), None, None


def _sources(a):
    paths = a.get("files")
    if paths:
        return [os.path.expanduser(str(p)) for p in paths][:200], None
    src = a.get("from_folder")
    if src:
        src = os.path.expanduser(src)
    else:
        try:
            dirs = [os.path.join(STAGING, d) for d in os.listdir(STAGING)
                    if not d.startswith("_")
                    and os.path.isdir(os.path.join(STAGING, d))]
        except OSError:
            dirs = []
        if not dirs:
            return None, "No downloaded files found to save."
        src = max(dirs, key=os.path.getmtime)
    if not os.path.isdir(src):
        return None, "Source folder not found: " + src
    names = sorted(n for n in os.listdir(src) if not n.startswith("."))
    return [os.path.join(src, n) for n in names][:200], None


def save_files(a):
    err = _storage_error()
    if err:
        return {"error": err}
    dest, hits, derr = _dest(a.get("folder"))
    if derr:
        return {"error": derr}
    if hits:
        return {"ask_user": "Several folders have that name. Ask which one.",
                "choices": [_show(h) for h in hits], "paths": hits}
    files, serr = _sources(a)
    if serr:
        return {"error": serr}
    good = []
    for f in files:
        if (os.path.isfile(f) and not os.path.islink(f)
                and (_inside(f, STAGING) or _inside(f, SHARED))):
            good.append(f)
    if not good:
        return {"error": "No usable files to save."}
    created = not os.path.isdir(dest)
    try:
        os.makedirs(dest, exist_ok=True)
    except OSError as e:
        return {"error": "Could not create the folder: " + str(e)[:100]}
    copied, same, renamed, failed = [], 0, 0, []
    for f in good:
        name = os.path.basename(f)
        target = os.path.join(dest, name)
        if os.path.exists(target):
            if os.path.getsize(target) == os.path.getsize(f):
                same += 1
                continue
            base, ext = os.path.splitext(name)
            i = 1
            while os.path.exists(target):
                target = os.path.join(dest, "%s_%d%s" % (base, i, ext))
                i += 1
            renamed += 1
        try:
            shutil.copyfile(f, target)
            copied.append(os.path.basename(target))
        except OSError as e:
            failed.append({"file": name, "error": str(e)[:60]})
    return {"saved_to": dest, "where": _show(dest),
            "created_folder": created, "copied": len(copied),
            "already_there": same, "saved_under_new_name": renamed,
            "failed": failed[:5],
            "note": "Files were copied; the originals were not deleted."}


def find_folder(a):
    err = _storage_error()
    if err:
        return {"error": err}
    name = (a.get("name") or "").strip()
    if not name:
        return {"error": "name is required"}
    hits = _find_dirs(name)
    return {"found": len(hits), "paths": hits,
            "where": [_show(h) for h in hits]}


def open_pdf(a):
    q = (a.get("name") or a.get("path") or "").strip()
    if not q:
        return {"error": "name or path is required"}
    err = _storage_error()
    if err:
        return {"error": err}
    if "/" in q or q.startswith("~"):
        path = os.path.expanduser(q)
        if not _inside(path, SHARED):
            return {"error": "Only files in phone storage can be opened. "
                             "Save it there first with save_files."}
        if not os.path.isfile(path):
            return {"error": "File not found: " + path}
    else:
        hits = _find_files(q)
        if not hits:
            return {"error": "No file with that name in phone storage. "
                             "If it was just downloaded, save it to a "
                             "phone folder first."}
        if len(hits) > 1:
            return {"ask_user": "Several files have that name.",
                    "paths": hits}
        path = hits[0]
    try:
        r = subprocess.run(["termux-open", "--view", path],
                           capture_output=True, text=True, timeout=20)
    except FileNotFoundError:
        return {"error": "termux-open not found. Run: pkg install termux-tools"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "termux-open timed out"}
    if r.returncode != 0:
        return {"ok": False, "error": (r.stderr or r.stdout)[:120]}
    return {"ok": True, "file": path,
            "note": "The open command ran. It cannot confirm that a "
                    "viewer app actually appeared."}


SCHEMAS = [
    {"type": "function", "function": {
        "name": "save_files",
        "description": "Copy downloaded files into a named folder on the "
                       "phone's storage. Finds the folder if it exists, "
                       "creates it if not. Never overwrites or deletes.",
        "parameters": {"type": "object", "properties": {
            "folder": {"type": "string"},
            "from_folder": {"type": "string"},
            "files": {"type": "array", "items": {"type": "string"}}},
            "required": ["folder"]}}},
    {"type": "function", "function": {
        "name": "find_folder",
        "description": "Find where a folder with this name is on the phone.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string"}}, "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "open_pdf",
        "description": "Open a PDF stored in phone storage in the phone's "
                       "PDF viewer, by file name or full path.",
        "parameters": {"type": "object", "properties": {
            "name": {"type": "string"}, "path": {"type": "string"}}}}},
]

TOOLS = {"save_files": save_files, "find_folder": find_folder,
         "open_pdf": open_pdf}
