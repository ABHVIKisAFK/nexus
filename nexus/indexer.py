import argparse
import json
import mimetypes
import os
import sqlite3
import subprocess
import time
import urllib.parse
from datetime import datetime

DB = os.path.expanduser("~/.nexus/index.db")
LAST = os.path.expanduser("~/.nexus/last_results.json")
STORAGE = os.path.expanduser("~/storage")
ROOTS = ["dcim", "movies", "downloads", "documents", "pictures", "music"]

VIDEO = {".mp4", ".mkv", ".webm", ".mov", ".3gp", ".avi", ".m4v"}
AUDIO = {".mp3", ".m4a", ".aac", ".wav", ".ogg", ".flac", ".opus"}
IMAGE = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic"}
DOC = {".pdf", ".doc", ".docx", ".txt", ".md", ".epub", ".ppt", ".pptx",
       ".xls", ".xlsx", ".csv"}
PRIMARY = "/storage/emulated/0/"


def kind_of(ext):
    if ext in VIDEO:
        return "video"
    if ext in AUDIO:
        return "audio"
    if ext in IMAGE:
        return "image"
    if ext in DOC:
        return "document"
    return "other"


def connect():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    db = sqlite3.connect(DB)
    db.execute(
        "CREATE TABLE IF NOT EXISTS files("
        "path TEXT PRIMARY KEY, name TEXT, ext TEXT, kind TEXT, "
        "size INTEGER, mtime REAL, duration REAL, seen REAL)"
    )
    return db


def probe(path):
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nk=1:nw=1", path],
            capture_output=True, text=True, timeout=20,
        )
        return float(r.stdout.strip())
    except Exception:
        return None


def scan():
    db = connect()
    start = time.time()
    total = new = probed = 0
    failed = []
    missing = []
    done = set()
    for root in ROOTS:
        top = os.path.realpath(os.path.join(STORAGE, root))
        if not os.path.isdir(top):
            missing.append(root)
            continue
        if top in done:
            continue
        done.add(top)
        count = 0
        for dirpath, dirs, files in os.walk(
            top, onerror=lambda e: failed.append(str(e.filename))
        ):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for fn in files:
                path = os.path.join(dirpath, fn)
                ext = os.path.splitext(fn)[1].lower()
                kind = kind_of(ext)
                try:
                    st = os.stat(path)
                except OSError:
                    failed.append(path)
                    continue
                row = db.execute(
                    "SELECT size, mtime, duration FROM files WHERE path=?",
                    (path,),
                ).fetchone()
                av = kind in ("video", "audio")
                if (row and row[0] == st.st_size and row[1] == st.st_mtime
                        and (not av or row[2] is not None)):
                    db.execute("UPDATE files SET seen=? WHERE path=?",
                               (start, path))
                else:
                    dur = None
                    if av:
                        dur = probe(path)
                        probed += 1
                    if not row:
                        new += 1
                    db.execute(
                        "INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?)",
                        (path, fn, ext, kind, st.st_size, st.st_mtime,
                         dur, start),
                    )
                total += 1
                count += 1
                if count % 200 == 0:
                    db.commit()
                    print(f"  {root}: {count} files so far...")
        db.execute("DELETE FROM files WHERE seen < ? AND path LIKE ?",
                   (start, top + "/%"))
        db.commit()
        print(f"Scanned {root}: {count} files")
    secs = int(time.time() - start)
    print(f"Done in {secs}s. Files seen: {total}, new: {new}, "
          f"durations read: {probed}")
    if missing:
        print("Folders not found:", ", ".join(missing))
    if failed:
        print(f"Could not read {len(failed)} items (permissions or errors).")
    print("Only the folders listed above were scanned, not the whole phone.")


def fmt_dur(s):
    if s is None:
        return None
    s = int(round(s))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def fmt_size(b):
    b = b or 0
    if b >= 1024 ** 3:
        return f"{b / 1024 ** 3:.2f} GB"
    if b >= 1024 ** 2:
        return f"{b / 1024 ** 2:.1f} MB"
    return f"{b / 1024:.0f} KB"


