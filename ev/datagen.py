#!/usr/bin/env python3
"""Random table sets that satisfy a schema's constraints, biased to edge cases:
NULLs, empty strings, trailing blanks, case variants, ties, 1.0 vs 1.00.

    datagen.py schema.json seed [max_rows] > data.json
"""
import json
import random
import sys

WORDS = ["open", "Open ", "OPEN", " open", "closed", "closed  ", "shipped", "", "a", "b", "ab"]


def num(r):
    v = r.choice([0, 1, 2, 5, 10, 99, 300, 1234])
    scale = r.choice([0, 1, 2])
    if r.random() < 0.5:
        return f"{v}.{'0' * scale}" if scale else f"{v}"
    return f"{v}.{r.randint(0, 99):02d}"


def date(r):
    return f"{r.choice([2022, 2023, 2023, 2024])}-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}"


def value(r, ty, lo=None, hi=None):
    if ty == "INT":
        a = int(lo) if lo is not None else -3
        b = int(hi) if hi is not None else 12
        return r.randint(a, b)
    if ty == "NUM":
        if lo is not None and hi is not None:
            a, b = int(round(float(lo) * 100)), int(round(float(hi) * 100))
            v = r.choice([a, b, r.randint(a, b), r.randint(a, b)])
            s = f"{v // 100}.{v % 100:02d}"
            return s.rstrip("0") + ("0" if s.endswith(".00") else "") if r.random() < 0.3 else s
        for _ in range(20):
            v = num(r)
            if (lo is None or float(v) >= float(lo)) and (hi is None or float(v) <= float(hi)):
                return v
        return str(lo if lo is not None else hi)
    if ty == "STR":
        return r.choice(WORDS)
    if ty == "DATE":
        return date(r)
    return r.choice([True, False])


def gen(schema, seed, max_rows=12):
    r = random.Random(seed)
    names = list(schema)
    order, seen = [], set()

    def visit(t):  # referenced tables first
        if t in seen:
            return
        seen.add(t)
        for ref in (schema[t].get("refs") or {}).values():
            rt = ref.split(".")[0]
            if rt != t:
                visit(rt)
        order.append(t)

    for t in names:
        visit(t)
    out = {}
    for t in order:
        T = schema[t]
        cols = T["columns"]
        cn = [c["name"] for c in cols]
        key = T.get("key", [])
        nn = set(key) | set(T.get("not_null", []))
        refs = T.get("refs") or {}
        check = T.get("check") or {}
        n = r.choice([0, 1, 2] + [r.randint(0, max_rows), max_rows] * 3)
        rows, keys = [], set()
        for _ in range(n * 3):
            if len(rows) >= n:
                break
            row = []
            for c in cols:
                name, ty = c["name"], c["type"]
                if name in refs:
                    rt, rc = refs[name].split(".")
                    pool = [x[[k["name"] for k in schema[rt]["columns"]].index(rc)]
                            for x in (out.get(rt) or {}).get("rows", rows if rt == t else [])]
                    pool = [p for p in pool if p is not None]
                    if not pool or (name not in nn and r.random() < 0.2):
                        v = None
                    else:
                        v = r.choice(pool)
                    if v is None and name in nn:
                        row = None
                        break
                else:
                    lo, hi = (check.get(name) or [None, None])
                    v = value(r, ty, lo, hi)
                    if name not in nn and r.random() < 0.15:
                        v = None
                row.append(v)
            if row is None:
                continue
            kv = tuple(float(row[cn.index(k)]) if isinstance(row[cn.index(k)], str) else row[cn.index(k)]
                       for k in key)
            if key and kv in keys:
                continue
            keys.add(kv)
            rows.append(row)
        if T.get("sorted"):
            idx = [cn.index(c) for c in T["sorted"]]
            rows.sort(key=lambda x: tuple((x[i] is not None, x[i] if x[i] is not None else 0) for i in idx))
        tab = {k: v for k, v in T.items() if k != "stats"}
        tab["rows"] = rows
        out[t] = tab
    return out


if __name__ == "__main__":
    s = json.load(open(sys.argv[1]))
    print(json.dumps(gen(s, int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 12)))
