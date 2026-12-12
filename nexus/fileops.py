"""Safe file and folder operations for NEXUS (core).

Rules (enforced here, not left to the AI model):
  * Only phone storage (~/storage/shared), ~/nexus_downloads and extra
    folders that the PERSON added with:  python -m nexus.fileops add-root
  * Never the Android folder, NEXUS's own code and keys, ~/.ssh, ~/.termux,
    shortcuts (symlinks), or the trash folder.
  * Moves, renames, deletes and overwrites ask the PERSON on screen. The
    model cannot answer for them; with nobody to ask they refuse.
  * Delete never destroys anything: items go to a hidden .nexus_trash
    folder on the same storage and can be restored.
  * Nothing is overwritten unless overwrite=true AND the person agrees; the
    old version then goes to the trash too.
  * Every change is written to ~/.nexus/file_actions.jsonl.
  * Permanent deletion is only possible by the person running:
        python -m nexus.fileops empty-trash   (or purge-trash --days N)
"""
import argparse
import fnmatch
import glob
import itertools
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time

from nexus import indexer, phone

LOG_DIR = os.path.expanduser("~/.nexus")
LOG = os.path.join(LOG_DIR, "file_actions.jsonl")
ROOTS_FILE = os.path.join(LOG_DIR, "file_roots.json")
TRASH = ".nexus_trash"
PROTECTED_TOP = {"android", "dcim", "download", "downloads", "documents",
                 "pictures", "music", "movies", "alarms", "notifications",
                 "ringtones", "podcasts", "audiobooks", "lost.dir"}
SECRET_DIRS = {".nexus", ".ssh", ".gnupg", ".termux"}
PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_ITEMS = 200
MAX_SELECT = 1000
SCAN_CAP = 100000
BIG_COPY = 500 * 1024 * 1024
UNDOABLE = ("delete", "move", "mkdir", "edit")
_counter = itertools.count(1)


# ---------- paths and roots ----------

def _inside(path, base):
    return path == base or path.startswith(base.rstrip(os.sep) + os.sep)


def _extra_roots():
    try:
        with open(ROOTS_FILE) as f:
            return [os.path.realpath(p) for p in json.load(f)
                    if os.path.isdir(p)]
    except (OSError, ValueError, TypeError):
        return []


def _roots():
    out = []
    for r in ([os.path.realpath(phone.SHARED),
               os.path.realpath(phone.STAGING)] + _extra_roots()):
        if r not in out:
            out.append(r)
    return out


def _never(real):
    return any(_inside(real, os.path.realpath(b)) for b in (LOG_DIR, PROJECT))


def _expand(p):
    p = str(p or "").strip()
    if p.startswith("Internal storage/"):
        p = os.path.join(phone.SHARED, p[len("Internal storage/"):])
    return os.path.expanduser(p)


def _label(root):
    if root == os.path.realpath(phone.SHARED):
        return "Internal storage"
    if root == os.path.realpath(phone.STAGING):
        return "nexus_downloads"
    return os.path.basename(root) or root


def _show(real, root):
    rel = os.path.relpath(real, root)
    return _label(root) + ("" if rel == "." else "/" + rel)


def _alias(real, root):
    """The path as NEXUS shows it elsewhere (~/storage/shared/...)."""
    rel = os.path.relpath(real, root)
    if root == os.path.realpath(phone.SHARED):
        base = phone.SHARED
    elif root == os.path.realpath(phone.STAGING):
        base = phone.STAGING
    else:
        base = root
    return base if rel == "." else os.path.join(base, rel)


def _root_of(real):
    for r in _roots():
        if _inside(real, r):
            return r
    return None


def _resolve(p, must_exist=True, allow_link=False):
    """Returns (real, root, error). Symlinks are refused unless
    allow_link (fine for destinations, listing and reading)."""
    raw = _expand(p)
    if not raw or not os.path.isabs(raw):
        return None, None, ("Use a full path starting with ~ or / (for "
                            "example one from find_folder).")
    if not allow_link and os.path.islink(raw.rstrip(os.sep) or raw):
        return None, None, "Shortcuts (symlinks) are not changed: " + raw
    real = os.path.realpath(raw)
    root = _root_of(real)
    if root is None:
        return None, None, ("Only phone storage, nexus_downloads and "
                            "folders you added can be used: " + raw)
    if set(real.split(os.sep)) & SECRET_DIRS or _never(real):
        return None, None, ("NEXUS's own files and system secrets are "
                            "off limits.")
    parts = os.path.relpath(real, root).split(os.sep)
    if TRASH in parts:
        return None, None, "The trash folder is managed separately."
    if root == os.path.realpath(phone.SHARED) and parts[0].lower() == \
            "android":
        return None, None, "The Android folder is off limits."
    if must_exist and not os.path.lexists(real):
        return None, None, "Not found: " + raw
    return real, root, None


