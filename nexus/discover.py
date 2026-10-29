import json
import re
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from nexus import config, crawler

MODEL = "groq/compound-mini"


def _ask(query):
    key = config.get_key()
    if not key:
        return None, "no Groq key found"
    prompt = (
        "Use web search. Find up to 6 official or reputable web pages "
        "most likely to link directly to downloadable PDF files for: "
        + query + ". Prefer official sources. Only give URLs that "
        "appeared in your search results. Reply with ONLY JSON like "
        '{"sites":[{"url":"https://...","why":"..."}]}')
    try:
        r = requests.post(
            config.API_URL,
            headers={"Authorization": "Bearer " + key,
                     "Content-Type": "application/json"},
            json={"model": MODEL,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=90)
    except Exception as e:
        return None, str(e)[:100]
    if r.status_code != 200:
        return None, "Groq HTTP %d: %s" % (r.status_code, r.text[:150])
    try:
        text = r.json()["choices"][0]["message"]["content"] or ""
    except Exception:
        return None, "unexpected reply from Groq"
    urls = []
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            for s in json.loads(m.group(0)).get("sites", []):
                if isinstance(s, dict) and s.get("url"):
                    urls.append(s["url"])
        except Exception:
            pass
    if not urls:
        urls = re.findall(r"https?://[^\s\"')>\]]+", text)
    return urls, None


def _check(url, kws):
    p = urlparse(url)
    if p.scheme not in ("http", "https"):
        return "bad url"
    low = url.lower()
    if any(b in low for b in crawler.ADULT) or crawler._skip_host(p.netloc):
        return "blocked site"
    if not crawler._allowed(url):
        return "robots.txt"
    try:
        r = crawler._fetch(url)
    except Exception:
        return "unreachable"
    try:
        if r.status_code >= 400:
            return "HTTP %d" % r.status_code
        if "html" not in r.headers.get("content-type", "").lower():
            return "not a web page"
        body = b""
        for c in r.iter_content(65536):
            body += c
            if len(body) > 600000:
                break
        enc = r.encoding or "utf-8"
    finally:
        r.close()
    soup = BeautifulSoup(body.decode(enc, "replace"), "html.parser")
    title = soup.title.get_text(" ") if soup.title else ""
    text = (title + " " + soup.get_text(" ")[:20000] + " " + url).lower()
    hits = sum(1 for k in kws if k in text)
    if hits < 2:
        return "page does not match topic"
    return None


def discover_sites(a):
    query = (a.get("query") or "").strip()
    if not query:
        return {"error": "query is required"}
    urls, err = _ask(query)
    if err:
        return {"error": err}
    kws = [k for k in crawler._keywords(query, None) if not k.isdigit()]
    sites, rejected, seen = [], [], set()
    for u in urls[:10]:
        u = u.rstrip(".,;")
        if u in seen:
            continue
        seen.add(u)
        why = _check(u, kws)
        if why:
            rejected.append({"url": u[:90], "why": why})
        else:
            sites.append(u)
    return {"sites": sites, "rejected": rejected[:6],
            "note": "Suggested by an AI web search. Each page was "
                    "loaded and keyword-checked, not read in depth."}


_inner = crawler.find_pdfs


def find_pdfs(a):
    a = dict(a)
    if a.get("seeds"):
        return _inner(a)
    d = discover_sites({"query": a.get("query", "")})
    if d.get("error") or not d.get("sites"):
        return {"error": "Could not find starting websites",
                "details": d.get("error") or d.get("rejected"),
                "hint": "ask the user for a website"}
    a["seeds"] = d["sites"]
    r = _inner(a)
    r["discovered_sites"] = d["sites"]
    return r


SCHEMAS = [{"type": "function", "function": {
    "name": "discover_sites",
    "description": "Find and check official websites likely to host "
                   "downloadable files for a topic. Does not download.",
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string"}}, "required": ["query"]}}}]

TOOLS = {"discover_sites": discover_sites, "find_pdfs": find_pdfs}


import os


def _ask(query):
    try:
        key = open(os.path.expanduser("~/.nexus_tavily_key")).read().strip()
    except OSError:
        return None, "Tavily key file not found"
    urls = []
    for q in (query, query + " official download pdf"):
        try:
            r = requests.post(
                "https://api.tavily.com/search",
                headers={"Authorization": "Bearer " + key,
                         "Content-Type": "application/json"},
                json={"query": q, "max_results": 10,
                      "search_depth": "basic"},
                timeout=40)
        except Exception as e:
            return None, str(e)[:100]
        if r.status_code != 200:
            return None, "Tavily HTTP %d: %s" % (r.status_code,
                                                 r.text[:120])
        try:
            for item in r.json().get("results", []):
                u = item.get("url")
                if u and u not in urls:
                    urls.append(u)
        except Exception:
            return None, "unexpected reply from Tavily"
    return urls, None


_old_check = _check
OFFICIAL = (".gov.in", ".nic.in", ".edu", ".ac.in", ".edu.in")


def _check(url, kws):
    p = urlparse(url)
    if p.path.lower().endswith(".pdf"):
        low = url.lower()
        if p.scheme not in ("http", "https"):
            return "bad url"
        if any(b in low for b in crawler.ADULT):
            return "blocked site"
        if crawler._skip_host(p.netloc):
            return "blocked site"
        if not crawler._allowed(url):
            return "robots.txt"
        return None
    return _old_check(url, kws)


_old_discover = discover_sites


def discover_sites(a):
    r = _old_discover(a)
    if "sites" in r:
        r["sites"].sort(key=lambda u: 0 if any(
            urlparse(u).netloc.endswith(s) for s in OFFICIAL) else 1)
        r["note"] = ("Found by Tavily web search. Each page was loaded "
                     "and keyword-checked, not read in depth. Official "
                     "(.gov.in/.nic.in/.edu) sites come first.")
    return r


TOOLS["discover_sites"] = discover_sites
TOOLS["find_pdfs"] = find_pdfs


_d2 = discover_sites


def discover_sites(a):
    r = _d2(a)
    if "sites" in r:
        off = [u for u in r["sites"]
               if urlparse(u).netloc.endswith(OFFICIAL)]
        if off:
            roots = []
            for u in off:
                p = urlparse(u)
                root = p.scheme + "://" + p.netloc + "/"
                if root not in roots and root not in off:
                    roots.append(root)
            r["sites"] = off + roots
            r["note"] += (" Only official sites kept; their home pages "
                          "were added as extra starting points.")
    return r


TOOLS["discover_sites"] = discover_sites


