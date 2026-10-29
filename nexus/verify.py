import os
import re
import subprocess

from nexus import crawler

CLASS_RE = re.compile(
    r"(class|कक्षा)\s*[-:–]?\s*(x|10|१०|दस)(?![a-z0-9])", re.I)
SQP_KW = ("sample question paper", "sample paper", "नमूना प्रश्न",
          "प्रतिदर्श प्रश्न")
MS_KW = ("marking scheme", "अंकन योजना", "अंकन", "मूल्यांकन", "अंक योजना")


def _first_pages(path):
    r = subprocess.run(
        ["pdftotext", "-l", "2", "-enc", "UTF-8", path, "-"],
        capture_output=True, text=True, errors="replace", timeout=60)
    return r.stdout if r.returncode == 0 else ""


def _subject_words(name):
    stem = os.path.splitext(name)[0]
    stem = re.sub(r"[-_ ](SQP|MS)$", "", stem, flags=re.I)
    words = re.findall(r"[A-Z][a-z]+|[A-Z]+(?![a-z])|[a-z]+", stem)
    return [w.lower() for w in words if len(w) > 3]


def verify_pdfs(a):
    folder = a.get("folder")
    if not folder:
        base = crawler.BASE
        dirs = [os.path.join(base, d) for d in os.listdir(base)
                if not d.startswith("_")
                and os.path.isdir(os.path.join(base, d))]
        if not dirs:
            return {"error": "no download folders found"}
        folder = max(dirs, key=os.path.getmtime)
    folder = os.path.expanduser(folder)
    if not os.path.isdir(folder):
        return {"error": "folder not found: " + folder}
    out = []
    for name in sorted(os.listdir(folder)):
        if not name.lower().endswith(".pdf"):
            continue
        try:
            text = _first_pages(os.path.join(folder, name))
        except Exception as e:
            out.append({"file": name, "verdict": "CHECK",
                        "missing": ["unreadable: " + str(e)[:40]]})
            continue
        low = text.lower()
        if len(text.split()) < 20:
            out.append({"file": name, "verdict": "CHECK",
                        "missing": ["no readable text (scanned or odd font)"]})
            continue
        missing = []
        if not CLASS_RE.search(text):
            missing.append("class X")
        kws = MS_KW if re.search(r"[-_]MS\.pdf$", name, re.I) else SQP_KW
        if not any(k in low for k in kws):
            missing.append("paper/scheme wording")
        words = _subject_words(name)
        if re.match(r"(?i)hindi", name):
            words = ["hindi", "ह िंदी", "ह ंदी", "हिंदी", "हिन्दी"]
        if words and not any(w in low for w in words):
            missing.append("subject name")
        out.append({"file": name,
                    "verdict": "OK" if not missing else "CHECK",
                    "missing": missing})
    ok = sum(1 for x in out if x["verdict"] == "OK")
    return {"folder": folder, "checked": len(out), "ok": ok,
            "need_check": len(out) - ok, "files": out,
            "note": "Keyword check on the first 2 pages only. OK means "
                    "the expected words were found, not that the content "
                    "was read or is complete."}


SCHEMAS = [{"type": "function", "function": {
    "name": "verify_pdfs",
    "description": "Check downloaded PDFs by reading their first pages: "
                   "class, paper/marking-scheme wording, subject. "
                   "Reports only; changes no files.",
    "parameters": {"type": "object", "properties": {
        "folder": {"type": "string"}}}}}]

TOOLS = {"verify_pdfs": verify_pdfs}


_full_verify = verify_pdfs


def verify_pdfs(a):
    r = _full_verify(a)
    if "files" in r:
        r["files"] = [x for x in r["files"] if x["verdict"] != "OK"]
        r["files_listed"] = "only files that need a check"
    return r


TOOLS["verify_pdfs"] = verify_pdfs
