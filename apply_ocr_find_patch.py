"""Let the OCR tools find files by name or search-result number.
Run from the folder that contains nexus/, after apply_ocr_patch.py."""
import os

def patch(path, pairs):
    s = open(path).read()
    for old, new in pairs:
        if s.count(old) != 1:
            raise SystemExit("Cannot patch %s (expected text not found "
                             "exactly once):\n%s" % (path, old[:70]))
        s = s.replace(old, new)
    open(path, "w").write(s)

if "_resolve" in open("nexus/ocr.py").read():
    raise SystemExit("Already applied. Nothing changed.")

patch("nexus/ocr.py", [
 ('''def _path(a):
    p = os.path.expanduser(str(a.get("path") or ""))
    return p
''', '''_FINDABLE = (".pdf",) + tuple(sorted(IMAGE_EXT))


def _resolve(a):
    """Turn path / number / name into one file. Returns (path, error)."""
    if a.get("path"):
        return os.path.expanduser(str(a["path"])), None
    from nexus import indexer
    if a.get("number") is not None:
        try:
            with open(indexer.LAST) as f:
                paths = json.load(f)
            n = int(a["number"])
        except Exception:
            return None, {"error": "No search results to use. Search "
                                   "first."}
        if not 1 <= n <= len(paths):
            return None, {"error": "Result %d does not exist. The latest "
                                   "search had %d results."
                                   % (n, len(paths))}
        return paths[n - 1], None
    name = str(a.get("name") or "").strip()
    if not name:
        return None, {"error": "Give a name, a search result number or a "
                               "path."}
    marks = ",".join("?" * len(_FINDABLE))
    rows = indexer.connect().execute(
        "SELECT path FROM files WHERE name LIKE ? AND ext IN (%s) "
        "ORDER BY mtime DESC LIMIT 25" % marks,
        ("%" + name + "%",) + _FINDABLE).fetchall()
    paths = [r[0] for r in rows if os.path.isfile(r[0])]
    if not paths:
        return None, {"error": "No image or PDF with '%s' in its name "
                               "was found. Only DCIM, Movies, Downloads, "
                               "Documents, Pictures and Music are "
                               "indexed; try rescan." % name}
    exact = [p for p in paths if os.path.basename(p).lower() == name.lower()]
    if len(exact) == 1:
        return exact[0], None
    if len(paths) == 1 or a.get("latest"):
        return paths[0], None
    return None, {"ask_user": "Several files match. Show these (newest "
                              "first) and ask which one, or use "
                              "latest=true for the newest.",
                  "paths": paths[:8]}
'''),
 ('''def tool_read_text(a):
    p = _path(a)
''', '''def tool_read_text(a):
    p, err = _resolve(a)
    if err:
        return err
    r = _read_text(p, a)
    if "error" not in r:
        r["path"] = p
    return r


def _read_text(p, a):
'''),
 ('''    try:
        return find_text(_path(a), query, lang=a.get("lang") or "eng")
    except OCRError as e:
        return {"error": str(e)}
''', '''    p, err = _resolve(a)
    if err:
        return err
    try:
        r = find_text(p, query, lang=a.get("lang") or "eng")
        r["path"] = p
        return r
    except OCRError as e:
        return {"error": str(e)}
'''),
 ('''_P = {"path": {"type": "string"},''',
  '''_P = {"path": {"type": "string",
               "description": "Full path. Not needed if name or number "
                              "is given."},
      "name": {"type": "string",
               "description": "Part of the file name; searches the file "
                              "index. E.g. 'screenshot'."},
      "latest": {"type": "boolean",
                 "description": "With name: use the newest match."},
      "number": {"type": "integer",
                 "description": "Result number from the latest "
                                "search_files."},'''),
 ('''last_page={"type": "integer"}), ["path"]),''',
  '''last_page={"type": "integer"})),'''),
 ('''dict(_P, query={"type": "string"}), ["path", "query"]),''',
  '''dict(_P, query={"type": "string"}), ["query"]),'''),
])

patch("nexus/cli.py", [
 ('''"never invent a position."\n)''', '''"never invent a position. "
    "For read_text_from_image and find_text_in_image never ask the user "
    "for a path: pass name (part of the file name) with latest=true for "
    "'my latest screenshot', or number from search_files. If it returns "
    "ask_user, show the paths and ask."\n)'''),
])
print("OCR can now find files by name or number.")
