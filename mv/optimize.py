import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import prog as P  # noqa: E402


def optimize(text, schema):
    p = P.parse(text)
    p = P.ssa(p)
    p = P.cse(p)
    p = P.dce(p)
    return P.fmt(p)


def main():
    text = open(sys.argv[1]).read()
    try:
        schema = json.load(open(sys.argv[2]))
    except Exception:
        schema = {}
    sys.stdout.write(optimize(text, schema))


if __name__ == "__main__":
    main()
