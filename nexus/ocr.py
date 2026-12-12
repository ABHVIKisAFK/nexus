"""OCR for NEXUS: text plus bounding boxes from images and scanned PDFs.

Uses the `tesseract` and `pdftoppm` command-line tools, so no Python
packages are needed (Termux: pkg install tesseract poppler).
Read-only: it never modifies the input file.

Limits (be honest with the user about these):
  * Tesseract reads printed text well. Handwriting is unreliable.
  * Accuracy drops on blurry, skewed or low-contrast photos.
  * Only languages whose tessdata is installed can be used.
  * Boxes are in pixels of the image that was OCR'd (for PDFs, the page
    rendered at the chosen dpi).
"""
import argparse
import contextlib
import csv
import io
import json
import os
import re
import shutil
import subprocess
import tempfile

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff",
             ".webp"}
TIMEOUT = 120
MAX_PDF_PAGES = 30
LOW_CONF = 60


class OCRError(Exception):
    pass


def _need(tool):
    if not shutil.which(tool):
        raise OCRError("%s is not installed (Termux: pkg install "
                       "tesseract poppler)" % tool)


def available_languages():
    _need("tesseract")
    r = subprocess.run(["tesseract", "--list-langs"], capture_output=True,
                       text=True, timeout=30)
    out = (r.stdout + "\n" + r.stderr).splitlines()
    return [l.strip() for l in out
            if l.strip() and not l.startswith("List of")]


def _check_lang(lang):
    have = available_languages()
    missing = [l for l in lang.split("+") if l not in have]
    if missing:
        raise OCRError("language data not installed: %s (installed: %s)"
                       % (", ".join(missing), ", ".join(have) or "none"))


