import hashlib
import heapq
import itertools
import os
import re
import time
from urllib import robotparser
from urllib.parse import urljoin, urlparse, urldefrag, unquote

import requests
from bs4 import BeautifulSoup

from nexus import research

BASE = os.path.expanduser("~/nexus_downloads")
MAX_PDF = 60 * 1024 * 1024
MAX_HTML = 1500000
PER_DOMAIN = 60
SKIP_HOSTS = ("facebook.com", "twitter.com", "x.com", "instagram.com",
              "youtube.com", "youtu.be", "linkedin.com", "pinterest.com",
              "t.me", "wa.me", "whatsapp.com", "play.google.com",
              "apps.apple.com", "telegram.me", "telegram.org", "bit.ly")
BAD = ("login", "signin", "sign-in", "signup", "register", "privacy",
       "terms-", "cookie", "logout", "javascript:", "mailto:", "tel:",
       "/cart", "checkout")
GOOD = ("download", "pdf", "sample", "paper", "question", "marking",
        "scheme", "previous", "year", "board", "syllabus", "solution")
STOP = {"the", "for", "and", "pdf", "download", "free", "with", "from",
        "of", "a", "in", "to"}

_robots = {}
_dom = {}
ADULT = ("porn", "xxx", "xvideo", "xnxx", "sxy", "hentai", "onlyfans",
         "nsfw", "escort", "sex.com", "nude", "erotic", "camgirl")
TOPIC = {"sample", "question", "questions", "paper", "papers", "marking",
         "scheme", "syllabus", "solution", "solutions", "previous", "pyq",
         "worksheet", "worksheets", "notes", "guide", "textbook", "ncert",
         "blueprint", "datesheet", "handbook", "report", "manual", "sqp"}
SKIP_EXT = {".zip", ".rar", ".7z", ".doc", ".docx", ".xls", ".xlsx",
            ".ppt", ".pptx", ".mp4", ".mp3", ".apk", ".exe", ".jpg",
            ".jpeg", ".png", ".gif"}
NEG = ("notification", "circular", "curriculum", "datesheet",
       "date_sheet", "date-sheet", "reminder")
ROMAN = {"ix": 9, "x": 10, "xi": 11, "xii": 12}


def _classes(t):
    out = set()
    for m in re.finditer(
            r"(?:class|std|grade)[\s_.-]*(\d{1,2}|xii|xi|ix|x)(?![a-z0-9])", t):
        g = m.group(1)
        out.add(ROMAN[g] if g in ROMAN else int(g))
    return out


def _years(t):
    return {int(y) for y in re.findall(r"(?:19|20)\d{2}", t)}


# Subjects we can tell apart. A link that clearly names a DIFFERENT
# subject than the one asked for is skipped. Links that name no subject at
# all are still allowed.
_SUBJECTS = {
    "science": (r"(?<![a-z])(?:science|sci)(?![a-z])",
                r"(?:social|computer|political|home|environmental|"
                r"library)[\W_]*(?:science|sci)(?![a-z])"),
    "sst": (r"(?<![a-z])(?:sst|social)(?![a-z])", None),
    "maths": (r"(?<![a-z])math", None),
    "physics": (r"(?<![a-z])(?:physics|phy)(?![a-z])", None),
    "chemistry": (r"(?<![a-z])(?:chemistry|chem)(?![a-z])", None),
    "biology": (r"(?<![a-z])(?:biology|bio)(?![a-z])", None),
    "english": (r"(?<![a-z])(?:english|eng)(?![a-z])", None),
    "hindi": (r"(?<![a-z])hindi(?![a-z])", None),
    "sanskrit": (r"(?<![a-z])sanskrit(?![a-z])", None),
    "computer": (r"(?<![a-z])(?:computer|informatics)(?![a-z])", None),
}


def _subjects(t):
    """Which known subjects does this text mention?"""
    t = t.lower()
    out = set()
    for name, (inc, exc) in _SUBJECTS.items():
        u = re.sub(exc, " ", t) if exc else t
        if re.search(inc, u):
            out.add(name)
    # "computer science" is one subject, "social science" another.
    if re.search(r"computer[\W_]*(?:science|sci)(?![a-z])", t):
        out.add("computer")
    return out


def _relevant(text, url, topic, qc, qy, qs=frozenset()):
    path = unquote(urlparse(url).path).lower()
    t = (text + " " + path).lower()
    if qs:
        present = _subjects(t)
        if present and not (present & qs):
            return False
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


def _keywords(query, extra):
    words = [w for w in re.findall(r"[a-z0-9]+", query.lower())
             if len(w) >= 2 and w not in STOP]
    return words + [str(x).lower() for x in (extra or [])]


