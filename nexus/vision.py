"""Photo understanding for NEXUS using a Groq vision model (cloud).

Photos are sent to Groq ONLY after you run, in Termux:
    python -m nexus.vision allow
Each photo is shrunk first (ffmpeg), analysed once, and the result is
cached in the NEXUS database, so searching later is instant and offline.

Limits (say these honestly):
  * Tags come from an AI model: they can be wrong or incomplete.
  * Only photos that have been analysed can be searched.
  * No bounding boxes (the model cannot place objects reliably).
  * Needs internet and a Groq key; free-tier rate limits apply.
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import time

from nexus import config, indexer, ocr, provider

CONSENT = os.path.expanduser("~/.nexus/vision_allowed")
DEFAULT_MODEL = "qwen/qwen3.8-27b"
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")
MAX_PER_CALL = 15

ANALYSE = (
    "Look at this photo. Reply with ONLY JSON, nothing else: "
    '{"description": "one or two plain sentences", '
    '"objects": ["short lowercase nouns for every distinct object, '
    'animal, person, furniture, food, vehicle or setting you can clearly '
    'see"], "has_text": true or false}. '
    "Do not guess at things you cannot clearly see.")


class VisionError(Exception):
    pass


def model():
    try:
        with open(config.ENV_FILE) as f:
            for line in f:
                if line.startswith("VISION_MODEL="):
                    v = line.split("=", 1)[1].strip()
                    if v:
                        return v
    except OSError:
        pass
    return DEFAULT_MODEL


def allowed():
    return os.path.exists(CONSENT)


def _no_permission():
    return {"needs_permission": (
        "Photos would be sent to Groq (a cloud service) to be analysed. "
        "That has not been allowed. Tell the user to run this in Termux, "
        "outside NEXUS, and then ask again:  python -m nexus.vision allow")}


def connect():
    db = indexer.connect()
    db.execute(
        "CREATE TABLE IF NOT EXISTS photo_tags(path TEXT PRIMARY KEY, "
        "size INTEGER, mtime REAL, description TEXT, objects TEXT, "
        "has_text INTEGER, model TEXT, analysed REAL)")
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS photo_fts USING fts5("
        "path UNINDEXED, body, tokenize='porter unicode61')")
    return db


def _encode(path):
    if not shutil.which("ffmpeg"):
        raise VisionError("ffmpeg is not installed (pkg install ffmpeg)")
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "s.jpg")
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", path, "-vf",
             "scale=w='min(768,iw)':h=-2", "-frames:v", "1", "-q:v", "4",
             out], capture_output=True, text=True, timeout=60)
        if r.returncode != 0 or not os.path.isfile(out):
            raise VisionError("could not read image: "
                              + (r.stderr or "")[:100])
        with open(out, "rb") as f:
            return base64.b64encode(f.read()).decode()


def _ask(path, prompt):
    b64 = _encode(path)
    msg = provider.chat([{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url",
         "image_url": {"url": "data:image/jpeg;base64," + b64}}]}],
        model=model())
    return msg.get("content") or ""


def _parse(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
        desc = str(d["description"]).strip()[:400]
        objs = [str(o).strip().lower() for o in d["objects"]][:40]
    except Exception:
        return None
    return {"description": desc, "objects": [o for o in objs if o],
            "has_text": bool(d.get("has_text"))}


def analyse(path):
    """Returns parsed dict, or None if the model's reply was unusable."""
    return _parse(_ask(path, ANALYSE))


def _photos(db, name=None):
    sql = ("SELECT path, size, mtime FROM files WHERE kind='image' AND "
           "ext IN (%s)" % ",".join("?" * len(IMG_EXT)))
    args = list(IMG_EXT)
    if name:
        sql += " AND name LIKE ?"
        args.append("%" + name + "%")
    return db.execute(sql + " ORDER BY mtime DESC", args).fetchall()


