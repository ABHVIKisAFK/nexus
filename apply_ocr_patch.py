"""Wire nexus/ocr.py into NEXUS. Run from the folder that contains nexus/.
Safe to run once; it refuses to patch anything it does not recognise."""
import os

def patch(path, pairs):
    s = open(path).read()
    for old, new in pairs:
        if s.count(old) != 1:
            raise SystemExit("Cannot patch %s: expected text not found "
                             "exactly once (already patched?):\n%s"
                             % (path, old[:70]))
        s = s.replace(old, new)
    open(path, "w").write(s)

if not os.path.exists("nexus/ocr.py"):
    raise SystemExit("nexus/ocr.py is missing. Create it first.")
if "ocr.SCHEMAS" in open("nexus/tools.py").read():
    raise SystemExit("Already applied. Nothing changed.")

patch("nexus/tools.py", [
 ("from nexus import doctext, indexer, research, crawler, verify, discover, phone, sources, history, reader",
  "from nexus import doctext, indexer, research, crawler, verify, discover, phone, sources, history, reader, ocr"),
 ("SCHEMAS.extend(reader.SCHEMAS)\nTOOLS.update(reader.TOOLS)\n",
  "SCHEMAS.extend(reader.SCHEMAS)\nTOOLS.update(reader.TOOLS)\nSCHEMAS.extend(ocr.SCHEMAS)\nTOOLS.update(ocr.TOOLS)\n"),
])

patch("nexus/reader.py", [
 ("from nexus import crawler, phone\n", "from nexus import crawler, ocr, phone\n"),
 ('''    if len(text.split()) < 20:
        return {"file": os.path.basename(path), "total_pages": total,
                "pages_read": "%d-%d" % (first, last),
                "error": "No readable text on these pages (scanned "
                         "images or an unusual font)."}
''', '''    ocr_used = False
    if len(text.split()) < 20:
        try:
            res = ocr.ocr_pdf(path, first=first, last=last)
            text = "\\n\\n".join(p["text"] for p in res["pages"]
                                if p["text"])
            text = re.sub(r"\\n{3,}", "\\n\\n", text).strip()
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
'''),
 ('''    if cut or (total and last < total):
        out["more"]''', '''    if ocr_used:
        out["ocr"] = True
        out["ocr_confidence"] = ocr_conf
        out["warning"] = ("Text was read by OCR (scanned pages), so it "
                          "may contain mistakes.")
    if cut or (total and last < total):
        out["more"]'''),
])

patch("nexus/doctext.py", [
 ("from nexus import indexer\n", "from nexus import indexer, ocr\n"),
 ("def extract(path, ext):\n", "def extract(path, ext, use_ocr=False):\n"),
 ('''    if len(text.split()) < need:
        return "no_text", ""
    return "ok", text
''', '''    if len(text.split()) < need:
        if ext == ".pdf" and use_ocr:
            return ocr.extract_scanned_pdf(path)
        return "no_text", ""
    return "ok", text
'''),
 ("def index_docs():\n", "def index_docs(use_ocr=False):\n"),
 ('''    counts = {}
    n = 0
    for path, ext, size, mtime in rows:
        if known.get(path) == (size, mtime):
''', '''    status_of = dict(db.execute("SELECT path, status FROM doctext"))
    counts = {}
    n = 0
    for path, ext, size, mtime in rows:
        retry = use_ocr and ext == ".pdf" and status_of.get(path) == "no_text"
        if known.get(path) == (size, mtime) and not retry:
'''),
 ("        status, text = extract(path, ext)\n",
  "        status, text = extract(path, ext, use_ocr)\n"),
 ('''    return {"result": index_docs(), "note": "Run after 'rescan' for "
            "new files. Files with status other than ok are NOT searchable."}''',
  '''    return {"result": index_docs(bool(a.get("ocr"))), "note": "Run after "
            "'rescan' for new files. Files with status other than ok are "
            "NOT searchable. Scanned PDFs are only searchable if ocr=true "
            "was used (very slow on a phone; text may contain mistakes)."}'''),
 ('''            "only do this when the user asks or searches find nothing.",
            {}),''', '''            "only do this when the user asks or searches find nothing. "
            "Set ocr=true to also read scanned PDFs with OCR (much slower).",
            {"ocr": {"type": "boolean"}}),'''),
 ('    sub.add_parser("index")\n',
  '    ix = sub.add_parser("index")\n    ix.add_argument("--ocr", action="store_true")\n'),
 ('        print("Result:", index_docs())', '        print("Result:", index_docs(a.ocr))'),
])

patch("nexus/cli.py", [
 ('''"so and never guess the content."\n)''',
  '''"so and never guess the content. "
    "read_pdf falls back to OCR on scanned pages and then returns "
    "ocr=true: say the text came from OCR and may have mistakes. "
    "read_text_from_image reads printed text in photos and "
    "screenshots; it cannot read handwriting reliably. If it returns "
    "warnings or a low mean_confidence, tell the user. "
    "find_text_in_image gives pixel boxes only; say if nothing matched, "
    "never invent a position."\n)'''),
])
print("OCR wired in: tools.py, reader.py, doctext.py, cli.py")
