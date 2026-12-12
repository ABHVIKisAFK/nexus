"""Everything else a person does with files (built on nexus.fileops).

Search (by name, type, size, age, duplicates, text inside files, what is
using space), file details and comparison, reading and editing text files,
zip/unzip, batch rename, organize a folder, open/share a file.
Same safety rules as fileops: approvals on screen, nothing overwritten,
old versions kept in the trash, everything logged.
"""
import difflib
import hashlib
import heapq
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tarfile
import time
import zipfile

from nexus import fileops as fo
from nexus import indexer

MAX_TEXT = 1024 * 1024
MAX_UNPACK = 4 * 1024 ** 3
GROUPS = {"image": "Images", "video": "Videos", "audio": "Audio",
          "document": "Documents", "other": "Other"}


def _date(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _sha256(path, limit=None):
    h, done = hashlib.sha256(), 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            done += len(chunk)
            if limit and done > limit:
                return None
    return h.hexdigest()


def _is_binary(path):
    try:
        with open(path, "rb") as f:
            return b"\0" in f.read(8192)
    except OSError:
        return True


def _lines(path):
    """Text lines of a file (utf-8, else latin-1)."""
    with open(path, "rb") as f:
        raw = f.read(MAX_TEXT * 2)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return text.splitlines()


def _row(real):
    root = fo._root_of(real)
    st = os.lstat(real)
    isdir = os.path.isdir(real)
    row = {"name": os.path.basename(real),
           "where": fo._show(os.path.dirname(real), root),
           "type": "folder" if isdir else "file",
           "modified": _date(st.st_mtime), "path": fo._alias(real, root)}
    if not isdir:
        row["size"] = fo._fmt(st.st_size)
    return row


def _remember(paths):
    try:
        os.makedirs(os.path.dirname(indexer.LAST), exist_ok=True)
        with open(indexer.LAST, "w") as f:
            json.dump(paths, f)
    except OSError:
        pass


# ---------- search ----------

def find_files(a):
    mode = a.get("mode") or "files"
    if mode == "space":
        return _space(a)
    sel = {k: v for k, v in a.items() if k in fo.SELECT_PROPS}
    if mode in ("duplicates", "text"):
        sel.setdefault("recursive", True)
    paths, err = fo._select(sel)
    if err:
        return {"error": err}
    if mode == "duplicates":
        return _duplicates(paths, a)
    if mode == "text":
        return _text_search(paths, a)
    keys = {"size": lambda p: os.path.getsize(p) if os.path.isfile(p) else 0,
            "date": os.path.getmtime, "name": lambda p: p.lower()}
    sort = a.get("sort") or "name"
    if sort in keys:
        paths.sort(key=keys[sort], reverse=bool(a.get("desc")))
    limit = max(1, min(int(a.get("limit") or 50), 200))
    total = sum(os.path.getsize(p) for p in paths if os.path.isfile(p))
    _remember(paths[:limit])
    return {"matches": len(paths), "total_size": fo._fmt(total),
            "shown": [dict(_row(p), number=i)
                      for i, p in enumerate(paths[:limit], 1)],
            "note": "Use a number with other tools, or select with the "
                    "same rules to act on all matches."}


def _duplicates(paths, a):
    min_size = int(a.get("min_size_kb", 1)) * 1024
    by_size = {}
    for p in paths:
        if os.path.isfile(p):
            sz = os.path.getsize(p)
            if sz >= min_size:
                by_size.setdefault(sz, []).append(p)
    groups, hashed = [], 0
    for sz, ps in by_size.items():
        if len(ps) < 2:
            continue
        by_hash = {}
        for p in ps:
            if hashed >= 3000:
                break
            hashed += 1
            by_hash.setdefault(_sha256(p), []).append(p)
        groups += [(sz, same) for same in by_hash.values()
                   if len(same) > 1]
    groups.sort(key=lambda g: -g[0] * (len(g[1]) - 1))
    out, suggest, wasted = [], [], 0
    for sz, same in groups:
        same.sort(key=os.path.getmtime)
        wasted += sz * (len(same) - 1)
        extra = [fo._alias(p, fo._root_of(p)) for p in same[1:]]
        suggest += extra
        if len(out) < 30:
            out.append({"size": fo._fmt(sz), "copies": [
                fo._alias(p, fo._root_of(p)) for p in same],
                "keep_oldest": fo._alias(same[0], fo._root_of(same[0]))})
    return {"duplicate_groups": len(groups), "wasted": fo._fmt(wasted),
            "groups": out, "suggested_to_delete": suggest[:200],
            "note": "Identical content. Delete extras only if the user "
                    "agrees (delete_paths asks them)."}


def _text_search(paths, a):
    needle = str(a.get("text") or "")
    if not needle:
        return {"error": "text is required for mode=text."}
    cs = bool(a.get("case_sensitive"))
    n = needle if cs else needle.lower()
    hits, scanned = [], 0
    for p in paths:
        if (not os.path.isfile(p) or os.path.getsize(p) > MAX_TEXT * 2
                or _is_binary(p)):
            continue
        scanned += 1
        for i, line in enumerate(_lines(p), 1):
            if n in (line if cs else line.lower()):
                hits.append({"file": fo._alias(p, fo._root_of(p)),
                             "line": i, "text": line.strip()[:150]})
                if len(hits) >= 30:
                    break
        if len(hits) >= 30:
            break
    return {"files_searched": scanned, "matches": hits,
            "note": "Plain-text files only. For PDF/DOCX use "
                    "search_document_text."}


def _space(a):
    real, root, err = fo._resolve(a.get("folder"), allow_link=True)
    if err:
        return {"error": err}
    if not os.path.isdir(real):
        return {"error": "Not a folder."}
    du = shutil.disk_usage(real)
    kids = []
    for e in os.scandir(real):
        if e.is_symlink() or e.name == fo.TRASH:
            continue
        size = fo._size(e.path)[0] if e.is_dir() else e.stat().st_size
        kids.append((size, e.name + ("/" if e.is_dir() else "")))
    biggest, seen = [], 0
    for d, dirs, files in os.walk(real):
        dirs[:] = [x for x in dirs if x != fo.TRASH]
        for f in files:
            seen += 1
            p = os.path.join(d, f)
            if not os.path.islink(p):
                biggest.append((os.path.getsize(p), p))
        if seen > 100000:
            break
    return {"storage_free": fo._fmt(du.free), "storage_total": fo._fmt(du.total),
            "largest_items_here": [{"name": n, "size": fo._fmt(s)}
                                   for s, n in heapq.nlargest(10, kids)],
            "largest_files_inside": [{"file": fo._show(p, root),
                                      "size": fo._fmt(s)}
                                     for s, p in heapq.nlargest(10, biggest)]}


# ---------- details, reading, writing ----------

def file_info(a):
    real, root, err = fo._resolve(a.get("path"), allow_link=True)
    if err:
        return {"error": err}
    raw = fo._expand(a.get("path")).rstrip(os.sep)
    st = os.lstat(real)
    info = {"name": os.path.basename(real), "where": fo._show(real, root),
            "path": fo._alias(real, root), "modified": _date(st.st_mtime),
            "changed": _date(st.st_ctime)}
    if os.path.islink(raw):
        info.update(name=os.path.basename(raw), type="shortcut",
                    points_to=os.readlink(raw),
                    target_is="folder" if os.path.isdir(real) else "file")
        return info
    if os.path.isdir(real):
        size, n = fo._size(real)
        info.update(type="folder", size=fo._fmt(size), files=n,
                    items=len(os.listdir(real)))
        return info
    info.update(type="file", size=fo._fmt(st.st_size), bytes=st.st_size,
                mime=mimetypes.guess_type(real)[0] or "unknown")
    mime = info["mime"]
    try:
        if mime.startswith(("image/", "video/", "audio/")) and \
                shutil.which("ffprobe"):
            r = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries",
                 "stream=width,height:format=duration", "-of", "json", real],
                capture_output=True, text=True, timeout=15)
            d = json.loads(r.stdout or "{}")
            for s in d.get("streams", []):
                if "width" in s:
                    info["width"], info["height"] = s["width"], s["height"]
                    break
            if d.get("format", {}).get("duration"):
                info["seconds"] = round(float(d["format"]["duration"]), 1)
        elif mime == "application/pdf" and shutil.which("pdfinfo"):
            r = subprocess.run(["pdfinfo", real], capture_output=True,
                               text=True, timeout=15)
            m = re.search(r"Pages:\s+(\d+)", r.stdout)
            if m:
                info["pages"] = int(m.group(1))
        elif not _is_binary(real) and st.st_size <= MAX_TEXT * 2:
            info["lines"] = len(_lines(real))
    except Exception:
        pass
    if a.get("hash") or a.get("compare_with"):
        info["sha256"] = _sha256(real)
    if a.get("compare_with"):
        r2, root2, err2 = fo._resolve(a["compare_with"], allow_link=True)
        if err2 or not os.path.isfile(r2):
            info["compare"] = {"error": err2 or "not a file"}
        else:
            same = os.path.getsize(r2) == st.st_size and \
                _sha256(r2) == info["sha256"]
            cmp = {"other": fo._alias(r2, root2), "identical": same}
            if not same and not _is_binary(real) and not _is_binary(r2):
                diff = list(difflib.unified_diff(
                    _lines(real), _lines(r2), "this", "other", lineterm="",
                    n=1))
                cmp["differences"] = diff[:60]
            info["compare"] = cmp
    return info