def _store(db, path, size, mtime, d):
    db.execute("DELETE FROM photo_fts WHERE path=?", (path,))
    body = d["description"] + " | " + " ".join(d["objects"])
    db.execute("INSERT INTO photo_fts(path, body) VALUES(?,?)",
               (path, body))
    db.execute("INSERT OR REPLACE INTO photo_tags VALUES(?,?,?,?,?,?,?,?)",
               (path, size, mtime, d["description"],
                json.dumps(d["objects"]), int(d["has_text"]), model(),
                time.time()))
    db.commit()


def index_photos(limit=MAX_PER_CALL, name=None, progress=None):
    if not allowed():
        return _no_permission()
    db = connect()
    rows = _photos(db, name)
    known = {r[0]: (r[1], r[2]) for r in db.execute(
        "SELECT path, size, mtime FROM photo_tags")}
    todo = [r for r in rows if known.get(r[0]) != (r[1], r[2])
            and os.path.isfile(r[0])]
    done = failed = 0
    stopped, first_err = None, None
    for path, size, mtime in todo[:limit]:
        if progress:
            progress(done + failed + 1, min(limit, len(todo)), path)
        try:
            d = analyse(path)
        except (provider.ProviderError, VisionError) as e:
            first_err = first_err or str(e)[:200]
            failed += 1
            if failed >= 2:
                stopped = "repeated errors"
                break
            continue
        if d is None:
            failed += 1
            first_err = first_err or "the model's reply was not usable"
            continue
        _store(db, path, size, mtime, d)
        done += 1
    out = {"analysed_now": done, "failed": failed,
           "still_to_do": max(len(todo) - done - failed, 0),
           "total_photos_in_index": len(rows)}
    if first_err:
        out["first_error"] = first_err
        if "model" in first_err.lower() or "400" in first_err or \
                "404" in first_err:
            out["hint"] = ("The vision model may have changed. Set "
                           "VISION_MODEL=<model id> in ~/.nexus/.env")
    if stopped:
        out["stopped_because"] = stopped
    if out["still_to_do"]:
        out["note"] = ("More photos remain. To analyse them all with "
                       "progress, run in Termux: python -m nexus.vision "
                       "index")
    return out


def find_photos(words, mode="all", limit=10):
    words = [str(w).replace('"', "") for w in words if str(w).strip()]
    if not words:
        return {"error": "words must be a non-empty list"}
    db = connect()
    total = len(_photos(db))
    analysed = db.execute("SELECT COUNT(*) FROM photo_tags").fetchone()[0]
    if analysed == 0:
        return {"error": "No photos have been analysed yet. Run "
                         "index_photos first (needs permission).",
                "analysed_photos": 0, "total_photos_in_index": total}
    q = (" OR " if mode == "any" else " AND ").join('"%s"' % w
                                                    for w in words)
    rows = db.execute(
        "SELECT t.path, t.description, t.objects, f.mtime FROM photo_fts "
        "JOIN photo_tags t ON t.path = photo_fts.path "
        "JOIN files f ON f.path = t.path WHERE photo_fts MATCH ? "
        "ORDER BY f.mtime DESC LIMIT ?", (q, limit)).fetchall()
    rows = [r for r in rows if os.path.isfile(r[0])]
    with open(indexer.LAST, "w") as f:
        json.dump([r[0] for r in rows], f)
    out = {"matches": [{"number": i, "name": os.path.basename(p),
                        "description": d,
                        "objects": json.loads(o)[:12],
                        "date": time.strftime("%Y-%m-%d",
                                              time.localtime(m))}
                       for i, (p, d, o, m) in enumerate(rows, 1)],
           "analysed_photos": analysed, "total_photos_in_index": total,
           "note": "Tags come from an AI and can be wrong or incomplete. "
                   "Only analysed photos are searched."}
    if analysed < total:
        out["warning"] = ("Only %d of %d photos have been analysed, so "
                          "matches may be missing." % (analysed, total))
    return out


def describe_photo(a):
    if not allowed():
        return _no_permission()
    path, err = ocr._resolve(a)
    if err:
        return err
    if os.path.splitext(path)[1].lower() not in IMG_EXT:
        return {"error": "Not a photo type that can be analysed "
                         "(jpg, png, webp)."}
    if not os.path.isfile(path):
        return {"error": "file not found: " + path}
    q = str(a.get("question") or "Describe this photo.").strip()[:300]
    try:
        text = _ask(path, q + " Answer briefly. Only mention what you can "
                              "clearly see.")
    except (provider.ProviderError, VisionError) as e:
        return {"error": str(e)[:200]}
    return {"path": path, "answer": text.strip()[:1500],
            "note": "From a cloud vision model; it can be wrong. No "
                    "exact positions are available."}


