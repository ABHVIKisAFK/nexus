import json
import os
import time

from nexus import doctext, indexer, research, crawler, verify, discover, phone, sources, history, reader, ocr, vision, fileops, filetools, webfiles, memory, shell, doctor, termux_api, planner, web_reader, automations, voice, sessions

KINDS = ["video", "audio", "image", "document", "other"]
fmt_size = indexer.fmt_size


def _filters(a):
    where, args = [], []
    for w in a.get("words") or []:
        where.append("name LIKE ?")
        args.append(f"%{w}%")
    kind = a.get("kind")
    if kind:
        if kind not in KINDS:
            raise ValueError("kind must be one of " + ", ".join(KINDS))
        where.append("kind=?")
        args.append(kind)
    days = a.get("modified_within_days")
    if days is not None:
        where.append("mtime>=?")
        args.append(time.time() - float(days) * 86400)
    return " AND ".join(where), tuple(args)


def _count(where, args):
    sql = "SELECT COUNT(*), COALESCE(SUM(size),0) FROM files"
    if where:
        sql += " WHERE " + where
    return indexer.connect().execute(sql, args).fetchone()


def _present(rows, total):
    paths, out = [], []
    for i, (path, kind, size, mtime, dur) in enumerate(rows, 1):
        paths.append(path)
        item = {
            "number": i,
            "name": os.path.basename(path),
            "kind": kind,
            "size": fmt_size(size),
            "date": time.strftime("%Y-%m-%d", time.localtime(mtime)),
        }
        if dur is not None:
            item["duration"] = indexer.fmt_dur(dur)
        out.append(item)
    with open(indexer.LAST, "w") as f:
        json.dump(paths, f)
    res = {"total_matches": total, "shown": len(out), "results": out}
    if total > len(out):
        res["note"] = f"Only the first {len(out)} of {total} are shown."
    return res


def _limit(a, default=10):
    return max(1, min(int(a.get("limit", default)), 20))


def search_files(a):
    where, args = _filters(a)
    total = _count(where, args)[0]
    rows = indexer.query(where, args, limit=_limit(a))
    return _present(rows, total)


def count_files(a):
    where, args = _filters(a)
    n, size = _count(where, args)
    return {"count": n, "total_size": fmt_size(size)}


def find_videos_by_duration(a):
    lo = float(a.get("min_minutes", 0)) * 60
    hi = float(a.get("max_minutes", 100000)) * 60
    where = "kind='video' AND duration BETWEEN ? AND ?"
    total = _count(where, (lo, hi))[0]
    rows = indexer.query(where, (lo, hi), order="duration", limit=20)
    return _present(rows, total)


def largest_files(a):
    kind = a.get("kind", "video")
    if kind not in KINDS:
        raise ValueError("kind must be one of " + ", ".join(KINDS))
    total = _count("kind=?", (kind,))[0]
    rows = indexer.query("kind=?", (kind,), order="size DESC",
                         limit=_limit(a))
    return _present(rows, total)


def open_file(a):
    n = int(a["number"])
    try:
        paths = json.load(open(indexer.LAST))
    except Exception:
        return {"ok": False, "error": "No results to open. Search first."}
    if not 1 <= n <= len(paths):
        return {"ok": False, "error": f"Result {n} does not exist. The "
                f"latest search had {len(paths)} results."}
    path = paths[n - 1]
    res = indexer.open_path(path)
    if not res["ok"]:
        res["file"] = os.path.basename(path)
        res["folder"] = os.path.dirname(path).replace(
            "/data/data/com.termux/files/home/storage", "internal storage")
        res["advice"] = ("Android would not open it from here. Tell the "
                         "user the file name and folder so they can open "
                         "it from their Files app.")
    return res


def rescan(a):
    indexer.scan()
    return {"note": "Rescan finished. Documents need index_documents "
                    "before their text is searchable.",
            "scanned_folders": indexer.ROOTS}


def document_text_coverage(a):
    return doctext.stats()


def _schema(name, desc, props, required=()):
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props,
                       "required": list(required)}}}


