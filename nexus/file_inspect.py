from pathlib import Path

def inspect_file(file_path: str, max_chars: int = 2000) -> dict:
    raw_path = (file_path or "").strip()
    if not raw_path:
        return {"ok": False, "error": "File path is required."}
    p = Path(raw_path).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    if not p.exists():
        return {"ok": False, "error": f"File does not exist: {p}"}
    if not p.is_file():
        return {"ok": False, "error": f"Path is not a regular file: {p}"}

    cap = max(100, min(int(max_chars or 2000), 10000))
    size_bytes = p.stat().st_size
    try:
        content = p.read_text(encoding="utf-8", errors="replace")
        line_count = len(content.splitlines())
        return {
            "ok": True,
            "path": str(p),
            "bytes": size_bytes,
            "lines": line_count,
            "preview": content[:cap],
            "truncated": len(content) > cap,
        }
    except Exception as exc:
        return {"ok": False, "path": str(p), "error": str(exc)[:300]}

def _tool_inspect_file(args: dict) -> dict:
    return inspect_file(
        file_path=args.get("path", args.get("file_path", "")),
        max_chars=int(args.get("max_chars", 2000)),
    )

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "inspect_file",
            "description": "Safely inspect a file's size, line count, and bounded text preview without modifying it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "max_chars": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
    }
]

TOOLS = {
    "inspect_file": _tool_inspect_file,
}
