"""Streaming rewrite pass: late materialization (gather composition), predicate
sinking onto base columns, sort/filter commuting, SLICE/TOPK rules.

Input must be SSA. Output is SSA with fresh `w<N>` names (CSE applied on emit).
Every rule preserves results on error-free inputs; a rule that evaluates an
operation on more rows than the original is only used for operations that
cannot raise errors for the operand types (see `total`).
"""
from prog import Ins, REG, KEYWORDS
from cost import Analyzer, is_reg, CMP

FAM = {"INT": "n", "NUM": "n", "STR": "s", "DATE": "d", "BOOL": "b"}


def comparable(a, b):
    if a == "NULL" or b == "NULL":
        return True
    return a in FAM and b in FAM and FAM[a] == FAM[b]


def total(op, t):
    """True if `op` over operand types `t` can never raise an error."""
    N = ("NULL",)
    if op in CMP or op == "NULLIF":
        return comparable(t[0], t[1])
    if op in ("AND", "OR"):
        return all(x in ("BOOL", "NULL") for x in t)
    if op == "NOT":
        return t[0] in ("BOOL", "NULL")
    if op in ("ISNULL", "NVL"):
        return True
    if op == "IF":
        return t[0] in ("BOOL", "NULL")
    if op in ("NULLIFE", "UPPER", "RTRIM", "TRIM", "LEFT", "SUBSTR", "LEN"):
        return t[0] in ("STR", "NULL")
    if op == "CAT":
        return all(x in ("STR", "NULL") for x in t)
    if op in ("YEAR", "MONTH", "DAY", "DOW"):
        return t[0] in ("DATE", "NULL")
    if op == "DATEDIFF":
        return all(x in ("DATE", "NULL") for x in t)
    return False


ELEM_TOTAL = {"EQ", "NE", "LT", "LE", "GT", "GE", "IS", "AND", "OR", "NOT", "ISNULL", "NVL", "IF", "NULLIF",
              "NULLIFE", "UPPER", "RTRIM", "TRIM", "LEFT", "SUBSTR", "LEN", "CAT", "YEAR", "MONTH", "DAY", "DOW",
              "DATEDIFF"}


class Builder:
    def __init__(self, schema, mode="always"):
        self.an = Analyzer(schema)
        self.out = []
        self.defs = {}
        self.seen = {}
        self.n = 0
        self.mode = mode

    def info(self, r):
        return self.an.get(r)

    def emit(self, op, args, nd=1):
        key = (op, tuple(args))
        if key in self.seen:
            d = self.seen[key]
            return d[0] if nd == 1 else d
        ds = []
        for _ in range(nd):
            self.n += 1
            ds.append(f"w{self.n}")
        ins = Ins(op, ds, list(args))
        self.out.append(ins)
        self.an.add(ins)
        for d in ds:
            self.defs[d] = ins
        if op != "OUT":
            self.seen[key] = ds
        return ds[0] if nd == 1 else ds

    # ---- gather with rules -------------------------------------------------
    def G(self, s, idx):
        I = self.info
        ds, di = self.defs.get(s), self.defs.get(idx)
        if di is not None and di.op == "IOTA" and I(s)["cls"] == I(idx)["cls"]:
            return s
        if di is not None and di.op == "SLICE":
            dd = self.defs.get(di.args[0])
            if dd is not None and dd.op == "IOTA" and I(s)["cls"] == I(di.args[0])["cls"]:
                return self.S(s, di.args[1])
        # sort then filter -> filter then sort
        if ds is not None and ds.op == "SORT" and di is not None and di.op == "IDX":
            mk = self.defs.get(di.args[0])
            if mk is not None and mk.op == "GATHER" and mk.args[1] == s:
                m = mk.args[0]
                if I(m)["cls"] == I(ds.args[0].split()[0])["cls"]:
                    q = self.emit("IDX", [m])
                    keys = []
                    for k in ds.args:
                        p = k.split()
                        keys.append(" ".join([self.G(p[0], q)] + p[1:]))
                    p2 = self.emit("SORT", keys)
                    return self.G(q, p2)
        if ds is not None and ds.op == "GATHER":
            i0 = ds.args[1]
            if self.mode == "always" or I(idx)["len"] <= I(i0)["len"]:
                n = self.G(i0, idx)
                return self.G(ds.args[0], n)
        return self.emit("GATHER", [s, idx])

    # ---- slice with rules --------------------------------------------------
    def S(self, s, n):
        ds = self.defs.get(s)
        nn = int(n)
        if ds is not None:
            if ds.op == "GATHER":
                return self.G(ds.args[0], self.S(ds.args[1], n))
            if ds.op == "SORT":
                return self.emit("TOPK", [str(nn)] + ds.args)
            if ds.op == "SLICE":
                return self.S(ds.args[0], str(min(nn, int(ds.args[1]))))
            if ds.op == "TOPK":
                return self.S_topk(ds, nn)
        return self.emit("SLICE", [s, str(nn)])

    def S_topk(self, ds, nn):
        return self.emit("TOPK", [str(min(nn, int(ds.args[0])))] + ds.args[1:])

    # ---- predicate sinking ---------------------------------------------------
    def try_sink(self, ins):
        if ins.op not in ELEM_TOTAL:
            return None
        regs = ins.reads()
        if not regs:
            return None
        idx = None
        m = {}
        for r in regs:
            d = self.defs.get(r)
            if d is None or d.op != "GATHER":
                return None
            if idx is None:
                idx = d.args[1]
            elif d.args[1] != idx:
                return None
            m[r] = d.args[0]
        srcs = [self.info(s) for s in m.values()]
        c0 = srcs[0]["cls"]
        if any(s["cls"] != c0 for s in srcs):
            return None
        if any(s.get("kind") != "col" for s in srcs):
            return None
        if not srcs[0]["len"] <= self.info(idx)["len"]:
            return None
        types = []
        for a in ins.args[: (1 if ins.op in ("LEFT", "SUBSTR") else len(ins.args))]:
            if is_reg(a):
                types.append(self.info(m.get(a, a))["ty"])
            else:
                types.append(self.info(a)["ty"])
        if not total(ins.op, types):
            return None
        new = Ins(ins.op, [], list(ins.args))
        new.rename_reads(m)
        m0 = self.emit(ins.op, new.args)
        return self.G(m0, idx)


def rewrite(prog, schema, mode="always"):
    B = Builder(schema, mode)
    ren = {}
    for ins in prog:
        ins = Ins(ins.op, list(ins.dests), list(ins.args))
        ins.rename_reads(ren)
        op = ins.op
        if op == "GATHER":
            ren[ins.dests[0]] = B.G(ins.args[0], ins.args[1])
        elif op == "SLICE":
            ren[ins.dests[0]] = B.S(ins.args[0], ins.args[1])
        elif op == "OUT":
            B.emit("OUT", ins.args, 0) if False else B.out.append(ins)
        else:
            r = B.try_sink(ins) if op in ELEM_TOTAL else None
            if r is not None:
                ren[ins.dests[0]] = r
            else:
                nd = len(ins.dests)
                res = B.emit(op, ins.args, nd)
                if nd == 1:
                    ren[ins.dests[0]] = res
                else:
                    for o, nw in zip(ins.dests, res):
                        ren[o] = nw
    return B.out
