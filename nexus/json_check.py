import json
from pathlib import Path

def check_json(raw_json: str | None = None, file_path: str | None = None, indent: int = 2) -> dict:
    ind = max(0, min(int(indent if indent is not None else 2), 8))
    if file_path and str(file_path).strip():
        p = Path(str(file_path).strip()).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        if not p.exists() or not p.is_file():
            return {"ok": False, "error": f"JSON file not found: {p}"}
        text = p.read_text(encoding="utf-8", errors="replace")
        source = str(p)
    else:
        text = raw_json if isinstance(raw_json, str) else ""
        source = "<string>"

    if not text.strip():
        return {"ok": False, "source": source, "error": "Empty JSON input."}

    try:
        parsed = json.loads(text)
        pretty = json.dumps(parsed, indent=ind, ensure_ascii=False)
        kind = type(parsed).__name__
        size_info = len(parsed) if isinstance(parsed, (dict, list)) else None
        return {
            "ok": True,
            "source": source,
            "type": kind,
            "size": size_info,
            "pretty": pretty[:6000],
            "truncated": len(pretty) > 6000,
        }
    except Exception as exc:
        return {"ok": False, "source": source, "error": str(exc)[:300]}

def _tool_check_json(args: dict) -> dict:
    return check_json(
        raw_json=args.get("json_str", args.get("raw_json")),
        file_path=args.get("file_path", args.get("path")),
        indent=int(args.get("indent", 2)),
    )

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "check_json",
            "description": "Validate and pretty-print a JSON string or JSON file safely.",
            "parameters": {
                "type": "object",
                "properties": {
                    "json_str": {"type": "string"},
                    "file_path": {"type": "string"},
                    "indent": {"type": "integer"},
                },
                "required": [],
            },
        },
    }
]

TOOLS = {
    "check_json": _tool_check_json,
}
