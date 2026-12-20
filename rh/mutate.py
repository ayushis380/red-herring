"""Plant a single small bug in Python source with a minimal text diff.

Mutations edit only the characters of one operator or constant, so the bug
commit's diff looks like a normal one-line change rather than a reformat.
"""

import ast
from dataclasses import dataclass

CMP_SWAPS = {
    ast.Lt: ("<", "<="),
    ast.LtE: ("<=", "<"),
    ast.Gt: (">", ">="),
    ast.GtE: (">=", ">"),
    ast.Eq: ("==", "!="),
    ast.NotEq: ("!=", "=="),
}
BIN_SWAPS = {ast.Add: ("+", "-"), ast.Sub: ("-", "+")}


@dataclass
class Mutation:
    kind: str        # "compare", "arith" or "constant"
    function: str    # enclosing function name
    lineno: int      # 1-indexed line
    col_start: int
    col_end: int
    old: str
    new: str

    def describe(self):
        return f"{self.kind}: '{self.old}' -> '{self.new}' in {self.function}() line {self.lineno}"


def _operator_span(line, left_end, right_start, token):
    """Find the operator token between two operands on one line."""
    segment = line[left_end:right_start]
    idx = segment.find(token)
    if idx < 0 or segment.strip() != token:
        return None
    start = left_end + idx
    return start, start + len(token)


def find_mutations(source):
    tree = ast.parse(source)
    lines = source.splitlines()
    found = []

    def visit(node, func):
        if isinstance(node, ast.FunctionDef):
            func = node.name
        if func and getattr(node, "lineno", None) and node.lineno == getattr(node, "end_lineno", None):
            line = lines[node.lineno - 1]
            if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in CMP_SWAPS:
                old, new = CMP_SWAPS[type(node.ops[0])]
                span = _operator_span(line, node.left.end_col_offset, node.comparators[0].col_offset, old)
                if span:
                    found.append(Mutation("compare", func, node.lineno, *span, old, new))
            elif isinstance(node, ast.BinOp) and type(node.op) in BIN_SWAPS:
                old, new = BIN_SWAPS[type(node.op)]
                span = _operator_span(line, node.left.end_col_offset, node.right.col_offset, old)
                if span:
                    found.append(Mutation("arith", func, node.lineno, *span, old, new))
            elif (
                isinstance(node, ast.Constant)
                and type(node.value) is int
                and 0 <= node.value <= 10
            ):
                text = line[node.col_offset:node.end_col_offset]
                if text == str(node.value):
                    new = str(node.value + 1) if node.value == 0 else str(node.value - 1)
                    found.append(Mutation("constant", func, node.lineno, node.col_offset, node.end_col_offset, text, new))
        for child in ast.iter_child_nodes(node):
            visit(child, func)

    visit(tree, None)
    return found


def apply_mutation(source, m):
    lines = source.splitlines(keepends=True)
    line = lines[m.lineno - 1]
    assert line[m.col_start:m.col_end] == m.old, "source changed since mutation was found"
    lines[m.lineno - 1] = line[:m.col_start] + m.new + line[m.col_end:]
    return "".join(lines)