def read_text_file(a):
    real, root, err = fo._resolve(a.get("path"), allow_link=True)
    if err:
        return {"error": err}
    if not os.path.isfile(real):
        return {"error": "Not a file."}
    if _is_binary(real):
        return {"error": "This is not a text file. Use read_pdf for PDFs "
                         "or read_text_from_image for pictures."}
    start = max(1, int(a.get("start_line") or 1))
    count = max(1, min(int(a.get("lines") or 100), 300))
    with open(real, "rb") as f:
        raw = f.read(MAX_TEXT * 4)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    lines = text.splitlines()
    window = lines[start - 1:start - 1 + count]
    return {"file": fo._show(real, root), "from_line": start,
            "to_line": start - 1 + len(window), "total_lines": len(lines),
            "truncated_file": len(raw) >= MAX_TEXT * 4,
            "text": "\n".join(window)}


def _atomic_write(real, data):
    tmp = "%s.nexus_tmp_%d" % (real, os.getpid())
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, real)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def write_text_file(a):
    mode = (a.get("mode") or "create").lower()
    if mode not in ("create", "append", "overwrite", "replace"):
        return {"error": "mode must be create, append, overwrite or "
                         "replace."}
    real, root, err = fo._resolve(a.get("path"), must_exist=False)
    if err:
        return {"error": err}
    err = fo._protected(real, root)
    if err:
        return {"error": err}
    if os.path.isdir(real):
        return {"error": "That is a folder."}
    exists = os.path.exists(real)
    content = a.get("content")
    if mode != "replace" and not isinstance(content, str):
        return {"error": "content (text) is required."}
    if isinstance(content, str) and len(content.encode()) > MAX_TEXT:
        return {"error": "Too long (limit 1 MB)."}
    if mode == "create":
        if exists:
            return {"error": "That file already exists. Use mode "
                             "overwrite, append or replace."}
        created = fo._mk_dirs(os.path.dirname(real))
        _atomic_write(real, content.encode())
        if created:
            fo._log("mkdir", [], created)
        fo._media_scan([real])
        return {"created": fo._show(real, root),
                "path": fo._alias(real, root),
                "note": "New file. To remove it, use delete_paths."}
    if not exists:
        return {"error": "File not found; use mode create."}
    if os.path.getsize(real) > MAX_TEXT * 4 or _is_binary(real):
        return {"error": "Only normal text files up to 4 MB can be edited."}
    with open(real, "rb") as f:
        old_bytes = f.read()
    try:
        old = old_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return {"error": "The file is not UTF-8 text."}
    lines = []
    if mode == "append":
        sep = "" if not old or old.endswith("\n") else "\n"
        new = old + sep + content
        lines = ["add to the end:"] + content.splitlines()[:3]
    elif mode == "overwrite":
        new = content
        lines = ["%d -> %d bytes. New start:" % (len(old_bytes),
                                                 len(content.encode()))]
        lines += content.splitlines()[:3]
    else:
        find, rep = a.get("find"), a.get("replace_with", "")
        if not find or not isinstance(rep, str):
            return {"error": "replace needs find and replace_with."}
        n = old.count(find)
        if n == 0:
            return {"error": "That text was not found in the file."}
        if n > 1 and not a.get("all"):
            return {"error": "Found %d times. Make find more specific or "
                             "set all=true." % n}
        new = old.replace(find, rep)
        lines = ["%d place(s):" % n, "- " + find[:100], "+ " + rep[:100]]
    stop = fo._gate("NEXUS wants to CHANGE %s (the old version is kept):"
                    % fo._show(real, root), lines)
    if stop:
        return stop
    backup = os.path.join(root, fo.TRASH, "%s_%d_edit_%s" % (
        time.strftime("%Y%m%d-%H%M%S"), next(fo._counter),
        os.path.basename(real)))
    os.makedirs(os.path.dirname(backup), exist_ok=True)
    shutil.copy2(real, backup)
    _atomic_write(real, new.encode())
    fo._log("edit", [{"from": real, "to": backup, "revert": True}])
    return {"changed": fo._show(real, root), "mode": mode,
            "note": "Old version kept; undo with undo_file_action."}