def show(rows):
    total = len(rows)
    rows = rows[:30]
    with open(LAST, "w") as f:
        json.dump([r[0] for r in rows], f)
    if not rows:
        print("No results. (Have you run 'scan' yet?)")
        return
    for i, (path, kind, size, mtime, dur) in enumerate(rows, 1):
        date = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d")
        parts = [kind]
        if fmt_dur(dur):
            parts.append(fmt_dur(dur))
        parts += [fmt_size(size), date]
        print(f"{i}. {os.path.basename(path)}")
        print("   " + " | ".join(parts))
    if total > 30:
        print(f"(showing first 30 of {total})")
    print("To open one: python -m nexus.indexer open <number>")


def query(where, args=(), order="mtime DESC", limit=None):
    sql = "SELECT path,kind,size,mtime,duration FROM files"
    if where:
        sql += " WHERE " + where
    sql += " ORDER BY " + order
    if limit:
        sql += f" LIMIT {int(limit)}"
    return connect().execute(sql, args).fetchall()


def stats():
    db = connect()
    rows = db.execute(
        "SELECT kind, COUNT(*), SUM(size) FROM files GROUP BY kind"
    ).fetchall()
    if not rows:
        print("Index is empty. Run: python -m nexus.indexer scan")
        return
    for kind, n, size in rows:
        print(f"{kind:9} {n:6} files  {fmt_size(size or 0)}")
    unk = db.execute(
        "SELECT COUNT(*) FROM files WHERE kind IN ('video','audio') "
        "AND duration IS NULL"
    ).fetchone()[0]
    if unk:
        print(f"{unk} video/audio files have no readable duration.")


def open_path(path):
    if not os.path.exists(path):
        return {"ok": False, "error": "That file no longer exists."}
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    ext = os.path.splitext(path)[1].lower()
    if ext in DOC and path.startswith(PRIMARY):
        rel = path[len(PRIMARY):]
        uri = ("content://com.android.externalstorage.documents/document/"
               "primary%3A" + urllib.parse.quote(rel, safe=""))
        cmd = ["am", "start", "-a", "android.intent.action.VIEW", "-d", uri,
               "-t", mime, "--grant-read-uri-permission"]
    else:
        uri = "file://" + urllib.parse.quote(path, safe="/")
        cmd = ["am", "start", "-a", "android.intent.action.VIEW", "-d", uri,
               "-t", mime]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    out = (r.stdout + r.stderr).strip()
    if r.returncode != 0 or "Error" in out:
        return {"ok": False, "error": out[:200]}
    return {"ok": True, "file": os.path.basename(path),
            "note": "Android accepted the request. I cannot see the "
                    "screen, so I cannot confirm it appeared."}


def open_n(n):
    try:
        paths = json.load(open(LAST))
        path = paths[n - 1]
    except Exception:
        print("No such result. Run a search first.")
        return
    res = open_path(path)
    if res["ok"]:
        print("Opening:", res["file"])
    else:
        print("Could not open:", res["error"])


def main():
    p = argparse.ArgumentParser(prog="nexus.indexer")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scan")
    sub.add_parser("stats")
    v = sub.add_parser("videos")
    v.add_argument("min", type=float, nargs="?", default=0)
    v.add_argument("max", type=float, nargs="?", default=1e9)
    la = sub.add_parser("largest")
    la.add_argument("kind", nargs="?", default="video")
    la.add_argument("n", type=int, nargs="?", default=10)
    r = sub.add_parser("recent")
    r.add_argument("days", type=float, nargs="?", default=1)
    r.add_argument("kind", nargs="?", default=None)
    fi = sub.add_parser("find")
    fi.add_argument("words", nargs="+")
    o = sub.add_parser("open")
    o.add_argument("n", type=int)
    a = p.parse_args()

    if a.cmd == "scan":
        scan()
    elif a.cmd == "stats":
        stats()
    elif a.cmd == "videos":
        show(query("kind='video' AND duration BETWEEN ? AND ?",
                   (a.min * 60, a.max * 60), order="duration"))
    elif a.cmd == "largest":
        show(query("kind=?", (a.kind,), order="size DESC", limit=a.n))
    elif a.cmd == "recent":
        since = time.time() - a.days * 86400
        if a.kind:
            show(query("mtime>=? AND kind=?", (since, a.kind)))
        else:
            show(query("mtime>=?", (since,)))
    elif a.cmd == "find":
        where = " AND ".join(["name LIKE ?"] * len(a.words))
        show(query(where, tuple(f"%{w}%" for w in a.words)))
    elif a.cmd == "open":
        open_n(a.n)


if __name__ == "__main__":
    main()
