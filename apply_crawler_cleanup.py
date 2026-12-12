"""Tidy nexus/crawler.py: replace the stack of find_pdfs/_relevant
wrappers with one clear version that behaves the same.
Run from the folder that contains nexus/. Makes nexus/crawler.py.bak first
and refuses to touch a file it does not recognise."""
import hashlib
import os
import shutil

PATH = "nexus/crawler.py"
TAIL_SHA = "607b214d3da93e8b0147f7011ec337e24ac43f3db7bf42b8f7f81dd8301bebb3"
TAIL_START = 'SCHEMAS = [{"type": "function"'

s = open(PATH).read()
if "def _crawl(" in s:
    raise SystemExit("Already cleaned up. Nothing changed.")
if s.count(TAIL_START) != 1:
    raise SystemExit("crawler.py is not the expected version (start).")
i = s.index(TAIL_START)
if hashlib.sha256(s[i:].rstrip().encode()).hexdigest() != TAIL_SHA:
    raise SystemExit("crawler.py is not the expected version: the bottom "
                     "part has changed. Nothing changed.")
s = s[:i]


def sub(old, new):
    global s
    if s.count(old) != 1:
        raise SystemExit("Cannot patch crawler.py, text not found exactly "
                         "once:\n" + old[:80])
    s = s.replace(old, new)


sub('''              "apps.apple.com")''',
    '''              "apps.apple.com", "telegram.me", "telegram.org", "bit.ly")''')

sub(r'''def _relevant(text, url, topic, qc, qy):
    t = (text + " " + unquote(urlparse(url).path)).lower()
    path = unquote(urlparse(url).path).lower()
    if any(w in path and w not in topic for w in NEG):
        return False
    if not any(w in t for w in topic):
        return False
    c = _classes(t)
    if qc and c and not (c & qc):
        return False
    y = _years(t)
    if qy and y and not any(a == b for a in y for b in qy):
        return False
    return True
''', r'''def _relevant(text, url, topic, qc, qy):
    path = unquote(urlparse(url).path).lower()
    t = (text + " " + path).lower()
    # If the search names a year, the link must mention one of them.
    if qy and not (_years(t) & set(qy)):
        return False
    # "...-ms.pdf" is a marking scheme: count it for paper-like topics.
    if re.search(r"[-_]ms\.pdf$", path) and any(
            w in topic for w in ("sample", "paper", "papers", "question",
                                 "questions", "sqp")):
        topic = list(topic) + ["ms"]
    if any(w in path and w not in topic for w in NEG):
        return False
    if not any(w in t for w in topic):
        return False
    c = _classes(t)
    if qc and c and not (c & qc):
        return False
    return True
''')

sub('''def find_pdfs(a):
    query = (a.get("query") or "").strip()
''', '''def _crawl(a, seeds=None):
    """Search (or use the given seed pages), crawl, download PDFs."""
    query = (a.get("query") or "").strip()
''')

sub('''        res = research.web_search({"query": v, "limit": 10})
''', '''        if seeds:
            res = {"results": [{"title": query, "url": u} for u in seeds]}
        else:
            res = research.web_search({"query": v, "limit": 10})
''')

s = s.rstrip() + "\n" + r'''

# Limits a caller (the AI model) asks for are only ever raised to these
# floors, never lowered, so a timid request cannot end a search early.
# _crawl caps the PDF count at 30, so in practice it is always 30.
FLOOR_PAGES, FLOOR_PDFS, FLOOR_SECONDS = 60, 40, 240


def find_pdfs(a):
    a = dict(a)
    a["max_pages"] = max(int(a.get("max_pages") or 0), FLOOR_PAGES)
    a["max_pdfs"] = max(int(a.get("max_pdfs") or 0), FLOOR_PDFS)
    a["max_seconds"] = max(int(a.get("max_seconds") or 0), FLOOR_SECONDS)
    r = _crawl(a, a.get("seeds") or None)
    if "found" in r:
        r["found"] = [{"file": os.path.basename(x["file"]),
                       "kb": x["bytes"] // 1024} for x in r["found"]]
        r.pop("skipped_sample", None)
        r["blocked"] = r.get("blocked", [])[:3]
        r["errors"] = r.get("errors", [])[:3]
    why = r.get("stopped_because")
    if why:
        r["complete"] = (why == "ran out of promising links")
        if not r["complete"]:
            r["warning"] = ("Stopped early: " + why + ". There are "
                            "probably more PDFs.")
    return r


SCHEMAS = [{"type": "function", "function": {
    "name": "find_pdfs",
    "description": "Search the web for sites likely to have a document "
                   "(e.g. board exam sample papers), then crawl them "
                   "deeply, best links first, and download real PDFs. "
                   "Respects robots.txt; does not bypass logins or "
                   "paywalls.",
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string"},
        "keywords": {"type": "array", "items": {"type": "string"}},
        "max_pdfs": {"type": "integer"},
        "max_pages": {"type": "integer"},
        "max_depth": {"type": "integer"},
        "max_seconds": {"type": "integer"},
        "seeds": {"type": "array", "items": {"type": "string"},
                  "description": "Starting page URLs to crawl instead of "
                                 "web search."}},
        "required": ["query"]}}}]

TOOLS = {"find_pdfs": find_pdfs}
'''

compile(s, PATH, "exec")          # refuse to write broken code
n = 1
while os.path.exists("%s.bak%s" % (PATH, "" if n == 1 else n)):
    n += 1
shutil.copy2(PATH, "%s.bak%s" % (PATH, "" if n == 1 else n))
open(PATH, "w").write(s)
print("crawler.py cleaned up (backup saved as crawler.py.bak)")