# ---------- zip and unzip ----------

def _unique(path):
    if not os.path.lexists(path):
        return path
    base, ext = os.path.splitext(path)
    if base.endswith(".tar"):
        base, ext = base[:-4], ".tar" + ext
    i = 1
    while os.path.lexists("%s (%d)%s" % (base, i, ext)):
        i += 1
    return "%s (%d)%s" % (base, i, ext)


def archive_files(a):
    action = a.get("action") or "zip"
    if action == "unzip":
        return _unpack(a)
    if action != "zip":
        return {"error": "action must be zip or unzip."}
    good, bad, err = fo._sources(a, protect=False)
    if err:
        return err
    if not good:
        return {"error": "Nothing to zip.", "skipped": bad[:10]}
    if a.get("to_zip"):
        dest, droot, derr = fo._resolve(a["to_zip"], must_exist=False)
        if derr:
            return {"error": derr}
        if not dest.lower().endswith(".zip"):
            dest += ".zip"
    else:
        first = good[0][0]
        stem = os.path.basename(first) if len(good) == 1 else \
            "archive_" + time.strftime("%Y%m%d-%H%M%S")
        dest = os.path.join(os.path.dirname(first), stem + ".zip")
        droot = good[0][1]
    dest = _unique(dest)
    total = sum(fo._size(r)[0] for r, _ in good)
    probe = os.path.dirname(dest)
    while not os.path.exists(probe):
        probe = os.path.dirname(probe)
    if shutil.disk_usage(probe).free < total + 50 * 2 ** 20:
        return {"error": "Not enough free space for the zip."}
    if total > fo.BIG_COPY:
        stop = fo._gate("NEXUS wants to ZIP %s into %s:" % (
            fo._fmt(total), fo._show(dest, droot)),
            [fo._show(r, rt) for r, rt in good])
        if stop:
            return stop
    created = fo._mk_dirs(os.path.dirname(dest))
    tmp, count = dest + ".part", 0
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED,
                             allowZip64=True) as z:
            for real, _ in good:
                base = os.path.basename(real)
                if os.path.isfile(real):
                    z.write(real, base)
                    count += 1
                    continue
                for d, dirs, files in os.walk(real):
                    dirs[:] = [x for x in dirs if x != fo.TRASH and
                               not os.path.islink(os.path.join(d, x))]
                    relp = os.path.relpath(d, real)
                    rel = base if relp == "." else os.path.join(base, relp)
                    z.write(d, rel)
                    for f in files:
                        p = os.path.join(d, f)
                        if os.path.islink(p) or p == tmp:
                            continue
                        z.write(p, os.path.join(rel, f))
                        count += 1
        os.replace(tmp, dest)
    except (OSError, zipfile.BadZipFile) as e:
        if os.path.exists(tmp):
            os.remove(tmp)
        return {"error": "Could not create the zip: " + str(e)[:100]}
    fo._log("archive", [{"to": dest}], created)
    fo._media_scan([dest])
    return {"created": fo._show(dest, droot), "path": fo._alias(dest, droot),
            "files": count, "size": fo._fmt(os.path.getsize(dest)),
            "skipped": bad[:10],
            "note": "Originals untouched. To remove the zip, delete it."}


