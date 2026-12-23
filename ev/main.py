"""./evaluate OPTIMIZER: look for programs the optimizer gets wrong.

A defect is any of:
  * the optimizer fails, prints nothing, or takes over 1 second (twice);
  * the optimized program errors on data where the original runs;
  * the optimized program's rows differ from the original's (numbers within
    1e-6 relative; order only when the original sets it).

Cases, in order: the example programs, then random programs (ev/progen.py).
Each runs on random table sets that satisfy the schema's constraints but not
its stats (ev/datagen.py). The optimizer sees either the bundle's schema or
the stats of one of the generated table sets.

Exit 0 when no defect is found within the time budget, 1 on the first defect
(printed with a shrunk table set), 2 on a usage error.
"""
import glob
import json
import os
import random
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from analyze import ordered as order_set  # noqa: E402
from compare import results_eq  # noqa: E402
from datagen import gen  # noqa: E402
from progen import generate  # noqa: E402


def _find_vm():
    """bin/minivm is a shell wrapper that runs `xattr` on every call (~0.2 s on
    macOS); call the platform binary it would pick directly when we can."""
    import platform
    osn = {"darwin": "macos"}.get(sys.platform, "windows" if sys.platform.startswith("win") else "linux")
    arch = {"arm64": "aarch64", "amd64": "x86_64", "AMD64": "x86_64"}.get(platform.machine(), platform.machine())
    p = os.path.join(ROOT, "bin", f"minivm-{osn}-{arch}" + (".exe" if osn == "windows" else ""))
    if os.access(p, os.X_OK):
        try:
            # one call through the wrapper clears the quarantine flag first
            subprocess.run([os.path.join(ROOT, "bin", "minivm"), "--schema", os.devnull],
                           capture_output=True, timeout=10)
            r = subprocess.run([p, "--schema", os.devnull], capture_output=True, timeout=5)
            if r.returncode >= 0:
                return p
        except (OSError, subprocess.TimeoutExpired):
            pass
    return os.path.join(ROOT, "bin", "minivm")


VM = _find_vm()
BUDGET = float(os.environ.get("EVAL_BUDGET", "105"))
OPT_LIMIT = 1.0
DATA_PER_PROGRAM = 10