# ---- tool interface ----

def tool_index(a):
    limit = max(1, min(int(a.get("limit") or 10), MAX_PER_CALL))
    return index_photos(limit, a.get("name"))


def tool_find(a):
    words = a.get("words") or []
    if not isinstance(words, list):
        return {"error": "words must be a list"}
    return find_photos(words, a.get("mode") or "all",
                       max(1, min(int(a.get("limit") or 10), 20)))


def _schema(name, desc, props, required=()):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props,
                       "required": list(required)}}}


SCHEMAS = [
    _schema("find_photos",
            "Find the user's photos that contain things (pillow, dog, "
            "red car...) by searching saved AI descriptions. Fast and "
            "offline. Use several words with mode=all for 'this AND "
            "that', and mode=any with synonyms (pillow, cushion). Only "
            "photos that were analysed are searched.",
            {"words": {"type": "array", "items": {"type": "string"}},
             "mode": {"type": "string", "enum": ["all", "any"]},
             "limit": {"type": "integer"}}, ["words"]),
    _schema("index_photos",
            "Analyse not-yet-analysed photos with a cloud vision model "
            "so find_photos can search them. Uploads photos to Groq, so "
            "it only works if the user allowed it. Does up to 15 per "
            "call. Optional name filter.",
            {"limit": {"type": "integer"}, "name": {"type": "string"}}),
    _schema("describe_photo",
            "Ask a question about ONE photo (what is in it, what colour "
            "is X). Uploads that photo to Groq; needs the user's "
            "permission. Give name (with latest=true), number or path.",
            {"question": {"type": "string"},
             "name": {"type": "string"}, "latest": {"type": "boolean"},
             "number": {"type": "integer"}, "path": {"type": "string"}}),
]

TOOLS = {"find_photos": tool_find, "index_photos": tool_index,
         "describe_photo": describe_photo}


def main():
    p = argparse.ArgumentParser(prog="nexus.vision")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("allow")
    sub.add_parser("deny")
    sub.add_parser("status")
    ix = sub.add_parser("index")
    ix.add_argument("--limit", type=int, default=100000)
    ix.add_argument("--name")
    a = p.parse_args()
    if a.cmd == "allow":
        print("This lets NEXUS upload your photos (shrunk to 768 px) to "
              "Groq, a cloud AI service, to describe them.\nOnly photos "
              "in the folders NEXUS indexes are used. Do not allow this "
              "if some photos are too private to leave your phone.")
        if input("Type yes to allow: ").strip().lower() == "yes":
            os.makedirs(os.path.dirname(CONSENT), exist_ok=True)
            open(CONSENT, "w").close()
            print("Allowed. Undo any time with: python -m nexus.vision deny")
        else:
            print("Not allowed. Nothing changed.")
    elif a.cmd == "deny":
        if allowed():
            os.remove(CONSENT)
        print("Photo uploads are not allowed.")
    elif a.cmd == "status":
        db = connect()
        print("Uploads allowed :", "yes" if allowed() else "no")
        print("Vision model    :", model())
        print("Photos analysed : %d of %d" % (
            db.execute("SELECT COUNT(*) FROM photo_tags").fetchone()[0],
            len(_photos(db))))
    else:
        def show(i, n, path):
            print("  [%d/%d] %s" % (i, n, os.path.basename(path)))
        while True:
            r = index_photos(min(a.limit, MAX_PER_CALL), a.name, show)
            if "needs_permission" in r:
                print("Not allowed. Run: python -m nexus.vision allow")
                break
            print(r)
            if r.get("stopped_because") or not r["still_to_do"] \
                    or not r["analysed_now"]:
                break
            a.limit -= r["analysed_now"]
            if a.limit <= 0:
                break


if __name__ == "__main__":
    main()
