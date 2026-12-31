"""One value, worked out in order: from the records to the answer.

`working.py` answers "what tree did the evaluator walk". This answers the
question a person checking a number asks, which is a sequence: which records
were there to begin with, what each line of the definition kept and left out
and why, what was read off the ones that remained, and the sum itself with the
numbers written in. A figure built from other figures is preceded by the
workings of those figures, so the page reads downwards from facts to answer
and never asks for something it has not shown yet.

Nothing here computes a value a second way. Membership is what the pass filed,
read back off the store; every number beside a formula is the one
`working.build` took from the evaluator's trace. What this adds is order,
sentences, and the fields that decided each record's fate.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any, Literal

from ..lang import written
from ..lang.ast import (
    Arith,
    BucketScope,
    BucketStat,
    ByAge,
    ByCompare,
    ByEverything,
    ByField,
    ByPredicate,
    ByPresence,
    CalcExpr,
    Coord,
    Count,
    Extreme,
    FieldPick,
    FieldTotal,
    FigureTotal,
    FigureUnit,
    IndexBy,
    IndexField,
    Ladder,
    ListOf,
    Number,
    Part,
    Pick,
    SetExpr,
    SetIndex,
    SetOp,
    SetRef,
    Spread,
    SubjectField,
    Sum,
)
from ..lang.plan import CompiledIndex, CompiledMeasure, FigurePlan, Library, Value
from ..results import Ok
from ..schema import Schema
from ..store import EngineStore, FactSource
from .buckets import (
    SEPARATOR,
    measure_of,
    read_instant,
    read_number,
    read_path,
    read_values,
    subject_of,
    tail_of,
)
from .evaluate import _picked as picked
from .project import format_value
from .working import Step as Traced
from .working import _resolve_prefetch as resolve_set
from .working import build as build_working

ROWS = 200
"""Records listed per side of a step. The counts are always the whole count."""

SECTIONS = 8
"""How many figures one explanation lays out in full before it links instead."""


@dataclass(frozen=True)
class Row:
    key: str
    title: str | None
    cells: tuple[str | None, ...] = ()
    """One per column, in the step's order. None is a field the record does
    not carry, which is a different finding from an empty one."""

    value: str | None = None
    running: str | None = None
    picked: bool = False
    figure: str | None = None
    subject: str | None = None
    of: Literal["figure", "projection"] = "figure"
    """What kind of thing `figure` names, for a row that is itself an answer."""


@dataclass(frozen=True)
class Listing:
    """Some records, the first `ROWS` of `total`."""

    rows: tuple[Row, ...]
    total: int


@dataclass(frozen=True)
class Check:
    """One line of a ladder, with its numbers written in."""

    text: str
    worked: str | None
    verdict: Literal["matched", "failed", "unknown", "not-reached"]


@dataclass(frozen=True)
class Explained:
    """One step."""

    kind: Literal["choose", "keep", "drop", "add", "read", "figures", "fields", "work", "check", "band", "carry"]
    code: str
    line: int | None
    """The line of the compiled source this step is; the caller maps it home."""

    rule: str | None = None
    """What a group or filter asks of a record, with the subject filled in."""

    unfiled: bool = False
    """Whether `left_out` is the records a group files under nobody, rather
    than ones this step turned away."""

    set: str | None = None
    record_kind: str | None = None
    before: int | None = None
    after: int | None = None
    columns: tuple[str, ...] = ()
    value_column: str | None = None
    running: bool = False
    kept: Listing | None = None
    left_out: Listing | None = None
    warnings: tuple[str, ...] = ()
    worked: str | None = None
    result: str | None = None
    checks: tuple[Check, ...] = ()


@dataclass(frozen=True)
class Section:
    figure: str
    subject: str
    title: str
    doc: str
    result: str | None
    level: str | None
    steps: tuple[Explained, ...]


@dataclass(frozen=True)
class Explanation:
    figure: str
    subject: str
    subject_name: str
    sentence: str
    result: str | None
    level: str | None
    agrees: bool | None
    sections: tuple[Section, ...] = field(default_factory=tuple)
    """In reading order: every figure before the one that reads it, the figure
    asked about last."""


def _records(kind: str, n: int) -> str:
    noun = kind.split("_", 1)[-1].replace("_", " ")
    return f"{n:,} {noun} record{'' if n == 1 else 's'}"


def measure_unit(measure: CompiledMeasure) -> FigureUnit:
    """What a measurement *is*, for the renderer: a duration measure produces
    seconds, a moment measure epoch milliseconds, and a field measure carries
    its declared unit (a bare field is a count)."""
    if measure.shape == "duration":
        return "duration"
    if measure.shape == "moment":
        return "moment"
    return measure.unit or "count"


def _fmt(value: Any, unit: FigureUnit) -> str | None:
    if value is None:
        return None
    if unit == "count" and isinstance(value, (int, float)) and value == int(value):
        # A whole number in full, where a board may round: a running total
        # that reads 2e+06 cannot be checked against anything.
        return f"{value:.0f}"
    return format_value(value, unit)


class _Explainer:
    def __init__(
        self,
        store: EngineStore,
        facts: FactSource,
        library: Library,
        schema: Schema,
        tenant: str,
    ) -> None:
        self.store = store
        self.facts = facts
        self.library = library
        self.schema = schema
        self.tenant = tenant
        self._rows: dict[str, dict[str, Mapping[str, Any]]] = {}

    async def records(self, kind: str) -> dict[str, Mapping[str, Any]]:
        if kind not in self._rows:
            self._rows[kind] = {
                row.key: row.value for row in await self.facts.of_kind(self.tenant, kind)
            }
        return self._rows[kind]

    async def name_of(self, kind: str | None, key: str) -> str:
        name_field = self.schema.name_fields.get(kind) if kind else None
        if kind is None or name_field is None:
            return key
        record = (await self.records(kind)).get(key)
        found = read_path(record, name_field) if record is not None else []
        return found[0] if found else key

    def _title(self, kind: str, record: Mapping[str, Any] | None) -> str | None:
        name_field = self.schema.name_fields.get(kind)
        found = read_path(record, name_field) if record is not None and name_field else []
        return found[0] if found else None

    # -------------------------------------------------------------- rules --

    async def _rule(self, spec: IndexBy, bucket: str | None, plan: FigurePlan) -> str:
        """What a group or filter asks of a record, with the subject filled in:
        `won == true`, `team = Minnesota Vikings`."""
        if isinstance(spec, ByPredicate):
            value = f'"{spec.value}"' if spec.quoted else spec.value
            return f"{spec.field} {spec.op} {value}"
        if isinstance(spec, ByEverything):
            return "every record"
        if isinstance(spec, ByCompare):
            return f"{spec.field} {spec.op} {spec.value:.15g}"
        if isinstance(spec, ByPresence):
            return f"{spec.field} is {'not set' if spec.negated else 'set'}"
        if isinstance(spec, ByAge):
            line = f"{spec.days:g} days" if spec.days is not None else str(spec.read)
            return f"{spec.field} {spec.direction} than {line}"
        parts = (spec.part,) if isinstance(spec, ByField) else spec.parts
        keys = (
            [None] * len(parts) if bucket is None
            else bucket.split(SEPARATOR) if len(parts) > 1
            else [bucket]
        )
        said = [
            await self._part(part, key, plan.scope if at == 0 else plan.across)
            for at, (part, key) in enumerate(zip(parts, keys, strict=False))
        ]
        return ", ".join(said)

    async def _part(self, part: IndexField, key: str | None, kind: str | None) -> str:
        said = part.field if part.until is None else f"{part.field} until {part.until}"
        cut = part.truncate or part.select
        if cut is not None:
            said = f"{said} by {cut}"
        if key is None:
            return f"any {said}"
        if cut is not None:
            return f"{said} = {key}"
        return f"{said} = {await self.name_of(part.through.kind if part.through else kind, key)}"

    @staticmethod
    def _tested(spec: IndexBy) -> tuple[str, ...]:
        if isinstance(spec, ByEverything):
            return ()
        if isinstance(spec, (ByPredicate, ByPresence, ByCompare)):
            return (spec.field,)
        if isinstance(spec, ByAge):
            own = [spec.field]
            if spec.read is not None and spec.through is None:
                own.append(spec.read)
            return tuple(own)
        parts = (spec.part,) if isinstance(spec, ByField) else spec.parts
        out: list[str] = []
        for part in parts:
            out += [f for f in (part.field, part.until) if f is not None and f not in out]
        return tuple(out)

    # --------------------------------------------------------------- rows --

    async def _listing(
        self, kind: str, keys: frozenset[str], columns: Sequence[str]
    ) -> Listing:
        held = await self.records(kind)
        rows = []
        for key in sorted(keys)[:ROWS]:
            record = held.get(key)
            rows.append(
                Row(
                    key=key,
                    title=self._title(kind, record),
                    cells=tuple(_cell(record, column) for column in columns),
                )
            )
        return Listing(tuple(rows), len(keys))

    # --------------------------------------------------------------- sets --

    async def members_of(self, plan: FigurePlan, expr: SetExpr, subject: str) -> frozenset[str]:
        return await resolve_set(self.store, self.library, self.tenant, expr, subject, {}, {})

    async def _sets(
        self, plan: FigurePlan, subject: str, used: set[str], shown: set[str]
    ) -> list[Explained]:
        """The steps to these sets, skipping any already laid out above."""
        out: list[Explained] = []
        defined: dict[str, frozenset[str]] = {}
        cache: dict[tuple[str, str | None], frozenset[str]] = {}

        async def members(expr: SetExpr) -> frozenset[str]:
            return await resolve_set(
                self.store, self.library, self.tenant, expr, subject, defined, cache
            )

        async def lay_out(name: str, expr: SetExpr) -> None:
            spine: list[SetOp] = []
            node = expr
            while isinstance(node, SetOp):
                spine.append(node)
                node = node.left
            for op in reversed(spine):
                if isinstance(op.right, SetOp):
                    # A bracketed part is a set of its own, so it is worked
                    # out first and then named by what is in the brackets.
                    said = written.condition if written.is_query(plan) else _set_code
                    await lay_out(f"({said(op.right)})", op.right)
            held = await members(node)
            out.append(await self._first(plan, name, node, subject, held))
            for op in reversed(spine):
                after = await members(op)
                out.append(await self._narrow(plan, name, op, subject, held, after))
                held = after

        needed = _needed(plan, used)
        for name, expr in plan.sets.items():
            if name in needed - shown:
                shown.add(name)
                await lay_out(name, expr)
            defined[name] = await members(expr)
        return out

    async def _first(
        self,
        plan: FigurePlan,
        name: str,
        node: SetExpr,
        subject: str,
        held: frozenset[str],
    ) -> Explained:
        if isinstance(node, SetRef):
            return Explained(
                kind="choose",
                code=node.name,
                line=node.line or None,
                set=None if written.is_query(plan) else name,
                after=len(held),
            )
        assert isinstance(node, SetIndex)
        index = self.library.indexes[node.index]
        everything = await self.records(index.kind)
        columns = self._tested(index.spec)
        bucket = subject if isinstance(node.bucket, BucketScope) else None
        warnings: list[str] = []
        left_out: Listing | None = None
        if index.bucketed:
            filed: set[str] = set()
            for bucketed in (await self.store.all_buckets(self.tenant, node.index)).values():
                filed |= bucketed
            nowhere = frozenset(everything) - filed
            if nowhere:
                # The records a grouping silently leaves out of *every*
                # subject. Nobody's total misses them, so nobody notices.
                left_out = await self._listing(index.kind, nowhere, columns)
                warnings.append(f"{_records(index.kind, len(nowhere))} in no group at all")
        elif len(held) < len(everything):
            left_out = await self._listing(index.kind, frozenset(everything) - held, columns)
        return Explained(
            kind="choose",
            code=written.first(node, name) if written.is_query(plan) else _index_code(node, index),
            rule=await self._rule(index.spec, bucket, plan),
            unfiled=index.bucketed,
            line=node.line or None,
            set=None if written.is_query(plan) else name,
            record_kind=index.kind,
            before=len(everything),
            after=len(held),
            columns=columns,
            kept=await self._listing(index.kind, held, columns),
            left_out=left_out,
            warnings=tuple(warnings),
        )

    async def _narrow(
        self,
        plan: FigurePlan,
        name: str,
        op: SetOp,
        subject: str,
        before: frozenset[str],
        after: frozenset[str],
    ) -> Explained:
        kind = _member_kind(op, plan, self.library)
        columns: tuple[str, ...] = ()
        warnings: list[str] = []
        rule: str | None = None
        operand = op.right
        if isinstance(operand, SetIndex):
            index = self.library.indexes[operand.index]
            bucket = subject if isinstance(operand.bucket, BucketScope) else None
            rule = await self._rule(index.spec, bucket, plan)
            code = _index_code(operand, index)
            if index.kind == kind:
                columns = self._tested(index.spec)
            if (
                isinstance(index.spec, ByPredicate)
                and index.spec.op == "!="
                and index.kind == kind
                and op.op == "intersect"
            ):
                held = await self.records(kind)
                unset = [k for k in after if not read_values(held.get(k, {}), index.spec.field)]
                if unset:
                    warnings.append(
                        f"{_records(kind, len(unset))} with no {index.spec.field} kept: "
                        "!= matches a missing value"
                    )
        else:
            code = _set_code(operand)
            if isinstance(operand, SetOp):
                code = f"({code})"
        before_it = {"intersect": "&", "union": "|", "difference": "-"}[op.op]
        if written.is_query(plan):
            before_it = written.joining(op)
            code = written.condition(operand)
            if isinstance(operand, SetOp):
                code = f"({code})"
            elif isinstance(operand, SetIndex) and ".where(" in operand.index:
                # Said in full already: the code is the rule.
                rule = None
        line = operand.line or op.line or None
        gone = before - after
        added = after - before
        if op.op == "union":
            return Explained(
                kind="add",
                code=f"{before_it} {code}",
                rule=rule,
                line=line,
                set=None if written.is_query(plan) else name,
                record_kind=kind,
                before=len(before),
                after=len(after),
                columns=columns,
                kept=await self._listing(kind, added, columns),
            )
        return Explained(
            kind="keep" if op.op == "intersect" else "drop",
            rule=rule,
            code=f"{before_it} {code}",
            line=line,
            set=None if written.is_query(plan) else name,
            record_kind=kind,
            before=len(before),
            after=len(after),
            columns=columns,
            kept=await self._listing(kind, after, columns),
            left_out=await self._listing(kind, gone, columns),
            warnings=tuple(warnings),
        )

    # ------------------------------------------------------- calculations --

    async def _reads(
        self,
        plan: FigurePlan,
        subject: str,
        e: CalcExpr,
        traced: Traced,
        out: list[Explained],
        shown: set[str],
    ) -> None:
        """Every aggregate and figure read, in evaluation order, one step each,
        straight after the steps that chose the records it reads."""
        if isinstance(e, (Arith, Pick)):
            for child, step in zip((e.left, e.right), traced.children, strict=True):
                await self._reads(plan, subject, child, step, out, shown)
            return
        if isinstance(e, Ladder):
            for rung, step in zip(e.rungs, traced.children, strict=False):
                if step.verdict == "not-reached":
                    # Never evaluated, so it is no part of how this answer came about.
                    break
                await self._reads(plan, subject, rung.left, step.children[0], out, shown)
                if rung.right is not None:
                    await self._reads(plan, subject, rung.right, step.children[1], out, shown)
            return
        out += await self._sets(plan, subject, _sets_read(e), shown)
        if isinstance(e, (Count, ListOf, Extreme, BucketStat, FieldTotal, FieldPick)) or (
            isinstance(e, Sum) and e.measure is not None
        ):
            read = await self._aggregate(plan, subject, e, traced)
            if not any(s.kind == "read" and s.code == read.code for s in out):
                out.append(read)
            return
        if isinstance(e, (Sum, FigureTotal, Part, Coord, Spread)):
            found = await self._figures(plan, e, traced)
            if not any(s.kind == "figures" and s.code == found.code for s in out):
                out.append(found)
            return
        if isinstance(e, SubjectField):
            key = subject_of(subject)
            name = await self.name_of(plan.scope, key)
            missing = traced.display is None
            out.append(
                Explained(
                    kind="read",
                    code=f"{e.kind}.{e.field}",
                    line=e.line or None,
                    record_kind=e.kind,
                    result=self._shown(plan, e, traced),
                    value_column=e.field,
                    kept=Listing((Row(key=key, title=name, value=self._shown(plan, e, traced)),), 1),
                    warnings=(f"no {e.field} on this record",) if missing else (),
                )
            )

    async def _aggregate(
        self, plan: FigurePlan, subject: str, e: Any, traced: Traced
    ) -> Explained:
        resolved: dict[str, frozenset[str]] = {}
        cache: dict[tuple[str, str | None], frozenset[str]] = {}
        for name, expr in plan.sets.items():
            resolved[name] = await resolve_set(
                self.store, self.library, self.tenant, expr, subject, resolved, cache
            )
        members = sorted(resolved.get(e.set, frozenset()))
        kind = _member_kind(plan.sets[e.set], plan, self.library)
        unit = self._unit(plan, e)
        measure: CompiledMeasure | None = None
        columns: tuple[str, ...] = ()
        column: str | None = None
        if isinstance(e, (FieldTotal, FieldPick)):
            column = e.field
        elif not isinstance(e, Count):
            measure = self.library.measures[e.measure]
            column = written.measure(e.measure)
            if measure.shape == "duration":
                columns = tuple(
                    c for c in (measure.later, measure.earlier) if c is not None and c != "now"
                )
        if isinstance(e, FieldPick) and e.ordered_by:
            columns = (e.ordered_by,)

        held = await self.records(kind)
        adds = isinstance(e, (FieldTotal, Sum))
        rows: list[Row] = []
        blank: list[str] = []
        total = 0.0
        winner: str | None = None
        if isinstance(e, FieldPick):
            winner = picked(
                e,
                resolved,
                SimpleNamespace(  # type: ignore[arg-type]
                    instants=lambda _kind, path, key: read_instant(held.get(key, {}), path)
                ),
            )
        elif isinstance(e, Extreme) and measure is not None:
            timed = [
                (at, key)
                for key in members
                if (at := measure_of(measure, held.get(key, {}), None)) is not None
            ]
            if timed:
                best = (max if e.which == "latest" else min)(at for at, _ in timed)
                winner = next(key for at, key in timed if at == best)
        for n, key in enumerate(members, 1):
            record = held.get(key)
            value: float | None = None
            if record is not None and measure is not None:
                value = measure_of(measure, record, None)
            elif record is not None and column is not None:
                value = read_number(record, column)
            if column is not None and value is None:
                blank.append(key)
            if value is not None:
                total += value
            if len(rows) < ROWS:
                rows.append(
                    Row(
                        key=key,
                        title=self._title(kind, record),
                        cells=tuple(_cell(record, c) for c in columns),
                        value=_fmt(value, unit),
                        running=(
                            f"{n:,}"
                            if isinstance(e, Count)
                            else _fmt(total, unit)
                            if adds and value is not None
                            else None
                        ),
                        picked=key == winner,
                    )
                )
        warnings: list[str] = []
        if blank and column is not None:
            warnings.append(f"{_records(kind, len(blank))} with no {column}, not used")
        return Explained(
            kind="read",
            code=_code(e, plan),
            line=e.line or None,
            set=None if written.is_query(plan) else e.set,
            record_kind=kind,
            after=len(members),
            columns=columns,
            value_column=column,
            running=adds or isinstance(e, Count),
            kept=Listing(tuple(rows), len(members)),
            warnings=tuple(warnings),
            result=self._shown(plan, e, traced),
        )

    async def _figures(self, plan: FigurePlan, e: Any, traced: Traced) -> Explained:
        """Values other figures already worked out."""
        parts = [traced] if isinstance(e, (Part, Coord)) else list(traced.children)
        rows: list[Row] = []
        absent: list[str] = []
        for part in parts:
            if part.figure is None or part.figure_subject is None:
                rows.append(Row(key=part.label, title=part.label, value=part.display))
                continue
            source = self.library.figure(part.figure)
            tail = tail_of(part.figure_subject)
            base = await self.name_of(source.scope if source else None, subject_of(part.figure_subject))
            name = base
            if tail is not None:
                name = await self.name_of(source.across if source else None, tail)
                if isinstance(e, FigureTotal):
                    name = f"{base}, {name}"
            if part.display is None:
                absent.append(name)
            rows.append(
                Row(
                    key=part.figure_subject,
                    title=name,
                    value=part.display,
                    figure=part.figure,
                    subject=part.figure_subject,
                )
            )
        return Explained(
            kind="figures",
            code=_code(e, plan),
            line=e.line or None,
            value_column="value",
            kept=Listing(tuple(rows[:ROWS]), len(rows)),
            warnings=(
                (f"no value for {', '.join(absent[:5])}",) if absent else ()
            ),
            result=self._shown(plan, e, traced),
        )

    # -------------------------------------------------------------- units --

    def _unit(self, plan: FigurePlan, e: Any) -> FigureUnit:
        """The unit one read is *in*, which the figure's own is not whenever the
        calculation changes it: hours over hours is a share, and an hour
        printed as a share is a number nobody recorded."""
        if isinstance(e, Count):
            return "count"
        if isinstance(e, (ListOf, Extreme, BucketStat, Sum)) and e.measure is not None:
            return measure_unit(self.library.measures[e.measure])
        source: str | None = None
        if isinstance(e, (FigureTotal, Spread)):
            source = e.figure
        elif isinstance(e, Sum):
            source = plan.combines[e.set][0]
        elif isinstance(e, (Part, Coord)):
            source = plan.combines[e.name][0]
        if source is not None:
            below = self.library.figure(source)
            return below.unit if below is not None else plan.unit
        # A bare field: the figure's unit is the only word on what it is, and
        # that word is about the answer, so it reaches the field only when the
        # field *is* the answer.
        return plan.unit if e is plan.calculate else "count"

    def _shown(self, plan: FigurePlan, e: Any, traced: Traced) -> str | None:
        if e is plan.calculate:
            return _fmt(traced.raw, plan.unit)
        if isinstance(e, (Arith, Pick)):
            return traced.display
        if not isinstance(
            e,
            (Count, ListOf, Extreme, BucketStat, Sum, FieldTotal, FieldPick, FigureTotal, Spread, Part, Coord, SubjectField),
        ):
            return traced.display
        return _fmt(traced.raw, self._unit(plan, e))

    def _worked(self, plan: FigurePlan, e: Any, traced: Traced) -> str:
        """The expression with every read replaced by what it answered."""
        if isinstance(e, Arith):
            left, right = traced.children
            return _joined(e, self._worked(plan, e.left, left), self._worked(plan, e.right, right))
        if isinstance(e, Pick):
            left, right = traced.children
            return (
                f"{e.which}({self._worked(plan, e.left, left)}, "
                f"{self._worked(plan, e.right, right)})"
            )
        return self._shown(plan, e, traced) or "nothing"

    def _ladder(
        self, kind: Literal["work", "band"], plan: FigurePlan, ladder: Ladder, traced: Traced
    ) -> Explained:
        checks: list[Check] = []
        for step in traced.children:
            worked: str | None = None
            if step.op == "rung" and step.verdict != "not-reached" and step.children:
                rung = ladder.rungs[len(checks)]
                sides = [rung.left] if rung.right is None else [rung.left, rung.right]
                shown = [
                    # A band's operands are thresholds already read, not nodes
                    # of this calculation, and arrive in their own units.
                    # A number written in the band is in the figure's: 45.0%, not
                    # 0.45, beside a share.
                    (
                        self._shown(plan, side, c)
                        if kind == "work"
                        else _fmt(side.value, plan.unit)
                        if isinstance(side, Number)
                        else c.display
                    )
                    or "nothing"
                    for side, c in zip(sides, step.children, strict=True)
                ]
                if len(shown) == 2:
                    a, b = (c.raw for c in step.children)
                    shown = list(apart(shown[0], shown[1], a, b))
                worked = (
                    f"{shown[0]} {rung.op} {shown[1]}"
                    if len(shown) == 2
                    else f"{shown[0]} is {rung.op}"
                )
            checks.append(
                Check(text=step.label, worked=worked, verdict=step.verdict or "not-reached")
            )
        return Explained(
            kind=kind,
            code="band" if kind == "band" else "when",
            line=ladder.line or None,
            worked=next((c.worked for c in checks if c.verdict == "matched"), None),
            result=traced.display,
            checks=tuple(checks),
            warnings=("stopped: a value it compares is missing",)
            if any(c.verdict == "unknown" for c in checks)
            else (),
        )

    # ------------------------------------------------------------- figure --

    async def _carried_from(self, plan: FigurePlan, subject: str) -> str | None:
        """The bucket a carried value was set in: the nearest earlier one that
        answers from records of its own."""
        base, tail = subject_of(subject), tail_of(subject)
        if tail is None or plan.scope_index is None:
            return None
        labels = [
            label
            for key in await self.store.bucket_keys(self.tenant, plan.scope_index)
            if subject_of(key) == base and (label := tail_of(key)) is not None and label < tail
        ]
        for label in sorted(labels, reverse=True):
            found = await build_working(
                self.store, self.facts, self.library, self.schema, self.tenant, plan,
                f"{base}{SEPARATOR}{label}",
            )
            if found is not None and found.live is not None:
                return found.subject
        return None

    async def section(
        self, plan: FigurePlan, subject: str
    ) -> tuple[Section, list[tuple[str, str]], Any] | None:
        working = await build_working(
            self.store, self.facts, self.library, self.schema, self.tenant, plan, subject
        )
        if working is None:
            return None
        name = await self.name_of(plan.scope, subject_of(subject))
        if working.coordinate is not None:
            name = f"{name}, {await self.name_of(plan.across, working.coordinate)}"
        steps: list[Explained] = []
        agrees = working.agrees
        origin: str | None = None
        if plan.carried and working.live is None and working.stored is not None:
            origin = await self._carried_from(plan, subject)
        if origin is not None:
            earlier = await self.section(plan, origin)
            assert earlier is not None
            steps += earlier[0].steps
            agrees = earlier[0].result == working.stored
            steps.append(
                Explained(
                    kind="carry",
                    code="carried forward",
                    rule=f"no change in {tail_of(subject)}, last set in {tail_of(origin)}",
                    line=plan.calculate.line or None,
                    result=working.stored,
                )
            )
        elif isinstance(working.state, Ok) and working.root is not None:
            root = working.root
            await self._reads(plan, subject, plan.calculate, root, steps, set())
            if isinstance(plan.calculate, (Arith, Pick)):
                steps.append(
                    Explained(
                        kind="work",
                        code=_code(plan.calculate, plan),
                        line=plan.calculate.line or None,
                        worked=self._worked(plan, plan.calculate, root),
                        result=self._shown(plan, plan.calculate, root),
                    )
                )
            elif isinstance(plan.calculate, Ladder):
                steps.append(self._ladder("work", plan, plan.calculate, root))
            if plan.band is not None and working.band is not None:
                steps.append(
                    self._ladder("band", plan, plan.band, working.band)
                )
        inputs = [
            (row.figure, row.subject)
            for step in steps
            if step.kind == "figures" and step.kept is not None and step.kept.total <= 2
            for row in step.kept.rows
            if row.figure is not None and row.subject is not None and row.value is not None
        ]
        section = Section(
            figure=plan.name,
            subject=subject,
            title=name,
            doc=plan.doc,
            result=working.stored,
            level=working.level,
            steps=tuple(steps),
        )
        return section, inputs, replace(working, agrees=agrees)


async def explain(
    store: EngineStore,
    facts: FactSource,
    library: Library,
    schema: Schema,
    tenant: str,
    plan: FigurePlan,
    subject: str,
) -> Explanation | None:
    """Every step to one stored value, or None where nothing is stored."""
    explainer = _Explainer(store, facts, library, schema, tenant)
    sections: list[Section] = []
    seen: set[tuple[str, str]] = set()
    top: Any = None

    async def visit(plan: FigurePlan, subject: str) -> bool:
        nonlocal top
        seen.add((plan.name, subject))
        found = await explainer.section(plan, subject)
        if found is None:
            return False
        section, inputs, working = found
        if top is None:
            top = working
        for name, key in inputs:
            below = library.figure(name)
            if below is not None and (name, key) not in seen and len(seen) < SECTIONS:
                await visit(below, key)
        sections.append(section)
        return True

    if not await visit(plan, subject):
        return None
    last = sections[-1]
    return Explanation(
        figure=plan.name,
        subject=subject,
        subject_name=last.title,
        sentence=top.sentence,
        result=last.result,
        level=last.level,
        agrees=top.agrees,
        sections=tuple(sections),
    )


def with_lines(explanation: Explanation, find: Any) -> Explanation:
    """The same explanation with every step's line replaced by `find(line)`."""
    return replace(
        explanation,
        sections=tuple(
            replace(s, steps=tuple(replace(step, line=find(step.line)) for step in s.steps))
            for s in explanation.sections
        ),
    )


