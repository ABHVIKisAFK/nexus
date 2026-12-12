import argparse
import html
import json
import os
import re
import subprocess
import time
import zipfile

from nexus import indexer, ocr

TEXT_EXT = {".txt", ".md", ".csv"}
MAX_CHARS = 500000


def connect():
    db = indexer.connect()
    db.execute(
        "CREATE TABLE IF NOT EXISTS doctext("
        "path TEXT PRIMARY KEY, size INTEGER, mtime REAL, "
        "status TEXT, chars INTEGER)"
    )
    db.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS doc_fts USING fts5("
        "path UNINDEXED, body, tokenize='porter unicode61')"
    )
    return db


def extract(path, ext, use_ocr=False):
    try:
        if ext == ".pdf":
            r = subprocess.run(
                ["pdftotext", "-l", "300", "-enc", "UTF-8", path, "-"],
                capture_output=True, text=True, errors="replace",
                timeout=90,
            )
            if r.returncode != 0:
                err = (r.stderr or "").lower()
                if "password" in err or "encrypt" in err:
                    return "encrypted", ""
                return "error", ""
            text = r.stdout
        elif ext in TEXT_EXT:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read(MAX_CHARS)
        elif ext == ".docx":
            with zipfile.ZipFile(path) as z:
                xml = z.read("word/document.xml").decode("utf-8", "replace")
            xml = xml.replace("</w:p>", "\n")
            text = html.unescape(re.sub(r"<[^>]+>", "", xml))
        else:
            return "unsupported", ""
    except subprocess.TimeoutExpired:
        return "timeout", ""
    except Exception:
        return "error", ""
    text = text[:MAX_CHARS]
    need = 20 if ext == ".pdf" else 1
    if len(text.split()) < need:
        if ext == ".pdf" and use_ocr:
            return ocr.extract_scanned_pdf(path)
        return "no_text", ""
    return "ok", text


def index_docs(use_ocr=False):
    db = connect()
    rows = db.execute(
        "SELECT path, ext, size, mtime FROM files WHERE kind='document'"
    ).fetchall()
    known = {
        r[0]: (r[1], r[2])
        for r in db.execute("SELECT path, size, mtime FROM doctext")
    }
    status_of = dict(db.execute("SELECT path, status FROM doctext"))
    counts = {}
    n = 0
    for path, ext, size, mtime in rows:
        retry = use_ocr and ext == ".pdf" and status_of.get(path) == "no_text"
        if known.get(path) == (size, mtime) and not retry:
            counts["unchanged"] = counts.get("unchanged", 0) + 1
            continue
        print(f"  reading {os.path.basename(path)} ...")
        status, text = extract(path, ext, use_ocr)
        db.execute("DELETE FROM doc_fts WHERE path=?", (path,))
        if status == "ok":
            db.execute("INSERT INTO doc_fts(path, body) VALUES(?,?)",
                       (path, text))
        db.execute("INSERT OR REPLACE INTO doctext VALUES(?,?,?,?,?)",
                   (path, size, mtime, status, len(text)))
        counts[status] = counts.get(status, 0) + 1
        n += 1
        if n % 5 == 0:
            db.commit()
    live = {r[0] for r in rows}
    for p in list(known):
        if p not in live:
            db.execute("DELETE FROM doc_fts WHERE path=?", (p,))
            db.execute("DELETE FROM doctext WHERE path=?", (p,))
    db.commit()
    return counts


def search(words, limit=10, mode="all"):
    words = [w.replace('"', "") for w in words if w.strip()]
    if not words:
        return []
    joiner = " OR " if mode == "any" else " AND "
    q = joiner.join(f'"{w}"' for w in words)
    return connect().execute(
        "SELECT f.path, f.kind, f.size, f.mtime, f.duration, "
        "snippet(doc_fts, 1, '[', ']', ' ... ', 14) "
        "FROM doc_fts JOIN files f ON f.path = doc_fts.path "
        "WHERE doc_fts MATCH ? ORDER BY rank LIMIT ?",
        (q, limit),
    ).fetchall()


def present(rows):
    paths, out = [], []
    for i, (path, kind, size, mtime, dur, snip) in enumerate(rows, 1):
        paths.append(path)
        out.append({
            "number": i,
            "name": os.path.basename(path),
            "size": indexer.fmt_size(size),
            "date": time.strftime("%Y-%m-%d", time.localtime(mtime)),
            "snippet": " ".join(snip.split())[:200],
        })
    with open(indexer.LAST, "w") as f:
        json.dump(paths, f)
    return out


def stats():
    db = connect()
    rows = db.execute(
        "SELECT status, COUNT(*) FROM doctext GROUP BY status"
    ).fetchall()
    total_docs = db.execute(
        "SELECT COUNT(*) FROM files WHERE kind='document'"
    ).fetchone()[0]
    return {"documents_in_file_index": total_docs,
            "by_status": dict(rows),
            "meaning": {
                "ok": "text indexed and searchable",
                "no_text": "no readable text (likely a scan or image)",
                "encrypted": "password protected",
                "unsupported": "format not supported yet (e.g. .doc, .pptx)",
                "timeout": "took too long to read",
                "error": "could not be read"}}


def tool_index(a):
    return {"result": index_docs(bool(a.get("ocr"))), "note": "Run after "
            "'rescan' for new files. Files with status other than ok are "
            "NOT searchable. Scanned PDFs are only searchable if ocr=true "
            "was used (very slow on a phone; text may contain mistakes)."}


def tool_search(a):
    words = a.get("words") or []
    if not isinstance(words, list) or not words:
        return {"error": "words must be a non-empty list"}
    limit = max(1, min(int(a.get("limit", 10)), 15))
    mode = a.get("mode", "all")
    rows = search([str(w) for w in words], limit, mode)
    return {"count": len(rows), "results": present(rows),
            "coverage": stats()["by_status"]}


def _schema(name, desc, props, required=()):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props,
                       "required": list(required)}}}


SCHEMAS = [
    _schema("search_document_text",
            "Search the TEXT INSIDE indexed documents (PDF, DOCX, TXT, MD, "
            "CSV) by words. Returns matches with short snippets. Use "
            "open_file with a result number to open one.",
            {"words": {"type": "array", "items": {"type": "string"}},
             "mode": {"type": "string", "enum": ["all", "any"]},
             "limit": {"type": "integer"}}, ["words"]),
    _schema("index_documents",
            "Read and index document text so it becomes searchable. Slow; "
            "only do this when the user asks or searches find nothing. "
            "Set ocr=true to also read scanned PDFs with OCR (much slower).",
            {"ocr": {"type": "boolean"}}),
]

TOOLS = {"search_document_text": tool_search, "index_documents": tool_index}


def main():
    p = argparse.ArgumentParser(prog="nexus.doctext")
    sub = p.add_subparsers(dest="cmd", required=True)
    ix = sub.add_parser("index")
    ix.add_argument("--ocr", action="store_true")
    sub.add_parser("stats")
    s = sub.add_parser("search")
    s.add_argument("words", nargs="+")
    a = p.parse_args()
    if a.cmd == "index":
        print("Result:", index_docs(a.ocr))
    elif a.cmd == "stats":
        print(json.dumps(stats(), indent=1))
    else:
        rows = search(a.words)
        out = present(rows)
        if not out:
            print("No matches.")
        for r in out:
            print(f"{r['number']}. {r['name']}  ({r['size']}, {r['date']})")
            print("   " + r["snippet"])


if __name__ == "__main__":
    main()
