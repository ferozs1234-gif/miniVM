"""MiniVM program model: parse, print, SSA rename, dead-code removal, CSE."""
import re
from dataclasses import dataclass, field

KEYWORDS = {"NULL", "TRUE", "FALSE", "ASC", "DESC", "NF", "NL", "NULLEQ"}
REG = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# ops whose operands after the destination are all value operands (reg or literal)
ELEMENTWISE = {
    "ADD", "SUB", "MUL", "DIV", "IDIV", "MOD", "NEG", "WRAP", "TRUNC",
    "EQ", "NE", "LT", "LE", "GT", "GE", "IS", "AND", "OR", "NOT", "ISNULL",
    "NVL", "IF", "NULLIF", "NULLIFE",
    "UPPER", "RTRIM", "TRIM", "LEFT", "SUBSTR", "LEN", "CAT",
    "YEAR", "MONTH", "DAY", "DOW", "DATEADD", "DATEDIFF",
}
TWO_DEST = {"NLJOIN", "HJOIN"}


@dataclass
class Ins:
    op: str
    dests: list
    args: list          # raw operand strings (after dests)
    comment: str = ""

    def reads(self):
        """Registers read by this instruction."""
        op = self.op
        if op == "LOAD":
            return []
        if op in ("SORT",):
            return [a.split()[0] for a in self.args]
        if op == "TOPK":
            return [a.split()[0] for a in self.args[1:]]
        if op in TWO_DEST:
            return [a for a in self.args[:2]]
        if op == "FILL":
            return [self.args[1]]
        if op in ("SLICE",):
            return [self.args[0]]
        if op in ("LEFT", "SUBSTR"):
            return [self.args[0]]
        out = []
        for a in self.args:
            if REG.match(a) and a.upper() not in KEYWORDS:
                out.append(a)
        return out

    def rename_reads(self, m):
        op = self.op
        f = lambda a: m.get(a, a)
        if op == "LOAD":
            return
        if op == "SORT":
            self.args = [" ".join([f(a.split()[0])] + a.split()[1:]) for a in self.args]
        elif op == "TOPK":
            self.args = [self.args[0]] + [" ".join([f(a.split()[0])] + a.split()[1:]) for a in self.args[1:]]
        elif op in TWO_DEST:
            self.args = [f(self.args[0]), f(self.args[1])] + self.args[2:]
        elif op == "FILL":
            self.args = [self.args[0], f(self.args[1])]
        elif op in ("SLICE", "LEFT", "SUBSTR"):
            self.args = [f(self.args[0])] + self.args[1:]
        else:
            self.args = [f(a) if (REG.match(a) and a.upper() not in KEYWORDS) else a for a in self.args]


def split_operands(s):
    out, cur, q = [], [], False
    i = 0
    while i < len(s):
        c = s[i]
        if c == "'":
            cur.append(c)
            if q and i + 1 < len(s) and s[i + 1] == "'":
                cur.append("'")
                i += 1
            else:
                q = not q
        elif c == "," and not q:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    last = "".join(cur).strip()
    if last or out:
        out.append(last)
    return out


def strip_comment(line):
    q = False
    for i, c in enumerate(line):
        if c == "'":
            q = not q
        elif c == ";" and not q:
            return line[:i]
    return line


def parse(text):
    prog = []
    for raw in text.splitlines():
        line = strip_comment(raw).strip()
        if not line:
            continue
        parts = re.split(r"[ \t]+", line, maxsplit=1)
        op = parts[0].upper()
        ops = split_operands(parts[1]) if len(parts) > 1 else []
        if op == "OUT":
            prog.append(Ins(op, [], ops))
        elif op in TWO_DEST:
            prog.append(Ins(op, ops[:2], ops[2:]))
        else:
            prog.append(Ins(op, ops[:1], ops[1:]))
        # TWO_DEST: reads() expects args[0:2] = lk, rk; ok since dests were split off
    return prog


def fmt(prog):
    lines = []
    for i in prog:
        parts = i.dests + i.args
        lines.append(f"{i.op} " + ", ".join(parts) if parts else i.op)
    return "\n".join(lines) + "\n"


def ssa(prog):
    """Rename so every register is written once. Unknown reads stay as is."""
    cur = {}
    n = 0
    out = []
    for ins in prog:
        ins = Ins(ins.op, list(ins.dests), list(ins.args))
        ins.rename_reads(cur)
        nd = []
        for d in ins.dests:
            n += 1
            new = f"v{n}"
            cur[d] = new
            nd.append(new)
        ins.dests = nd
        out.append(ins)
    return out


def dce(prog):
    live = set()
    out = []
    for ins in reversed(prog):
        if ins.op == "OUT" or any(d in live for d in ins.dests):
            live.update(ins.reads())
            out.append(ins)
    out.reverse()
    return out


def cse(prog):
    """Merge identical pure instructions (prog must be SSA)."""
    seen = {}
    rename = {}
    out = []
    for ins in prog:
        ins.rename_reads(rename)
        if ins.op == "OUT":
            out.append(ins)
            continue
        key = (ins.op, tuple(ins.args))
        if key in seen:
            for d, e in zip(ins.dests, seen[key]):
                rename[d] = e
            continue
        seen[key] = ins.dests
        out.append(ins)
    return out
