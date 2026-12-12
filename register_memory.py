"""Register nexus/memory.py tools and persistent session history in NEXUS."""
import os
import re
import shutil
import textwrap

for need in ("nexus/memory.py", "nexus/tools.py", "nexus/cli.py"):
    if not os.path.exists(need):
        raise SystemExit(need + " is missing.")

tools = old_tools = open("nexus/tools.py").read()
m = re.search(r"^from nexus import (.+)$", tools, re.M)
if not m:
    raise SystemExit("Could not find 'from nexus import ...' in nexus/tools.py.")
names = [n.strip() for n in m.group(1).split(",")]
if "memory" not in names:
    tools = tools[:m.start(1)] + ", ".join(names + ["memory"]) + tools[m.end(1):]

block = "SCHEMAS.extend(memory.SCHEMAS)\nTOOLS.update(memory.TOOLS)\n"
if block not in tools:
    last = list(re.finditer(r"^TOOLS\.update\(\w+\.TOOLS\)\n", tools, re.M))
    if not last:
        raise SystemExit("Could not find tool registration block in nexus/tools.py.")
    pos = last[-1].end()
    tools = tools[:pos] + block + tools[pos:]

cli = old_cli = open("nexus/cli.py").read()
m_imp = re.search(r"^from nexus import (.+)$", cli, re.M)
if m_imp:
    cnames = [n.strip() for n in m_imp.group(1).split(",")]
    if "memory" not in cnames:
        cli = cli[:m_imp.start(1)] + ", ".join(cnames + ["memory"]) + cli[m_imp.end(1):]

mem_note = (
    "Memory tools (save_memory, search_memory, forget_memory) store non-sensitive "
    "preferences, facts, project notes, and decisions across restarts. Never store "
    "API keys, passwords, or tokens in memory."
)
m_sys = re.search(r"^SYSTEM = \(\n.*?^\)\n", cli, re.S | re.M)
if m_sys and "Memory tools (" not in cli:
    pieces = textwrap.wrap(mem_note, 68)
    pieces = [p + " " for p in pieces[:-1]] + [pieces[-1]]
    pieces[0] = " " + pieces[0]
    body = "".join('    "%s"\n' % p for p in pieces)
    cli = cli[: m_sys.end() - 2] + body + cli[m_sys.end() - 2 :]

if "memory.start_session(" not in cli:
    m_main = re.search(r"^def main\([^)]*\):\n", cli, re.M)
    if m_main:
        hook = (
            "    _session_id = memory.start_session()\n"
            "    _mem_ctx = memory.prompt_context()\n"
        )
        cli = cli[: m_main.end()] + hook + cli[m_main.end() :]

compile(tools, "nexus/tools.py", "exec")
compile(cli, "nexus/cli.py", "exec")

if tools != old_tools:
    shutil.copy2("nexus/tools.py", "nexus/tools.py.bak_memory")
    open("nexus/tools.py", "w").write(tools)
if cli != old_cli:
    shutil.copy2("nexus/cli.py", "nexus/cli.py.bak_memory")
    open("nexus/cli.py", "w").write(cli)

print("Memory module registered.")
