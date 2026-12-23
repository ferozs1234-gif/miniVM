"""Static type, length and cycle estimation for MiniVM programs.

Used by the optimizer to decide between candidate rewrites. Lengths are
estimates built from schema stats; `cls` is an exact structural length class:
two registers with equal `cls` always have equal length.
"""
import math
import re

from prog import REG, KEYWORDS

CMP = {"EQ", "NE", "LT", "LE", "GT", "GE", "IS"}
NOSTR = {"ISNULL", "NVL", "IF", "NULLIF", "NULLIFE"}
INT_RES = {"IDIV", "MOD", "WRAP", "TRUNC", "LEN", "YEAR", "MONTH", "DAY", "DOW", "DATEDIFF"}
STR_RES = {"UPPER", "RTRIM", "TRIM", "LEFT", "SUBSTR", "CAT"}
BOOL_RES = CMP | {"AND", "OR", "NOT", "ISNULL"}
COST_BASE = {"DIV": 6, "IDIV": 6, "MOD": 6, "TRUNC": 2, "YEAR": 2, "MONTH": 2,
             "DAY": 2, "DOW": 2, "DATEADD": 2, "DATEDIFF": 2}


class Schema:
    def __init__(self, raw):
        self.t = {}
        for tn, t in (raw or {}).items():
            cols = {}
            st = (t.get("stats") or {})
            rows = st.get("rows", 1000)
            sc = st.get("columns") or {}
            keys = [k.lower() for k in t.get("key", [])]
            nn = set(keys) | {k.lower() for k in t.get("not_null", [])}
            for c in t.get("columns", []):
                n = c["name"].lower()
                s = None
                for k, v in sc.items():
                    if k.lower() == n:
                        s = v
                s = s or {}
                uniq = (len(keys) == 1 and keys[0] == n) or (
                    s.get("distinct") == rows and s.get("nulls", 1) == 0 and rows > 0 and (len(keys) == 1 and keys[0] == n))
                cols[n] = dict(ty=c["type"], ndv=s.get("distinct"), avgb=s.get("avg_bytes", 8.0),
                               uniq=uniq, nulls=s.get("nulls", 0), notnull=n in nn)
            self.t[tn.lower()] = dict(rows=rows, cols=cols)


def lit_info(a):
    a = a.strip()
    u = a.upper()
    if a.startswith("'"):
        return dict(lit=True, ty="STR", avgb=float(len(a) - 2), v=a)
    if a.startswith("#"):
        return dict(lit=True, ty="DATE", avgb=0.0, v=a)
    if u in ("TRUE", "FALSE"):
        return dict(lit=True, ty="BOOL", avgb=0.0, v=a)
    if u == "NULL":
        return dict(lit=True, ty="NULL", avgb=0.0, v=a)
    if re.match(r"^-?\d+$", a):
        return dict(lit=True, ty="INT", avgb=0.0, v=a)
    return dict(lit=True, ty="NUM", avgb=0.0, v=a)


def is_reg(a):
    return bool(REG.match(a)) and a.upper() not in KEYWORDS


