#!/usr/bin/env python3
"""Run ./optimize on every example, compare results to the original, print cycles."""
import glob
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VM = os.path.join(ROOT, "bin", "minivm")


def run(prog, data):
    r = subprocess.run([VM, prog, data], capture_output=True, text=True)
    return (json.loads(r.stdout) if r.returncode == 0 else None), r.stderr.strip()


def main():
    data = os.path.join(ROOT, "examples", "data.json")
    schema = os.path.join(ROOT, "examples", "schema.json")
    tb = ta = 0
    for f in sorted(glob.glob(os.path.join(ROOT, "examples", "programs", "*.mini"))):
        opt = subprocess.run([os.path.join(ROOT, "optimize"), f, schema], capture_output=True, text=True).stdout
        with tempfile.NamedTemporaryFile("w", suffix=".mini", delete=False) as t:
            t.write(opt)
        a, ea = run(f, data)
        b, eb = run(t.name, data)
        os.unlink(t.name)
        if a is None or b is None:
            print(os.path.basename(f), "ERROR", ea, "|", eb)
            continue
        same = a["rows"] == b["rows"]
        tb += a["cycles"]
        ta += b["cycles"]
        print(f"{os.path.basename(f)}  {a['cycles']:>7} -> {b['cycles']:>7}  {'same' if same else 'DIFF'}")
    print(f"total {tb} -> {ta}")


if __name__ == "__main__":
    main()
