"""Random, well-typed MiniVM programs over a schema.

Programs look like the ones an SQL front end emits: scan a table, compute
columns, filter, join along refs (or any same-typed columns), group, run the
"count of better rows" and "correlated aggregate" self-join idioms, sort, cut
with SLICE/TOPK, output. They also carry the waste an optimizer goes after
(dead loads, checks the schema proves, NULL checks on not-null columns), so
the optimizer's rules actually fire.

`Program.ordered` says whether the output order is set by the program: the
final rows come out of a SORT/TOPK (through filters, cuts and gathers).
`Program.types` gives each OUT column's type, for value comparison.
"""
import random

NUMS = ("INT", "NUM")
LIT = {
    "INT": ["0", "1", "2", "-1", "3", "5", "10", "300"],
    "NUM": ["0.0", "1.00", "0.5", "2.5", "10.0", "300.00", "-1.5"],
    "STR": ["'open'", "''", "'OPEN'", "'closed'", "'a'", "'shipped'"],
    "DATE": ["#2023-01-01#", "#2024-01-01#", "#2023-06-30#"],
    "BOOL": ["TRUE", "FALSE"],
}


class Program:
    def __init__(self, text, ordered, types):
        self.text, self.ordered, self.types = text, ordered, types


class Rows:
    """A row set: registers of equal length, and whether its order is set."""

    def __init__(self, regs, ordered, table=None):
        self.regs = dict(regs)  # name -> type
        self.ordered = ordered
        self.table = table


