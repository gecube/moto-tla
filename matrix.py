"""Write the TLC configs for SqsFifo.tla: scenarios x variants.

python3 matrix.py   -> cfg/m/*.cfg and jobs.txt
"""
import os

SCENARIOS = {
    # two messages of one group, two consumers that long poll and may stall
    "group": dict(Consumers='{"B", "C"}', Scope='"queue"', MaxResend=0, MaxRecv=4),
    # one message, sent again after a lost acknowledgement
    "resend": dict(Consumers='{"B"}', Scope='"queue"', MaxResend=1, MaxRecv=3),
    # the same deduplication id in two groups, DeduplicationScope messageGroup
    "scope": dict(Consumers='{"B"}', Scope='"messageGroup"', MaxResend=0, MaxRecv=3),
}
FLAGS = ["StaleGroups", "DedupPresent", "IgnoreScope", "AnyHandle"]
VARIANTS = {"aws": []} | {f: [f] for f in FLAGS} | {"moto": FLAGS}
INVARIANTS = ["GroupExclusive", "GroupOrder", "NoDuplicate", "NoLoss", "DeleteCurrent"]

os.makedirs("cfg/m", exist_ok=True)
jobs = []
for s, consts in SCENARIOS.items():
    for v, on in VARIANTS.items():
        for inv in INVARIANTS:
            name = f"{s}-{v}-{inv}"
            lines = ["SPECIFICATION Spec", f"INVARIANT {inv}", "CONSTANTS"]
            lines += [f"    {k} = {val}" for k, val in consts.items()] + [f'    Scenario = "{s}"']
            lines += [f"    {f} = {'TRUE' if f in on else 'FALSE'}" for f in FLAGS]
            open(f"cfg/m/{name}.cfg", "w").write("\n".join(lines) + "\n")
            jobs.append(name)
open("jobs.txt", "w").write("\n".join(jobs) + "\n")
print(len(jobs), "jobs")
