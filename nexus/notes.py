import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path.home() / ".nexus" / "memory.db"

def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("""
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            tag TEXT DEFAULT 'general',
            done INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)
    con.commit()
    return con

def add_note(title: str, body: str, tag: str = "general") -> dict:
    title = (title or "").strip()
    body = (body or "").strip()
    if not title and not body:
        return {"ok": False, "error": "Note title or body is required."}
    if not title:
        title = body[:48]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    con = _conn()
    cur = con.execute(
        "INSERT INTO notes (title, body, tag, done, created_at) VALUES (?, ?, ?, 0, ?)",
        (title, body, (tag or "general").strip(), now),
    )
    con.commit()
    nid = cur.lastrowid
    con.close()
    return {"ok": True, "id": nid, "title": title, "tag": tag or "general"}

def list_notes(
    tag: str | None = None,
    include_done: bool = True,
    open_only: bool = False,
    query: str | None = None,
    limit: int = 20,
) -> list:
    con = _conn()
    q = "SELECT id, title, body, tag, done, created_at FROM notes WHERE 1=1"
    params = []
    if tag:
        q += " AND LOWER(tag) = LOWER(?)"
        params.append(tag.strip())
    if open_only or not include_done:
        q += " AND done = 0"
    if query and query.strip():
        like = f"%{query.strip().lower()}%"
        q += " AND (LOWER(title) LIKE ? OR LOWER(body) LIKE ? OR LOWER(tag) LIKE ?)"
        params.extend([like, like, like])
    q += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(int(limit or 20), 100)))
    rows = [dict(r) for r in con.execute(q, params).fetchall()]
    con.close()
    return rows

def toggle_note_done(note_id: int, done: bool = True) -> dict:
    con = _conn()
    cur = con.execute("UPDATE notes SET done = ? WHERE id = ?", (1 if done else 0, int(note_id)))
    con.commit()
    changed = cur.rowcount
    con.close()
    return {"ok": changed > 0, "id": int(note_id), "done": bool(done)}

def manage_notes(args: dict) -> dict:
    action = (args.get("action") or "list").strip().lower()
    if action == "add":
        return add_note(args.get("title", ""), args.get("body", ""), args.get("tag", "general"))
    if action == "done":
        return toggle_note_done(args.get("id", 0), bool(args.get("done", True)))
    if action == "search":
        return {
            "ok": True,
            "notes": list_notes(
                tag=args.get("tag"),
                include_done=bool(args.get("include_done", True)),
                open_only=bool(args.get("open_only", False)),
                query=args.get("query", ""),
                limit=int(args.get("limit", 20)),
            ),
        }
    return {
        "ok": True,
        "notes": list_notes(
            tag=args.get("tag"),
            include_done=bool(args.get("include_done", True)),
            open_only=bool(args.get("open_only", False)),
            query=args.get("query"),
            limit=int(args.get("limit", 20)),
        ),
    }

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "manage_notes",
            "description": "Create, list, search, or mark done personal notes, tasks, and reminders in NEXUS SQLite storage.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["add", "list", "search", "done"]},
                    "id": {"type": "integer"},
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                    "tag": {"type": "string"},
                    "query": {"type": "string"},
                    "done": {"type": "boolean"},
                    "include_done": {"type": "boolean"},
                    "open_only": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    }
]

TOOLS = {
    "manage_notes": manage_notes,
}
