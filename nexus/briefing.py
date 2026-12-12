from datetime import datetime, timezone

def get_briefing(note_limit: int = 5) -> dict:
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    tier = "unknown"
    open_notes = []
    git_branch = ""
    git_clean = None
    tool_count = 0

    try:
        from nexus import device_caps
        tier = device_caps.detect_capabilities().get("tier", "unknown")
    except Exception:
        pass

    try:
        from nexus import notes
        open_notes = notes.list_notes(open_only=True, limit=max(1, min(int(note_limit or 5), 20)))
    except Exception:
        open_notes = []

    try:
        from nexus import gitops
        st = gitops.git_status()
        if st.get("ok"):
            lines = [ln for ln in (st.get("stdout") or "").splitlines() if ln.strip()]
            if lines and lines[0].startswith("##"):
                git_branch = lines[0][2:].strip()
                git_clean = len(lines) == 1
            else:
                git_clean = len(lines) == 0
    except Exception:
        pass

    try:
        from nexus import tools
        tool_count = len(getattr(tools, "TOOLS", {}))
    except Exception:
        pass

    return {
        "ok": True,
        "generated_at": now_str,
        "device_tier": tier,
        "tool_count": tool_count,
        "git_branch": git_branch,
        "git_clean": git_clean,
        "open_notes_count": len(open_notes),
        "open_notes": [
            {"id": n.get("id"), "title": n.get("title"), "tag": n.get("tag")}
            for n in open_notes
        ],
    }

def _tool_get_briefing(args: dict) -> dict:
    return get_briefing(note_limit=int(args.get("note_limit", 5)))

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "get_briefing",
            "description": "Return a combined NEXUS snapshot of device capability tier, registered tool count, git working state, and open notes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "note_limit": {"type": "integer"},
                },
                "required": [],
            },
        },
    }
]

TOOLS = {
    "get_briefing": _tool_get_briefing,
}
