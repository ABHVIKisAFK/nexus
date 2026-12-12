"""Session inspection and resume helpers for NEXUS SQLite history."""
import argparse
import json
from nexus import memory


def inspect_session(session_id: str, limit: int = 25) -> dict:
    sid = (session_id or "").strip()
    if not sid:
        return {"error": "session_id is required."}
    msgs = memory.load_messages(sid, limit=limit)
    if not msgs:
        return {"session_id": sid, "count": 0, "messages": [], "note": "No messages found or unknown session_id."}
    return {"session_id": sid, "count": len(msgs), "messages": msgs}


SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "manage_sessions",
            "description": "List recent saved NEXUS chat sessions or inspect messages from a specific session_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "inspect"]},
                    "session_id": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    }
]

TOOLS = {
    "manage_sessions": lambda a: (
        inspect_session(a.get("session_id") or "", int(a.get("limit") or 25))
        if (a.get("action") or "list") == "inspect"
        else {"sessions": memory.list_sessions(int(a.get("limit") or 15))}
    )
}


def main() -> None:
    p = argparse.ArgumentParser(prog="nexus.sessions")
    sub = p.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list"); ls.add_argument("--limit", type=int, default=15)
    ins = sub.add_parser("inspect"); ins.add_argument("session_id"); ins.add_argument("--limit", type=int, default=25)
    a = p.parse_args()
    if a.cmd == "list":
        print(json.dumps(memory.list_sessions(a.limit), indent=2))
    else:
        print(json.dumps(inspect_session(a.session_id, a.limit), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
