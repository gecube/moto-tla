"""Print a TLC counterexample from out/NAME.txt as one line per step."""
import re, sys
t = open(sys.argv[1]).read()
for m in re.finditer(r"State (\d+): <(\w+)[^>]*>\n(.*?)(?=\n\nState|\n\n[A-Z0-9]|\Z)", t, re.S):
    n, act, body = m.groups()
    s = dict(re.findall(r"/\\ (\w+) = (.*?)(?=\n/\\ |\Z)", body, re.S))
    q = re.sub(r"\s+", " ", s.get("q", ""))
    q = re.sub(r'\[m \|-> (\d+), st \|-> "(\w+)", h \|-> (\d+), by \|-> (\d+)\]', r"m\1:\2/h\3", q)
    hold = re.sub(r"\s+", " ", s.get("hold", ""))
    print(f"{n:>2} {act:<10} q={q}  hold={hold}  snap={re.sub(chr(10)+'| +',' ',s.get('snap',''))}")