# ------------------------------------------------------------- plain helpers --


def apart(left: str, right: str, a: Value, b: Value) -> tuple[str, str]:
    """Two sides of a comparison as shown, in full where rounding would print
    different numbers alike: "5.0h > 5.0h, yes" is no explanation."""
    if left == right and a != b and isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return f"{a:.12g}", f"{b:.12g}"
    return left, right


def _cell(record: Mapping[str, Any] | None, path: str) -> str | None:
    """A field as the engine reads it, or None where the record has none."""
    if record is None:
        return None
    found = read_values(record, path)
    return ", ".join(found) if found else None


def _index_code(node: SetIndex, index: CompiledIndex) -> str:
    if isinstance(node.bucket, BucketScope):
        return f"{index.name}:{{{node.bucket.variable}}}"
    return index.name


def _set_code(expr: SetExpr) -> str:
    """A set as written, brackets included: `a - (b - c)` without them is a
    different set."""
    if isinstance(expr, SetRef):
        return expr.name
    if isinstance(expr, SetIndex):
        if isinstance(expr.bucket, BucketScope):
            return f"{expr.index}:{{{expr.bucket.variable}}}"
        return expr.index
    right = _set_code(expr.right)
    if isinstance(expr.right, SetOp):
        right = f"({right})"
    symbol = {"intersect": "&", "union": "|", "difference": "-"}[expr.op]
    return f"{_set_code(expr.left)} {symbol} {right}"


