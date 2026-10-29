import hashlib
import json
import os
import time

from nexus import crawler


def _path(folder):
    return os.path.join(folder, ".sources.json")


def _load(folder):
    try:
        with open(_path(folder)) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _record(folder, file_path, url, size):
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    data = _load(folder)
    data[os.path.basename(file_path)] = {
        "url": url,
        "downloaded": time.strftime("%Y-%m-%d %H:%M"),
        "bytes": size,
        "sha256": h.hexdigest()}
    with open(_path(folder), "w") as f:
        json.dump(data, f, indent=1)


if not getattr(crawler, "_sources_hooked", False):
    _orig_save = crawler._save_pdf

    def _hooked(r, folder, hashes):
        res = _orig_save(r, folder, hashes)
        try:
            if res and "file" in res:
                _record(folder, res["file"], r.url, res.get("bytes"))
        except Exception:
            pass
        return res

    crawler._save_pdf = _hooked
    crawler._sources_hooked = True


def file_sources(a):
    name = (a.get("name") or "").strip().lower()
    base = crawler.BASE
    try:
        dirs = [os.path.join(base, d) for d in os.listdir(base)
                if os.path.isdir(os.path.join(base, d))]
    except OSError:
        return {"error": "no downloads folder yet"}
    if a.get("folder"):
        dirs = [os.path.expanduser(a["folder"])]
    elif not name:
        dirs = [max([d for d in dirs
                     if not os.path.basename(d).startswith("_")] or dirs,
                    key=os.path.getmtime)]
    out = []
    for d in dirs:
        for fname, info in _load(d).items():
            if name and name not in fname.lower():
                continue
            out.append({"file": fname, "url": info.get("url"),
                        "downloaded": info.get("downloaded"),
                        "folder": os.path.basename(d)})
    if not out:
        return {"found": 0,
                "note": "No source record. Only files downloaded after "
                        "source tracking was added have one."}
    return {"found": len(out), "records": out[:30]}


SCHEMAS = [{"type": "function", "function": {
    "name": "file_sources",
    "description": "Say which web address a downloaded file came from, "
                   "from the saved download records. Never guess.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string"}, "folder": {"type": "string"}}}}}]

TOOLS = {"file_sources": file_sources}