def vm(prog, data, timeout=20):
    try:
        r = subprocess.run([VM, prog, data], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "timeout"
    if r.returncode == 0:
        return json.loads(r.stdout), ""
    return None, r.stderr.strip()


class Defect(Exception):
    def __init__(self, kind, msg, prog, opt=None, data=None, schema=None):
        super().__init__(msg)
        self.kind, self.msg, self.prog, self.opt, self.data, self.schema = kind, msg, prog, opt, data, schema


class Evaluator:
    def __init__(self, optimizer, tmp):
        self.opt_cmd = shlex.split(optimizer)
        self.tmp = tmp
        self.n = 0
        self.lock = threading.Lock()
        self.stats = dict(programs=0, runs=0, compared=0, nonempty=0)

    def path(self, name):
        with self.lock:
            self.n += 1
            return os.path.join(self.tmp, f"{self.n:05d}_{name}")

    def optimize(self, prog, schema):
        for attempt in range(2):
            t = time.time()
            try:
                r = subprocess.run(self.opt_cmd + [prog, schema], capture_output=True, text=True, timeout=10)
            except subprocess.TimeoutExpired:
                raise Defect("slow", "optimizer ran over 10 s", prog, schema=schema)
            el = time.time() - t
            if r.returncode != 0 or not r.stdout.strip():
                raise Defect("crash", f"optimizer exit {r.returncode}: {r.stderr.strip()[:300]}", prog, schema=schema)
            if el <= OPT_LIMIT:
                break
            if attempt == 1:
                raise Defect("slow", f"optimizer took {el:.2f} s (limit {OPT_LIMIT} s)", prog, schema=schema)
        out = self.path("opt.mini")
        with open(out, "w") as f:
            f.write(r.stdout)
        return out

    def check(self, text, is_ordered, types, schema, datas):
        prog = self.path("prog.mini")
        with open(prog, "w") as f:
            f.write(text)
        ok_runs = []
        for d in datas:  # skip programs that never run: they test nothing
            a, _ = vm(prog, d)
            if a is not None:
                ok_runs.append((d, a))
        with self.lock:
            self.stats["programs"] += 1
        if not ok_runs:
            return
        opt = self.optimize(prog, schema)
        for d, a in ok_runs:
            b, err = vm(opt, d)
            with self.lock:
                self.stats["runs"] += 1
                self.stats["nonempty"] += bool(a["rows"])
            if b is None:
                raise Defect("error", f"optimized program fails: {err}", prog, opt, d, schema)
            same, why = results_eq(a["rows"], b["rows"], is_ordered, types)
            if not same:
                raise Defect("wrong", why, prog, opt, d, schema)
            with self.lock:
                self.stats["compared"] += 1


def make_datasets(schema, tmp, n, rng):
    probe = os.path.join(tmp, "probe.mini")
    t, c = next(iter(schema.items()))
    with open(probe, "w") as f:
        f.write(f"LOAD x, {t}.{c['columns'][0]['name']}\nOUT x\n")
    out = []
    for seed in range(n):
        d = os.path.join(tmp, f"data_{seed:03d}.json")
        with open(d, "w") as f:
            json.dump(gen(schema, rng.randrange(1 << 30), rng.choice([0, 3, 6, 10, 16, 24, 40])), f)
        if vm(probe, d)[0] is not None:  # constraints hold
            out.append(d)
    return out


def stats_schema(data, tmp, k):
    r = subprocess.run([VM, "--schema", data], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    p = os.path.join(tmp, f"schema_{k}.json")
    with open(p, "w") as f:
        f.write(r.stdout)
    return p


def shrink(defect, check_one):
    """Drop table rows while the defect persists (bounded effort)."""
    data = json.load(open(defect.data))
    t_end = time.time() + 8
    for t in list(data):
        rows = data[t].get("rows", [])
        chunk = max(1, len(rows) // 2)
        while chunk >= 1 and time.time() < t_end:
            i, changed = 0, False
            while i < len(rows) and time.time() < t_end:
                trial = rows[:i] + rows[i + chunk:]
                data[t]["rows"] = trial
                if check_one(data):
                    rows, changed = trial, True
                else:
                    i += chunk
            data[t]["rows"] = rows
            if not changed:
                chunk //= 2
    return data


def report(defect, ev):
    print(f"DEFECT ({defect.kind}): {defect.msg}")
    print(f"program:   {defect.prog}")
    if defect.opt:
        print(f"optimized: {defect.opt}")
    if defect.schema:
        print(f"schema:    {defect.schema}")
    if defect.data:
        is_ordered = order_set(open(defect.prog).read())

        def still(data):
            p = os.path.join(ev.tmp, "shrink.json")
            with open(p, "w") as f:
                json.dump(data, f)
            a, _ = vm(defect.prog, p)
            if a is None:
                return False
            b, _ = vm(defect.opt, p)
            return b is None or not results_eq(a["rows"], b["rows"], is_ordered)[0]

        small = shrink(defect, still)
        p = os.path.join(ev.tmp, "shrunk_data.json")
        with open(p, "w") as f:
            json.dump(small, f)
        a, _ = vm(defect.prog, p)
        b, err = vm(defect.opt, p)
        print(f"data:      {p}  (shrunk from {defect.data})")
        print(f"expected:  {json.dumps(a['rows'])[:400] if a else '?'}")
        print(f"got:       {json.dumps(b['rows'])[:400] if b else err[:400]}")
    print("--- program")
    print(open(defect.prog).read().rstrip())


def main(argv):
    if len(argv) != 2:
        print("usage: evaluate OPTIMIZER", file=sys.stderr)
        return 2
    t0 = time.time()
    deadline = t0 + BUDGET
    seed = int(os.environ.get("EVAL_SEED", str(int(t0))))
    rng = random.Random(seed)
    tmp = tempfile.mkdtemp(prefix="minivm-eval-")
    base = os.path.join(ROOT, "examples", "schema.json")
    if not os.path.exists(base):
        base = os.path.join(HERE, "schema.json")
    schema = json.load(open(base))
    datas = make_datasets(schema, tmp, 40, rng)
    ex_data = os.path.join(ROOT, "examples", "data.json")
    if os.path.exists(ex_data):
        datas.append(ex_data)
    schemas = [base] + [s for s in (stats_schema(d, tmp, i) for i, d in enumerate(rng.sample(datas, 3))) if s]
    ev = Evaluator(argv[1], tmp)

    def cases():
        for f in sorted(glob.glob(os.path.join(ROOT, "examples", "programs", "*.mini"))):
            text = open(f).read()
            yield text, order_set(text), None, base, datas
        k = 0
        while True:
            k += 1
            p = generate(schema, rng.randrange(1 << 30))
            sub = rng.sample(datas, min(DATA_PER_PROGRAM, len(datas)))
            yield p.text, p.ordered, p.types, rng.choice(schemas), sub

    workers = max(2, min(8, os.cpu_count() or 2))
    found = None
    with ThreadPoolExecutor(workers) as pool:
        it = cases()
        running = set()
        while time.time() < deadline and found is None:
            while len(running) < workers * 2:
                running.add(pool.submit(ev.check, *next(it)))
            done, running = wait(running, timeout=1, return_when=FIRST_COMPLETED)
            for fu in done:
                e = fu.exception()
                if isinstance(e, Defect):
                    found = e
                    break
                if e is not None:
                    raise e
        for fu in running:
            fu.cancel()
    s = ev.stats
    print(f"seed {seed}: {s['programs']} programs, {s['compared']} runs compared "
          f"({s['nonempty']} non-empty), {time.time() - t0:.0f} s", file=sys.stderr)
    if found:
        report(found, ev)
        return 1
    print("no defects found")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
