"""Summarise s3v/out: one row per variant, the verdict per invariant."""
import glob
import os
import re

os.chdir(os.path.dirname(os.path.abspath(__file__)))
rows = {}
for f in sorted(glob.glob("out/*.txt")):
    name = os.path.basename(f)[:-4]
    variant, inv = name.split("-", 1)
    t = open(f).read()
    v = "VIOL" if "is violated" in t else ("ok" if "No error has been found" in t else "ERR")
    m = re.search(r"(\d+) distinct states found", t)
    rows.setdefault(variant, []).append(f"{inv}={v}" + (f"({m.group(1)})" if m and v == "ok" else ""))
for variant, cells in sorted(rows.items()):
    print(f"{variant:<10} {' '.join(cells)}")