class Analyzer:
    def __init__(self, schema):
        self.S = schema
        self.info = {}
        self.cost = 0.0

    def get(self, a):
        if is_reg(a):
            return self.info.get(a) or dict(kind="col", len=1000.0, ty="?", avgb=8.0, cls=("U", a), ndv=None)
        return lit_info(a)

    def add(self, ins):
        c = self._step(ins)
        self.cost += c
        return c

    def _set(self, d, **kw):
        kw.setdefault("kind", "col")
        kw.setdefault("ndv", None)
        kw.setdefault("avgb", 0.0)
        kw.setdefault("ty", "?")
        self.info[d] = kw

    def _step(self, ins):
        op, A, D = ins.op, ins.args, ins.dests
        g = self.get
        if op == "OUT":
            return 4
        if op == "LOAD":
            t, c = A[0].split(".")
            T = self.S.t.get(t.lower())
            if T and c.lower() in T["cols"]:
                ci = T["cols"][c.lower()]
                n = float(T["rows"])
                self._set(D[0], len=n, ty=ci["ty"], avgb=float(ci["avgb"] or 0) if ci["ty"] == "STR" else 0.0,
                          cls=("T", t.lower()), ndv=ci["ndv"], uniq=bool(ci["uniq"]), base=(t.lower(), c.lower()),
                          notnull=ci["notnull"])
            else:
                n = 1000.0
                self._set(D[0], len=n, cls=("T", t.lower()))
            return 4 + n
        if op in ("EQ", "NE", "LT", "LE", "GT", "GE", "IS", "AND", "OR", "NOT", "ISNULL", "NVL", "IF", "NULLIF",
                  "NULLIFE", "UPPER", "RTRIM", "TRIM", "LEFT", "SUBSTR", "LEN", "CAT", "ADD", "SUB", "MUL", "DIV",
                  "IDIV", "MOD", "NEG", "WRAP", "TRUNC", "YEAR", "MONTH", "DAY", "DOW", "DATEADD", "DATEDIFF"):
            return self._elem(ins)
        if op == "FILL":
            s = g(A[1])
            self._set(D[0], len=s["len"], cls=s["cls"], ty=lit_info(A[0])["ty"], avgb=lit_info(A[0])["avgb"])
            return 4 + s["len"]
        if op == "IOTA":
            s = g(A[0])
            self._set(D[0], len=s["len"], cls=s["cls"], ty="INT")
            return 4 + s["len"]
        if op == "IDX":
            s = g(A[0])
            sel = s.get("sel", 0.5)
            n = max(1.0, s["len"] * sel)
            self._set(D[0], len=n, cls=("X", D[0]), ty="INT")
            return 4 + s["len"]
        if op == "GATHER":
            s, i = g(A[0]), g(A[1])
            n = i["len"]
            self._set(D[0], len=n, cls=("I", i["cls"]), ty=s["ty"], avgb=s["avgb"],
                      ndv=None if s["ndv"] is None else min(s["ndv"], n), notnull=bool(s.get("notnull")))
            return 4 + n
        if op == "SLICE":
            s = g(A[0])
            n = min(s["len"], float(A[1]))
            self._set(D[0], len=n, cls=("S", D[0]), ty=s["ty"], avgb=s["avgb"], ndv=s["ndv"])
            return 4 + n
        if op in ("SORT", "TOPK"):
            keys = A if op == "SORT" else A[1:]
            k0 = g(keys[0].split()[0])
            n = k0["len"]
            kb = sum(g(k.split()[0])["avgb"] for k in keys) / max(1, len(keys))
            cmp_cost = 2 + kb
            if op == "SORT":
                self._set(D[0], len=n, cls=k0["cls"], ty="INT", sorted_of=ins)
                return 4 + 2 * n + n * max(1.0, math.log2(max(n, 2))) * cmp_cost
            k = min(n, float(A[0]))
            self._set(D[0], len=k, cls=("K", D[0]), ty="INT")
            return 4 + 2 * n + n * max(1.0, math.log2(max(k, 2))) * cmp_cost + k
        if op in ("NLJOIN", "HJOIN"):
            lk, rk = g(A[0]), g(A[1])
            ll, lr = lk["len"], rk["len"]
            if rk.get("uniq"):
                out = ll * (1.0 if True else 0)
            elif lk.get("uniq"):
                out = lr
            else:
                nd = max(lk["ndv"] or 0, rk["ndv"] or 0)
                if not nd and A[0] == A[1]:
                    nd = max(1.0, ll ** 0.5)  # self-join on an unknown key
                out = ll * lr / nd if nd else max(ll, lr)
            out = max(1.0, out)
            cls = ("J", D[0])
            self._set(D[0], len=out, cls=cls, ty="INT")
            self._set(D[1], len=out, cls=cls, ty="INT")
            if op == "NLJOIN":
                return 4 + ll * lr * (1 + min(lk["avgb"], rk["avgb"])) + 2 * out
            return 4 + ll * (6 + lk["avgb"]) + lr * (6 + rk["avgb"]) + 2 * out
        if op == "GROUP":
            ks = [g(a) for a in A]
            n = ks[0]["len"]
            ng = n
            nd = 1.0
            for k in ks:
                nd *= (k["ndv"] if k.get("ndv") else max(1.0, n ** 0.5))
            ng = max(1.0, min(n, nd))
            self._set(D[0], kind="gs", len=n, cls=ks[0]["cls"], ng=ng)
            return 4 + n * (6 + sum(k["avgb"] for k in ks))
        if op == "GALL":
            s = g(A[0])
            self._set(D[0], kind="gs", len=s["len"], cls=s["cls"], ng=1.0)
            return 4 + s["len"]
        gs = g(A[0]) if A else None
        if op == "GID":
            self._set(D[0], len=gs["len"], cls=gs["cls"], ty="INT")
            return 4 + gs["len"]
        if op in ("GFIRST", "GCOUNT"):
            self._set(D[0], len=gs["ng"], cls=("G", gs["cls"], A[0]), ty="INT")
            return 4 + gs["len"] * (1 if op == "GFIRST" else 2)
        if op in ("GCOUNTV", "GSUM", "GMIN", "GMAX"):
            s = g(A[1])
            ty = "INT" if op == "GCOUNTV" else s["ty"]
            self._set(D[0], len=gs["ng"], cls=("G", gs["cls"], A[0]), ty=ty, avgb=s["avgb"] if op in ("GMIN", "GMAX") else 0.0)
            return 4 + gs["len"] * 2 + (gs["len"] * s["avgb"] if op in ("GMIN", "GMAX") else 0)
        return 4

    def _elem(self, ins):
        op, A, D = ins.op, ins.args, ins.dests
        vals = [self.get(a) for a in A]
        regs = [v for v in vals if not v.get("lit")]
        rv = regs[0] if regs else dict(len=1.0, cls=("L",), ty="?")
        n = rv["len"]
        t = [v["ty"] for v in vals]
        if op in BOOL_RES:
            ty = "BOOL"
        elif op in INT_RES:
            ty = "INT"
        elif op in STR_RES:
            ty = "STR"
        elif op in ("ADD", "SUB", "MUL"):
            ty = "INT" if t[0] == "INT" and t[1] == "INT" else ("NUM" if "?" not in t[:2] else "?")
        elif op == "DIV":
            ty = "NUM"
        elif op in ("NEG", "NULLIFE"):
            ty = t[0]
        elif op == "NULLIF":
            ty = t[0]
        elif op == "DATEADD":
            ty = "DATE"
        elif op == "NVL":
            ty = t[0] if t[0] == t[1] else "?"
        elif op == "IF":
            ty = t[1] if t[1] == t[2] else "?"
        else:
            ty = "?"
        # result bytes
        if op in ("UPPER", "RTRIM", "TRIM"):
            rb = vals[0]["avgb"]
        elif op in ("LEFT", "SUBSTR"):
            rb = min(vals[0]["avgb"], float(A[-1]) if op == "SUBSTR" else float(A[1]))
        elif op == "CAT":
            rb = vals[0]["avgb"] + vals[1]["avgb"]
        elif op in ("NULLIFE", "NULLIF"):
            rb = vals[0]["avgb"]
        elif op == "NVL":
            rb = max(vals[0]["avgb"], vals[1]["avgb"])
        elif op == "IF":
            rb = max(vals[1]["avgb"], vals[2]["avgb"])
        else:
            rb = 0.0
        sel = None
        if ty == "BOOL":
            if op in ("EQ", "IS") and len(vals) == 2:
                col = [v for v in vals if not v.get("lit")]
                nd = col[0].get("ndv") if col else None
                sel = 1.0 / nd if nd else 0.1
            elif op == "NE":
                sel = 0.9
            elif op in ("LT", "LE", "GT", "GE"):
                sel = 0.33
            elif op == "AND":
                sel = vals[0].get("sel", 0.5) * vals[1].get("sel", 0.5)
            elif op == "OR":
                a, b = vals[0].get("sel", 0.5), vals[1].get("sel", 0.5)
                sel = a + b - a * b
            elif op == "NOT":
                sel = 1 - vals[0].get("sel", 0.5)
            else:
                sel = 0.5
        # a function of one column has at most that column's distinct values
        ndv = rv.get("ndv") if len(regs) == 1 and op not in BOOL_RES else None
        self._set(D[0], len=n, cls=rv["cls"], ty=ty, avgb=rb, ndv=ndv, **({"sel": sel} if sel is not None else {}))
        base = COST_BASE.get(op, 1)
        if op in CMP:
            by = min(vals[0]["avgb"], vals[1]["avgb"])
        elif op == "LEN":
            by = vals[0]["avgb"]
        elif op in NOSTR:
            by = 0.0
        else:
            by = sum(v["avgb"] for v in vals) + rb
        return 4 + n * (base + by)


def total_cost(prog, schema):
    a = Analyzer(schema)
    for ins in prog:
        a.add(ins)
    return a.cost