def _member_kind(expr: SetExpr, plan: FigurePlan, library: Library) -> str:
    if isinstance(expr, SetIndex):
        return library.indexes[expr.index].kind
    if isinstance(expr, SetRef):
        return _member_kind(plan.sets[expr.name], plan, library)
    return _member_kind(expr.left, plan, library)


def _sets_read(e: Any) -> set[str]:
    """The set one aggregate reads, if it reads one."""
    named = getattr(e, "set", None)
    return {named} if isinstance(named, str) else set()


def _needed(plan: FigurePlan, used: set[str]) -> set[str]:
    """The sets the calculation reads, and the sets those are written from."""
    out: set[str] = set()

    def refs(expr: SetExpr) -> set[str]:
        if isinstance(expr, SetRef):
            return {expr.name}
        if isinstance(expr, SetOp):
            return refs(expr.left) | refs(expr.right)
        return set()

    todo = [name for name in used if name in plan.sets]
    while todo:
        name = todo.pop()
        if name not in out:
            out.add(name)
            todo += [r for r in refs(plan.sets[name]) if r in plan.sets]
    return out


_BINDS = {"+": 1, "-": 1, "*": 2, "/": 2}


def _code(e: Any, plan: FigurePlan) -> str:
    """The expression as somebody would write it, brackets included."""
    said = written.aggregate(e, plan)
    if said is not None:
        return said
    if isinstance(e, Arith):
        return _joined(e, _code(e.left, plan), _code(e.right, plan))
    if isinstance(e, Pick):
        return f"{e.which}({_code(e.left, plan)}, {_code(e.right, plan)})"
    if isinstance(e, Count):
        return f"count({e.set})"
    if isinstance(e, Sum):
        return f"sum({e.measure} over {e.set})" if e.measure else f"sum({plan.combines[e.set][0]})"
    if isinstance(e, ListOf):
        return f"list({e.measure} over {e.set})"
    if isinstance(e, Extreme):
        return f"{e.which}({e.measure} over {e.set})"
    if isinstance(e, BucketStat):
        return f"{e.fn}({e.measure} over {e.set})"
    if isinstance(e, FieldTotal):
        return f"sum({e.kind}.{e.field} over {e.set})"
    if isinstance(e, FieldPick):
        return f"{e.which}({e.kind}.{e.field} over {e.set})"
    if isinstance(e, FigureTotal):
        return f"sum({e.figure} over {e.set})"
    if isinstance(e, Spread):
        return f"spread({e.figure} over {e.set})"
    if isinstance(e, (Part, Coord)):
        return plan.combines.get(e.name, (e.name, None))[0]
    if isinstance(e, SubjectField):
        return f"{e.kind}.{e.field}"
    value = getattr(e, "value", None)
    if isinstance(value, float | int):
        return format_value(value, "count")
    return f'"{value}"' if value is not None else getattr(e, "name", "?")


def _joined(e: Arith, left: str, right: str) -> str:
    mine = _BINDS[e.op]
    if isinstance(e.left, Arith) and _BINDS[e.left.op] < mine:
        left = f"({left})"
    if isinstance(e.right, Arith) and (
        _BINDS[e.right.op] < mine or (_BINDS[e.right.op] == mine and e.op in "-/")
    ):
        right = f"({right})"
    return f"{left} {e.op} {right}"