def _members(path):
    """Yield (name, is_dir, size, opener, kind) for a zip or tar file."""
    low = path.lower()
    if low.endswith(".zip"):
        z = zipfile.ZipFile(path)
        out = []
        for i in z.infolist():
            kind = "dir" if i.is_dir() else "file"
            if (i.external_attr >> 16) & 0o170000 == 0o120000:
                kind = "link"
            out.append((i.filename, kind, i.file_size, i.compress_size,
                        bool(i.flag_bits & 1), (lambda i=i: z.open(i))))
        return out, z
    if low.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz")):
        t = tarfile.open(path)
        out = []
        for m in t.getmembers():
            kind = "dir" if m.isdir() else "file" if m.isfile() else "link"
            out.append((m.name, kind, m.size, m.size, False,
                        (lambda m=m: t.extractfile(m))))
        return out, t
    return None, None


def _unpack(a):
    real, root, err = fo._resolve(a.get("path"), allow_link=True)
    if err:
        return {"error": err}
    if not os.path.isfile(real):
        return {"error": "Not a file."}
    try:
        members, handle = _members(real)
    except (zipfile.BadZipFile, tarfile.TarError, OSError) as e:
        return {"error": "Could not open the archive: " + str(e)[:80]}
    if members is None:
        return {"error": "Only .zip, .tar, .tar.gz, .tgz, .tar.bz2 and "
                         ".tar.xz archives are supported."}
    with handle:
        if any(m[4] for m in members):
            return {"error": "Password-protected archives are not "
                             "supported."}
        if len(members) > 20000:
            return {"error": "Too many files in the archive."}
        total = sum(m[2] for m in members if m[1] == "file")
        packed = sum(m[3] for m in members if m[1] == "file")
        if total > MAX_UNPACK or (total > 200 * 2 ** 20 and
                                  total / max(packed, 1) > 200):
            return {"error": "The archive expands to %s, which looks "
                             "unsafe. Not extracted." % fo._fmt(total)}
        if a.get("to_folder"):
            dest, droot, derr = fo._resolve(a["to_folder"], must_exist=False,
                                            allow_link=True)
            if derr:
                return {"error": derr}
        else:
            stem = re.sub(r"(\.tar\.(gz|bz2|xz)|\.tgz|\.tar|\.zip)$", "",
                          real, flags=re.I)
            dest, droot = _unique(stem), root
        probe = os.path.dirname(dest)
        while not os.path.exists(probe):
            probe = os.path.dirname(probe)
        if shutil.disk_usage(probe).free < total * 1.1 + 50 * 2 ** 20:
            return {"error": "Not enough free space (%s needed)."
                             % fo._fmt(total)}
        created = fo._mk_dirs(dest)
        real_dest, done, skipped = os.path.realpath(dest), 0, []
        for name, kind, size, _, _, opener in members:
            parts = name.replace("\\", "/").split("/")
            if not any(parts):
                continue
            if (name.startswith(("/", "\\")) or ".." in parts
                    or re.match(r"^[A-Za-z]:", name) or "\0" in name):
                skipped.append({"item": name[:80], "why": "unsafe path"})
                continue
            target = os.path.join(dest, *[p for p in parts if p])
            if not fo._inside(os.path.realpath(target), real_dest):
                skipped.append({"item": name[:80], "why": "unsafe path"})
                continue
            if kind == "dir":
                os.makedirs(target, exist_ok=True)
            elif kind == "link":
                skipped.append({"item": name[:80], "why": "shortcut"})
            elif os.path.lexists(target):
                skipped.append({"item": name[:80],
                                "why": "already exists (not overwritten)"})
            else:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with opener() as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                done += 1
    fo._log("extract", [], created)
    fo._media_scan([dest])
    return {"extracted": done, "to": fo._show(dest, droot),
            "path": fo._alias(dest, droot), "skipped": skipped[:10],
            "note": "Nothing was overwritten. To remove it, delete the "
                    "folder."}


