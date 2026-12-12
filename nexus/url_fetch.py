import re
import urllib.parse
import urllib.request

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

def _html_to_text(raw: str) -> str:
    cleaned = re.sub(r"(?is)<(script|style|noscript).*?>.*?</\1>", " ", raw or "")
    cleaned = _TAG_RE.sub(" ", cleaned)
    cleaned = _WS_RE.sub(" ", cleaned).strip()
    return cleaned

def fetch_url_text(url: str, max_chars: int = 4000, timeout: int = 12) -> dict:
    u = (url or "").strip()
    parsed = urllib.parse.urlparse(u)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"ok": False, "error": "Only valid http/https URLs are supported."}
    cap_chars = max(200, min(int(max_chars or 4000), 20000))
    req = urllib.request.Request(
        u,
        headers={"User-Agent": "Mozilla/5.0 (NEXUS-Termux)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=max(3, min(int(timeout or 12), 30))) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            raw_bytes = resp.read(cap_chars * 4)
        text = raw_bytes.decode("utf-8", errors="replace")
        if "html" in ctype or "<html" in text.lower() or "<body" in text.lower():
            text = _html_to_text(text)
        else:
            text = _WS_RE.sub(" ", text).strip()
        return {
            "ok": True,
            "url": u,
            "content_type": ctype,
            "text": text[:cap_chars],
            "truncated": len(text) > cap_chars,
        }
    except Exception as exc:
        return {"ok": False, "url": u, "error": str(exc)[:300]}

def _tool_fetch_url_text(args: dict) -> dict:
    return fetch_url_text(
        url=args.get("url", ""),
        max_chars=int(args.get("max_chars", 4000)),
        timeout=int(args.get("timeout", 12)),
    )

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "fetch_url_text",
            "description": "Safely fetch and extract readable text from an http/https URL with timeout and length caps.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "max_chars": {"type": "integer"},
                    "timeout": {"type": "integer"},
                },
                "required": ["url"],
            },
        },
    }
]

TOOLS = {
    "fetch_url_text": _tool_fetch_url_text,
}
