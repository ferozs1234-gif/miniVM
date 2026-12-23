"""Replace quadratic self-joins ("for each row, look at every row of its group")
with linear or n log n plans.

Recognized shape (input must be SSA, after CSE):

    HJOIN  L, R, k, k [, NULLEQ]        ; every pair (i, j) with k[i] = k[j]
    GATHER xl, x, L / GATHER xr, x, R   ; values of row i / row j
    ...element-wise predicate on xl, xr...
    GROUP  G, L                          ; one group per row i, in order of i
    AGG    a, G, ...                     ; aggregate over the rows j of i's group
    GFIRST F, G
    GATHER P, L, F                       ; P = the rows i that have a pair

Every row i with a non-NULL key pairs with itself, so P is exactly the rows
with a non-NULL key (all rows with NULLEQ), in order. The aggregates become:

* AGG over xr (GMIN/GMAX/GSUM/GCOUNTV) or GCOUNT: a plain per-key aggregate,
  GROUP k + AGG + GID, then read at P. Group members come in the same order
  (j ascending), so GMIN/GMAX keep the same "first of equals".
* GSUM over IF(better(j, i), 1, 0), where better is a lexicographic strict
  order on columns of the same rows ("count of better rows"): a rank. Sort by
  (k, columns), the rank is the position of the row's run of equal values
  minus the start of its key's run; an inverse permutation maps it back.

Anything else in the pair domain (a filter over pairs, other uses of L or R)
makes the pass leave that join alone.
"""
from prog import Ins
from cost import Analyzer, is_reg

AGG = {"GMIN", "GMAX", "GSUM", "GCOUNTV"}
STRICT = {"LT": "ASC", "GT": "DESC"}  # op(xr, xl): j better when x_j < x_i -> ASC
FLIP = {"ASC": "DESC", "DESC": "ASC"}
ORDERED = {"INT", "NUM", "STR", "DATE", "BOOL"}


def selfjoin(prog, schema):
    for _ in range(4):
        new = _once(prog, schema)
        if new is None:
            return prog
        prog = new
    return prog


def _once(prog, schema):
    an = Analyzer(schema)
    for ins in prog:
        an.add(ins)
    defs, uses = {}, {}
    for n, ins in enumerate(prog):
        for d in ins.dests:
            defs[d] = ins
        for r in ins.reads():
            uses.setdefault(r, []).append(ins)
    for ins in prog:
        if ins.op in ("HJOIN", "NLJOIN") and ins.args[0] == ins.args[1] and ins.dests[0] != ins.dests[1]:
            r = _try(prog, ins, defs, uses, an)
            if r is not None:
                return r
    return None


class _Bail(Exception):
    pass


def _try(prog, join, defs, uses, an):
    try:
        return _rewrite(prog, join, defs, uses, an)
    except _Bail:
        return None


def _rewrite(prog, join, defs, uses, an):
    L, R = join.dests
    k = join.args[0]
    nulleq = any(a.upper() == "NULLEQ" for a in join.args[2:])
    I = an.get
    kcls = I(k)["cls"]
    if I(k)["ty"] not in ORDERED:
        raise _Bail
    side = {}     # pair-domain gather -> ("L"|"R", source column)
    pair = {L, R}
    group = None
    # 1. walk the pair domain
    work = [L, R]
    while work:
        r = work.pop()
        for u in uses.get(r, []):
            d = u.dests[0] if u.dests else None
            if u.op == "GATHER" and u.args[1] in (L, R) and u.args[0] not in pair:
                x = u.args[0]
                xi = I(x)
                if xi.get("kind") != "col" or xi["cls"] != kcls:
                    raise _Bail
                side[d] = ("L" if u.args[1] == L else "R", x)
                if d not in pair:
                    pair.add(d)
                    work.append(d)
            elif u.op == "GROUP" and u.args == [L]:
                if group not in (None, d):
                    raise _Bail
                group = d
            elif u.op == "GATHER":
                pass  # checked below (must be "read at GFIRST")
            elif u.op in ("EQ", "NE", "LT", "LE", "GT", "GE", "IS", "AND", "OR", "NOT", "ISNULL", "IF"):
                if d not in pair:
                    pair.add(d)
                    work.append(d)
            elif u.op in AGG or u.op == "GCOUNT":
                pass  # checked below
            else:
                raise _Bail
    if group is None:
        raise _Bail
    # 2. uses of the group set
    firsts, aggs = set(), []
    for u in uses.get(group, []):
        if u.op == "GFIRST":
            firsts.add(u.dests[0])
        elif u.op in AGG or u.op == "GCOUNT":
            aggs.append(u)
        else:
            raise _Bail
    # 3. every use of a pair-domain register that leaves the domain is replaceable
    reads_at_first = []
    for r in pair:
        for u in uses.get(r, []):
            if u.dests and u.dests[0] in pair:
                continue
            if u.op == "GROUP" and u.args == [L]:
                continue
            if u in aggs:
                continue
            if u.op == "GATHER" and u.args[1] in firsts and (u.args[0] == L or side.get(u.args[0], ("R",))[0] == "L"):
                reads_at_first.append(u)
                continue
            raise _Bail
    for f in firsts:
        for u in uses.get(f, []):
            if u not in reads_at_first:
                raise _Bail
    # 4. build the replacement
    E = _Emit(prog)
    if nulleq or I(k).get("notnull"):
        P = E("IOTA", [k])
    else:
        P = E("IDX", [E("NOT", [E("ISNULL", [k])])])
    ren = {}
    for u in reads_at_first:
        src = u.args[0]
        ren[u.dests[0]] = P if src == L else E("GATHER", [side[src][1], P])
    K = None
    for a in aggs:
        if a.op == "GCOUNT" or (a.op in AGG and side.get(a.args[1], ("L",))[0] == "R"):
            if K is None:
                K = E("GROUP", [k])
                kid = E("GID", [K])
            args = [K] if a.op == "GCOUNT" else [K, side[a.args[1]][1]]
            v = E("GATHER", [E(a.op, args), kid])
            ren[a.dests[0]] = E("GATHER", [v, P])
        elif a.op == "GSUM":
            ifi = defs.get(a.args[1])
            if ifi is None or ifi.op != "IF" or ifi.args[1:] != ["1", "0"]:
                raise _Bail
            cols = _better(ifi.args[0], defs, side)
            if not cols:
                raise _Bail
            if len(cols) > 1 and not all(I(x).get("notnull") for x, _ in cols):
                raise _Bail
            if any(I(x)["ty"] not in ORDERED for x, _ in cols):
                raise _Bail
            rank = _rank(E, k, cols, nulls_zero=len(cols) == 1 and not I(cols[0][0]).get("notnull"))
            ren[a.dests[0]] = E("GATHER", [rank, P])
        else:
            raise _Bail
    # 5. splice in, rename consumers, restore dependency order
    out = []
    for ins in prog:
        ins = Ins(ins.op, list(ins.dests), list(ins.args))
        ins.rename_reads(ren)
        out.append(ins)
    return _topo(out + E.code)


