import re

_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "if", "then", "else", "for", "to", "of",
    "in", "on", "at", "by", "with", "from", "as", "is", "are", "was", "were", "be",
    "been", "being", "have", "has", "had", "do", "does", "did", "will", "would",
    "could", "should", "may", "might", "can", "this", "that", "these", "those",
    "it", "its", "they", "them", "their", "we", "our", "you", "your", "he", "she",
    "his", "her", "not", "no", "so", "just", "into", "out", "about", "more", "most",
}

def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", (text or "").strip())
    return [p.strip() for p in parts if len(p.strip()) >= 12]

def _tokenize(text: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[A-Za-z0-9_]+", text or "") if w.lower() not in _STOPWORDS and len(w) > 1]

def text_stats(text: str) -> dict:
    raw = text or ""
    words = re.findall(r"\S+", raw)
    lines = raw.splitlines() if raw else []
    sentences = _split_sentences(raw)
    word_count = len(words)
    read_minutes = round(max(0.1, word_count / 200.0), 1) if word_count else 0.0
    return {
        "characters": len(raw),
        "words": word_count,
        "lines": len(lines),
        "sentences": len(sentences),
        "estimated_read_minutes": read_minutes,
    }

def summarize_text(text: str, max_sentences: int = 3, max_bullets: int = 5) -> dict:
    raw = (text or "").strip()
    if not raw:
        return {"ok": False, "error": "Input text is empty."}
    stats = text_stats(raw)
    sentences = _split_sentences(raw)
    tokens = _tokenize(raw)
    freq: dict[str, int] = {}
    for tok in tokens:
        freq[tok] = freq.get(tok, 0) + 1

    scored = []
    for idx, sent in enumerate(sentences):
        stoks = _tokenize(sent)
        if not stoks:
            continue
        score = sum(freq.get(t, 0) for t in stoks) / (len(stoks) ** 0.5)
        if idx == 0:
            score *= 1.15
        scored.append((score, idx, sent))

    n_sent = max(1, min(int(max_sentences or 3), 10))
    top_sent = sorted(scored, key=lambda x: x[0], reverse=True)[:n_sent]
    top_sent_ordered = [s for _, _, s in sorted(top_sent, key=lambda x: x[1])]

    n_bul = max(1, min(int(max_bullets or 5), 10))
    bullets = [s[:180] for s in top_sent_ordered[:n_bul]]

    return {
        "ok": True,
        "summary": " ".join(top_sent_ordered) if top_sent_ordered else raw[:300],
        "key_points": bullets,
        "stats": stats,
    }

def _tool_analyze_text(args: dict) -> dict:
    action = (args.get("action") or "summarize").strip().lower()
    txt = args.get("text", "")
    if action == "stats":
        return {"ok": True, "stats": text_stats(txt)}
    return summarize_text(
        txt,
        max_sentences=int(args.get("max_sentences", 3)),
        max_bullets=int(args.get("max_bullets", 5)),
    )

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "analyze_text",
            "description": "Summarize text locally into key sentences and bullets, or compute word/line/reading-time stats.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["summarize", "stats"]},
                    "text": {"type": "string"},
                    "max_sentences": {"type": "integer"},
                    "max_bullets": {"type": "integer"},
                },
                "required": ["text"],
            },
        },
    }
]

TOOLS = {
    "analyze_text": _tool_analyze_text,
}
