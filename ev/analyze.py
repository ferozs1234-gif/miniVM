"""Does a program set its output order?

The order is set when the OUT columns come out of a SORT or TOPK, through any
number of filters (IDX), cuts (SLICE), gathers and element-wise steps. Rows
straight from a table, a join or a group without an earlier sort are in no
order the program chose, so they are compared as multisets.
"""
import re


def _ops(text):
    for raw in text.splitlines():
        line, q = [], False
        for c in raw:
            if c == "'":
                q = not q
            if c == ";" and not q:
                break
            line.append(c)
        line = "".join(line).strip()
        if not line:
            continue
        parts = re.split(r"[ \t]+", line, maxsplit=1)
        args = [a.strip() for a in re.split(r",(?=(?:[^']*'[^']*')*[^']*$)", parts[1])] if len(parts) > 1 else []
        yield parts[0].upper(), args


def ordered(text):
    od = {}
    out = []
    for op, a in _ops(text):
        first = lambda xs: any(od.get(x.split()[0], False) for x in xs)
        if op == "OUT":
            out = a
            continue
        if op in ("SORT", "TOPK"):
            od[a[0]] = True
        elif op in ("HJOIN", "NLJOIN"):
            od[a[0]] = od[a[1]] = False
        elif op == "LOAD":
            od[a[0]] = False
        elif op == "GATHER":
            od[a[0]] = od.get(a[2], False)
        else:
            od[a[0]] = first(a[1:])
    return any(od.get(x, False) for x in out)