def _better(c, defs, side):
    """Columns [(x, dir)] such that c(j, i) is "row j sorts strictly before row i"."""
    d = defs.get(c)
    if d is None:
        return None
    if d.op in STRICT:
        a, b = side.get(d.args[0]), side.get(d.args[1])
        if not a or not b or a[1] != b[1] or a[0] == b[0]:
            return None
        dr = STRICT[d.op] if a[0] == "R" else FLIP[STRICT[d.op]]
        return [(a[1], dr)]
    if d.op == "OR":
        for p, q in ((0, 1), (1, 0)):
            head = _better(d.args[p], defs, side)
            if not head or len(head) != 1:
                continue
            rest = _tie(d.args[q], head[0][0], defs, side)
            if rest:
                out = list(head)
                for x, dr in rest:
                    if x not in [y for y, _ in out]:
                        out.append((x, dr))
                return out
    return None


def _tie(c, x, defs, side):
    """c = EQ(x_j, x_i) AND better(...): return the rest of the order."""
    d = defs.get(c)
    if d is None or d.op != "AND":
        return None
    for p, q in ((0, 1), (1, 0)):
        e = defs.get(d.args[p])
        if e is not None and e.op == "EQ":
            a, b = side.get(e.args[0]), side.get(e.args[1])
            if a and b and a[1] == b[1] == x and a[0] != b[0]:
                rest = _better(d.args[q], defs, side)
                if rest:
                    return rest
    return None


def _rank(E, k, cols, nulls_zero):
    keys = [f"{k} ASC NF"] + [f"{x} {dr} NL" for x, dr in cols]
    p = E("SORT", keys)
    ks = E("GATHER", [k, p])
    gk = E("GROUP", [ks])
    sk = E("GATHER", [E("GFIRST", [gk]), E("GID", [gk])])
    xs = [E("GATHER", [x, p]) for x, _ in cols]
    gt = E("GROUP", [ks] + xs)
    st = E("GATHER", [E("GFIRST", [gt]), E("GID", [gt])])
    rs = E("SUB", [st, sk])
    inv = E("SORT", [f"{p} ASC NF"])
    r = E("GATHER", [rs, inv])
    if nulls_zero:
        r = E("IF", [E("ISNULL", [cols[0][0]]), "0", r])
    return r


class _Emit:
    def __init__(self, prog):
        self.code = []
        self.n = 0
        self.seen = {}

    def __call__(self, op, args):
        key = (op, tuple(args))
        if key in self.seen:
            return self.seen[key]
        self.n += 1
        d = f"sj{id(self) % 9973}_{self.n}"
        self.code.append(Ins(op, [d], list(args)))
        self.seen[key] = d
        return d


def _topo(prog):
    """Stable dependency order; OUT stays last."""
    defs = {}
    for n, ins in enumerate(prog):
        for d in ins.dests:
            defs[d] = n
    done, out, seen = set(), [], set()

    def visit(n):
        if n in done:
            return
        if n in seen:
            raise _Bail
        seen.add(n)
        for r in prog[n].reads():
            if r in defs:
                visit(defs[r])
        done.add(n)
        out.append(prog[n])

    outs = [n for n, i in enumerate(prog) if i.op == "OUT"]
    for n in range(len(prog)):
        if prog[n].op != "OUT":
            visit(n)
    for n in outs:
        visit(n)
    return out