def _run_tsv(image, lang, psm):
    cmd = ["tesseract", image, "stdout", "-l", lang, "--psm", str(psm),
           "tsv"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           errors="replace", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise OCRError("OCR timed out after %d s" % TIMEOUT)
    if r.returncode != 0:
        raise OCRError("tesseract failed: " + (r.stderr or "")[:200])
    return r.stdout


def _parse(tsv):
    rows = csv.DictReader(io.StringIO(tsv), delimiter="\t",
                          quoting=csv.QUOTE_NONE)
    words, size = [], None
    for r in rows:
        try:
            level = int(r["level"])
            if level == 1:
                size = [int(r["width"]), int(r["height"])]
                continue
            if level != 5:
                continue
            text = (r.get("text") or "").strip()
            conf = float(r["conf"])
            if not text or conf < 0:
                continue
            words.append({
                "text": text, "conf": round(conf, 1),
                "box": {"x": int(r["left"]), "y": int(r["top"]),
                        "w": int(r["width"]), "h": int(r["height"])},
                "line": [int(r["block_num"]), int(r["par_num"]),
                         int(r["line_num"])]})
        except (KeyError, TypeError, ValueError):
            continue
    return words, size


def _layout(words):
    """Rebuild text keeping line and paragraph breaks."""
    out, prev, line = [], None, []
    for w in words:
        key = tuple(w["line"])
        if key != prev:
            if line:
                out.append(" ".join(line))
            if prev and key[:2] != prev[:2]:
                out.append("")
            line, prev = [], key
        line.append(w["text"])
    if line:
        out.append(" ".join(line))
    return "\n".join(out)


def _clean(words):
    return [dict(w) for w in words]


def _summary(words, size):
    warnings = []
    mean = (sum(w["conf"] for w in words) / len(words)) if words else 0.0
    if not words:
        warnings.append("No text found.")
    elif mean < LOW_CONF:
        warnings.append("Low confidence (%.0f%%): the text may contain "
                        "errors. Handwriting and blurry photos are not "
                        "read reliably." % mean)
    return round(mean, 1), warnings


def _words_for_image(path, lang, psm):
    if not os.path.isfile(path):
        raise OCRError("file not found: " + path)
    if os.path.splitext(path)[1].lower() not in IMAGE_EXT:
        raise OCRError("not a supported image type: "
                       + os.path.splitext(path)[1])
    _need("tesseract")
    _check_lang(lang)
    return _parse(_run_tsv(path, lang, psm))


def ocr_image(path, lang="eng", psm=3, min_conf=0):
    words, size = _words_for_image(path, lang, psm)
    words = [w for w in words if w["conf"] >= min_conf]
    mean, warnings = _summary(words, size)
    return {"file": os.path.basename(path), "text": _layout(words),
            "words": _clean(words), "image_size": size,
            "mean_confidence": mean, "warnings": warnings}


def _render_pdf(path, first, last, dpi, tmp):
    _need("pdftoppm")
    r = subprocess.run(
        ["pdftoppm", "-r", str(dpi), "-f", str(first), "-l", str(last),
         "-png", path, os.path.join(tmp, "p")],
        capture_output=True, text=True, errors="replace", timeout=300)
    if r.returncode != 0:
        err = (r.stderr or "").lower()
        if "password" in err or "encrypt" in err:
            raise OCRError("PDF is password protected")
        raise OCRError("could not render PDF: " + (r.stderr or "")[:150])
    pages = []
    for name in os.listdir(tmp):
        m = re.match(r"p-(\d+)\.png$", name)
        if m:
            pages.append((int(m.group(1)), os.path.join(tmp, name)))
    return sorted(pages)


def ocr_pdf(path, first=1, last=None, dpi=200, lang="eng", psm=3):
    if not os.path.isfile(path):
        raise OCRError("file not found: " + path)
    _need("tesseract")
    _check_lang(lang)
    cap = first + MAX_PDF_PAGES - 1
    last = min(last, cap) if last else cap
    pages_out, truncated = [], False
    with tempfile.TemporaryDirectory() as tmp:
        rendered = _render_pdf(path, first, last, dpi, tmp)
        if not rendered:
            raise OCRError("no pages rendered (page range outside the "
                           "document?)")
        truncated = len(rendered) == last - first + 1 == MAX_PDF_PAGES
        for num, img in rendered:
            words, size = _parse(_run_tsv(img, lang, psm))
            mean, warnings = _summary(words, size)
            pages_out.append({"page": num, "text": _layout(words),
                              "words": _clean(words), "image_size": size,
                              "mean_confidence": mean,
                              "warnings": warnings})
    note = None
    if truncated:
        note = ("Stopped after %d pages; there may be more. Ask for the "
                "next range." % MAX_PDF_PAGES)
    return {"file": os.path.basename(path), "dpi": dpi,
            "pages": pages_out, "note": note}


def _norm(s):
    return re.sub(r"[^\w]+", "", s.lower())


def _line_boxes(seg):
    lines = {}
    for w in seg:
        b = w["box"]
        l = lines.setdefault(tuple(w["line"]), [b["x"], b["y"],
                                          b["x"] + b["w"], b["y"] + b["h"]])
        l[0], l[1] = min(l[0], b["x"]), min(l[1], b["y"])
        l[2], l[3] = max(l[2], b["x"] + b["w"]), max(l[3], b["y"] + b["h"])
    return [{"x": a, "y": b, "w": c - a, "h": d - b}
            for a, b, c, d in lines.values()]


def locate(words, query):
    """Find a word or phrase in OCR words. Returns every match."""
    toks = [t for t in (_norm(t) for t in query.split()) if t]
    if not toks:
        return []
    usable = [w for w in words if _norm(w["text"])]
    norm = [_norm(w["text"]) for w in usable]
    hits, i = [], 0
    while i <= len(usable) - len(toks):
        if norm[i:i + len(toks)] == toks:
            seg = usable[i:i + len(toks)]
            hits.append({"text": " ".join(w["text"] for w in seg),
                         "boxes": _line_boxes(seg),
                         "confidence": round(sum(w["conf"] for w in seg)
                                             / len(seg), 1)})
            i += len(toks)
        else:
            i += 1
    return hits


def find_text(path, query, lang="eng", psm=3, dpi=200):
    if os.path.splitext(path)[1].lower() == ".pdf":
        res = ocr_pdf(path, dpi=dpi, lang=lang, psm=psm)
        matches = []
        for p in res["pages"]:
            for h in locate(p["words"], query):
                h["page"] = p["page"]
                matches.append(h)
        return {"file": res["file"], "query": query, "matches": matches,
                "note": res["note"]}
    words, size = _words_for_image(path, lang, psm)
    return {"file": os.path.basename(path), "query": query,
            "image_size": size, "matches": locate(words, query)}


def extract_scanned_pdf(path, max_pages=30, lang="eng"):
    """Fallback for doctext.extract: same (status, text) contract."""
    try:
        res = ocr_pdf(path, last=max_pages, lang=lang)
    except OCRError as e:
        return ("encrypted" if "password" in str(e) else "error"), ""
    text = "\n\n".join(p["text"] for p in res["pages"] if p["text"])
    if len(text.split()) < 20:
        return "no_text", ""
    return "ok", text


# ---- tool interface (same shape as the other NEXUS modules) ----

_FINDABLE = (".pdf",) + tuple(sorted(IMAGE_EXT))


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


def tool_read_text(a):
    p, err = _resolve(a)
    if err:
        return err
    r = _read_text(p, a)
    if "error" not in r:
        r["path"] = p
    return r


@contextlib.contextmanager
def _shrunk(path, max_side=2000):
    """Shrink huge photos before OCR so it is much faster. Falls back to
    the original file if ffmpeg is missing or fails."""
    if not shutil.which("ffmpeg"):
        yield path
        return
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "s.png")
        try:
            r = subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", path, "-vf",
                 "scale=w='min(%d,iw)':h=-2" % max_side, "-frames:v", "1",
                 out], capture_output=True, timeout=60)
            ok = r.returncode == 0 and os.path.isfile(out)
        except Exception:
            ok = False
        yield out if ok else path