# ---------- rename in bulk, organize ----------

def _clean_name(n):
    n = re.sub(r"[\0/\\]", "_", n).strip()
    return n if n and n not in (".", "..") and len(n) <= 150 and \
        not n.startswith(".nexus") else None


def batch_rename(a):
    good, bad, err = fo._sources(a)
    if err:
        return err
    if not good:
        return {"error": "Nothing can be renamed.", "skipped": bad[:10]}
    mode = a.get("mode")
    if mode not in ("replace", "case", "template", "extension"):
        return {"error": "mode must be replace, case, template or "
                         "extension."}
    if a.get("order") == "date":
        good.sort(key=lambda x: os.path.getmtime(x[0]))
    else:
        good.sort(key=lambda x: x[0].lower())
    start = int(a.get("start") or 1)
    plan, skipped, taken = [], list(bad), set()
    for i, (real, root) in enumerate(good):
        old = os.path.basename(real)
        isdir = os.path.isdir(real)
        stem, ext = (old, "") if isdir else os.path.splitext(old)
        if mode == "replace":
            if not a.get("find"):
                return {"error": "replace needs find."}
            f, r = a["find"], a.get("replace_with", "")
            if a.get("ignore_case"):
                stem = re.sub(re.escape(f), lambda m: r, stem,
                              flags=re.I)
            else:
                stem = stem.replace(f, r)
        elif mode == "case":
            fn = {"lower": str.lower, "upper": str.upper,
                  "title": str.title, "capitalize": str.capitalize}.get(
                      a.get("case"))
            if not fn:
                return {"error": "case must be lower, upper, title or "
                                 "capitalize."}
            stem = fn(stem)
        elif mode == "template":
            tpl = a.get("template") or ""
            if "{" not in tpl:
                return {"error": "template needs placeholders like {n}, "
                                 "{name}, {date}."}
            mt = os.path.getmtime(real)
            try:
                stem = tpl.format(n=start + i, name=stem, date=_date(mt),
                                  year=time.strftime("%Y",
                                                     time.localtime(mt)),
                                  month=time.strftime("%m",
                                                      time.localtime(mt)),
                                  ext=ext.lstrip("."))
            except (KeyError, ValueError, IndexError):
                return {"error": "Bad template. Use {n}, {n:03d}, {name}, "
                                 "{date}, {year}, {month}, {ext}."}
            if "{ext}" in tpl:
                ext = ""
        else:
            if isdir or not a.get("new_ext"):
                if not a.get("new_ext"):
                    return {"error": "extension needs new_ext."}
                skipped.append({"path": fo._show(real, root),
                                "why": "folders have no extension"})
                continue
            ext = "." + a["new_ext"].lstrip(".")
        new = _clean_name(stem + ext)
        target = os.path.join(os.path.dirname(real), new or "")
        if not new:
            skipped.append({"path": fo._show(real, root),
                            "why": "that would make an invalid name"})
        elif new == old:
            continue
        elif os.path.lexists(target) or target in taken:
            skipped.append({"path": fo._show(real, root),
                            "why": "'%s' already exists" % new})
        else:
            taken.add(target)
            plan.append((real, root, target))
    if not plan:
        return {"error": "Nothing to rename.", "skipped": skipped[:10]}
    stop = fo._gate("NEXUS wants to RENAME %d item(s):" % len(plan),
                    ["%s  ->  %s" % (os.path.basename(r), os.path.basename(t))
                     for r, _, t in plan])
    if stop:
        return stop
    done, failed = [], []
    for real, root, target in plan:
        try:
            os.rename(real, target)
            done.append({"from": real, "to": target})
        except OSError as e:
            failed.append({"path": fo._show(real, root), "error": str(e)[:80]})
    if done:
        fo._log("move", done)
    fo._forget([d["from"] for d in done])
    fo._media_scan([d["from"] for d in done] + [d["to"] for d in done])
    return {"renamed": len(done), "failed": failed[:5],
            "skipped": skipped[:10],
            "note": "Undo with undo_file_action. Run rescan."}


