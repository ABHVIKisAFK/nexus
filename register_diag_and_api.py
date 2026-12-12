"""Register nexus/doctor.py and nexus/termux_api.py tools in NEXUS."""
import os
import re
import shutil
import textwrap

for need in ("nexus/doctor.py", "nexus/termux_api.py", "nexus/tools.py", "nexus/cli.py"):
    if not os.path.exists(need):
        raise SystemExit(need + " is missing.")

tools = old_tools = open("nexus/tools.py").read()
m = re.search(r"^from nexus import (.+)$", tools, re.M)
if not m:
    raise SystemExit("Could not find 'from nexus import ...' in nexus/tools.py.")
names = [n.strip() for n in m.group(1).split(",")]
for mod in ("doctor", "termux_api"):
    if mod not in names:
        names.append(mod)
tools = tools[: m.start(1)] + ", ".join(names) + tools[m.end(1) :]

for mod in ("doctor", "termux_api"):
    block = f"SCHEMAS.extend({mod}.SCHEMAS)\nTOOLS.update({mod}.TOOLS)\n"
    if block not in tools:
        last = list(re.finditer(r"^TOOLS\.update\(\w+\.TOOLS\)\n", tools, re.M))
        if not last:
            raise SystemExit("Could not find tool registration block in nexus/tools.py.")
        pos = last[-1].end()
        tools = tools[:pos] + block + tools[pos:]

cli = old_cli = open("nexus/cli.py").read()
note = (
    "Diagnostics and Termux:API tools (run_diagnostics, battery_status, "
    "clipboard, send_notification, speak_text) report actual device/tool "
    "state and never invent readings when a tool or permission is unavailable."
)
m_sys = re.search(r"^SYSTEM = \(\n.*?^\)\n", cli, re.S | re.M)
if m_sys and "Diagnostics and Termux:API tools (" not in cli:
    pieces = textwrap.wrap(note, 68)
    pieces = [p + " " for p in pieces[:-1]] + [pieces[-1]]
    pieces[0] = " " + pieces[0]
    body = "".join('    "%s"\n' % p for p in pieces)
    cli = cli[: m_sys.end() - 2] + body + cli[m_sys.end() - 2 :]

compile(tools, "nexus/tools.py", "exec")
compile(cli, "nexus/cli.py", "exec")

if tools != old_tools:
    shutil.copy2("nexus/tools.py", "nexus/tools.py.bak_diag_api")
    open("nexus/tools.py", "w").write(tools)
if cli != old_cli:
    shutil.copy2("nexus/cli.py", "nexus/cli.py.bak_diag_api")
    open("nexus/cli.py", "w").write(cli)

print("Doctor and Termux:API modules registered.")
