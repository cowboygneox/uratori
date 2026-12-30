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
from typing import Any, Literal

from ..lang.ast import (
    Arith,
    BucketScope,
    BucketStat,
    ByAge,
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
    IndexBy,
    IndexField,
    Ladder,
    ListOf,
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
from ..lang.plan import CompiledIndex, CompiledMeasure, FigurePlan, Library
from ..results import Ok
from ..schema import Schema
from ..store import EngineStore, FactSource
from .buckets import SEPARATOR, measure_of, read_number, read_path, read_values, subject_of, tail_of
from .project import format_value
from .working import Step as Traced
from .working import _resolve_prefetch as resolve_set
from .working import _set_expr_label as set_label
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

    kind: Literal["choose", "keep", "drop", "add", "read", "figures", "work", "band"]
    title: str
    code: str
    line: int | None
    """The line of the compiled source this step is; the caller maps it home."""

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
    written: str | None = None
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


def _fmt(value: Any, unit: str) -> str | None:
    return None if value is None else format_value(value, unit)  # type: ignore[arg-type]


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

    # ---------------------------------------------------------- sentences --

    async def _part(self, part: IndexField, key: str | None) -> str:
        """`courier_id is Aki`, `kickoff falls in 2024-10`."""
        if key is None:
            return f"{part.field} is filed"
        if part.through is not None:
            owner = await self.name_of(part.through.kind, key)
            text = f"{part.field} belongs to {owner}"
        elif part.truncate is not None:
            text = f"{part.field} falls in the {part.truncate} {key}"
        elif part.select is not None:
            text = f"{part.field} falls on {key}, the {part.select}"
        else:
            text = f"{part.field} is {key}"
        if part.until is not None:
            text = f"{part.field} to {part.until} covers {key}"
        return text

    async def _condition(
        self, spec: IndexBy, bucket: str | None, plan: FigurePlan
    ) -> str:
        if isinstance(spec, ByPredicate):
            value = f'"{spec.value}"' if spec.quoted else spec.value
            return f"{spec.field} {'is' if spec.op == '==' else 'is not'} {value}"
        if isinstance(spec, ByPresence):
            return f"{spec.field} is {'not set' if spec.negated else 'set'}"
        if isinstance(spec, ByAge):
            line = f"{spec.days:g} days" if spec.days is not None else f"its {spec.read} in days"
            than = "at least" if spec.direction == "older" else "less than"
            return f"{spec.field} is {than} {line} ago"
        if isinstance(spec, ByField):
            return await self._named_part(spec.part, bucket, plan, first=True)
        keys = bucket.split(SEPARATOR) if bucket is not None else [None] * len(spec.parts)
        said = [
            await self._named_part(part, key, plan, first=at == 0)
            for at, (part, key) in enumerate(zip(spec.parts, keys, strict=False))
        ]
        return " and ".join(said)

    async def _named_part(
        self, part: IndexField, key: str | None, plan: FigurePlan, *, first: bool
    ) -> str:
        plain = part.through is None and part.truncate is None and part.select is None
        if key is not None and plain:
            kind = plan.scope if first else plan.across
            name = await self.name_of(kind, key)
            return f"{part.field} is {name}" + (f" ({key})" if name != key else "")
        return await self._part(part, key)

    @staticmethod
    def _tested(spec: IndexBy) -> tuple[str, ...]:
        if isinstance(spec, (ByPredicate, ByPresence)):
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

        needed = _needed(plan, used)
        for name, expr in plan.sets.items():
            if name in needed - shown:
                shown.add(name)
                spine: list[SetExpr] = []
                node = expr
                while isinstance(node, SetOp):
                    spine.append(node)
                    node = node.left
                held = await members(node)
                out.append(await self._first(plan, name, node, subject, held))
                for op in reversed(spine):
                    assert isinstance(op, SetOp)
                    after = await members(op)
                    right = await members(op.right)
                    out.append(await self._narrow(plan, name, op, subject, held, after, right))
                    held = after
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
                title=f"Start again from {node.name}, worked out above",
                code=node.name,
                line=node.line or None,
                set=name,
                after=len(held),
            )
        assert isinstance(node, SetIndex)
        index = self.library.indexes[node.index]
        everything = await self.records(index.kind)
        columns = self._tested(index.spec)
        bucket = subject if isinstance(node.bucket, BucketScope) else None
        condition = await self._condition(index.spec, bucket, plan)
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
                warnings.append(
                    f"{_records(index.kind, len(nowhere))} "
                    f"{'is' if len(nowhere) == 1 else 'are'} not filed under anyone by this "
                    "group, so no answer counts "
                    f"{'it' if len(nowhere) == 1 else 'them'}."
                )
        elif len(held) < len(everything):
            left_out = await self._listing(index.kind, frozenset(everything) - held, columns)
        return Explained(
            kind="choose",
            title=f"Take the {_plural(index.kind)} where {condition}",
            code=_index_code(node, index),
            line=node.line or None,
            set=name,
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
        right: frozenset[str],
    ) -> Explained:
        kind = _member_kind(op, plan, self.library)
        columns: tuple[str, ...] = ()
        warnings: list[str] = []
        operand = op.right
        if isinstance(operand, SetIndex):
            index = self.library.indexes[operand.index]
            bucket = subject if isinstance(operand.bucket, BucketScope) else None
            condition = await self._condition(index.spec, bucket, plan)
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
                    one = len(unset) == 1
                    warnings.append(
                        f"{_records(kind, len(unset))} {'has' if one else 'have'} no "
                        f"{index.spec.field} at all, and {'is' if one else 'are'} kept: a "
                        f"missing {index.spec.field} is not {index.spec.value!r}. Add a filter "
                        f"with `where {index.spec.field} is set` if "
                        f"{'it' if one else 'they'} should not count."
                    )
        else:
            code = set_label(operand, subject_of(subject))
            condition = f"it is in {code}"
        line = operand.line or op.line or None
        gone = before - after
        added = after - before
        if op.op == "union":
            return Explained(
                kind="add",
                title=f"Also take the {_plural(kind)} where {condition}",
                code=f"| {code}",
                line=line,
                set=name,
                record_kind=kind,
                before=len(before),
                after=len(after),
                columns=columns,
                kept=await self._listing(kind, added, columns),
            )
        verb = "Keep the ones" if op.op == "intersect" else "Leave out the ones"
        return Explained(
            kind="keep" if op.op == "intersect" else "drop",
            title=f"{verb} where {condition}",
            code=f"{'&' if op.op == 'intersect' else '-'} {code}",
            line=line,
            set=name,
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
                    title=f"Read {e.field} off {name}'s own record",
                    code=f"{e.kind}.{e.field}",
                    line=e.line or None,
                    record_kind=e.kind,
                    result=traced.display,
                    value_column=e.field,
                    kept=Listing((Row(key=key, title=name, value=traced.display),), 1),
                    warnings=(f"{name}'s record has no {e.field}.",) if missing else (),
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
        unit = plan.unit
        measure: CompiledMeasure | None = None
        columns: tuple[str, ...] = ()
        column: str | None = None
        if isinstance(e, (FieldTotal, FieldPick)):
            column = e.field
        elif not isinstance(e, Count):
            measure = self.library.measures[e.measure]
            column = e.measure.split(".", 1)[1]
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
        winner = {r.key for r in traced.records if r.role == "winner"}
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
                        picked=key in winner,
                    )
                )
        warnings: list[str] = []
        if blank and column is not None:
            one = len(blank) == 1
            warnings.append(
                f"{_records(kind, len(blank))} {'has' if one else 'have'} no {column}, so "
                f"{'it adds' if one else 'they add'} nothing here."
            )
        if traced.display is None:
            warnings.append(
                "There is nothing to work with, so this has no answer. That is not the "
                "same as nought."
            )
        return Explained(
            kind="read",
            title=_aggregate_title(e, kind, column),
            code=_code(e, plan),
            line=e.line or None,
            set=e.set,
            record_kind=kind,
            after=len(members),
            columns=columns,
            value_column=column,
            running=adds or isinstance(e, Count),
            kept=Listing(tuple(rows), len(members)),
            warnings=tuple(warnings),
            result=traced.display,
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
        source_name = parts[0].figure if parts else None
        if isinstance(e, (Part, Coord)):
            title = f"Take the answer from {source_name}"
        elif isinstance(e, Spread):
            title = f"Share {e.figure} evenly over its buckets"
        else:
            title = f"Add up {source_name or 'the parts'}, one value per line"
        return Explained(
            kind="figures",
            title=title,
            code=_code(e, plan),
            line=e.line or None,
            value_column="value",
            kept=Listing(tuple(rows[:ROWS]), len(rows)),
            warnings=(
                (f"There is no value for {', '.join(absent[:5])}, so the result is missing too.",)
                if absent
                else ()
            ),
            result=traced.display,
        )

    # ------------------------------------------------------------- figure --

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
        if isinstance(working.state, Ok) and working.root is not None:
            root = working.root
            await self._reads(plan, subject, plan.calculate, root, steps, set())
            if isinstance(plan.calculate, (Arith, Pick)):
                steps.append(
                    Explained(
                        kind="work",
                        title="Work out the answer",
                        code=_code(plan.calculate, plan),
                        line=plan.calculate.line or None,
                        written=_code(plan.calculate, plan),
                        worked=_worked(plan.calculate, root),
                        result=root.display,
                        warnings=(_sentence(root.note),) if root.note else (),
                    )
                )
            elif isinstance(plan.calculate, Ladder):
                steps.append(_ladder("work", "Go down the list until one is true", plan.calculate, root, plan))
            if plan.band is not None and working.band is not None:
                steps.append(
                    _ladder("band", "Choose the word for this answer", plan.band, working.band, plan)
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
        return section, inputs, working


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


def _cell(record: Mapping[str, Any] | None, path: str) -> str | None:
    """A field as the engine reads it, or None where the record has none."""
    if record is None:
        return None
    found = read_values(record, path)
    return ", ".join(found) if found else None


def _plural(kind: str) -> str:
    return kind.split("_", 1)[-1].replace("_", " ") + " records"


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def _index_code(node: SetIndex, index: CompiledIndex) -> str:
    if isinstance(node.bucket, BucketScope):
        return f"{index.name}:{{{node.bucket.variable}}}"
    return index.name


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


def _aggregate_title(e: Any, kind: str, column: str | None) -> str:
    if isinstance(e, Count):
        return "Count what is left"
    if isinstance(e, (Sum, FieldTotal)):
        return f"Add up {column}"
    if isinstance(e, ListOf):
        return f"List every {column}"
    if isinstance(e, Extreme):
        return f"Find the {e.which} {column}"
    if isinstance(e, FieldPick):
        return f"Read {column} off the {e.which} one"
    said = {"mean": "average", "median": "middle value", "worst": "largest"}[e.fn]
    return f"Find the {said} of {column}"


_BINDS = {"+": 1, "-": 1, "*": 2, "/": 2}


def _code(e: Any, plan: FigurePlan) -> str:
    """The expression as somebody would write it, brackets included."""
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


def _worked(e: Any, traced: Traced) -> str:
    """The same expression with every read replaced by what it answered."""
    if isinstance(e, Arith):
        return _joined(
            e, _worked(e.left, traced.children[0]), _worked(e.right, traced.children[1])
        )
    if isinstance(e, Pick):
        left, right = (
            _worked(child, step)
            for child, step in zip((e.left, e.right), traced.children, strict=True)
        )
        return f"{e.which}({left}, {right})"
    return traced.display if traced.display is not None else "nothing"


def _ladder(
    kind: Literal["work", "band"], title: str, ladder: Ladder, traced: Traced, plan: FigurePlan
) -> Explained:
    checks: list[Check] = []
    for step in traced.children:
        worked: str | None = None
        if step.op == "rung" and step.verdict != "not-reached" and step.children:
            shown = [c.display if c.display is not None else "nothing" for c in step.children]
            rung = ladder.rungs[len(checks)]
            if len(shown) == 2:
                worked = f"{shown[0]} {rung.op} {shown[1]}"
            else:
                worked = f"{shown[0]} is {rung.op}"
        checks.append(Check(text=step.label, worked=worked, verdict=step.verdict or "not-reached"))
    return Explained(
        kind=kind,
        title=title,
        code="band" if kind == "band" else "ladder",
        line=ladder.line or None,
        result=traced.display,
        checks=tuple(checks),
        warnings=("Something this list compares against is missing, so it stops there.",)
        if any(c.verdict == "unknown" for c in checks)
        else (),
    )