def _score(text, url, kws):
    t = (text + " " + url).lower()
    s = sum(3 for k in kws if k in t)
    s += sum(1 for g in GOOD if g in t)
    if urlparse(url).path.lower().endswith(".pdf"):
        s += 2
    if any(b in t for b in BAD):
        s -= 6
    return s


def _skip_host(host):
    return any(host == h or host.endswith("." + h) for h in SKIP_HOSTS)


def _allowed(url):
    p = urlparse(url)
    base = p.scheme + "://" + p.netloc
    rp = _robots.get(base)
    if rp is None:
        rp = robotparser.RobotFileParser()
        try:
            r = requests.get(base + "/robots.txt",
                             headers=research.HEADERS, timeout=8)
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except Exception:
            rp.parse([])
        _robots[base] = rp
    return rp.can_fetch(research.UA, url)


def _fetch(url):
    host = urlparse(url).netloc
    w = 1.0 - (time.time() - _dom.get(host, 0))
    if w > 0:
        time.sleep(w)
    _dom[host] = time.time()
    return requests.get(url, headers=research.HEADERS, timeout=(8, 20),
                        stream=True, allow_redirects=True)


def _filename(r):
    cd = r.headers.get("content-disposition", "")
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)', cd)
    name = m.group(1) if m else os.path.basename(urlparse(r.url).path)
    name = unquote(name or "document")
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")[:80]
    if not name:
        name = "document"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name


def _unique(folder, name):
    base, ext = os.path.splitext(name)
    path = os.path.join(folder, name)
    i = 1
    while os.path.exists(path):
        path = os.path.join(folder, "%s_%d%s" % (base, i, ext))
        i += 1
    return path


def _save_pdf(r, folder, hashes):
    it = r.iter_content(65536)
    first = next(it, b"")
    if not first.startswith(b"%PDF"):
        return None
    tmp = os.path.join(folder, ".part")
    h = hashlib.sha256()
    with open(tmp, "wb") as f:
        f.write(first)
        h.update(first)
        size = len(first)
        for c in it:
            size += len(c)
            if size > MAX_PDF:
                f.close()
                os.remove(tmp)
                return {"skipped": "larger than 60 MB"}
            f.write(c)
            h.update(c)
    digest = h.hexdigest()
    if digest in hashes:
        os.remove(tmp)
        return {"skipped": "duplicate of " + hashes[digest]}
    path = _unique(folder, _filename(r))
    os.rename(tmp, path)
    hashes[digest] = path
    return {"file": path, "bytes": size}


