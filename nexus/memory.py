"""Persistent SQLite memory and saved conversation history for NEXUS.

Stores non-sensitive preferences, long-term facts, project notes, decisions,
and session transcripts in ~/.nexus/memory.db so context survives restarts.
"""
import argparse
import json
import os
import re
import sqlite3
import time
import uuid

DB_DIR = os.path.expanduser("~/.nexus")
DB_PATH = os.path.join(DB_DIR, "memory.db")

CATEGORIES = ("preference", "fact", "project", "decision")

# Guard against accidentally persisting secrets/tokens into memory.
_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"(?i)\b(api[_-]?key|password|passwd|secret|token|bearer)\s*[:=]\s*\S+"),
)


class MemoryError(Exception):
    pass


def _looks_secret(text: str) -> bool:
    return any(p.search(text) for p in _SECRET_PATTERNS)


def connect(db_path: str = DB_PATH) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            topic TEXT NOT NULL DEFAULT 'general',
            content TEXT NOT NULL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
            category, topic, content,
            content='memories', content_rowid='id',
            tokenize='porter unicode61'
        );

        CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
            INSERT INTO memory_fts(rowid, category, topic, content)
            VALUES (new.id, new.category, new.topic, new.content);
        END;

        CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
            INSERT INTO memory_fts(memory_fts, rowid, category, topic, content)
            VALUES ('delete', old.id, old.category, old.topic, old.content);
        END;

        CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
            INSERT INTO memory_fts(memory_fts, rowid, category, topic, content)
            VALUES ('delete', old.id, old.category, old.topic, old.content);
            INSERT INTO memory_fts(rowid, category, topic, content)
            VALUES (new.id, new.category, new.topic, new.content);
        END;

        CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at REAL NOT NULL,
            FOREIGN KEY (session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
        );
        """
    )
    conn.commit()
    return conn


def remember(category: str, content: str, topic: str = "general", memory_id: int | None = None,
             db_path: str = DB_PATH) -> dict:
    cat = (category or "fact").strip().lower()
    if cat not in CATEGORIES:
        cat = "fact"
    top = (topic or "general").strip()[:80] or "general"
    txt = (content or "").strip()
    if not txt:
        raise MemoryError("Memory content cannot be empty.")
    if len(txt) > 2000:
        raise MemoryError("Memory content is too long (max 2000 chars).")
    if _looks_secret(txt):
        raise MemoryError("Refused: NEXUS does not store API keys, tokens, or passwords in memory.")

    now = time.time()
    conn = connect(db_path)
    try:
        if memory_id is not None:
            cur = conn.execute(
                "UPDATE memories SET category=?, topic=?, content=?, updated_at=? WHERE id=?",
                (cat, top, txt, now, int(memory_id)),
            )
            conn.commit()
            if cur.rowcount == 0:
                raise MemoryError(f"No memory found with id {memory_id}.")
            return {"updated": True, "id": int(memory_id), "category": cat, "topic": top, "content": txt}

        existing = conn.execute(
            "SELECT id FROM memories WHERE category=? AND lower(content)=lower(?)",
            (cat, txt),
        ).fetchone()
        if existing:
            mid = existing["id"]
            conn.execute(
                "UPDATE memories SET topic=?, updated_at=? WHERE id=?",
                (top, now, mid),
            )
            conn.commit()
            return {"saved": True, "deduplicated": True, "id": mid, "category": cat, "topic": top, "content": txt}

        cur = conn.execute(
            "INSERT INTO memories(category, topic, content, created_at, updated_at) VALUES(?,?,?,?,?)",
            (cat, top, txt, now, now),
        )
        conn.commit()
        return {"saved": True, "id": cur.lastrowid, "category": cat, "topic": top, "content": txt}
    finally:
        conn.close()


def recall(query: str = "", category: str | None = None, limit: int = 10,
           db_path: str = DB_PATH) -> dict:
    lim = max(1, min(int(limit or 10), 50))
    cat = (category or "").strip().lower()
    if cat and cat not in CATEGORIES:
        cat = ""
    q = (query or "").strip()

    conn = connect(db_path)
    try:
        if q:
            tokens = re.findall(r"[A-Za-z0-9_]+", q.lower())
            if tokens:
                fts_q = " OR ".join(f'"{t}"' for t in tokens[:10])
                sql = (
                    "SELECT m.id, m.category, m.topic, m.content, m.updated_at "
                    "FROM memory_fts f JOIN memories m ON m.id = f.rowid "
                    "WHERE memory_fts MATCH ?"
                )
                params: list = [fts_q]
                if cat:
                    sql += " AND m.category = ?"
                    params.append(cat)
                sql += " ORDER BY bm25(memory_fts), m.updated_at DESC LIMIT ?"
                params.append(lim)
                rows = conn.execute(sql, params).fetchall()
                if rows:
                    return {
                        "query": q,
                        "count": len(rows),
                        "memories": [dict(r) for r in rows],
                    }

        sql = "SELECT id, category, topic, content, updated_at FROM memories"
        params = []
        if cat:
            sql += " WHERE category = ?"
            params.append(cat)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(lim)
        rows = conn.execute(sql, params).fetchall()
        return {
            "query": q,
            "count": len(rows),
            "memories": [dict(r) for r in rows],
        }
    finally:
        conn.close()


def forget_memory(memory_id: int, db_path: str = DB_PATH) -> dict:
    mid = int(memory_id)
    conn = connect(db_path)
    try:
        cur = conn.execute("DELETE FROM memories WHERE id=?", (mid,))
        conn.commit()
        if cur.rowcount == 0:
            raise MemoryError(f"No memory found with id {mid}.")
        return {"deleted": True, "id": mid}
    finally:
        conn.close()


def start_session(title: str = "", session_id: str | None = None, db_path: str = DB_PATH) -> str:
    sid = (session_id or "").strip() or uuid.uuid4().hex[:12]
    now = time.time()
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT OR IGNORE INTO sessions(session_id, title, created_at, updated_at) VALUES(?,?,?,?)",
            (sid, (title or "")[:120], now, now),
        )
        conn.commit()
        return sid
    finally:
        conn.close()


def append_message(session_id: str, role: str, content: str, title: str = "",
                   db_path: str = DB_PATH) -> None:
    if not content:
        return
    sid = start_session(title=title, session_id=session_id, db_path=db_path)
    now = time.time()
    conn = connect(db_path)
    try:
        conn.execute(
            "INSERT INTO messages(session_id, role, content, created_at) VALUES(?,?,?,?)",
            (sid, role, content[:12000], now),
        )
        if title:
            conn.execute(
                "UPDATE sessions SET title = CASE WHEN title = '' THEN ? ELSE title END, updated_at = ? WHERE session_id = ?",
                (title[:120], now, sid),
            )
        else:
            conn.execute("UPDATE sessions SET updated_at = ? WHERE session_id = ?", (now, sid))
        conn.commit()
    finally:
        conn.close()


def load_messages(session_id: str, limit: int = 30, db_path: str = DB_PATH) -> list[dict]:
    lim = max(1, min(int(limit or 30), 200))
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
            (session_id, lim),
        ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]
    finally:
        conn.close()


def list_sessions(limit: int = 15, db_path: str = DB_PATH) -> list[dict]:
    lim = max(1, min(int(limit or 15), 100))
    conn = connect(db_path)
    try:
        rows = conn.execute(
            """
            SELECT s.session_id, s.title, s.updated_at, COUNT(m.id) AS message_count
            FROM sessions s LEFT JOIN messages m ON m.session_id = s.session_id
            GROUP BY s.session_id
            ORDER BY s.updated_at DESC
            LIMIT ?
            """,
            (lim,),
        ).fetchall()
        return [
            {
                "session_id": r["session_id"],
                "title": r["title"] or "(untitled)",
                "messages": r["message_count"],
                "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(r["updated_at"])),
            }
            for r in rows
        ]
    finally:
        conn.close()


def prompt_context(max_items: int = 12) -> str:
    """Compact summary injected into the system prompt so NEXUS remembers key facts."""
    data = recall(query="", limit=max_items)
    items = data.get("memories") or []
    if not items:
        return ""
    lines = ["Saved user memory (non-sensitive):"]
    for m in items:
        lines.append(f"- [#{m['id']} {m['category']}/{m['topic']}] {m['content']}")
    return "\n".join(lines)


def _tool_remember(a: dict) -> dict:
    try:
        return remember(
            category=a.get("category") or "fact",
            content=a.get("content") or "",
            topic=a.get("topic") or "general",
            memory_id=a.get("id"),
        )
    except (MemoryError, ValueError, TypeError) as e:
        return {"error": str(e)}


def _tool_recall(a: dict) -> dict:
    try:
        return recall(
            query=a.get("query") or "",
            category=a.get("category"),
            limit=a.get("limit") or 10,
        )
    except (MemoryError, ValueError, TypeError) as e:
        return {"error": str(e)}


def _tool_forget(a: dict) -> dict:
    if a.get("id") is None:
        return {"error": "id is required to delete a memory."}
    try:
        return forget_memory(int(a["id"]))
    except (MemoryError, ValueError, TypeError) as e:
        return {"error": str(e)}


def _schema(name: str, desc: str, props: dict, required: tuple = ()) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {"type": "object", "properties": props, "required": list(required)},
        },
    }


SCHEMAS = [
    _schema(
        "save_memory",
        "Save a useful non-sensitive preference, fact, project note, or decision across restarts (or update an existing one by id). Never stores secrets/API keys.",
        {
            "category": {"type": "string", "enum": list(CATEGORIES)},
            "topic": {"type": "string", "description": "Short topic label, e.g. project, workflow, tools"},
            "content": {"type": "string", "description": "Concise note to remember"},
            "id": {"type": "integer", "description": "Optional existing memory id to update"},
        },
        ("content",),
    ),
    _schema(
        "search_memory",
        "Search or list saved persistent memories across sessions.",
        {
            "query": {"type": "string", "description": "Keywords to search for; leave empty to list recent memories"},
            "category": {"type": "string", "enum": list(CATEGORIES)},
            "limit": {"type": "integer"},
        },
    ),
    _schema(
        "forget_memory",
        "Delete a saved memory by its numeric id.",
        {"id": {"type": "integer"}},
        ("id",),
    ),
]

TOOLS = {
    "save_memory": _tool_remember,
    "search_memory": _tool_recall,
    "forget_memory": _tool_forget,
}


def main() -> None:
    p = argparse.ArgumentParser(prog="nexus.memory")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add")
    p_add.add_argument("content")
    p_add.add_argument("--category", default="fact", choices=CATEGORIES)
    p_add.add_argument("--topic", default="general")

    p_s = sub.add_parser("search")
    p_s.add_argument("query", nargs="?", default="")
    p_s.add_argument("--category", default="")
    p_s.add_argument("--limit", type=int, default=15)

    p_d = sub.add_parser("forget")
    p_d.add_argument("id", type=int)

    p_sess = sub.add_parser("sessions")
    p_sess.add_argument("--limit", type=int, default=15)

    args = p.parse_args()
    if args.cmd == "add":
        print(json.dumps(remember(args.category, args.content, args.topic), indent=2))
    elif args.cmd == "search":
        print(json.dumps(recall(args.query, args.category or None, args.limit), indent=2))
    elif args.cmd == "forget":
        print(json.dumps(forget_memory(args.id), indent=2))
    elif args.cmd == "sessions":
        print(json.dumps(list_sessions(args.limit), indent=2))


if __name__ == "__main__":
    main()
