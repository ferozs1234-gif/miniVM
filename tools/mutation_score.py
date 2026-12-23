#!/usr/bin/env python3
"""Run ./evaluate against every mutant in tools/mutants/mutant.py and report
which bugs it finds and how fast. `identity` and `nlj_drop` are correct
transformations and must come out clean.

    mutation_score.py [budget_seconds] [seed]
"""
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "mutants"))
from mutant import MUTANTS  # noqa: E402

CORRECT = {"identity", "nlj_drop"}


def main():
    budget = sys.argv[1] if len(sys.argv) > 1 else "20"
    seed = sys.argv[2] if len(sys.argv) > 2 else "1"
    m = os.path.join(ROOT, "tools", "mutants", "mutant.py")
    names = ["identity"] + list(MUTANTS)
    good = 0
    for n in names:
        opt = os.path.join(ROOT, "tools", "mutants", "identity") if n == "identity" else f"python3 {m} {n}"
        t = time.time()
        r = subprocess.run([os.path.join(ROOT, "evaluate"), opt], capture_output=True, text=True,
                           env=dict(os.environ, EVAL_BUDGET=budget, EVAL_SEED=seed))
        el = time.time() - t
        found = r.returncode != 0
        ok = found != (n in CORRECT)
        good += ok
        why = ""
        if found:
            mm = re.search(r"DEFECT \((\w+)\): (.*)", r.stdout)
            why = mm.group(0)[:90] if mm else r.stdout[:90]
        print(f"{'ok  ' if ok else 'MISS'} {n:20s} {'found' if found else 'clean':5s} {el:5.1f}s  {why}", flush=True)
    print(f"{good}/{len(names)} as expected")


if __name__ == "__main__":
    main()