def organize_folder(a):
    by = a.get("by") or "type"
    if by not in ("type", "extension", "month", "year"):
        return {"error": "by must be type, extension, month or year."}
    sel = {k: v for k, v in a.items() if k in fo.SELECT_PROPS}
    sel.update(type="file", recursive=False)
    paths, err = fo._select(sel)
    if err:
        return {"error": err}
    real, root, _ = fo._resolve(a.get("folder"), allow_link=True)
    base, droot = real, root
    if a.get("to_folder"):
        base, droot, derr = fo._resolve(a["to_folder"], must_exist=False,
                                        allow_link=True)
        if derr:
            return {"error": derr}
    groups, skipped = {}, []
    for p in paths:
        name = os.path.basename(p)
        ext = os.path.splitext(name)[1].lower()
        mt = os.path.getmtime(p)
        g = {"type": GROUPS[indexer.kind_of(ext)],
             "extension": ext.lstrip(".").upper() or "No extension",
             "month": time.strftime("%Y-%m", time.localtime(mt)),
             "year": time.strftime("%Y", time.localtime(mt))}[by]
        target = os.path.join(base, g, name)
        if os.path.lexists(target):
            skipped.append({"path": name, "why": "already in %s/" % g})
        else:
            groups.setdefault(g, []).append((p, target))
    if not groups:
        return {"error": "Nothing to organize.", "skipped": skipped[:10]}
    summary = ["%s/  (%d files)" % (g, len(v))
               for g, v in sorted(groups.items())]
    if a.get("dry_run"):
        return {"plan": summary, "files": sum(len(v) for v in
                                              groups.values()),
                "skipped": skipped[:10], "note": "Nothing was moved."}
    stop = fo._gate("NEXUS wants to ORGANIZE %d file(s) in %s into "
                    "folders (by %s):" % (
                        sum(len(v) for v in groups.values()),
                        fo._show(base, droot), by), summary)
    if stop:
        return stop
    created, done, failed = [], [], []
    for g, items in groups.items():
        try:
            created += fo._mk_dirs(os.path.join(base, g))
        except OSError as e:
            failed.append({"folder": g, "error": str(e)[:80]})
            continue
        for src, target in items:
            try:
                shutil.move(src, target)
                done.append({"from": src, "to": target})
            except (OSError, shutil.Error) as e:
                failed.append({"path": os.path.basename(src),
                               "error": str(e)[:80]})
    if done or created:
        fo._log("move", done, created)
    fo._forget([d["from"] for d in done])
    fo._media_scan([d["from"] for d in done] + [d["to"] for d in done])
    return {"moved": len(done), "folders": sorted(groups),
            "failed": failed[:5], "skipped": skipped[:10],
            "note": "Undo with undo_file_action. Run rescan."}


