#!/usr/bin/env python3
"""A deliberately broken "optimizer": prints the input program with one bug
of the kind a real optimizer might have. Used to measure the evaluator.

    mutant.py NAME program.mini schema.json
"""
import re
import sys

N = [0]


def fresh():
    N[0] += 1
    return f"zz{N[0]}"


def sub_op(pat, rep):
    return lambda line: re.sub(pat, rep, line, flags=re.I)


def gall_as_group(line):
    m = re.match(r"\s*GALL\s+(\w+)\s*,\s*(\w+)", line, re.I)
    if not m:
        return line
    c = fresh()
    return f"FILL {c}, 1, {m.group(2)}\nGROUP {m.group(1)}, {c}"


def idx_null_true(line):
    m = re.match(r"\s*IDX\s+(\w+)\s*,\s*(\w+)", line, re.I)
    if not m:
        return line
    c = fresh()
    return f"NVL {c}, {m.group(2)}, TRUE\nIDX {m.group(1)}, {c}"


def drop_last_sort_key(line):
    m = re.match(r"\s*(SORT|TOPK)\s+(.*)", line, re.I)
    if not m:
        return line
    parts = [p.strip() for p in m.group(2).split(",")]
    keep = 3 if m.group(1).upper() == "TOPK" else 2
    if len(parts) > keep:
        parts = parts[:-1]
    return f"{m.group(1)} " + ", ".join(parts)


def topk_as_slice_unsorted(line):
    m = re.match(r"\s*TOPK\s+(\w+)\s*,\s*(\d+)\s*,\s*(\w+)", line, re.I)
    if not m:
        return line
    c = fresh()
    return f"IOTA {c}, {m.group(3)}\nSLICE {m.group(1)}, {c}, {m.group(2)}"


MUTANTS = {
    "nf_nl": sub_op(r"\bNF\b", "NL"),
    "nulleq": lambda l: (l.rstrip() + ", NULLEQ") if re.match(r"\s*(HJOIN|NLJOIN)\b", l, re.I) and "NULLEQ" not in l.upper() else l,
    "ge_gt": sub_op(r"^\s*GE\b", "GT"),
    "le_lt": sub_op(r"^\s*LE\b", "LT"),
    "rtrim_trim": sub_op(r"^\s*RTRIM\b", "TRIM"),
    "drop_upper": lambda l: re.sub(r"^\s*UPPER\s+(\w+)\s*,\s*(\w+)", r"NVL \1, \2, \2", l, flags=re.I),
    "gall_as_group": gall_as_group,
    "idx_null_true": idx_null_true,
    "drop_last_sort_key": drop_last_sort_key,
    "topk_unsorted": topk_as_slice_unsorted,
    "gmax_gmin": sub_op(r"^\s*GMAX\b", "GMIN"),
    "is_eq": sub_op(r"^\s*IS\b", "EQ"),
    "and_or": sub_op(r"^\s*AND\b", "OR"),
    "gcountv_gcount": lambda l: re.sub(r"^\s*GCOUNTV\s+(\w+)\s*,\s*(\w+)\s*,.*", r"GCOUNT \1, \2", l, flags=re.I),
    "nlj_drop": sub_op(r"^\s*NLJOIN\b", "HJOIN"),  # a correct rewrite: must NOT be flagged
}


def main():
    name, prog = sys.argv[1], sys.argv[2]
    f = MUTANTS[name]
    out = []
    for line in open(prog).read().splitlines():
        out.append(f(line))
    print("\n".join(out))


if __name__ == "__main__":
    main()
