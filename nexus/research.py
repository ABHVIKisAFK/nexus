import time
from urllib.parse import urlparse, parse_qs, unquote

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36")
HEADERS = {"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.8"}
_last = {"t": 0.0}


def _get(url, **kw):
    wait = 1.5 - (time.time() - _last["t"])
    if wait > 0:
        time.sleep(wait)
    _last["t"] = time.time()
    return requests.get(url, headers=HEADERS, timeout=20, **kw)


def _ddg(q):
    r = _get("https://html.duckduckgo.com/html/", params={"q": q})
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for a in soup.select("a.result__a"):
        href = a.get("href", "")
        if "uddg=" in href:
            qs = parse_qs(urlparse(href).query)
            href = unquote(qs.get("uddg", [""])[0])
        if href.startswith("http"):
            out.append({"title": a.get_text(" ", strip=True), "url": href})
    return out


def _mojeek(q):
    r = _get("https://www.mojeek.com/search", params={"q": q})
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for a in soup.select("a.title"):
        href = a.get("href", "")
        if href.startswith("http"):
            out.append({"title": a.get_text(" ", strip=True), "url": href})
    return out



import base64


def _bing_url(href):
    if "bing.com/ck/a" in href:
        u = parse_qs(urlparse(href).query).get("u", [""])[0]
        if u.startswith("a1"):
            u = u[2:]
            u += "=" * (-len(u) % 4)
            try:
                return base64.urlsafe_b64decode(u).decode()
            except Exception:
                return ""
    return href


def _bing(q):
    r = _get("https://www.bing.com/search", params={"q": q, "setlang": "en", "adlt": "strict"})
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for a in soup.select("li.b_algo h2 a"):
        href = _bing_url(a.get("href", ""))
        if href.startswith("http"):
            out.append({"title": a.get_text(" ", strip=True), "url": href})
    return out


def web_search(a):
    q = (a.get("query") or "").strip()
    if not q:
        return {"error": "query is required"}
    n = min(int(a.get("limit") or 10), 20)
    errors = []
    for name, fn in (("bing", _bing), ("duckduckgo", _ddg), ("mojeek", _mojeek)):
        try:
            res = fn(q)
        except Exception as e:
            errors.append(name + ": " + str(e))
            continue
        if not res:
            errors.append(name + ": no results (possibly blocked)")
            continue
        seen, uniq = set(), []
        for item in res:
            if item["url"] not in seen:
                seen.add(item["url"])
                uniq.append(item)
        return {"engine": name, "query": q, "results": uniq[:n]}
    return {"error": "All search engines failed", "details": errors}


SCHEMAS = [{"type": "function", "function": {
    "name": "web_search",
    "description": "Search the web and return result titles and URLs. "
                   "Use several different queries for broad topics.",
    "parameters": {"type": "object", "properties": {
        "query": {"type": "string"},
        "limit": {"type": "integer"}}, "required": ["query"]}}}]

TOOLS = {"web_search": web_search}


def _bing(q):
    r = _get("https://www.bing.com/search", params={"q": q, "setlang": "en", "adlt": "strict"})
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for li in soup.select("li.b_algo"):
        h2 = li.find("h2")
        if not h2:
            continue
        a = h2.find("a") or h2.find_parent("a")
        if not a:
            continue
        href = _bing_url(a.get("href", ""))
        if href.startswith("http"):
            out.append({"title": h2.get_text(" ", strip=True), "url": href})
    return out
