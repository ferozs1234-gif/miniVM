#!/usr/bin/env python3
"""Run each example program, original and optimized, on random data sets and
compare. Order matters only when the original ends with a sort-defined order;
to stay strict this compares rows exactly in order.

    fuzz_examples.py [n_datasets] [program ...]
"""
import glob
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from gen_data import gen  # noqa: E402

VM = os.path.join(ROOT, "bin", "minivm")
SCHEMA = os.path.join(ROOT, "examples", "schema.json")


def run(prog, data):
    r = subprocess.run([VM, prog, data], capture_output=True, text=True)
    return json.loads(r.stdout) if r.returncode == 0 else ("ERR", r.stderr.strip()[:200])


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    progs = sys.argv[2:] or sorted(glob.glob(os.path.join(ROOT, "examples", "programs", "*.mini")))
    schema = json.load(open(SCHEMA))
    tmp = tempfile.mkdtemp(dir=os.environ.get("KIROCREW_SCRATCH"))
    bad = 0
    for f in progs:
        opt = os.path.join(tmp, os.path.basename(f))
        with open(opt, "w") as o:
            o.write(subprocess.run([os.path.join(ROOT, "optimize"), f, SCHEMA], capture_output=True, text=True).stdout)
        fails = 0
        for seed in range(n):
            d = os.path.join(tmp, "d.json")
            with open(d, "w") as o:
                json.dump(gen(schema, seed, 4 + seed % 20), o)
            a, b = run(f, d), run(opt, d)
            if isinstance(a, tuple):
                continue  # original errors: anything goes
            if isinstance(b, tuple) or a["rows"] != b["rows"]:
                fails += 1
                if fails == 1:
                    keep = os.path.join(tmp, f"fail_{os.path.basename(f)}_{seed}.json")
                    os.rename(d, keep)
                    print(f"  {os.path.basename(f)} seed {seed}: {str(a['rows'])[:120]} vs {str(b)[:160]}  data={keep}")
        bad += fails
        print(f"{os.path.basename(f)}: {n - fails}/{n} ok")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
