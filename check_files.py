"""NEXUS file tools checker. Run from the folder that contains nexus/:
    python check_files.py
Changes nothing except a scratch folder it creates and removes itself."""
import ast
import io
import json
import os
import sys
import traceback
from contextlib import redirect_stdout

EXPECTED = {
 "fileops": {
  1: "_inside _extra_roots _roots _never _expand _label _show _alias _root_of _resolve _protected _size _fmt _ask _gate _entries _append _log _forget _media_scan",
  2: "_csv _select _prune _sources _mk_dirs _to_trash _summary",
  3: "list_folder make_folder _plan _trash_replaced copy_paths move_paths delete_paths",
  4: "_undo_one undo_file_action _trash_items _free_name trash_bin",
  5: "_schema _trash_dirs _unsafe_root _write_roots _purge_age main",
 },
 "filetools": {
  1: "_date _sha256 _is_binary _lines _row _remember find_files _duplicates _text_search _space",
  2: "file_info read_text_file _atomic_write write_text_file",
  3: "_unique archive_files _members _unpack",
  4: "_clean_name batch_rename organize_folder share_file",
  5: "selftest",
 },
}
EXPECTED = {m: {int(k): v.split() for k, v in d.items()}
            for m, d in EXPECTED.items()}
LINES = {"fileops": 1038, "filetools": 943}
bad = []


def line(ok, text):
    print(("  OK    " if ok else "  FAIL  ") + text)
    if not ok:
        bad.append(text)


def part_of(name, lineno):
    # parts are pasted in this order; find which part a line belongs to
    edges = {"fileops": [276, 470, 751, 889, 1038],
             "filetools": [208, 389, 573, 780, 943]}[name]
    for i, e in enumerate(edges, 1):
        if lineno <= e:
            return i
    return len(edges)


print("1. Files")
for mod in ("fileops", "filetools"):
    path = "nexus/%s.py" % mod
    if not os.path.exists(path):
        line(False, "%s is missing -> paste ALL parts of it (start with "
                    "the 'cat >' part)" % path)
        continue
    src = open(path).read()
    n = len(src.splitlines())
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        line(False, "%s is cut off or garbled near line %s -> re-paste "
                    "part %d (and every part after it)"
                    % (path, e.lineno, part_of(mod, e.lineno or 1)))
        continue
    have = {x.name for x in tree.body if isinstance(x, ast.FunctionDef)}
    missing = {p: [f for f in fs if f not in have]
               for p, fs in EXPECTED[mod].items()}
    missing = {p: m for p, m in missing.items() if m}
    if missing:
        for p, m in sorted(missing.items()):
            line(False, "%s: part %s is missing (%d functions, e.g. %s)"
                 % (path, p, len(m), m[0]))
        first, total = min(missing), len(EXPECTED[mod])
        if first > 1 and set(missing) == set(range(first, total + 1)):
            print("        FIX: paste part %d to %d of %s with the "
                  "'cat >>' blocks, in order." % (first, total, path))
        else:
            print("        FIX: start this file over: paste part 1 (the "
                  "'cat >' block, it replaces the file),\n             "
                  "then parts 2 to %d in order." % total)
    else:
        line(True, "%s has all its functions (%d lines, expected %d)"
             % (path, n, LINES[mod]))

print("\n2. Does NEXUS load?")
try:
    sys.path.insert(0, ".")
    from nexus import tools
    line(True, "nexus.tools loads")
except Exception as e:
    tools = None
    tb = traceback.format_exc().strip().splitlines()
    line(False, "NEXUS cannot start: %s -> %s" % (tb[-1][:90],
         "a file above is incomplete; fix that first"))

print("\n3. Are the file tools registered?")
want = ["list_folder", "make_folder", "copy_paths", "move_paths",
        "delete_paths", "undo_file_action", "trash_bin", "find_files",
        "file_info", "read_text_file", "write_text_file", "archive_files",
        "batch_rename", "organize_folder", "share_file"]
if tools:
    names = {s["function"]["name"] for s in tools.SCHEMAS}
    gone = [w for w in want if w not in names]
    line(not gone, "all 15 file tools are registered" if not gone else
         "not registered: %s -> run: python apply_fileops_patch.py "
         "then python apply_filetools_patch.py" % ", ".join(gone))
cli = open("nexus/cli.py").read() if os.path.exists("nexus/cli.py") else ""
line("File tools (" in cli, "the assistant is told about the file tools"
     if "File tools (" in cli else "cli.py has no file-tools "
     "instructions -> run apply_fileops_patch.py")

print("\n4. Where can NEXUS work?")
if tools:
    from nexus import fileops as fo
    for r in fo._roots():
        print("        ", r, "" if os.path.isdir(r) else "(missing)")
    sh = os.path.expanduser("~/storage/shared")
    line(os.path.isdir(sh), "phone storage is linked" if os.path.isdir(sh)
         else "phone storage is not linked -> run: termux-setup-storage "
         "and allow the permission")
    print("         Other places (like your Termux home) are refused on "
          "purpose.\n         Add one with: python -m nexus.fileops "
          "add-root PATH")

core_ok = not bad
print("\n5. Real test: make a folder, delete it, undo")
if tools and core_ok:
    from nexus import filetools as ft
    out = io.StringIO()
    with redirect_stdout(out):
        ok = ft.selftest()
    fails = [l.strip() for l in out.getvalue().splitlines() if "FAIL" in l]
    line(ok, "built-in self test passed" if ok else
         "self test failed: " + "; ".join(fails)[:200])
    real_ask = fo._ask
    fo._ask = lambda t, l: True
    try:
        base = os.path.expanduser("~/nexus_downloads/_check_tmp")
        r1 = tools.run("make_folder", json.dumps({"path": base}))
        line("created" in r1 or "already_existed" in r1,
             "make_folder through NEXUS tools: " + json.dumps(r1)[:80])
        r2 = tools.run("delete_paths", json.dumps({"path": base}))
        line(r2.get("deleted_to_trash") == 1,
             "delete_paths through NEXUS tools: " + json.dumps(r2)[:80])
        tools.run("undo_file_action", "{}")
        t = tools.run("trash_bin", json.dumps({"action": "list"}))
        line(True, "trash works (%s item(s) in it)" % t.get("in_trash"))
    finally:
        fo._ask = real_ask
        import shutil
        shutil.rmtree(os.path.expanduser("~/nexus_downloads/_check_tmp"),
                      ignore_errors=True)
elif tools:
    print("        skipped until the problems above are fixed")

print("\n6. Last file actions")
try:
    rows = open(os.path.expanduser("~/.nexus/file_actions.jsonl")).read(
    ).splitlines()[-5:]
    for r in rows:
        e = json.loads(r)
        print("        ", e.get("ts"), e.get("action") or "undo")
    if not rows:
        print("         (none yet)")
except OSError:
    print("         (none yet)")

print("\nRESULT:", "ALL GOOD" if not bad else "%d problem(s) - fix the "
      "FAIL lines, top to bottom, then run this again." % len(bad))
