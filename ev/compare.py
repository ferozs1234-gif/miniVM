"""Result equality as the task defines it.

* Numbers (INT and NUM columns) are equal within 1e-6 relative, so `1.0`
  and `1.00` match.
* Row order counts only when the program sets it (`ordered`); otherwise the
  rows are compared as multisets.
"""
from decimal import Decimal, InvalidOperation

TOL = Decimal("1e-6")


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return Decimal(str(v))
    try:
        return Decimal(v)
    except (InvalidOperation, TypeError, ValueError):
        return None


def _is_num_type(ty):
    return ty in ("INT", "NUM")


def value_eq(a, b, ty):
    if a == b:
        return True
    if a is None or b is None:
        return False
    if ty is None or _is_num_type(ty):
        x, y = _num(a), _num(b)
        if x is None or y is None:
            return False
        if ty is None and not (isinstance(a, (int, float)) or isinstance(b, (int, float))) \
                and not all(_looks_num(s) for s in (a, b)):
            return False
        m = max(abs(x), abs(y))
        return abs(x - y) <= TOL * m
    return False


def _looks_num(s):
    return isinstance(s, str) and s.replace("-", "", 1).replace(".", "", 1).isdigit()


def row_eq(r, s, types):
    return len(r) == len(s) and all(value_eq(a, b, types[i] if types else None) for i, (a, b) in enumerate(zip(r, s)))


def _key(row, types):
    out = []
    for i, v in enumerate(row):
        ty = types[i] if types else None
        n = _num(v) if (ty is None or _is_num_type(ty)) and not isinstance(v, bool) else None
        if n is not None and (ty is not None or isinstance(v, (int, float)) or _looks_num(v)):
            out.append((1, round(float(n), 9), ""))
        elif v is None:
            out.append((0, 0.0, ""))
        else:
            out.append((2, 0.0, repr(v)))
    return out


def results_eq(a, b, ordered, types=None):
    """a, b: the `rows` lists. Returns (equal, reason)."""
    if len(a) != len(b):
        return False, f"{len(a)} rows expected, got {len(b)}"
    if a and b and len(a[0]) != len(b[0]):
        return False, f"{len(a[0])} columns expected, got {len(b[0])}"
    if not ordered:
        a = sorted(a, key=lambda r: _key(r, types))
        b = sorted(b, key=lambda r: _key(r, types))
    for n, (r, s) in enumerate(zip(a, b)):
        if not row_eq(r, s, types):
            if not ordered:
                return _multiset_eq(a, b, types)
            return False, f"row {n}: expected {r}, got {s}"
    return True, ""


def _multiset_eq(a, b, types):
    """Slow exact matching, for when sorting by rounded keys was not enough."""
    rest = list(b)
    for r in a:
        for i, s in enumerate(rest):
            if row_eq(r, s, types):
                del rest[i]
                break
        else:
            return False, f"expected row {r} is missing"
    return True, ""
