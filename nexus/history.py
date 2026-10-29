import json
import os
import re
import sqlite3
import time

from nexus import discover

DB = os.path.expanduser("~/.nexus/history.db")
TTL = 7 * 86400


def _db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    c = sqlite3.connect(DB)
    c.execute("CREATE TABLE IF NOT EXISTS searches (key TEXT PRIMARY KEY, "
              "query TEXT, urls TEXT, ts REAL)")
    c.execute("CREATE TABLE IF NOT EXISTS crawls (id INTEGER PRIMARY KEY "
              "AUTOINCREMENT, key TEXT, query TEXT, folder TEXT, "
              "pdfs INTEGER, stopped TEXT, ts REAL)")
    return c


def _key(text):
    return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _when(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


if not getattr(discover, "_history_hooked", False):
    _orig_ask = discover._ask

    def _cached_ask(query):
        k = _key(query)
        try:
            c = _db()
            try:
                row = c.execute("SELECT urls, ts FROM searches WHERE key=?",
                                (k,)).fetchone()
            finally:
                c.close()
            if row and time.time() - row[1] < TTL:
                return json.loads(row[0]), None
        except Exception:
            pass
        urls, err = _orig_ask(query)
        if urls and not err:
            try:
                c = _db()
                try:
                    c.execute("INSERT OR REPLACE INTO searches VALUES "
                              "(?,?,?,?)",
                              (k, query, json.dumps(urls), time.time()))
                    c.commit()
                finally:
                    c.close()
            except Exception:
                pass
        return urls, err

    discover._ask = _cached_ask
    discover._history_hooked = True


def _last_crawl(k):
    try:
        c = _db()
        try:
            row = c.execute("SELECT folder, ts FROM crawls WHERE key=? AND "
                            "pdfs>0 ORDER BY ts DESC LIMIT 1",
                            (k,)).fetchone()
        finally:
            c.close()
    except Exception:
        return None
    if not row or time.time() - row[1] > TTL or not os.path.isdir(row[0]):
        return None
    n = sum(1 for f in os.listdir(row[0]) if f.lower().endswith(".pdf"))
    if n == 0:
        return None
    return {"folder": row[0], "files_in_folder": n, "when": _when(row[1])}


if not getattr(discover, "_history_find", False):
    _inner_find = discover.find_pdfs

    def find_pdfs(a):
        a = dict(a)
        refresh = bool(a.pop("refresh", False))
        k = _key((a.get("query") or "") + " "
                 + " ".join(sorted(a.get("seeds") or [])))
        if not refresh:
            prev = _last_crawl(k)
            if prev:
                return {"reused": True, "folder": prev["folder"],
                        "files_in_folder": prev["files_in_folder"],
                        "downloaded_on": prev["when"],
                        "note": "Already downloaded on this date. Nothing "
                                "new was fetched. Ask to refresh to "
                                "download again."}
        r = _inner_find(a)
        try:
            if r.get("folder") and r.get("pdfs_found") is not None:
                c = _db()
                try:
                    c.execute("INSERT INTO crawls (key, query, folder, pdfs, "
                              "stopped, ts) VALUES (?,?,?,?,?,?)",
                              (k, a.get("query", ""), r["folder"],
                               int(r["pdfs_found"]),
                               r.get("stopped_because", ""), time.time()))
                    c.commit()
                finally:
                    c.close()
        except Exception:
            pass
        return r

    discover.TOOLS["find_pdfs"] = find_pdfs
    discover._history_find = True


def research_history(a):
    n = min(int(a.get("limit") or 10), 30)
    try:
        c = _db()
        try:
            s = c.execute("SELECT query, ts, urls FROM searches ORDER BY ts "
                          "DESC LIMIT ?", (n,)).fetchall()
            d = c.execute("SELECT query, folder, pdfs, stopped, ts FROM "
                          "crawls ORDER BY ts DESC LIMIT ?", (n,)).fetchall()
        finally:
            c.close()
    except Exception as e:
        return {"error": str(e)[:100]}
    return {"searches": [{"query": q, "when": _when(t),
                          "sites_found": len(json.loads(u))}
                         for q, t, u in s],
            "downloads": [{"query": q, "folder": os.path.basename(f),
                           "pdfs": p, "when": _when(t)}
                          for q, f, p, st, t in d],
            "note": "Kept on this phone only. Entries older than 7 days "
                    "are no longer reused."}


try:
    from nexus import crawler
    crawler.SCHEMAS[0]["function"]["parameters"]["properties"]["refresh"] = {
        "type": "boolean",
        "description": "True to download again even if already done."}
except Exception:
    pass

SCHEMAS = [{"type": "function", "function": {
    "name": "research_history",
    "description": "List recent searches and downloads NEXUS has done.",
    "parameters": {"type": "object", "properties": {
        "limit": {"type": "integer"}}}}}]

TOOLS = {"research_history": research_history}
