"""Print an S3Versioning counterexample from s3v/out/NAME.txt, one line per step."""
import re
import sys

t = open(sys.argv[1]).read()
for m in re.finditer(r"State (\d+): <(\w+)[^>]*>\n(.*?)(?=\n\nState|\n\n[A-Z0-9]|\Z)", t, re.S):
    n, act, body = m.groups()
    s = dict(re.findall(r"/\\ (\w+) = (.*?)(?=\n/\\ |\Z)", body, re.S))
    vs = re.sub(r"\s+", " ", s.get("vs", ""))
    vs = re.sub(r"\[id \|-> (\d+), mk \|-> (TRUE|FALSE)\]",
                lambda x: ("null" if x.group(1) == "0" else "v" + x.group(1)) + ("(marker)" if x.group(2) == "TRUE" else ""),
                vs)
    print(f"{n:>2} {act:<8} st={s.get('st', '')} vs={vs} hdr={s.get('hdr', '')}/{s.get('hdrWant', '')} crashed={s.get('crashed', '')}")