def _crawl(a, seeds=None):
    """Search (or use the given seed pages), crawl, download PDFs."""
    query = (a.get("query") or "").strip()
    if not query:
        return {"error": "query is required"}
    max_pages = min(int(a.get("max_pages") or 60), 300)
    max_depth = min(int(a.get("max_depth") or 50), 50)
    max_pdfs = min(int(a.get("max_pdfs") or 8), 30)
    max_secs = min(int(a.get("max_seconds") or 240), 900)
    kws = _keywords(query, a.get("keywords"))
    topic = [str(x).lower() for x in (a.get("must_include") or [])]
    if not topic:
        topic = [k for k in kws if k in TOPIC]
    if not topic:
        topic = [k for k in kws if not k.isdigit()]
    qc = _classes(query.lower())
    qy = _years(query)
    qs = _subjects(query.lower())
    if any(w in topic for w in ("sample", "paper", "papers",
                                "question", "questions")):
        topic += ["sqp", "marking", "scheme"]
    slug = re.sub(r"[^a-z0-9]+", "_", query.lower()).strip("_")[:50]
    folder = os.path.join(BASE, slug or "research")
    os.makedirs(folder, exist_ok=True)

    heap, seen, tick = [], set(), itertools.count()

    def push(url, score, depth, ref, text):
        url = urldefrag(url)[0]
        p = urlparse(url)
        if p.scheme not in ("http", "https") or url in seen:
            return
        if _skip_host(p.netloc):
            return
        low = (url + " " + text).lower()
        if any(b in low for b in ADULT):
            return
        if os.path.splitext(p.path.lower())[1] in SKIP_EXT:
            return
        if qc:
            c = _classes(low)
            if c and not (c & qc):
                return
        if qy:
            y = _years(low)
            if y and not any(a == b for a in y for b in qy):
                return
        seen.add(url)
        heapq.heappush(heap, (-score, next(tick), depth, url, ref, text))

    got_results = False
    for v in (query, query + " pdf download", query + " download"):
        if seeds:
            res = {"results": [{"title": query, "url": u} for u in seeds]}
        else:
            res = research.web_search({"query": v, "limit": 10})
        for item in res.get("results", []):
            t = (item["title"] + " " + item["url"]).lower()
            if sum(1 for k in kws if k in t) < 2:
                print("seed dropped (off-topic):", item["url"][:70],
                      flush=True)
                continue
            got_results = True
            print("seed:", item["url"][:80], flush=True)
            push(item["url"], _score(item["title"], item["url"], kws) + 5,
                 0, "search: " + v, item["title"])
    if not got_results:
        return {"error": "Search returned nothing", "folder": folder}

    found, blocked, errors, hashes = [], [], [], {}
    skipped_irrelevant = []
    per_domain, pages, t0 = {}, 0, time.time()

    while heap:
        if pages >= max_pages or len(found) >= max_pdfs:
            break
        if time.time() - t0 > max_secs:
            break
        negs, _, depth, url, ref, text = heapq.heappop(heap)
        host = urlparse(url).netloc
        ok = _relevant(text, url, topic, qc, qy, qs)
        if urlparse(url).path.lower().endswith(".pdf") and not ok:
            skipped_irrelevant.append(url)
            continue
        if per_domain.get(host, 0) >= PER_DOMAIN:
            continue
        if not _allowed(url):
            blocked.append({"url": url, "why": "robots.txt"})
            continue
        per_domain[host] = per_domain.get(host, 0) + 1
        pages += 1
        print('[%d] depth %d  %s' % (pages, depth, url[:70]), flush=True)
        try:
            r = _fetch(url)
        except Exception as e:
            errors.append({"url": url, "error": str(e)[:80]})
            continue
        try:
            if r.status_code == 429:
                per_domain[host] = PER_DOMAIN
                blocked.append({"url": url, "why": "rate limited (429)"})
                continue
            if r.status_code in (401, 402, 403):
                blocked.append({"url": url,
                                "why": "access denied (%d)" % r.status_code})
                continue
            if r.status_code >= 400:
                errors.append({"url": url, "error": "HTTP %d" % r.status_code})
                continue
            ct = r.headers.get("content-type", "").lower()
            looks_pdf = ("pdf" in ct or "octet-stream" in ct
                         or urlparse(r.url).path.lower().endswith(".pdf"))
            if looks_pdf:
                if not ok:
                    skipped_irrelevant.append(url)
                    continue
                res = _save_pdf(r, folder, hashes)
                if res and "file" in res:
                    res.update({"pdf_url": r.url, "found_on": ref,
                                "link_text": text[:100], "depth": depth})
                    found.append(res)
                elif res:
                    errors.append({"url": url, "error": res["skipped"]})
                if res or "html" not in ct:
                    continue
            if "html" not in ct or depth >= max_depth:
                continue
            body = b""
            for c in r.iter_content(65536):
                body += c
                if len(body) > MAX_HTML:
                    break
            soup = BeautifulSoup(body.decode(r.encoding or "utf-8",
                                             "replace"), "html.parser")
            page_score = -negs
            for tag in soup.find_all(["a", "iframe", "embed", "object"]):
                href = tag.get("href") or tag.get("src") or tag.get("data")
                if not href:
                    continue
                link = urljoin(r.url, href)
                label = (tag.get_text(" ", strip=True) + " "
                         + (tag.get("title") or "") + " "
                         + (tag.get("aria-label") or "")).strip()
                s = _score(label, link, kws)
                if s >= 3:
                    push(link, s + page_score * 0.3, depth + 1, r.url, label)
        except Exception as e:
            errors.append({"url": url, "error": str(e)[:80]})
        finally:
            r.close()

    if len(found) >= max_pdfs:
        why = "found enough PDFs"
    elif time.time() - t0 > max_secs:
        why = "time budget reached"
    elif pages >= max_pages:
        why = "page budget reached"
    else:
        why = "ran out of promising links"
    return {"folder": folder, "pdfs_found": len(found), "found": found,
            "pages_visited": pages, "stopped_because": why,
            "skipped_irrelevant_pdfs": len(skipped_irrelevant),
            "skipped_sample": [u for u in skipped_irrelevant if re.search(
                r"(?i)class[_ -]*(x|10)(?![a-z0-9])", u)][:8]
                + skipped_irrelevant[:4],
            "blocked": blocked[:10], "errors": errors[:10],
            "note": "Files are verified as real PDFs by their header. "
                    "Relevance is judged from link text and URLs only; "
                    "contents are not read yet."}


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
