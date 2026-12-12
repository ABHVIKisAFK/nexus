"""Register ALL the file tools (nexus/fileops.py + nexus/filetools.py) in
NEXUS and teach the assistant about them. Safe to run any time: it only
adds what is missing, keeps a backup, and checks the result compiles.
Run from the folder that contains nexus/."""
import os
import re
import shutil
import textwrap

for need in ("nexus/fileops.py", "nexus/filetools.py", "nexus/tools.py",
             "nexus/cli.py"):
    if not os.path.exists(need):
        raise SystemExit(need + " is missing.")
if "def _select" not in open("nexus/fileops.py").read():
    raise SystemExit("nexus/fileops.py is incomplete. Run check_files.py.")

P1 = ("File tools (list_folder, make_folder, copy_paths, move_paths, "
      "delete_paths, undo_file_action) work only inside phone storage "
      "(paths like ~/storage/shared/Download/name) and nexus_downloads, "
      "and only when the user asks for a change. Moves, renames and "
      "deletes are approved by the user on screen: if a result says "
      "cancelled, say nothing was changed and do not retry. Deleted items "
      "go to a trash folder: tell the user they can be restored with "
      "undo, and that only the user can empty the trash (python -m "
      "nexus.fileops empty-trash). Never say something was moved, copied "
      "or deleted unless the result says so, and report skipped and "
      "failed items. Use full paths from find_folder or list_folder. "
      "After changes, suggest the user runs rescan.")
P2 = ("More file tools: find_files (search by name, type, size or age; "
      "mode duplicates, text or space), file_info, read_text_file, "
      "write_text_file (create, append, overwrite or replace text; the "
      "user approves changes to existing files and the old version is "
      "kept), archive_files (zip and unzip), batch_rename, "
      "organize_folder, share_file and trash_bin (list or restore "
      "deleted items). To act on many files use select (folder plus "
      "pattern, ext, older_than_days, larger_than_mb...) instead of "
      "listing paths. Replacing an existing item needs overwrite=true and "
      "the user's approval. Never guess: report skipped and failed items, "
      "and say when nothing matched.")

tools = old_tools = open("nexus/tools.py").read()
m = re.search(r"^from nexus import (.+)$", tools, re.M)
if not m:
    raise SystemExit("Could not find the import line in tools.py.")
names = [n.strip() for n in m.group(1).split(",")]
add = [n for n in ("fileops", "filetools") if n not in names]
if add:
    tools = tools[:m.start(1)] + ", ".join(names + add) + tools[m.end(1):]
for mod in ("fileops", "filetools"):
    block = "SCHEMAS.extend(%s.SCHEMAS)\nTOOLS.update(%s.TOOLS)\n" % (mod, mod)
    if block not in tools:
        last = list(re.finditer(r"^TOOLS\.update\(\w+\.TOOLS\)\n", tools,
                                re.M))
        if not last:
            raise SystemExit("Could not find where tools are registered.")
        tools = tools[:last[-1].end()] + block + tools[last[-1].end():]

cli = old_cli = open("nexus/cli.py").read()
m = re.search(r"^SYSTEM = \(\n.*?^\)\n", cli, re.S | re.M)
if not m:
    raise SystemExit("Could not find the SYSTEM prompt in cli.py.")
for marker, text in (("File tools (", P1), ("More file tools", P2)):
    if marker in cli:
        continue
    pieces = textwrap.wrap(text, 68)
    pieces = [p + " " for p in pieces[:-1]] + [pieces[-1]]
    pieces[0] = " " + pieces[0]
    body = "".join('    "%s"\n' % p for p in pieces)
    m = re.search(r"^SYSTEM = \(\n.*?^\)\n", cli, re.S | re.M)
    cli = cli[:m.end() - 2] + body + cli[m.end() - 2:]

if tools == old_tools and cli == old_cli:
    raise SystemExit("Already registered. Nothing changed.")
compile(tools, "tools.py", "exec")
compile(cli, "cli.py", "exec")
if tools != old_tools:
    shutil.copy2("nexus/tools.py", "nexus/tools.py.bak_files")
    open("nexus/tools.py", "w").write(tools)
if cli != old_cli:
    shutil.copy2("nexus/cli.py", "nexus/cli.py.bak_files")
    open("nexus/cli.py", "w").write(cli)
print("File tools registered. Now run:  python check_files.py")