def _protected(real, root):
    rel = os.path.relpath(real, root)
    if rel == ".":
        return "that is a main storage folder"
    if (root == os.path.realpath(phone.SHARED) and os.sep not in rel
            and rel.lower() in PROTECTED_TOP):
        return "'%s' is a standard phone folder" % rel
    return None


def _size(path, cap=50000):
    if os.path.isfile(path):
        try:
            return os.path.getsize(path), 1
        except OSError:
            return 0, 1
    total = n = 0
    for d, _, files in os.walk(path):
        for f in files:
            n += 1
            try:
                total += os.path.getsize(os.path.join(d, f))
            except OSError:
                pass
            if n >= cap:
                return total, n
    return total, n


def _fmt(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" \
                else "%.1f %s" % (n, unit)
        n /= 1024.0


# ---------- the human gate ----------

def _ask(title, lines):
    """Ask the person. True/False, or None if nobody can be asked."""
    if not sys.stdin.isatty():
        return None
    print("\n" + title)
    for l in lines[:10]:
        print("   " + l)
    if len(lines) > 10:
        print("   ... and %d more" % (len(lines) - 10))
    try:
        return input("Allow this? (yes/no): ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _gate(title, lines):
    ok = _ask(title, lines)
    if ok is None:
        return {"error": "This needs the user to approve it on screen, and "
                         "no one can be asked right now. Nothing changed."}
    if not ok:
        return {"cancelled": "The user said no. Nothing was changed. Do "
                             "not try again unless the user asks."}
    return None


# ---------- log, index, gallery ----------

def _entries():
    out = []
    try:
        with open(LOG) as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def _append(rec):
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(json.dumps(rec) + "\n")


def _log(action, items, created=()):
    ents = _entries()
    nid = 1 + max([e.get("id", 0) for e in ents] or [0])
    _append({"id": nid, "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
             "action": action, "items": items, "created": list(created)})
    return nid


def _forget(real_paths):
    """Drop files that moved or were deleted from the NEXUS indexes."""
    try:
        db = indexer.connect()
        sh = os.path.realpath(phone.SHARED)
        for p in real_paths:
            variants = {p}
            if _inside(p, sh):
                variants.add(phone.SHARED + p[len(sh):])
            for v in variants:
                like = v.rstrip(os.sep) + os.sep
                for table in ("files", "doctext", "doc_fts", "photo_tags",
                              "photo_fts"):
                    try:
                        db.execute(
                            "DELETE FROM %s WHERE path=? OR "
                            "substr(path,1,?)=?" % table,
                            (v, len(like), like))
                    except sqlite3.OperationalError:
                        pass
        db.commit()
    except Exception:
        pass


def _media_scan(paths):
    """Tell the Gallery about changes (needs Termux:API; best effort)."""
    exe = shutil.which("termux-media-scan")
    sh = os.path.realpath(phone.SHARED)
    todo = [p for p in paths if _inside(p, sh)][:50]
    if not exe or not todo:
        return
    cmd = [exe] + (["-r"] if any(os.path.isdir(p) for p in todo) else [])
    try:
        subprocess.run(cmd + todo, capture_output=True, timeout=30)
    except Exception:
        pass


# ---------- choosing items ----------

SELECT_PROPS = {
    "folder": {"type": "string"},
    "pattern": {"type": "string",
                "description": "Name pattern(s), e.g. *.pdf or *.jpg,*.png"},
    "ext": {"type": "string", "description": "e.g. pdf or pdf,docx"},
    "kind": {"type": "string",
             "enum": ["image", "video", "audio", "document", "other"]},
    "type": {"type": "string", "enum": ["file", "folder", "any"]},
    "recursive": {"type": "boolean"},
    "older_than_days": {"type": "number"},
    "newer_than_days": {"type": "number"},
    "larger_than_mb": {"type": "number"},
    "smaller_than_mb": {"type": "number"},
    "hidden": {"type": "boolean"},
    "empty_folders": {"type": "boolean"},
}
SELECT_SCHEMA = {
    "type": "object",
    "description": "Pick many items by rules instead of listing paths: "
                   "folder (required), pattern (*.pdf), ext, kind "
                   "(image/video/audio/document), type (file/folder), "
                   "recursive, older_than_days, newer_than_days, "
                   "larger_than_mb, smaller_than_mb, hidden, "
                   "empty_folders."}


def _csv(v):
    return [x.strip().lower() for x in str(v or "").split(",") if x.strip()]


def _select(sel):
    """Pick files/folders by rules. Returns (real paths, error)."""
    if not isinstance(sel, dict) or not sel.get("folder"):
        return None, "select needs a folder."
    base, root, err = _resolve(sel["folder"], allow_link=True)
    if err:
        return None, err
    if not os.path.isdir(base):
        return None, "Not a folder: " + str(sel["folder"])
    pats, exts = _csv(sel.get("pattern")), \
        [e.lstrip(".") for e in _csv(sel.get("ext"))]
    kind, typ = sel.get("kind"), sel.get("type") or "file"
    empty = bool(sel.get("empty_folders"))
    if empty:
        typ = "folder"
    rec = bool(sel.get("recursive", empty))
    hidden = bool(sel.get("hidden"))
    now, shared = time.time(), os.path.realpath(phone.SHARED)

    def num(k):
        v = sel.get(k)
        return float(v) if v not in (None, "") else None
    older, newer = num("older_than_days"), num("newer_than_days")
    big, small = num("larger_than_mb"), num("smaller_than_mb")
    out, scanned = [], 0
    for dirpath, dirs, files in os.walk(base, topdown=not empty):
        if not empty:
            dirs[:] = [d for d in dirs if d != TRASH
                       and (hidden or not d.startswith("."))
                       and not (d.lower() == "android" and dirpath == shared)
                       and d not in SECRET_DIRS]
            if not rec:
                names = list(dirs)
                dirs[:] = []
            else:
                names = list(dirs)
        else:
            names = [d for d in dirs if d != TRASH]
        scanned += len(files) + len(names)
        if scanned > SCAN_CAP:
            return None, "Too many files to scan. Pick a smaller folder."
        cands = []
        if typ in ("file", "any"):
            cands += [(f, False) for f in files]
        if typ in ("folder", "any"):
            cands += [(d, True) for d in names]
        for name, is_dir in cands:
            if not hidden and name.startswith("."):
                continue
            path = os.path.join(dirpath, name)
            if os.path.islink(path) or name in SECRET_DIRS:
                continue
            low = name.lower()
            if pats and not any(fnmatch.fnmatch(low, p) for p in pats):
                continue
            ext = os.path.splitext(low)[1].lstrip(".")
            if not is_dir:
                if exts and ext not in exts:
                    continue
                if kind and indexer.kind_of("." + ext) != kind:
                    continue
            elif empty and os.listdir(path):
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            if older is not None and now - st.st_mtime < older * 86400:
                continue
            if newer is not None and now - st.st_mtime > newer * 86400:
                continue
            if not is_dir:
                if big is not None and st.st_size < big * 1048576:
                    continue
                if small is not None and st.st_size > small * 1048576:
                    continue
            out.append(path)
            if len(out) > MAX_SELECT:
                return None, ("More than %d matches. Narrow the "
                              "selection." % MAX_SELECT)
        if not rec and not empty:
            break
    return sorted(out), None


def _prune(items):
    """Drop items that sit inside another selected folder."""
    dirs = [r for r, _ in items if os.path.isdir(r)]
    return [(r, root) for r, root in items
            if not any(r != d and r.startswith(d + os.sep) for d in dirs)]


def _sources(a, protect=True):
    """Resolve path / paths / globs / select into [(real, root)]."""
    given = list(a.get("paths") or ([a["path"]] if a.get("path") else []))
    if not isinstance(given, list):
        return None, None, {"error": "paths must be a list."}
    if not given and not a.get("select"):
        return None, None, {"error": "Give path, paths or select."}
    if len(given) > MAX_ITEMS:
        return None, None, {"error": "At most %d listed paths at a time; "
                                     "use select for more." % MAX_ITEMS}
    paths, bad = [], []
    for p in given:
        if any(c in str(p) for c in "*?["):
            hits = sorted(glob.glob(_expand(p)))
            if not hits:
                bad.append({"path": str(p)[:100], "why": "no match"})
            paths += hits
        else:
            paths.append(p)
    if a.get("select"):
        picked, serr = _select(a["select"])
        if serr:
            return None, None, {"error": serr}
        paths += picked
    if len(paths) > MAX_SELECT:
        return None, None, {"error": "More than %d items. Narrow it down."
                                     % MAX_SELECT}
    good, seen = [], set()
    for p in paths:
        real, root, err = _resolve(p)
        if not err and protect:
            err = _protected(real, root)
        if err:
            bad.append({"path": str(p)[:100], "why": err})
        elif real not in seen:
            seen.add(real)
            good.append((real, root))
    return _prune(good), bad, None


def _mk_dirs(path):
    """makedirs that reports which folders it created."""
    created, cur = [], path
    while cur and not os.path.exists(cur):
        created.append(cur)
        cur = os.path.dirname(cur)
    os.makedirs(path, exist_ok=True)
    return list(reversed(created))


def _to_trash(real, root, label=""):
    dest = os.path.join(root, TRASH, "%s_%d_%s%s" % (
        time.strftime("%Y%m%d-%H%M%S"), next(_counter), label,
        os.path.basename(real)))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.move(real, dest)
    return dest


def _summary(good, protect_note=""):
    lines, total = [], 0
    for real, root in good:
        size, n = _size(real)
        total += size
        lines.append("%s  (%s%s)" % (
            _show(real, root), _fmt(size),
            ", %d files" % n if os.path.isdir(real) else ""))
    return lines, total

# ---------- tools: look and make ----------

def list_folder(a):
    real, root, err = _resolve(a.get("path"), allow_link=True)
    if err:
        return {"error": err}
    if not os.path.isdir(real):
        return {"error": "Not a folder: " + str(a.get("path"))}
    limit = max(1, min(int(a.get("limit") or 60), 200))
    show_hidden = bool(a.get("hidden"))
    sort = a.get("sort") or "name"
    rows, hidden = [], 0
    for e in os.scandir(real):
        if e.name == TRASH:
            continue
        if e.name.startswith(".") and not show_hidden:
            hidden += 1
            continue
        try:
            st = e.stat()
        except OSError:
            continue
        item = {"name": e.name, "type": "folder" if e.is_dir() else "file",
                "modified": time.strftime("%Y-%m-%d",
                                          time.localtime(st.st_mtime)),
                "_m": st.st_mtime, "_s": st.st_size}
        if e.is_dir():
            try:
                item["items"] = len(os.listdir(e.path))
            except OSError:
                pass
        else:
            item["size"] = _fmt(st.st_size)
        rows.append(item)
    key = {"size": lambda r: -r["_s"], "date": lambda r: -r["_m"]}.get(
        sort, lambda r: r["name"].lower())
    rows.sort(key=lambda r: (r["type"] != "folder", key(r))
              if sort == "name" else key(r))
    for r in rows:
        r.pop("_m"), r.pop("_s")
    return {"folder": _show(real, root), "path": _alias(real, root),
            "total": len(rows), "shown": rows[:limit],
            "hidden_items_not_shown": hidden}


def make_folder(a):
    targets = a.get("paths") or ([a["path"]] if a.get("path") else [])
    if not targets:
        return {"error": "Give path or paths."}
    made, existing, errors, allcreated = [], [], [], []
    for p in targets[:MAX_ITEMS]:
        real, root, err = _resolve(p, must_exist=False, allow_link=True)
        if err:
            errors.append({"path": str(p)[:100], "why": err})
        elif os.path.isfile(real):
            errors.append({"path": str(p)[:100],
                           "why": "a file with that name exists"})
        elif os.path.isdir(real):
            existing.append(_alias(real, root))
        else:
            try:
                allcreated += _mk_dirs(real)
                made.append(_alias(real, root))
            except OSError as e:
                errors.append({"path": str(p)[:100], "why": str(e)[:80]})
    if allcreated:
        _log("mkdir", [], allcreated)
        _media_scan(allcreated)
    if errors and not made and not existing:
        return {"error": errors[0]["why"], "problems": errors[:5]}
    out = {"created": made, "already_existed": existing,
           "problems": errors[:5]}
    if len(targets) == 1 and made:
        out["path"] = made[0]
    return out


# ---------- tools: copy, move, delete ----------

def _plan(good, dest, droot, new_name, overwrite, moving):
    plan, skipped = [], []
    for real, root in good:
        target = os.path.join(dest, new_name or os.path.basename(real))
        verb = "move" if moving else "copy"
        if target == real:
            skipped.append({"path": _show(real, root),
                            "why": "already there"})
        elif os.path.isdir(real) and (target == real or
                                      dest == real or
                                      dest.startswith(real + os.sep)):
            skipped.append({"path": _show(real, root),
                            "why": "cannot %s a folder into itself" % verb})
        elif os.path.lexists(target):
            if not overwrite:
                skipped.append({"path": _show(real, root),
                                "why": "something with that name already "
                                       "exists there (not overwritten)"})
            elif os.path.isdir(target) != os.path.isdir(real):
                skipped.append({"path": _show(real, root),
                                "why": "a file and a folder cannot "
                                       "replace each other"})
            elif _protected(target, droot):
                skipped.append({"path": _show(real, root),
                                "why": "that would replace a protected "
                                       "folder"})
            else:
                plan.append((real, root, target, True))
        else:
            plan.append((real, root, target, False))
    return plan, skipped


def _trash_replaced(plan, droot):
    """Move the items about to be replaced into the trash, logged."""
    replaced = []
    for real, root, target, rep in plan:
        if rep:
            replaced.append({"from": target,
                             "to": _to_trash(target, droot, "replaced_")})
    if replaced:
        _log("delete", replaced)
    return replaced


def copy_paths(a):
    good, bad, err = _sources(a, protect=False)
    if err:
        return err
    dest, droot, derr = _resolve(a.get("to_folder"), must_exist=False,
                                 allow_link=True)
    if derr:
        return {"error": derr}
    if os.path.isfile(dest):
        return {"error": "The destination is a file, not a folder."}
    overwrite = bool(a.get("overwrite"))
    plan, skipped = _plan(good, dest, droot, None, overwrite, False)
    skipped = list(bad) + skipped
    if not plan:
        return {"error": "Nothing to copy.", "skipped": skipped[:10]}
    total = sum(_size(r)[0] for r, _, _, _ in plan)
    probe = dest
    while not os.path.exists(probe):
        probe = os.path.dirname(probe)
    if shutil.disk_usage(probe).free < total * 1.1 + 50 * 1024 * 1024:
        return {"error": "Not enough free space to copy %s." % _fmt(total)}
    replaces = [p for p in plan if p[3]]
    if total > BIG_COPY or replaces:
        lines = ["%s%s" % (_show(r, rt), "  (REPLACES existing)" if rep
                           else "") for r, rt, _, rep in plan]
        stop = _gate("NEXUS wants to COPY %d item(s), %s, into %s:"
                     % (len(plan), _fmt(total), _show(dest, droot)), lines)
        if stop:
            return stop
    try:
        created = _mk_dirs(dest)
        _trash_replaced(plan, droot)
    except OSError as e:
        return {"error": "Could not prepare the folder: " + str(e)[:100]}
    done, failed = [], []
    for real, root, target, rep in plan:
        try:
            if os.path.isdir(real):
                shutil.copytree(real, target, symlinks=True)
            else:
                shutil.copy2(real, target)
            done.append({"from": real, "to": target})
        except (OSError, shutil.Error) as e:
            failed.append({"path": _show(real, root), "error": str(e)[:80]})
    if done or created:
        _log("copy", done, created)
    _media_scan([d["to"] for d in done])
    return {"copied": len(done), "to": _show(dest, droot),
            "path": _alias(dest, droot), "failed": failed[:5],
            "skipped": skipped[:10],
            "note": "Originals were not touched. To undo a copy, delete "
                    "the copy."}


def move_paths(a):
    good, bad, err = _sources(a)
    if err:
        return err
    if not good:
        return {"error": "Nothing can be moved.", "skipped": bad[:10]}
    new_name = (a.get("new_name") or "").strip()
    if new_name:
        if (len(good) != 1 or os.sep in new_name or new_name in (".", "..")
                or new_name.startswith(".nexus") or len(new_name) > 150
                or "\0" in new_name):
            return {"error": "new_name needs exactly one item and a plain "
                             "name without slashes."}
    if a.get("to_folder"):
        dest, droot, derr = _resolve(a["to_folder"], must_exist=False,
                                     allow_link=True)
        if derr:
            return {"error": derr}
        if os.path.isfile(dest):
            return {"error": "The destination is a file, not a folder."}
    elif new_name:
        dest, droot = os.path.dirname(good[0][0]), good[0][1]
    else:
        return {"error": "Give to_folder (move) or new_name (rename)."}
    overwrite = bool(a.get("overwrite"))
    plan, skipped = _plan(good, dest, droot, new_name, overwrite, True)
    skipped = list(bad) + skipped
    if not plan:
        return {"error": "Nothing to move.", "skipped": skipped[:10]}
    verb = "RENAME" if new_name and not a.get("to_folder") else "MOVE"
    lines = ["%s  ->  %s%s" % (_show(r, rt), _show(t, droot),
                               "  (REPLACES existing)" if rep else "")
             for r, rt, t, rep in plan]
    if not os.path.isdir(dest):
        lines.append("(new folder will be created: %s)"
                     % _show(dest, droot))
    stop = _gate("NEXUS wants to %s %d item(s):" % (verb, len(plan)), lines)
    if stop:
        return stop
    try:
        created = _mk_dirs(dest)
    except OSError as e:
        return {"error": "Could not create the folder: " + str(e)[:100]}
    done, failed, replaced = [], [], []
    for real, root, target, rep in plan:
        old = None
        try:
            if rep:
                old = _to_trash(target, droot, "replaced_")
                replaced.append({"from": target, "to": old})
            shutil.move(real, target)
            done.append({"from": real, "to": target})
        except (OSError, shutil.Error) as e:
            failed.append({"path": _show(real, root), "error": str(e)[:80]})
            if old and not os.path.lexists(target):
                try:
                    shutil.move(old, target)
                    replaced.pop()
                except (OSError, shutil.Error):
                    pass
    if replaced:
        _log("delete", replaced)
    if done or created:
        _log("move", done, created)
    _forget([d["from"] for d in done])
    _media_scan([d["from"] for d in done] + [d["to"] for d in done])
    return {"moved": len(done), "to": _show(dest, droot),
            "path": _alias(dest, droot), "failed": failed[:5],
            "skipped": skipped[:10],
            "note": "Undo with undo_file_action. Run rescan so the file "
                    "list is refreshed."}


def delete_paths(a):
    good, bad, err = _sources(a)
    if err:
        return err
    if not good:
        return {"error": "Nothing can be deleted.", "skipped": bad[:10]}
    lines, total = _summary(good)
    stop = _gate("NEXUS wants to DELETE %d item(s), %s in total.\n"
                 "They go to a trash folder and can be restored."
                 % (len(good), _fmt(total)), lines)
    if stop:
        return stop
    done, failed = [], []
    for real, root in good:
        try:
            done.append({"from": real, "to": _to_trash(real, root)})
        except (OSError, shutil.Error) as e:
            failed.append({"path": _show(real, root), "error": str(e)[:80]})
    if done:
        _log("delete", done)
    _forget([d["from"] for d in done])
    _media_scan([d["from"] for d in done])
    return {"deleted_to_trash": len(done), "failed": failed[:5],
            "skipped": bad[:10],
            "note": "Nothing is permanently gone: restore with "
                    "undo_file_action or trash_bin. Only the user can "
                    "empty the trash (python -m nexus.fileops "
                    "empty-trash)."}


# ---------- tools: undo and trash ----------

def _undo_one(e):
    restored, problems = [], []
    for it in reversed(e["items"]):
        src, dst = it["to"], it["from"]
        if it.get("revert"):
            if not os.path.lexists(src):
                problems.append("backup is gone: " + os.path.basename(dst))
                continue
            try:
                os.replace(src, dst)
                restored.append(os.path.basename(dst))
            except OSError as ex:
                problems.append("%s: %s" % (os.path.basename(dst),
                                            str(ex)[:60]))
        elif not os.path.lexists(src):
            problems.append("missing now: " + os.path.basename(src))
        elif os.path.lexists(dst):
            problems.append("original place is taken: "
                            + os.path.basename(dst))
        else:
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(src, dst)
                restored.append(os.path.basename(dst))
            except (OSError, shutil.Error) as ex:
                problems.append("%s: %s" % (os.path.basename(dst),
                                            str(ex)[:60]))
    removed = []
    for d in reversed(e.get("created") or []):
        try:
            os.rmdir(d)
            removed.append(os.path.basename(d))
        except OSError:
            pass
    _append({"undo_of": e["id"], "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
    _media_scan([it["from"] for it in e["items"]]
                + [it["to"] for it in e["items"]])
    return {"undone": e["action"], "restored": len(restored),
            "removed_empty_folders": removed, "problems": problems[:5]}


def undo_file_action(a):
    steps = max(1, min(int(a.get("steps") or 1), 20))
    results = []
    for _ in range(steps):
        ents = _entries()
        undone = {e["undo_of"] for e in ents if "undo_of" in e}
        todo = [e for e in ents if "action" in e and e["id"] not in undone
                and e["action"] in UNDOABLE]
        if not todo:
            break
        results.append(_undo_one(todo[-1]))
    if not results:
        return {"error": "Nothing to undo. (Copies, zips and new files are "
                         "not undone automatically: delete them instead.)"}
    if len(results) == 1:
        results[0]["note"] = "Run rescan so the file list is refreshed."
        return results[0]
    return {"undone_actions": results,
            "note": "Run rescan so the file list is refreshed."}


def _trash_items():
    items, seen = [], set()
    for e in reversed(_entries()):
        if e.get("action") not in ("delete", "edit"):
            continue
        for it in e["items"]:
            t = it["to"]
            if t in seen or TRASH not in t.split(os.sep) or \
                    not os.path.lexists(t):
                continue
            seen.add(t)
            items.append({"trash": t, "from": it["from"], "ts": e["ts"],
                          "kind": "earlier version" if e["action"] == "edit"
                          else "deleted"})
    return items


def _free_name(path, suffix):
    base, ext = os.path.splitext(path)
    cand, i = "%s (%s)%s" % (base, suffix, ext), 2
    while os.path.lexists(cand):
        cand = "%s (%s %d)%s" % (base, suffix, i, ext)
        i += 1
    return cand


def trash_bin(a):
    items = _trash_items()
    action = a.get("action") or "list"
    if action == "list":
        rows = []
        for n, it in enumerate(items[:50], 1):
            root = _root_of(os.path.dirname(it["from"]))
            rows.append({"number": n, "name": os.path.basename(it["from"]),
                         "was_in": _show(os.path.dirname(it["from"]), root)
                         if root else os.path.dirname(it["from"]),
                         "when": it["ts"], "kind": it["kind"],
                         "size": _fmt(_size(it["trash"])[0])})
        return {"in_trash": len(items), "shown": rows,
                "note": "Restore with action=restore and numbers."}
    if action != "restore":
        return {"error": "action must be list or restore."}
    nums = a.get("numbers") or []
    if not nums:
        return {"error": "Give numbers from the list."}
    restored, problems, created_all, log_items = [], [], [], []
    for n in nums[:50]:
        if not isinstance(n, int) or not 1 <= n <= len(items):
            problems.append("no item number %s" % n)
            continue
        it = items[n - 1]
        dest = it["from"]
        if it["kind"] == "earlier version":
            dest = _free_name(dest, "earlier version")
        elif os.path.lexists(dest):
            dest = _free_name(dest, "restored")
        if _root_of(os.path.dirname(dest)) is None:
            problems.append("original folder is not available: "
                            + os.path.basename(dest))
            continue
        try:
            created_all += _mk_dirs(os.path.dirname(dest))
            shutil.move(it["trash"], dest)
            log_items.append({"from": it["trash"], "to": dest})
            restored.append(_alias(dest, _root_of(dest)))
        except (OSError, shutil.Error) as ex:
            problems.append("%s: %s" % (os.path.basename(dest), str(ex)[:60]))
    if log_items:
        _log("move", log_items, created_all)
        _media_scan([i["to"] for i in log_items])
    return {"restored": restored, "problems": problems[:5],
            "note": "Run rescan so the file list is refreshed."}


# ---------- tool interface ----------

def _schema(name, desc, props, required=()):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props,
                       "required": list(required)}}}


_PATHS = {"paths": {"type": "array", "items": {"type": "string"},
                    "description": "Full paths; wildcards like *.pdf ok."},
          "path": {"type": "string", "description": "One full path."},
          "select": SELECT_SCHEMA}

SCHEMAS = [
    _schema("list_folder", "List what is inside a folder on the phone.",
            {"path": {"type": "string"}, "limit": {"type": "integer"},
             "hidden": {"type": "boolean"},
             "sort": {"type": "string", "enum": ["name", "size", "date"]}},
            ["path"]),
    _schema("make_folder", "Create folder(s) (and parents).",
            {"path": {"type": "string"},
             "paths": {"type": "array", "items": {"type": "string"}}}),
    _schema("copy_paths", "Copy files/folders into a folder. Replaces "
            "existing items only with overwrite=true (user approves).",
            dict(_PATHS, to_folder={"type": "string"},
                 overwrite={"type": "boolean"}), ["to_folder"]),
    _schema("move_paths", "Move files/folders into to_folder, or rename "
            "ONE item with new_name. The user approves on screen. Replaces "
            "existing items only with overwrite=true.",
            dict(_PATHS, to_folder={"type": "string"},
                 new_name={"type": "string"},
                 overwrite={"type": "boolean"})),
    _schema("delete_paths", "Delete files/folders (to a restorable trash). "
            "The user approves on screen. Only when asked.", _PATHS),
    _schema("undo_file_action", "Undo the last change (delete, move, "
            "rename, new folder, text edit). steps undoes several.",
            {"steps": {"type": "integer"}}),
    _schema("trash_bin", "List what is in the trash, or restore items by "
            "number.", {"action": {"type": "string",
                                   "enum": ["list", "restore"]},
                        "numbers": {"type": "array",
                                    "items": {"type": "integer"}}}),
]

TOOLS = {"list_folder": list_folder, "make_folder": make_folder,
         "copy_paths": copy_paths, "move_paths": move_paths,
         "delete_paths": delete_paths,
         "undo_file_action": undo_file_action, "trash_bin": trash_bin}


# ---------- commands only the person can run ----------

def _trash_dirs():
    return [os.path.join(r, TRASH) for r in _roots()
            if os.path.isdir(os.path.join(r, TRASH))]


def _unsafe_root(path):
    if path == os.sep or set(path.split(os.sep)) & SECRET_DIRS:
        return "that folder is not allowed"
    for b in (LOG_DIR, PROJECT):
        b = os.path.realpath(b)
        if _inside(path, b) or _inside(b, path):
            return "it contains or is part of NEXUS's own files"
    return None


def _write_roots(roots):
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(ROOTS_FILE, "w") as f:
        json.dump(sorted(set(roots)), f)


def _purge_age(name, path):
    try:
        return time.mktime(time.strptime(name[:15], "%Y%m%d-%H%M%S"))
    except ValueError:
        return os.path.getmtime(path)


def main():
    p = argparse.ArgumentParser(prog="nexus.fileops")
    sub = p.add_subparsers(dest="cmd", required=True)
    for c in ("log", "trash", "empty-trash", "roots"):
        sub.add_parser(c)
    pt = sub.add_parser("purge-trash")
    pt.add_argument("--days", type=int, required=True)
    for c in ("add-root", "remove-root"):
        sub.add_parser(c).add_argument("path")
    a = p.parse_args()
    if a.cmd == "log":
        for e in _entries()[-20:]:
            if "action" in e:
                print(e["ts"], e["action"], len(e["items"]), "item(s)")
            else:
                print(e["ts"], "undo of #%d" % e["undo_of"])
    elif a.cmd == "roots":
        for r in _roots():
            print(r, "" if r in _extra_roots() else "(built in)")
    elif a.cmd in ("add-root", "remove-root"):
        path = os.path.realpath(os.path.expanduser(a.path))
        extra = _extra_roots()
        if a.cmd == "remove-root":
            _write_roots([r for r in extra if r != path])
            print("Removed (if it was there):", path)
        elif not os.path.isdir(path):
            print("Not a folder:", path)
        elif _unsafe_root(path):
            print("Refused:", _unsafe_root(path))
        else:
            _write_roots(extra + [path])
            print("Added. NEXUS can now work in:", path)
    else:
        dirs = _trash_dirs()
        if not sum(len(os.listdir(d)) for d in dirs):
            print("The trash is empty.")
            return
        victims = []
        for d in dirs:
            for n in os.listdir(d):
                q = os.path.join(d, n)
                if a.cmd != "purge-trash" or \
                        time.time() - _purge_age(n, q) > a.days * 86400:
                    victims.append(q)
        for d in dirs:
            print("%s  %s, %d item(s)" % (d, _fmt(_size(d)[0]),
                                          len(os.listdir(d))))
        if a.cmd == "trash":
            return
        if not victims:
            print("Nothing is old enough.")
            return
        if input("Permanently delete %d item(s)? Type yes: " % len(victims)
                 ).strip().lower() == "yes":
            for q in victims:
                if os.path.isdir(q) and not os.path.islink(q):
                    shutil.rmtree(q)
                else:
                    os.remove(q)
            print("Done.")
        else:
            print("Nothing deleted.")


if __name__ == "__main__":
    main()
