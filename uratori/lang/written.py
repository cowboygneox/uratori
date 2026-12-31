"""A query's parts in its author's words, after `lower` has put them in the
engine's. A reader is shown `sum(weight)` and `status = "open"`, never the name
of the group or the measure those were filed under."""

from __future__ import annotations

from .ast import (
    BucketScope,
    BucketStat,
    CalcExpr,
    Count,
    Extreme,
    FieldPick,
    FieldTotal,
    FigureTotal,
    ListOf,
    SetExpr,
    SetIndex,
    SetOp,
    Spread,
    Sum,
)
from .lower import ROWS

POPULATION = "from"
"""What a projection's rows are called while they are explained."""


def measure(name: str) -> str:
    """`order.(due - placed)` is `due - placed`; a declared one keeps its name."""
    said = name.split(".", 1)[1] if "." in name else name
    if not said.startswith("("):
        return said
    return said[1:-1].split(" in ")[0]


def declared(name: str) -> str | None:
    """The definition there is to open, if somebody wrote one of this name."""
    return None if "(" in name else name


def called(name: str) -> str:
    """What to call a grouping, a condition or a measure when it is at fault."""
    kind, _, said = name.partition(".")
    for prefix, clause in (("by(", "group by"), ("where(", "where")):
        if said.startswith(prefix):
            return f"`{clause} {said[len(prefix):-1]}` over {kind}"
    if said.startswith("("):
        return f"`{measure(name)}` over {kind}"
    return f"filter {name}"


def clause(name: str) -> str:
    """A generated name as the text it stands for: `group by courier`,
    `where status = "open"`, `due - placed`."""
    said = name.partition(".")[2]
    for prefix, word in (("by(", "group by"), ("where(", "where")):
        if said.startswith(prefix):
            return f"{word} {said[len(prefix):-1]}"
    return measure(name)


def aggregate(e: CalcExpr) -> str | None:
    """`count(*)`, `sum(weight)`: None where this is not taken over records."""
    if isinstance(e, Count):
        return "count(*)"
    if isinstance(e, Sum) and e.measure is not None:
        return f"sum({measure(e.measure)})"
    if isinstance(e, ListOf):
        return f"list({measure(e.measure)})"
    if isinstance(e, Extreme):
        return f"{e.which}({measure(e.measure)})"
    if isinstance(e, BucketStat):
        return f"{e.fn}({measure(e.measure)})"
    if isinstance(e, FieldTotal):
        return f"sum({e.field})"
    if isinstance(e, FieldPick):
        return f"{e.which}({e.field})"
    if isinstance(e, FigureTotal):
        return f"sum({e.figure})"
    if isinstance(e, Spread):
        return f"spread({e.figure})"
    return None


def grouping(index: str) -> str:
    """`order.by(courier, month(placed))` as `from order group by ...`."""
    kind, _, parts = index.partition(".by(")
    return f"from {kind} group by {parts[:-1]}"


def first(node: SetIndex, name: str = ROWS) -> str:
    """The step a set starts from: whose records, or a bracket's first test."""
    if node.index.endswith(".all()"):
        return f"every {node.index[:-6]}"
    if _is_group(node):
        return grouping(node.index)
    return f"where {condition(node)}" if name == POPULATION else condition(node)


def scope(index: str) -> str:
    _, _, parts = index.partition(".by(")
    return parts[:-1] or index


def condition(expr: SetExpr) -> str:
    """What a record has to meet. The subject's own group is not part of it:
    every condition is asked only of records already in that."""
    if isinstance(expr, SetIndex):
        _, _, said = expr.index.partition(".where(")
        return said[:-1] if said else expr.index.split(".", 1)[1]
    right = condition(expr.right)
    if isinstance(expr.right, SetOp) and not (
        _from_everything(expr.right) or (expr.op == "union" and expr.right.op != "union")
    ):
        right = f"({right})"
    if expr.op == "difference":
        right = f"not {right}"
    if _is_group(expr.left):
        return right
    left = condition(expr.left)
    if expr.op == "union":
        return f"{left} or {right}"
    if isinstance(expr.left, SetOp) and expr.left.op == "union":
        left = f"({left})"
    return f"{left} and {right}"


def joining(op: SetOp) -> str:
    """The words before a condition, where it is shown as a step of its own."""
    if op.op == "union":
        return "or"
    word = "where" if _is_group(op.left) else "and"
    return f"{word} not" if op.op == "difference" else word


def _is_group(expr: SetExpr) -> bool:
    """Where a condition starts from, rather than part of it."""
    return isinstance(expr, SetIndex) and (
        isinstance(expr.bucket, BucketScope) or expr.index.endswith(".all()")
    )


def _from_everything(expr: SetOp) -> bool:
    return expr.op == "difference" and _is_group(expr.left)
