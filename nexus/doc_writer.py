import json
from datetime import datetime, timezone
from pathlib import Path

BASE_OUT = Path.home() / ".nexus" / "reports"

def _safe_target(out_path: str | None, fmt: str) -> Path:
    fmt = (fmt or "md").strip().lower()
    ext_map = {"md": ".md", "markdown": ".md", "json": ".json", "txt": ".txt", "text": ".txt"}
    ext = ext_map.get(fmt, ".md")
    if out_path and out_path.strip():
        p = Path(out_path.strip()).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        if p.suffix == "":
            p = p.with_suffix(ext)
        return p
    BASE_OUT.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return BASE_OUT / f"report_{ts}{ext}"

def write_report(
    title: str,
    sections: list[dict] | None = None,
    summary: str = "",
    fmt: str = "md",
    out_path: str | None = None,
    overwrite: bool = False,
) -> dict:
    title = (title or "NEXUS Report").strip()
    fmt_norm = (fmt or "md").strip().lower()
    target = _safe_target(out_path, fmt_norm)
    if target.exists() and not overwrite:
        return {
            "ok": False,
            "requires_confirmation": True,
            "error": f"File already exists: {target}. Pass overwrite=True to replace it.",
        }
    secs = sections if isinstance(sections, list) else []
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    if fmt_norm in ("json",):
        payload = {
            "title": title,
            "generated_at": now_iso,
            "summary": summary or "",
            "sections": secs,
        }
        content = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    elif fmt_norm in ("txt", "text"):
        lines = [title, "=" * len(title), f"Generated: {now_iso}", ""]
        if summary:
            lines.extend(["Summary:", summary.strip(), ""])
        for s in secs:
            stitle = str(s.get("heading") or s.get("title") or "Section").strip()
            sbody = str(s.get("body") or s.get("content") or "").strip()
            lines.extend([stitle, "-" * len(stitle), sbody, ""])
        content = "\n".join(lines).strip() + "\n"
    else:
        lines = [f"# {title}", "", f"*Generated: {now_iso}*", ""]
        if summary:
            lines.extend(["## Summary", "", summary.strip(), ""])
        for s in secs:
            stitle = str(s.get("heading") or s.get("title") or "Section").strip()
            sbody = str(s.get("body") or s.get("content") or "").strip()
            lines.extend([f"## {stitle}", "", sbody, ""])
        content = "\n".join(lines).strip() + "\n"

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return {
        "ok": True,
        "path": str(target),
        "bytes": len(content.encode("utf-8")),
        "format": fmt_norm,
    }

def _tool_write_report(args: dict) -> dict:
    return write_report(
        title=args.get("title", "NEXUS Report"),
        sections=args.get("sections"),
        summary=args.get("summary", ""),
        fmt=args.get("format", "md"),
        out_path=args.get("out_path"),
        overwrite=bool(args.get("overwrite", False)),
    )

SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "write_report",
            "description": "Create structured Markdown, JSON, or text reports and documents safely on disk.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "sections": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "heading": {"type": "string"},
                                "body": {"type": "string"},
                            },
                        },
                    },
                    "format": {"type": "string", "enum": ["md", "json", "txt"]},
                    "out_path": {"type": "string"},
                    "overwrite": {"type": "boolean"},
                },
                "required": ["title"],
            },
        },
    }
]

TOOLS = {
    "write_report": _tool_write_report,
}