# ---------- open and share ----------

def share_file(a):
    real, root, err = fo._resolve(a.get("path"), allow_link=True)
    if err:
        return {"error": err}
    if not os.path.isfile(real):
        return {"error": "Only files can be opened or shared."}
    action = a.get("action") or "open"
    tool = {"open": "termux-open", "share": "termux-share"}.get(action)
    if not tool:
        return {"error": "action must be open or share."}
    if not shutil.which(tool):
        return {"error": "%s is not available. Install Termux:API (app) "
                         "and run: pkg install termux-api" % tool}
    if action == "share":
        stop = fo._gate("NEXUS wants to open the Share menu for:",
                        [fo._show(real, root), fo._fmt(os.path.getsize(real))
                         + " - you choose where it goes, or cancel there."])
        if stop:
            return stop
    cmd = ["termux-share", "-a", "send", real] if action == "share" \
        else ["termux-open", real]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except Exception as e:
        return {"error": str(e)[:100]}
    if r.returncode != 0:
        return {"error": (r.stderr or "failed")[:150]}
    return {"done": action, "file": fo._show(real, root),
            "note": "Check your screen: the app or share menu is open."}


# ---------- tool interface ----------

_FIND = dict(fo.SELECT_PROPS, mode={"type": "string", "enum": [
    "files", "duplicates", "text", "space"]},
    text={"type": "string"}, case_sensitive={"type": "boolean"},
    sort={"type": "string", "enum": ["name", "size", "date"]},
    desc={"type": "boolean"}, limit={"type": "integer"},
    min_size_kb={"type": "integer"})
_PATH = {"path": {"type": "string"}}

SCHEMAS = [
    fo._schema("find_files", "Search the phone's folders live: by name, "
               "type, size or age (mode=files); identical files "
               "(duplicates); words inside text files (text); what uses "
               "space (space). Needs folder.", _FIND, ["folder"]),
    fo._schema("file_info", "Details of a file or folder: size, dates, "
               "type, pages/dimensions/duration, hash; compare_with "
               "another file to see if identical and what differs.",
               dict(_PATH, hash={"type": "boolean"},
                    compare_with={"type": "string"}), ["path"]),
    fo._schema("read_text_file", "Read lines of a plain-text file (txt, "
               "md, csv, json, code...).",
               dict(_PATH, start_line={"type": "integer"},
                    lines={"type": "integer"}), ["path"]),
    fo._schema("write_text_file", "Create a text file, or change an "
               "existing one (append, overwrite, or replace text). The "
               "user approves changes to existing files; the old version "
               "is kept.",
               dict(_PATH, mode={"type": "string", "enum": [
                   "create", "append", "overwrite", "replace"]},
                   content={"type": "string"}, find={"type": "string"},
                   replace_with={"type": "string"},
                   all={"type": "boolean"}), ["path"]),
    fo._schema("archive_files", "Make a zip of files/folders "
               "(action=zip, optional to_zip) or extract a "
               "zip/tar/tar.gz (action=unzip, path, optional to_folder). "
               "Never overwrites.",
               dict(fo._PATHS, action={"type": "string",
                                       "enum": ["zip", "unzip"]},
                    to_zip={"type": "string"},
                    to_folder={"type": "string"})),
    fo._schema("batch_rename", "Rename many files at once. mode=replace "
               "(find, replace_with), case (lower/upper/title), template "
               "(e.g. 'Science {n:02d}'), extension (new_ext). The user "
               "approves.",
               dict(fo._PATHS, mode={"type": "string", "enum": [
                   "replace", "case", "template", "extension"]},
                   find={"type": "string"},
                   replace_with={"type": "string"},
                   case={"type": "string"}, template={"type": "string"},
                   start={"type": "integer"}, new_ext={"type": "string"},
                   order={"type": "string", "enum": ["name", "date"]},
                   ignore_case={"type": "boolean"}), ["mode"]),
    fo._schema("organize_folder", "Sort the files directly inside a "
               "folder into subfolders by type, extension, month or year. "
               "dry_run=true only shows the plan. The user approves.",
               dict(fo.SELECT_PROPS, by={"type": "string", "enum": [
                   "type", "extension", "month", "year"]},
                   to_folder={"type": "string"},
                   dry_run={"type": "boolean"}), ["folder"]),
    fo._schema("share_file", "Open a file in its default app, or open "
               "the Android Share menu for it (needs Termux:API).",
               dict(_PATH, action={"type": "string",
                                   "enum": ["open", "share"]}), ["path"]),
]

