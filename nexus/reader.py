import os
import re
import subprocess

from nexus import crawler, ocr, phone

MAX_CHARS = 2500


def _find(q):
    q = os.path.expanduser(q.strip())
    roots = (crawler.BASE, phone.SHARED)
    if "/" in q:
        p = os.path.realpath(q)
        ok = any(p == os.path.realpath(r)
                 or p.startswith(os.path.realpath(r) + os.sep)
                 for r in roots)
        if not ok:
            return None, "Only files in downloads or phone storage can be read."
        if not os.path.isfile(p):
            return None, "File not found: " + p
        return p, None
    want = q.lower()
    hits = []
    for root, dirs, files in os.walk(crawler.BASE):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        if root[len(crawler.BASE):].count(os.sep) > 2:
            dirs[:] = []
        for f in files:
            if f.lower() in (want, want + ".pdf"):
                hits.append(os.path.join(root, f))
    if not hits:
        hits = phone._find_files(q)
    if not hits:
        return None, "No PDF with that name was found."
    if len(hits) > 1:
        return None, {"ask_user": "Several files have that name.",
                      "paths": hits[:10]}
    return hits[0], None


def _pages(path):
    try:
        r = subprocess.run(["pdfinfo", path], capture_output=True,
                           text=True, timeout=20)
        m = re.search(r"^Pages:\s+(\d+)", r.stdout, re.M)
        return int(m.group(1)) if m else None
    except Exception:
        return None


def read_pdf(a):
    q = (a.get("name") or a.get("path") or "").strip()
    if not q:
        return {"error": "name or path is required"}
    path, err = _find(q)
    if err:
        return err if isinstance(err, dict) else {"error": err}
    first = max(int(a.get("first_page") or 1), 1)
    count = min(max(int(a.get("pages") or 3), 1), 5)
    total = _pages(path)
    last = first + count - 1
    if total:
        if first > total:
            return {"error": "That PDF has only %d pages." % total}
        last = min(last, total)
    try:
        r = subprocess.run(
            ["pdftotext", "-f", str(first), "-l", str(last), "-enc",
             "UTF-8", path, "-"],
            capture_output=True, text=True, errors="replace", timeout=60)
    except Exception as e:
        return {"error": "Could not read the file: " + str(e)[:80]}
    if r.returncode != 0:
        low = (r.stderr or "").lower()
        if "password" in low or "encrypt" in low:
            return {"error": "This PDF is password protected."}
        return {"error": "pdftotext failed: " + (r.stderr or "")[:80]}
    text = re.sub(r"\n{3,}", "\n\n", r.stdout).strip()
    text = re.sub(r"[ \t]+", " ", text)
    ocr_used = False
    if len(text.split()) < 20:
        try:
            res = ocr.ocr_pdf(path, first=first, last=last)
            text = "\n\n".join(p["text"] for p in res["pages"]
                                if p["text"])
            text = re.sub(r"\n{3,}", "\n\n", text).strip()
            confs = [p["mean_confidence"] for p in res["pages"]
                     if p["text"]]
            ocr_conf = round(sum(confs) / len(confs)) if confs else 0
            ocr_used = True
        except ocr.OCRError as e:
            return {"file": os.path.basename(path), "total_pages": total,
                    "pages_read": "%d-%d" % (first, last),
                    "error": "No readable text on these pages (scanned "
                             "images or an unusual font), and OCR was "
                             "not possible: " + str(e)}
    if len(text.split()) < 20:
        return {"file": os.path.basename(path), "total_pages": total,
                "pages_read": "%d-%d" % (first, last),
                "error": "No readable text on these pages, even with "
                         "OCR."}
    cut = len(text) > MAX_CHARS
    out = {"file": os.path.basename(path), "total_pages": total,
           "pages_read": "%d-%d" % (first, last),
           "text": text[:MAX_CHARS], "truncated": cut}
    if ocr_used:
        out["ocr"] = True
        out["ocr_confidence"] = ocr_conf
        out["warning"] = ("Text was read by OCR (scanned pages), so it "
                          "may contain mistakes.")
    if cut or (total and last < total):
        out["more"] = ("Not everything was returned. Call again with "
                       "first_page=%d for the next pages." % (last + 1))
    return out


SCHEMAS = [{"type": "function", "function": {
    "name": "read_pdf",
    "description": "Read the text of a few pages of a downloaded or saved "
                   "PDF by file name or path. Returns about 2500 characters "
                   "and which pages they came from.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string"}, "path": {"type": "string"},
        "first_page": {"type": "integer"}, "pages": {"type": "integer"}}}}}]

TOOLS = {"read_pdf": read_pdf}
