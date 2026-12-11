"""TLC configs for S3Versioning.tla: variants x invariants.

python3 s3v/matrix.py  -> s3v/cfg/m/*.cfg and s3v/jobs.txt; then s3v/run.sh
"""
import os

os.chdir(os.path.dirname(os.path.abspath(__file__)))
FLAGS = ["PutWipes", "DelWipes", "DelVWipes", "MarkerHdr", "PopCrash"]
VARIANTS = {"aws": []} | {f: [f] for f in FLAGS} | {"moto": FLAGS}
INVARIANTS = ["NullUnique", "NoLostVersion", "MarkerHeader", "NoCrash"]
MAX_STEPS = 6

os.makedirs("cfg/m", exist_ok=True)
jobs = []
for v, on in VARIANTS.items():
    for inv in INVARIANTS:
        name = f"{v}-{inv}"
        lines = ["SPECIFICATION Spec", "CHECK_DEADLOCK FALSE", f"INVARIANT {inv}", "CONSTANTS", f"    MaxSteps = {MAX_STEPS}"]
        lines += [f"    {f} = {'TRUE' if f in on else 'FALSE'}" for f in FLAGS]
        open(f"cfg/m/{name}.cfg", "w").write("\n".join(lines) + "\n")
        jobs.append(name)
open("jobs.txt", "w").write("\n".join(jobs) + "\n")
print(len(jobs), "jobs")