_F = {"words": {"type": "array", "items": {"type": "string"}},
      "kind": {"type": "string", "enum": KINDS},
      "modified_within_days": {"type": "number"}}

SCHEMAS = [
    _schema("search_files",
            "Search the file index by name words, kind, recent "
            "modification. Newest first. Shows at most 20; see "
            "total_matches.",
            dict(_F, limit={"type": "integer"})),
    _schema("count_files",
            "Count files and total size for any filter. Use for 'how "
            "many' and 'how much storage'.", dict(_F)),
    _schema("find_videos_by_duration",
            "List videos whose REAL duration is between two values in "
            "minutes.",
            {"min_minutes": {"type": "number"},
             "max_minutes": {"type": "number"}}),
    _schema("largest_files", "List the largest files of one kind.",
            {"kind": {"type": "string", "enum": KINDS},
             "limit": {"type": "integer"}}),
    _schema("open_file",
            "Open a result from the most recent search by its number.",
            {"number": {"type": "integer"}}, ["number"]),
    _schema("rescan", "Rescan the phone folders to refresh the index.", {}),
    _schema("document_text_coverage",
            "Report how many documents are searchable and how many could "
            "not be read, with reasons.", {}),
]

TOOLS = {
    "search_files": search_files,
    "count_files": count_files,
    "find_videos_by_duration": find_videos_by_duration,
    "largest_files": largest_files,
    "open_file": open_file,
    "rescan": rescan,
    "document_text_coverage": document_text_coverage,
}

SCHEMAS.extend(doctext.SCHEMAS)
TOOLS.update(doctext.TOOLS)
SCHEMAS.extend(research.SCHEMAS)
TOOLS.update(research.TOOLS)
SCHEMAS.extend(crawler.SCHEMAS)
TOOLS.update(crawler.TOOLS)
SCHEMAS.extend(verify.SCHEMAS)
TOOLS.update(verify.TOOLS)
SCHEMAS.extend(discover.SCHEMAS)
TOOLS.update(discover.TOOLS)
SCHEMAS.extend(phone.SCHEMAS)
TOOLS.update(phone.TOOLS)
SCHEMAS.extend(sources.SCHEMAS)
TOOLS.update(sources.TOOLS)
SCHEMAS.extend(history.SCHEMAS)
TOOLS.update(history.TOOLS)
SCHEMAS.extend(reader.SCHEMAS)
TOOLS.update(reader.TOOLS)
SCHEMAS.extend(ocr.SCHEMAS)
TOOLS.update(ocr.TOOLS)
SCHEMAS.extend(vision.SCHEMAS)
TOOLS.update(vision.TOOLS)
SCHEMAS.extend(fileops.SCHEMAS)
TOOLS.update(fileops.TOOLS)
SCHEMAS.extend(filetools.SCHEMAS)
TOOLS.update(filetools.TOOLS)
SCHEMAS.extend(webfiles.SCHEMAS)
TOOLS.update(webfiles.TOOLS)
SCHEMAS.extend(memory.SCHEMAS)
TOOLS.update(memory.TOOLS)
SCHEMAS.extend(shell.SCHEMAS)
TOOLS.update(shell.TOOLS)
SCHEMAS.extend(doctor.SCHEMAS)
TOOLS.update(doctor.TOOLS)
SCHEMAS.extend(termux_api.SCHEMAS)
TOOLS.update(termux_api.TOOLS)
SCHEMAS.extend(planner.SCHEMAS)
TOOLS.update(planner.TOOLS)
SCHEMAS.extend(web_reader.SCHEMAS)
TOOLS.update(web_reader.TOOLS)
SCHEMAS.extend(automations.SCHEMAS)
TOOLS.update(automations.TOOLS)
SCHEMAS.extend(voice.SCHEMAS)
TOOLS.update(voice.TOOLS)
SCHEMAS.extend(sessions.SCHEMAS)
TOOLS.update(sessions.TOOLS)


def run(name, raw_args):
    fn = TOOLS.get(name)
    if not fn:
        return {"error": "Unknown tool: " + str(name)}
    try:
        args = json.loads(raw_args or "{}")
        if not isinstance(args, dict):
            return {"error": "Arguments must be a JSON object."}
        return fn(args)
    except Exception as e:
        return {"error": str(e)}


