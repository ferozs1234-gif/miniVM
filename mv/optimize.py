import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prog as P  # noqa: E402


def optimize(text, schema):
    from cost import Schema, total_cost
    from rewrite import rewrite
    S = Schema(schema)
    p = P.dce(P.cse(P.ssa(P.parse(text))))
    from selfjoin import selfjoin
    best, best_c = p, total_cost(p, S)
    starts = [p]
    try:
        q = P.dce(P.cse(P.ssa(selfjoin(p, S))))
        starts.append(q)
        c = total_cost(q, S)
        if c <= best_c:
            best, best_c = q, c
    except Exception:
        pass
    for start in starts:
        for mode in ("always", "short"):
            cur = start
            for _ in range(3):
                cur = P.dce(P.cse(P.ssa(rewrite(cur, S, mode))))
                c = total_cost(cur, S)
                if c <= best_c:
                    best, best_c = cur, c
    return P.fmt(P.ssa(best))


def main():
    text = open(sys.argv[1]).read()
    try:
        schema = json.load(open(sys.argv[2]))
    except Exception:
        schema = {}
    sys.stdout.write(optimize(text, schema))


if __name__ == "__main__":
    main()