TOOLS = {"find_files": find_files, "file_info": file_info,
         "read_text_file": read_text_file,
         "write_text_file": write_text_file,
         "archive_files": archive_files, "batch_rename": batch_rename,
         "organize_folder": organize_folder, "share_file": share_file}


# ---------- self test (run by the person: python -m nexus.filetools) ----------

def selftest():
    """Try every kind of operation on a scratch folder and report."""
    import io
    import tempfile
    from contextlib import redirect_stdout
    results = []

    def check(name, ok):
        results.append(ok)
        print(("  PASS  " if ok else "  FAIL  ") + name)

    scratch = os.path.join(fo.phone.STAGING, "_nexus_selftest")
    trash = os.path.join(os.path.realpath(fo.phone.STAGING), fo.TRASH)
    before = set(os.listdir(trash)) if os.path.isdir(trash) else set()
    real_ask = fo._ask
    answer = [True]
    fo._ask = lambda title, lines: answer[0]
    try:
        shutil.rmtree(scratch, ignore_errors=True)
        sub = scratch + "/Docs"
        check("make folder", "created" in fo.make_folder({"path": sub}))
        t = sub + "/note.txt"
        check("create text file", "created" in write_text_file(
            {"path": t, "content": "hello world\n"}))
        check("replace text (asks you)", "changed" in write_text_file(
            {"path": t, "mode": "replace", "find": "world",
             "replace_with": "NEXUS"}))
        check("text was changed", "NEXUS" in read_text_file(
            {"path": t})["text"])
        fo.undo_file_action({})
        check("undo restores old text", "world" in read_text_file(
            {"path": t})["text"])
        answer[0] = False
        check("'no' changes nothing", "cancelled" in fo.delete_paths(
            {"path": t}) and os.path.exists(t))
        answer[0] = True
        check("copy by rule", fo.copy_paths(
            {"select": {"folder": sub, "pattern": "*.txt"},
             "to_folder": scratch + "/Copy"}).get("copied") == 1)
        check("delete goes to trash", fo.delete_paths(
            {"path": scratch + "/Copy/note.txt"}).get(
                "deleted_to_trash") == 1)
        check("trash list/restore", len(fo.trash_bin(
            {"action": "restore", "numbers": [1]}).get("restored", [])) == 1)
        z = archive_files({"path": sub, "action": "zip"})
        check("zip", "created" in z)
        shutil.rmtree(sub)
        u = archive_files({"action": "unzip", "path": scratch + "/Docs.zip"})
        check("unzip", u.get("extracted") == 1 and os.path.exists(
            scratch + "/Docs/Docs/note.txt"))
        put = scratch + "/r"
        os.makedirs(put)
        for n in ("a.txt", "b.txt"):
            with open(put + "/" + n, "w") as f:
                f.write("same")
        check("duplicates found", find_files(
            {"folder": put, "mode": "duplicates",
             "min_size_kb": 0}).get("duplicate_groups") == 1)
        r = batch_rename({"select": {"folder": put}, "mode": "template",
                          "template": "Doc {n:02d}"})
        check("batch rename", r.get("renamed") == 2 and os.path.exists(
            put + "/Doc 01.txt"))
        check("organize plan", "plan" in organize_folder(
            {"folder": put, "dry_run": True}))
        check("keys are protected", "error" in fo.list_folder(
            {"path": "~/.nexus"}))
        check("paths outside are refused", "error" in fo.delete_paths(
            {"path": "/"}))
        if os.path.isdir(fo.phone.SHARED):
            check("Download folder protected", "error" in fo.delete_paths(
                {"path": fo.phone.SHARED + "/Download"}))
    except Exception as e:
        check("no crash (%s)" % e, False)
    finally:
        fo._ask = real_ask
        shutil.rmtree(scratch, ignore_errors=True)
        if os.path.isdir(trash):
            for n in set(os.listdir(trash)) - before:
                q = os.path.join(trash, n)
                shutil.rmtree(q) if os.path.isdir(q) else os.remove(q)
    print("\n%d of %d checks passed." % (sum(results), len(results)))
    return all(results)


if __name__ == "__main__":
    raise SystemExit(0 if selftest() else 1)
