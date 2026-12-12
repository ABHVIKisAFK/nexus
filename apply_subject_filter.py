"""Make find_pdfs skip PDFs that clearly belong to a DIFFERENT subject
(e.g. an SST marking scheme when you asked for science).
Run from the folder that contains nexus/, after apply_crawler_cleanup.py.
Makes nexus/crawler.py.bak_subject first."""
import os
import shutil

PATH = "nexus/crawler.py"
s = open(PATH).read()
if "_SUBJECTS" in s:
    raise SystemExit("Already applied. Nothing changed.")
if "def _crawl(" not in s:
    raise SystemExit("Run apply_crawler_cleanup.py first.")


def sub(old, new):
    global s
    if s.count(old) != 1:
        raise SystemExit("Cannot patch crawler.py, text not found exactly "
                         "once:\n" + old[:80])
    s = s.replace(old, new)


sub('''def _relevant(text, url, topic, qc, qy):
    path = unquote(urlparse(url).path).lower()
    t = (text + " " + path).lower()
''', r'''# Subjects we can tell apart. A link that clearly names a DIFFERENT
# subject than the one asked for is skipped. Links that name no subject at
# all are still allowed.
_SUBJECTS = {
    "science": (r"(?<![a-z])(?:science|sci)(?![a-z])",
                r"(?:social|computer|political|home|environmental|"
                r"library)[\W_]*(?:science|sci)(?![a-z])"),
    "sst": (r"(?<![a-z])(?:sst|social)(?![a-z])", None),
    "maths": (r"(?<![a-z])math", None),
    "physics": (r"(?<![a-z])(?:physics|phy)(?![a-z])", None),
    "chemistry": (r"(?<![a-z])(?:chemistry|chem)(?![a-z])", None),
    "biology": (r"(?<![a-z])(?:biology|bio)(?![a-z])", None),
    "english": (r"(?<![a-z])(?:english|eng)(?![a-z])", None),
    "hindi": (r"(?<![a-z])hindi(?![a-z])", None),
    "sanskrit": (r"(?<![a-z])sanskrit(?![a-z])", None),
    "computer": (r"(?<![a-z])(?:computer|informatics)(?![a-z])", None),
}


def _subjects(t):
    """Which known subjects does this text mention?"""
    t = t.lower()
    out = set()
    for name, (inc, exc) in _SUBJECTS.items():
        u = re.sub(exc, " ", t) if exc else t
        if re.search(inc, u):
            out.add(name)
    # "computer science" is one subject, "social science" another.
    if re.search(r"computer[\W_]*(?:science|sci)(?![a-z])", t):
        out.add("computer")
    return out


def _relevant(text, url, topic, qc, qy, qs=frozenset()):
    path = unquote(urlparse(url).path).lower()
    t = (text + " " + path).lower()
    if qs:
        present = _subjects(t)
        if present and not (present & qs):
            return False
''')

sub('''    qy = _years(query)
''', '''    qy = _years(query)
    qs = _subjects(query.lower())
''')
sub("        ok = _relevant(text, url, topic, qc, qy)\n",
    "        ok = _relevant(text, url, topic, qc, qy, qs)\n")

compile(s, PATH, "exec")
shutil.copy2(PATH, PATH + ".bak_subject")
open(PATH, "w").write(s)
print("Subject filter added (backup: crawler.py.bak_subject)")
