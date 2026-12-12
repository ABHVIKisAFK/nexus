"""Multi-step task planner and execution tracker for NEXUS."""
import argparse
import json
import time
import uuid
from nexus import memory


def _ensure_tables(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS plans (
            plan_id TEXT PRIMARY KEY,
            goal TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS plan_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id TEXT NOT NULL,
            step_order INTEGER NOT NULL,
            title TEXT NOT NULL,
            tool_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            result_summary TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL,
            FOREIGN KEY (plan_id) REFERENCES plans(plan_id) ON DELETE CASCADE
        );
        """
    )
    conn.commit()


def create_plan(goal: str, steps: list[dict] | list[str]) -> dict:
    g = (goal or "").strip()
    if not g:
        return {"error": "goal is required."}
    if not isinstance(steps, list) or not steps:
        return {"error": "steps must be a non-empty list."}

    pid = uuid.uuid4().hex[:10]
    now = time.time()
    normalized = []
    for idx, s in enumerate(steps[:25], 1):
        if isinstance(s, dict):
            title = str(s.get("title") or s.get("step") or f"Step {idx}").strip()
            tool = str(s.get("tool") or s.get("tool_name") or "").strip()
        else:
            title, tool = str(s).strip(), ""
        if title:
            normalized.append((idx, title, tool))

    if not normalized:
        return {"error": "No valid step titles provided."}

    conn = memory.connect()
    try:
        _ensure_tables(conn)
        conn.execute("INSERT INTO plans(plan_id, goal, status, created_at, updated_at) VALUES(?,?,?,?,?)", (pid, g, "active", now, now))
        for idx, title, tool in normalized:
            conn.execute(
                "INSERT INTO plan_steps(plan_id, step_order, title, tool_name, status, updated_at) VALUES(?,?,?,?, 'pending', ?)",
                (pid, idx, title[:240], tool[:80], now),
            )
        conn.commit()
    finally:
        conn.close()
    return get_plan(pid)


def update_step(plan_id: str, step_order: int, status: str, result_summary: str = "") -> dict:
    st = (status or "").strip().lower()
    if st not in ("pending", "in_progress", "completed", "failed", "skipped"):
        return {"error": "Invalid status. Use pending, in_progress, completed, failed, or skipped."}
    now = time.time()
    conn = memory.connect()
    try:
        _ensure_tables(conn)
        cur = conn.execute(
            "UPDATE plan_steps SET status=?, result_summary=?, updated_at=? WHERE plan_id=? AND step_order=?",
            (st, (result_summary or "")[:600], now, (plan_id or "").strip(), int(step_order)),
        )
        if cur.rowcount == 0:
            return {"error": f"Step {step_order} not found in plan '{plan_id}'."}
        rows = conn.execute("SELECT status FROM plan_steps WHERE plan_id=?", ((plan_id or "").strip(),)).fetchall()
        statuses = {r["status"] for r in rows}
        if "failed" in statuses:
            p_status = "blocked_or_failed"
        elif statuses == {"completed"} or statuses <= {"completed", "skipped"}:
            p_status = "completed"
        else:
            p_status = "active"
        conn.execute("UPDATE plans SET status=?, updated_at=? WHERE plan_id=?", (p_status, now, (plan_id or "").strip()))
        conn.commit()
    finally:
        conn.close()
    return get_plan(plan_id)


def get_plan(plan_id: str) -> dict:
    pid = (plan_id or "").strip()
    conn = memory.connect()
    try:
        _ensure_tables(conn)
        p = conn.execute("SELECT plan_id, goal, status, updated_at FROM plans WHERE plan_id=?", (pid,)).fetchone()
        if not p:
            return {"error": f"Plan '{pid}' not found."}
        steps = conn.execute(
            "SELECT step_order, title, tool_name, status, result_summary FROM plan_steps WHERE plan_id=? ORDER BY step_order ASC",
            (pid,),
        ).fetchall()
        return {
            "plan_id": p["plan_id"],
            "goal": p["goal"],
            "status": p["status"],
            "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(p["updated_at"])),
            "steps": [dict(r) for r in steps],
        }
    finally:
        conn.close()


def list_plans(limit: int = 10) -> dict:
    conn = memory.connect()
    try:
        _ensure_tables(conn)
        rows = conn.execute(
            "SELECT plan_id, goal, status, updated_at FROM plans ORDER BY updated_at DESC LIMIT ?",
            (max(1, min(int(limit or 10), 50)),),
        ).fetchall()
        return {
            "plans": [
                {
                    "plan_id": r["plan_id"],
                    "goal": r["goal"],
                    "status": r["status"],
                    "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(r["updated_at"])),
                }
                for r in rows
            ]
        }
    finally:
        conn.close()


SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "manage_plan",
            "description": "Create a multi-step execution plan, update a step's verified status (completed, failed, in_progress, skipped), inspect a plan, or list recent plans.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["create", "update_step", "get", "list"]},
                    "goal": {"type": "string"},
                    "steps": {"type": "array", "items": {"type": "string"}},
                    "plan_id": {"type": "string"},
                    "step_order": {"type": "integer"},
                    "status": {"type": "string", "enum": ["pending", "in_progress", "completed", "failed", "skipped"]},
                    "result_summary": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    }
]


def _tool_plan(a: dict) -> dict:
    act = (a.get("action") or "list").strip()
    if act == "create":
        return create_plan(a.get("goal") or "", a.get("steps") or [])
    if act == "update_step":
        return update_step(a.get("plan_id") or "", a.get("step_order") or 1, a.get("status") or "completed", a.get("result_summary") or "")
    if act == "get":
        return get_plan(a.get("plan_id") or "")
    return list_plans(a.get("limit") or 10)


TOOLS = {"manage_plan": _tool_plan}


def main() -> None:
    p = argparse.ArgumentParser(prog="nexus.planner")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create"); c.add_argument("goal"); c.add_argument("steps", nargs="+")
    u = sub.add_parser("update"); u.add_argument("plan_id"); u.add_argument("step", type=int); u.add_argument("status"); u.add_argument("--note", default="")
    g = sub.add_parser("get"); g.add_argument("plan_id")
    sub.add_parser("list")
    a = p.parse_args()
    if a.cmd == "create":
        print(json.dumps(create_plan(a.goal, a.steps), indent=2))
    elif a.cmd == "update":
        print(json.dumps(update_step(a.plan_id, a.step, a.status, a.note), indent=2))
    elif a.cmd == "get":
        print(json.dumps(get_plan(a.plan_id), indent=2))
    else:
        print(json.dumps(list_plans(), indent=2))


if __name__ == "__main__":
    main()
