"""Register the extra file tools (nexus/filetools.py) in NEXUS and teach
the assistant about them. Run from the folder that contains nexus/, after
creating nexus/fileops.py and nexus/filetools.py."""
import os
import shutil


def patch(path, pairs):
    s = open(path).read()
    for old, new in pairs:
        if s.count(old) != 1:
            raise SystemExit("Cannot patch %s (expected text not found "
                             "exactly once). Did you run "
                             "apply_fileops_patch.py first?\n%s"
                             % (path, old[:70]))
        s = s.replace(old, new)
    shutil.copy2(path, path + ".bak_filetools")
    open(path, "w").write(s)


for need in ("nexus/fileops.py", "nexus/filetools.py"):
    if not os.path.exists(need):
        raise SystemExit(need + " is missing. Create it first.")
if "def _select" not in open("nexus/fileops.py").read():
    raise SystemExit("nexus/fileops.py is the old version. Replace it with "
                     "the new one first.")
if "filetools" in open("nexus/tools.py").read():
    raise SystemExit("Already applied. Nothing changed.")

patch("nexus/tools.py", [
 ("history, reader, ocr, vision, fileops\n",
  "history, reader, ocr, vision, fileops, filetools\n"),
 ("SCHEMAS.extend(fileops.SCHEMAS)\nTOOLS.update(fileops.TOOLS)\n",
  "SCHEMAS.extend(fileops.SCHEMAS)\nTOOLS.update(fileops.TOOLS)\n"
  "SCHEMAS.extend(filetools.SCHEMAS)\nTOOLS.update(filetools.TOOLS)\n"),
])

patch("nexus/cli.py", [
 ('''    "changes, suggest the user runs rescan."\n)''',
  '''    "changes, suggest the user runs rescan. "
    "More file tools: find_files (search by name, type, size or age; "
    "mode duplicates, text or space), file_info, read_text_file, "
    "write_text_file (create, append, overwrite or replace text; the "
    "user approves changes to existing files and the old version is "
    "kept), archive_files (zip and unzip), batch_rename, "
    "organize_folder, share_file and trash_bin (list or restore deleted "
    "items). To act on many files use select (folder plus pattern, ext, "
    "older_than_days, larger_than_mb...) instead of listing paths. "
    "Replacing an existing item needs overwrite=true and the user's "
    "approval. Never guess: report skipped and failed items, and say "
    "when nothing matched."\n)'''),
])
print("Extra file tools added. Backups: tools.py.bak_filetools, "
      "cli.py.bak_filetools")
print("Check everything with:  python -m nexus.filetools")