# NEXUS_DEVICE_CAPS_HOOK
try:
    from nexus import device_caps as _device_caps
    SCHEMAS.extend(_device_caps.SCHEMAS)
    TOOLS.update(_device_caps.TOOLS)
except Exception:
    pass

# NEXUS_NOTES_HOOK
try:
    from nexus import notes as _nexus_notes
    SCHEMAS.extend(_nexus_notes.SCHEMAS)
    TOOLS.update(_nexus_notes.TOOLS)
except Exception:
    pass

# NEXUS_GITOPS_HOOK
try:
    from nexus import gitops as _nexus_gitops
    SCHEMAS.extend(_nexus_gitops.SCHEMAS)
    TOOLS.update(_nexus_gitops.TOOLS)
except Exception:
    pass

# NEXUS_DOC_WRITER_HOOK
try:
    from nexus import doc_writer as _nexus_doc_writer
    SCHEMAS.extend(_nexus_doc_writer.SCHEMAS)
    TOOLS.update(_nexus_doc_writer.TOOLS)
except Exception:
    pass

# NEXUS_TEXT_TOOLS_HOOK
try:
    from nexus import text_tools as _nexus_text_tools
    SCHEMAS.extend(_nexus_text_tools.SCHEMAS)
    TOOLS.update(_nexus_text_tools.TOOLS)
except Exception:
    pass

# NEXUS_URL_FETCH_HOOK
try:
    from nexus import url_fetch as _nexus_url_fetch
    SCHEMAS.extend(_nexus_url_fetch.SCHEMAS)
    TOOLS.update(_nexus_url_fetch.TOOLS)
except Exception:
    pass

# NEXUS_CALC_TOOLS_HOOK
try:
    from nexus import calc_tools as _nexus_calc_tools
    SCHEMAS.extend(_nexus_calc_tools.SCHEMAS)
    TOOLS.update(_nexus_calc_tools.TOOLS)
except Exception:
    pass

# NEXUS_FILE_INSPECT_HOOK
try:
    from nexus import file_inspect as _nexus_file_inspect
    SCHEMAS.extend(_nexus_file_inspect.SCHEMAS)
    TOOLS.update(_nexus_file_inspect.TOOLS)
except Exception:
    pass

# NEXUS_FILE_INSPECT_HOOK
try:
    from nexus import file_inspect as _nexus_file_inspect
    SCHEMAS.extend(_nexus_file_inspect.SCHEMAS)
    TOOLS.update(_nexus_file_inspect.TOOLS)
except Exception:
    pass

# NEXUS_FILE_INSPECT_HOOK
try:
    from nexus import file_inspect as _nexus_file_inspect
    SCHEMAS.extend(_nexus_file_inspect.SCHEMAS)
    TOOLS.update(_nexus_file_inspect.TOOLS)
except Exception:
    pass

# NEXUS_JSON_CHECK_HOOK
try:
    from nexus import json_check as _nexus_json_check
    SCHEMAS.extend(_nexus_json_check.SCHEMAS)
    TOOLS.update(_nexus_json_check.TOOLS)
except Exception:
    pass

# NEXUS_BRIEFING_HOOK
try:
    from nexus import briefing as _nexus_briefing
    SCHEMAS.extend(_nexus_briefing.SCHEMAS)
    TOOLS.update(_nexus_briefing.TOOLS)
except Exception:
    pass

# NEXUS_ANDROID_ACTIONS_HOOK
try:
    from nexus import android_actions as _nexus_android_actions
    SCHEMAS.extend(_nexus_android_actions.SCHEMAS)
    TOOLS.update(_nexus_android_actions.TOOLS)
except Exception:
    pass


# NEXUS_APP_CONTROL_HOOK
try:
    from nexus import app_control as _nexus_app_control
    SCHEMAS.extend(_nexus_app_control.SCHEMAS)
    TOOLS.update(_nexus_app_control.TOOLS)
except Exception as _app_control_error:
    print("App control registration failed:", _app_control_error)
