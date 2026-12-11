"""TLC configs for Paginator.tla: strategies x patterns x invariants.

python3 pagination/matrix.py -> pagination/cfg/*.cfg, pagination/jobs.txt
"""
import os

os.chdir(os.path.dirname(os.path.abspath(__file__)))
STRATEGIES = [("position", "error"), ("next_item", "error"), ("next_item", "end"),
              ("last_item", "error"), ("last_item", "end"), ("offset", "error")]
PATTERNS = {"own": (True, False, False), "other": (False, True, False), "insert": (False, False, True)}
INVARIANTS = ["NoError", "Complete", "NoRepeat"]
os.makedirs("cfg", exist_ok=True)
jobs = []
for strat, missing in STRATEGIES:
    for pat, (own, other, ins) in PATTERNS.items():
        for inv in INVARIANTS:
            name = f"{strat}-{missing}-{pat}-{inv}"
            cfg = f"""SPECIFICATION Spec
INVARIANT {inv}
CONSTANTS
    Initial = {{1, 3, 5, 7, 9}}
    NewItem = 2
    Size = 2
    Strategy = "{strat}"
    Missing = "{missing}"
    Own = {'TRUE' if own else 'FALSE'}
    Other = {'TRUE' if other else 'FALSE'}
    Insert = {'TRUE' if ins else 'FALSE'}
"""
            open(f"cfg/{name}.cfg", "w").write(cfg)
            jobs.append(name)
open("jobs.txt", "w").write("\n".join(jobs) + "\n")
print(len(jobs), "jobs")
