"""Saved automation routines and execution logs for NEXUS."""
import argparse
import json
import time
from nexus import memory, shell


def _ensure_tables(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS routines (
            name TEXT PRIMARY KEY,
            description TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'shell',
            action_payload TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            run_count INTEGER NOT NULL DEFAULT 0,
            last_status TEXT NOT NULL DEFAULT 'never_run',
            last_run_at REAL
        );
        CREATE TABLE IF NOT EXISTS routine_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            routine_name TEXT NOT NULL,
            status TEXT NOT NULL,
            output_summary TEXT NOT NULL DEFAULT '',
            ran_at REAL NOT NULL
        );
        """
    )
    conn.commit()


def save_routine(name: str, kind: str, payload: str, description: str = "") -> dict:
    rname = (name or "").strip().lower().replace(" ", "_")[:60]
    rkind = (kind or "shell").strip().lower()
    act = (payload or "").strip()
    if not rname:
        return {"error": "name is required."}
    if rkind not in ("shell", "python"):
        return {"error": "kind must be 'shell' or 'python'."}
    if not act:
        return {"error": "payload is required (shell command or python code)."}

    now = time.time()
    conn = memory.connect()
    try:
        _ensure_tables(conn)
        conn.execute(
            """
            INSERT INTO routines(name, description, kind, action_payload, enabled, last_run_at)
            VALUES(?,?,?,?,1,?)
            ON CONFLICT(name) DO UPDATE SET
                description=excluded.description,
                kind=excluded.kind,
                action_payload=excluded.action_payload,
                enabled=1
            """,
            (rname, (description or "")[:200], rkind, act[:4000], now),
        )
        conn.commit()
    finally:
        conn.close()
    return {"saved": True, "name": rname, "kind": rkind}


def run_routine(name: str, timeout: int = 30) -> dict:
    rname = (name or "").strip().lower().replace(" ", "_")
    if not rname:
        return {"error": "name is required."}
    conn = memory.connect()
    try:
        _ensure_tables(conn)
        row = conn.execute("SELECT name, kind, action_payload, enabled FROM routines WHERE name=?", (rname,)).fetchone()
    finally:
        conn.close()

    if not row:
        return {"error": f"Routine '{rname}' not found."}
    if not row["enabled"]:
        return {"error": f"Routine '{rname}' is disabled."}

    if row["kind"] == "python":
        res = shell.run_python(code=row["action_payload"], timeout=timeout)
    else:
        res = shell.run_shell(command=row["action_payload"], timeout=timeout)

    ok = bool(res.get("success"))
    status = "ok" if ok else ("cancelled" if res.get("cancelled") else "failed")
    summary = ((res.get("stdout") or "") + "\n" + (res.get("stderr") or "") + (res.get("error") or "") + (res.get("cancelled") or "")).strip()[:500]
    now = time.time()

    conn = memory.connect()
    try:
        _ensure_tables(conn)
        conn.execute(
            "UPDATE routines SET run_count = run_count + 1, last_status=?, last_run_at=? WHERE name=?",
            (status, now, rname),
        )
        conn.execute(
            "INSERT INTO routine_runs(routine_name, status, output_summary, ran_at) VALUES(?,?,?,?)",
            (rname, status, summary, now),
        )
        conn.commit()
    finally:
        conn.close()

    return {"routine": rname, "status": status, "success": ok, "summary": summary, "detail": res}


def list_routines() -> dict:
    conn = memory.connect()
    try:
        _ensure_tables(conn)
        rows = conn.execute(
            "SELECT name, description, kind, enabled, run_count, last_status, last_run_at FROM routines ORDER BY name ASC"
        ).fetchall()
        runs = conn.execute(
            "SELECT routine_name, status, output_summary, ran_at FROM routine_runs ORDER BY id DESC LIMIT 10"
        ).fetchall()
        return {
            "routines": [
                {
                    "name": r["name"],
                    "description": r["description"],
                    "kind": r["kind"],
                    "enabled": bool(r["enabled"]),
                    "run_count": r["run_count"],
                    "last_status": r["last_status"],
                    "last_run": time.strftime("%Y-%m-%d %H:%M", time.localtime(r["last_run_at"])) if r["last_run_at"] else None,
                }
                for r in rows
            ],
            "recent_runs": [
                {
                    "routine": x["routine_name"],
                    "status": x["status"],
                    "summary": x["output_summary"],
                    "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(x["ran_at"])),
                }
                for x in runs
            ],
        }
    finally:
        conn.close()


def _tool_routine(a: dict) -> dict:
    act = (a.get("action") or "list").strip().lower()
    if act == "save":
        return save_routine(a.get("name") or "", a.get("kind") or "shell", a.get("payload") or "", a.get("description") or "")
    if act == "run":
        return run_routine(a.get("name") or "", timeout=int(a.get("timeout") or 30))
    return list_routines()


SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "manage_routine",
            "description": "Save, list, or run a named shell or Python automation routine and record execution logs in SQLite.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["save", "run", "list"]},
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "kind": {"type": "string", "enum": ["shell", "python"]},
                    "payload": {"type": "string"},
                    "timeout": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    }
]

TOOLS = {"manage_routine": _tool_routine}


def main() -> None:
    p = argparse.ArgumentParser(prog="nexus.automations")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("save"); s.add_argument("name"); s.add_argument("kind", choices=["shell", "python"]); s.add_argument("payload"); s.add_argument("--desc", default="")
    r = sub.add_parser("run"); r.add_argument("name"); r.add_argument("--timeout", type=int, default=30)
    sub.add_parser("list")
    a = p.parse_args()
    if a.cmd == "save":
        print(json.dumps(save_routine(a.name, a.kind, a.payload, a.desc), indent=2))
    elif a.cmd == "run":
        print(json.dumps(run_routine(a.name, a.timeout), indent=2))
    else:
        print(json.dumps(list_routines(), indent=2))


if __name__ == "__main__":
    main()
