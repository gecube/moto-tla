"""Print a Paginator.tla counterexample: python3 pagination/trace.py out/NAME.txt"""
import re
import sys

t = open(sys.argv[1]).read()
for m in re.finditer(r"State (\d+): <(\w+)[^>]*>\n(.*?)(?=\n\nState|\n\n[A-Z0-9]|\Z)", t, re.S):
    n, act, body = m.groups()
    s = {k: re.sub(r"\s+", " ", v) for k, v in re.findall(r"/\\ (\w+) = (.*?)(?=\n/\\ |\Z)", body, re.S)}
    print(f"{n:>2} {act:<11} live={s.get('live'):<16} tok={s.get('tok'):<3} page={s.get('page'):<10} "
          f"seen={s.get('seen'):<22} phase={s.get('phase')}")