class Gen:
    def __init__(self, schema, rng):
        self.S = {t.lower(): v for t, v in schema.items()}
        self.r = rng
        self.lines = []
        self.n = 0

    # -- helpers ------------------------------------------------------------
    def reg(self):
        self.n += 1
        return f"r{self.n}"

    def emit(self, op, *args):
        self.lines.append(f"{op} " + ", ".join(args))

    def of(self, rows, *types):
        c = [k for k, t in rows.regs.items() if t in types]
        return self.r.choice(c) if c else None

    def lit(self, ty):
        if self.r.random() < 0.08:
            return "NULL"
        return self.r.choice(LIT.get(ty, ["NULL"]))

    def operand(self, rows, ty):
        fam = NUMS if ty in NUMS else (ty,)
        x = self.of(rows, *fam)
        if x is None or self.r.random() < 0.4:
            return self.lit(ty if ty in LIT else "INT")
        return x

    # -- scan ---------------------------------------------------------------
    def scan(self, t):
        T = self.S[t]
        regs = {}
        cols = T["columns"]
        pick = [c for c in cols if self.r.random() < 0.8] or cols[:1]
        for c in pick:
            d = self.reg()
            self.emit("LOAD", d, f"{t}.{c['name']}")
            regs[d] = c["type"]
        rows = Rows(regs, False, t)
        rows.cols = {d: c["name"] for d, c in zip(regs, pick)}
        return rows

    # -- element-wise ---------------------------------------------------------
    def compute(self, rows):
        r = self.r
        kinds = ["cmp", "cmp", "arith", "logic", "str", "date", "null", "if"]
        k = r.choice(kinds)
        d = self.reg()
        if k == "cmp":
            ty = r.choice(["INT", "NUM", "STR", "DATE"])
            a = self.of(rows, *(NUMS if ty in NUMS else (ty,)))
            if a is None:
                return None
            b = self.operand(rows, rows.regs[a])
            self.emit(r.choice(["EQ", "NE", "LT", "LE", "GT", "GE", "IS"]), d, a, b)
            rows.regs[d] = "BOOL"
        elif k == "arith":
            a = self.of(rows, *NUMS)
            if a is None:
                return None
            op = r.choice(["ADD", "SUB", "MUL", "DIV", "NEG", "TRUNC", "IDIV", "MOD", "WRAP"])
            if op in ("IDIV", "MOD", "WRAP") and rows.regs[a] != "INT":
                op = "ADD"
            if op in ("NEG", "TRUNC", "WRAP"):
                self.emit(op, d, a)
                ty = "INT" if op in ("TRUNC", "WRAP") else rows.regs[a]
            else:
                if op in ("IDIV", "MOD"):
                    b = self.of(rows, "INT") if r.random() < 0.5 else r.choice(["0", "2", "3", "-1"])
                else:
                    b = self.operand(rows, "INT")
                    if b == "NULL" or b.startswith("'"):
                        b = "2"
                self.emit(op, d, a, b)
                bt = rows.regs.get(b, "NUM" if "." in b else "INT")
                ty = "NUM" if op == "DIV" else ("INT" if rows.regs[a] == "INT" and bt == "INT" else "NUM")
            rows.regs[d] = ty
        elif k == "logic":
            a = self.of(rows, "BOOL")
            if a is None:
                return None
            op = r.choice(["AND", "OR", "NOT"])
            if op == "NOT":
                self.emit(op, d, a)
            else:
                b = self.of(rows, "BOOL") if r.random() < 0.7 else r.choice(["TRUE", "FALSE", "NULL"])
                self.emit(op, d, a, b)
            rows.regs[d] = "BOOL"
        elif k == "str":
            a = self.of(rows, "STR")
            if a is None:
                return None
            op = r.choice(["UPPER", "RTRIM", "TRIM", "NULLIFE", "LEFT", "SUBSTR", "LEN", "CAT"])
            if op == "LEFT":
                self.emit(op, d, a, str(r.randint(0, 3)))
            elif op == "SUBSTR":
                self.emit(op, d, a, str(r.randint(1, 3)), str(r.randint(0, 3)))
            elif op == "CAT":
                self.emit(op, d, a, self.operand(rows, "STR"))
            else:
                self.emit(op, d, a)
            rows.regs[d] = "INT" if op == "LEN" else "STR"
        elif k == "date":
            a = self.of(rows, "DATE")
            if a is None:
                return None
            op = r.choice(["YEAR", "MONTH", "DAY", "DOW", "DATEADD", "DATEDIFF"])
            if op == "DATEADD":
                self.emit(op, d, a, str(r.choice([-30, 0, 1, 365])))
                rows.regs[d] = "DATE"
            elif op == "DATEDIFF":
                self.emit(op, d, a, self.operand(rows, "DATE"))
                rows.regs[d] = "INT"
            else:
                self.emit(op, d, a)
                rows.regs[d] = "INT"
        elif k == "null":
            a = r.choice(list(rows.regs))
            op = r.choice(["ISNULL", "NVL", "NULLIF"])
            if op == "ISNULL":
                self.emit(op, d, a)
                rows.regs[d] = "BOOL"
            else:
                ty = rows.regs[a]
                self.emit(op, d, a, self.operand(rows, ty) if ty in LIT else "NULL")
                rows.regs[d] = ty
        else:
            c = self.of(rows, "BOOL")
            a = r.choice(list(rows.regs))
            if c is None:
                return None
            ty = rows.regs[a]
            b = self.of(rows, ty) or self.lit(ty)
            self.emit("IF", d, c, a, b)
            rows.regs[d] = ty
        return d

    def pred(self, rows):
        """A BOOL register of `rows`, built from a few comparisons."""
        for _ in range(6):
            d = self.compute(rows)
            if d and rows.regs[d] == "BOOL":
                break
        b = [k for k, t in rows.regs.items() if t == "BOOL"]
        if not b:
            return None
        p = self.r.choice(b)
        if len(b) > 1 and self.r.random() < 0.5:
            d = self.reg()
            self.emit(self.r.choice(["AND", "OR"]), d, p, self.r.choice(b))
            rows.regs[d] = "BOOL"
            p = d
        return p

    # -- row-set operations -------------------------------------------------
    def carry(self, rows, idx, ordered, keep=None):
        regs = {}
        names = list(rows.regs)
        if keep is None:
            keep = [x for x in names if self.r.random() < 0.85] or names[:1]
        for x in keep:
            d = self.reg()
            self.emit("GATHER", d, x, idx)
            regs[d] = rows.regs[x]
        return Rows(regs, ordered)

    def filter(self, rows):
        p = self.pred(rows)
        if p is None:
            return rows
        i = self.reg()
        self.emit("IDX", i, p)
        return self.carry(rows, i, rows.ordered)

    def join(self, rows):
        r = self.r
        t2 = r.choice(list(self.S))
        other = self.scan(t2)
        pairs = [(a, b) for a, ta in rows.regs.items() for b, tb in other.regs.items()
                 if ta == tb and ta in ("INT", "STR", "DATE") or (ta in NUMS and tb in NUMS)]
        if not pairs:
            return rows
        a, b = r.choice(pairs)
        li, ri = self.reg(), self.reg()
        extra = [", NULLEQ"] if r.random() < 0.15 else [""]
        self.lines.append(f"{r.choice(['HJOIN', 'HJOIN', 'NLJOIN'])} {li}, {ri}, {a}, {b}{extra[0]}")
        left = self.carry(rows, li, False)
        right = self.carry(other, ri, False)
        left.regs.update(right.regs)
        return left

    def group(self, rows):
        r = self.r
        g = self.reg()
        if r.random() < 0.2:
            self.emit("GALL", g, r.choice(list(rows.regs)))
            keys = []
        else:
            cand = [k for k, t in rows.regs.items() if t != "BOOL"] or list(rows.regs)
            keys = r.sample(cand, min(len(cand), r.choice([1, 1, 2])))
            self.emit("GROUP", g, *keys)
        regs = {}
        f = self.reg()
        self.emit("GFIRST", f, g)
        for k in keys:
            d = self.reg()
            self.emit("GATHER", d, k, f)
            regs[d] = rows.regs[k]
        for _ in range(r.randint(1, 3)):
            d = self.reg()
            op = r.choice(["GCOUNT", "GCOUNTV", "GSUM", "GMIN", "GMAX"])
            if op == "GCOUNT":
                self.emit(op, d, g)
                regs[d] = "INT"
                continue
            x = self.of(rows, *NUMS) if op == "GSUM" else r.choice(list(rows.regs))
            if x is None:
                continue
            self.emit(op, d, g, x)
            regs[d] = "INT" if op == "GCOUNTV" else rows.regs[x]
        if not regs:
            d = self.reg()
            self.emit("GCOUNT", d, g)
            regs[d] = "INT"
        return Rows(regs, rows.ordered)

    def sortkeys(self, rows):
        cand = [k for k, t in rows.regs.items()]
        ks = self.r.sample(cand, min(len(cand), self.r.choice([1, 1, 2, 3])))
        return [f"{k} {self.r.choice(['ASC', 'DESC'])} {self.r.choice(['NF', 'NL'])}" for k in ks]

    def sort(self, rows):
        p = self.reg()
        keys = self.sortkeys(rows)
        if self.r.random() < 0.35:
            self.emit("TOPK", p, str(self.r.choice([0, 1, 2, 3, 5, 10])), *keys)
        else:
            self.emit("SORT", p, *keys)
        out = self.carry(rows, p, True)
        if self.r.random() < 0.3:
            n = str(self.r.choice([1, 2, 3, 5]))
            regs = {}
            for x, t in out.regs.items():
                d = self.reg()
                self.emit("SLICE", d, x, n)
                regs[d] = t
            out = Rows(regs, True)
        return out

    def selfjoin(self, rows):
        """'For each row, look at every row with the same key' idioms."""
        r = self.r
        keys = [k for k, t in rows.regs.items() if t in ("STR", "INT", "DATE")]
        vals = [k for k, t in rows.regs.items() if t in ("INT", "NUM", "DATE", "STR")]
        if not keys or not vals:
            return rows
        k, x = r.choice(keys), r.choice(vals)
        L, R = self.reg(), self.reg()
        self.emit("HJOIN", L, R, k, k)
        xl, xr = self.reg(), self.reg()
        self.emit("GATHER", xl, x, L)
        self.emit("GATHER", xr, x, R)
        g = self.reg()
        self.emit("GROUP", g, L)
        agg = self.reg()
        if r.random() < 0.5:
            # count of better rows, maybe with a tie-break on a second column
            hit = self.reg()
            self.emit(r.choice(["LT", "GT"]), hit, xr, xl)
            if r.random() < 0.5:
                y = r.choice(vals)
                yl, yr, eq, lt, a2, o = (self.reg() for _ in range(6))
                self.emit("GATHER", yl, y, L)
                self.emit("GATHER", yr, y, R)
                self.emit("EQ", eq, xr, xl)
                self.emit(r.choice(["LT", "GT"]), lt, yr, yl)
                self.emit("AND", a2, eq, lt)
                self.emit("OR", o, hit, a2)
                hit = o
            one = self.reg()
            self.emit("IF", one, hit, "1", "0")
            self.emit("GSUM", agg, g, one)
            aty = "INT"
        else:
            op = r.choice(["GMAX", "GMIN", "GCOUNTV"] + (["GSUM"] if rows.regs[x] in NUMS else []))
            self.emit(op, agg, g, xr)
            aty = "INT" if op == "GCOUNTV" else rows.regs[x]
        f, pos = self.reg(), self.reg()
        self.emit("GFIRST", f, g)
        self.emit("GATHER", pos, L, f)
        out = self.carry(rows, pos, rows.ordered)
        out.regs[agg] = aty
        if aty == "INT" and r.random() < 0.6:
            m, i = self.reg(), self.reg()
            self.emit("LT", m, agg, str(r.choice([1, 2, 3])))
            self.emit("IDX", i, m)
            out = self.carry(out, i, out.ordered, keep=list(out.regs))
        return out

    def waste(self, rows):
        """Checks the schema proves true, the kind an optimizer may drop."""
        T = self.S.get(rows.table or "", {})
        cols = getattr(rows, "cols", {})
        nn = set(T.get("key", [])) | set(T.get("not_null", []))
        for d, c in cols.items():
            if c in nn and self.r.random() < 0.5:
                a, b = self.reg(), self.reg()
                self.emit("ISNULL", a, d)
                self.emit("NOT", b, a)
                rows.regs[b] = "BOOL"
            if c in (T.get("check") or {}) and self.r.random() < 0.5:
                lo, hi = T["check"][c]
                if lo is not None:
                    a = self.reg()
                    self.emit("GE", a, d, str(lo))
                    rows.regs[a] = "BOOL"

    # -- whole program ------------------------------------------------------
    def program(self):
        r = self.r
        rows = self.scan(r.choice(list(self.S)))
        self.waste(rows)
        steps = r.randint(1, 6)
        for _ in range(steps):
            k = r.choice(["compute", "compute", "filter", "filter", "join", "group", "sort", "selfjoin"])
            if k == "compute":
                self.compute(rows)
            elif k == "filter":
                rows = self.filter(rows)
            elif k == "join" and len(self.lines) < 60:
                rows = self.join(rows)
            elif k == "group":
                rows = self.group(rows)
            elif k == "sort":
                rows = self.sort(rows)
            elif k == "selfjoin":
                rows = self.selfjoin(rows)
        if r.random() < 0.5:
            rows = self.sort(rows)
        outs = r.sample(list(rows.regs), min(len(rows.regs), r.randint(1, 4)))
        self.emit("OUT", *outs)
        return Program("\n".join(self.lines) + "\n", rows.ordered, [rows.regs[o] for o in outs])


def generate(schema, seed):
    return Gen(schema, random.Random(seed)).program()