def _read_text(p, a):
    lang = a.get("lang") or "eng"
    try:
        if p.lower().endswith(".pdf"):
            r = ocr_pdf(p, first=int(a.get("first_page") or 1),
                        last=a.get("last_page"), lang=lang)
            for pg in r["pages"]:
                if not a.get("with_boxes"):
                    pg.pop("words")
            return r
        if a.get("with_boxes"):
            return ocr_image(p, lang=lang)
        with _shrunk(p) as small:
            r = ocr_image(small, lang=lang)
        r["file"] = os.path.basename(p)
        r.pop("words")
        r["has_text"] = bool(r["text"].strip())
        return r
    except OCRError as e:
        return {"error": str(e)}


def tool_find_text(a):
    query = str(a.get("query") or "").strip()
    if not query:
        return {"error": "query is required"}
    p, err = _resolve(a)
    if err:
        return err
    try:
        r = find_text(p, query, lang=a.get("lang") or "eng")
        r["path"] = p
        return r
    except OCRError as e:
        return {"error": str(e)}


def _schema(name, desc, props, required=()):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props,
                       "required": list(required)}}}


_P = {"path": {"type": "string",
               "description": "Full path. Not needed if name or number "
                              "is given."},
      "name": {"type": "string",
               "description": "Part of the file name; searches the file "
                              "index. E.g. 'screenshot'."},
      "latest": {"type": "boolean",
                 "description": "With name: use the newest match."},
      "number": {"type": "integer",
                 "description": "Result number from the latest "
                                "search_files."},
      "lang": {"type": "string",
               "description": "Tesseract language code, e.g. eng or "
                              "eng+hin. Must be installed."}}

SCHEMAS = [
    _schema("read_text_from_image",
            "OCR: read printed text from an image or a scanned PDF. "
            "Does not read handwriting reliably. Set with_boxes to get "
            "word positions.",
            dict(_P, with_boxes={"type": "boolean"},
                 first_page={"type": "integer"},
                 last_page={"type": "integer"})),
    _schema("find_text_in_image",
            "Find where a word or phrase appears in an image or scanned "
            "PDF. Returns bounding boxes in pixels.",
            dict(_P, query={"type": "string"}), ["query"]),
]

TOOLS = {"read_text_from_image": tool_read_text,
         "find_text_in_image": tool_find_text}


def main():
    p = argparse.ArgumentParser(prog="nexus.ocr")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("read")
    r.add_argument("path")
    r.add_argument("--lang", default="eng")
    r.add_argument("--boxes", action="store_true")
    f = sub.add_parser("find")
    f.add_argument("path")
    f.add_argument("query")
    f.add_argument("--lang", default="eng")
    sub.add_parser("langs")
    a = p.parse_args()
    if a.cmd == "langs":
        print(", ".join(available_languages()))
    elif a.cmd == "read":
        print(json.dumps(tool_read_text(
            {"path": a.path, "lang": a.lang, "with_boxes": a.boxes}),
            indent=1, ensure_ascii=False))
    else:
        print(json.dumps(tool_find_text(
            {"path": a.path, "query": a.query, "lang": a.lang}),
            indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
