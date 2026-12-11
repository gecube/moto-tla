"""Summarise pagination/out/*.txt as a table: strategy x pattern -> invariants violated."""
import glob
import os
import re

os.chdir(os.path.dirname(os.path.abspath(__file__)))
rows = {}
for f in sorted(glob.glob("out/*.txt")):
    name = os.path.basename(f)[:-4]
    strat, missing, pat, inv = name.split("-")
    t = open(f).read()
    if "is violated" in t:
        v = "X"
    elif "No error has been found" in t:
        v = "ok"
    else:
        v = "ERR"
    rows.setdefault((strat, missing), {}).setdefault(pat, {})[inv] = v
pats = ["own", "other", "insert"]
print("| strategy | " + " | ".join(pats) + " |")
print("|---|" + "---|" * len(pats))
for (strat, missing), r in rows.items():
    cells = []
    for p in pats:
        bad = [i for i, v in sorted(r.get(p, {}).items()) if v != "ok"]
        errs = [i for i, v in r.get(p, {}).items() if v == "ERR"]
        cells.append("ERR " + ",".join(errs) if errs else (", ".join(bad) if bad else "ok"))
    label = strat if strat in ("position", "offset") else f"{strat} ({missing})"
    print(f"| {label} | " + " | ".join(cells) + " |")
