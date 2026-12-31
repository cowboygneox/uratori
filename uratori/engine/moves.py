"""What recalculates a definition, and what it recalculates in turn.

Read off the compiled plans the engine works from, never off the text, so it
cannot promise a route the engine does not take. `tests/test_moves.py` changes
one field at a time and holds this to what actually moved.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Literal

from ..lang import written
from ..lang.ast import (
    Arith,
    ByAge,
    ByComposite,
    ByField,
    CalcExpr,
    DaysBetween,
    FieldPick,
    FieldTotal,
    IndexBy,
    IndexField,
    Ladder,
    Pick,
    SubjectField,
)
from ..lang.plan import CompiledIndex, FigurePlan, Library, ProjectPlan, ReadingPlan

Kind = Literal["figure", "reading", "projection", "summary", "bundle", "filter"]


@dataclass(frozen=True)
class FieldRead:
    kind: str
    field: str
    does: str
    """What it decides: whose the record is, whether it counts, the number."""


@dataclass(frozen=True)
class Source:
    """One definition in the answer's making, and what it reads for itself."""

    name: str
    kind: Kind
    fields: tuple[FieldRead, ...]
    arrivals: tuple[str, ...]
    """Kinds whose records coming and going move it, whatever they hold:
    somebody new has an answer, and somebody gone has none."""

    clock: str | None
    """When it moves with no record changing. None for nearly everything."""


@dataclass(frozen=True)
class Feed:
    name: str
    kind: Kind
    through: str
    """The definition it reads this by: the name asked about, where directly."""


@dataclass(frozen=True)
class Moves:
    sources: tuple[Source, ...]
    """The definition itself, then everything it reads, nearest first."""

    feeds: tuple[Feed, ...]
    """Everything that reads it, nearest first."""

    everything: tuple[str, ...]
    """Kinds read here whose every write recalculates the whole tenant."""


def refiling_kinds(library: Library) -> frozenset[str]:
    """Kinds a write to which changes where *other* records are filed.

    An account's owner, a subject's calendar, a limit an age is held against.
    Nothing about the records filed there says they moved, so such a write
    recalculates everything (`Uratori.recompute`).
    """
    found: set[str] = set()
    for index in library.indexes.values():
        if isinstance(index.spec, ByAge) and index.spec.through is not None:
            found.add(index.spec.through.kind)
        for part in _parts(index.spec):
            if part.through is not None:
                found.add(part.through.kind)
            if part.zone is not None and part.zone.kind is not None:
                found.add(part.zone.kind)
    return frozenset(found)


def moves(library: Library, name: str, board: Library | None = None) -> Moves | None:
    """`board` is the rest of what is taught, where `library` is a draft
    compiled with only what the draft itself reads: whatever reads the draft
    is there and nowhere else."""
    kinds = _kinds(library)
    if name not in kinds:
        return None
    sources = tuple(_source(library, found) for found, _ in _walk(name, lambda n: _reads(library, n)))
    readers: dict[str, list[str]] = {}
    everyone = kinds if board is None else {**_kinds(board), **kinds}
    for other in everyone:
        held = library if other in kinds or board is None else board
        for read in [*_reads(held, other), *_filters(held, other)]:
            readers.setdefault(read, []).append(other)
    feeds = tuple(
        Feed(found, everyone[found], through)
        for found, through in _walk(name, lambda n: readers.get(n, []))
        if through is not None
    )
    touched = {field.kind for source in sources for field in source.fields}
    refiling = refiling_kinds(library) | (frozenset() if board is None else refiling_kinds(board))
    return Moves(sources, feeds, tuple(sorted(touched & refiling)))


def _walk(name: str, nexts: Callable[[str], list[str]]) -> Iterator[tuple[str, str | None]]:
    """Everything reachable, nearest first, each with what it was reached by."""
    seen = {name}
    queue: list[tuple[str, str | None]] = [(name, None)]
    while queue:
        found, through = queue.pop(0)
        yield found, through
        for other in nexts(found):
            if other not in seen:
                seen.add(other)
                queue.append((other, found))


def _kinds(library: Library) -> dict[str, Kind]:
    return {
        **{p.name: "figure" for p in library.figures},
        **{p.name: "reading" for p in library.readings},
        **{p.name: "projection" for p in library.projections},
        **{p.name: "summary" for p in library.summaries},
        **{p.name: "bundle" for p in library.bundles},
        **{name: "filter" for name in library.indexes if written.declared(name)},
    }


def _reads(library: Library, name: str) -> list[str]:
    """The definitions this one reads directly."""
    if (figure := library.figure(name)) is not None:
        return [*figure.reads, *figure.band_reads]
    if (reading := library.reading(name)) is not None:
        return [*([reading.source] if reading.source else []), *reading.band_reads]
    if (projection := library.projection(name)) is not None:
        return list(projection.figures)
    if (summary := library.summary(name)) is not None:
        return [summary.over]
    bundle = library.bundle(name)
    return [] if bundle is None else [member.name for member in bundle.members]


def _filters(library: Library, name: str) -> list[str]:
    """The filters it names. Not among `_reads`, because what a filter tests
    is said under whatever it is used in."""
    plan = library.figure(name) or library.reading(name) or library.projection(name)
    return [] if plan is None else [index for index in plan.indexes if written.declared(index)]


class _Fields:
    """The fields read, each once, with everything it decides."""

    def __init__(self) -> None:
        self.held: dict[tuple[str, str], list[str]] = {}

    def add(self, kind: str, field: str, does: str) -> None:
        said = self.held.setdefault((kind, field), [])
        if does not in said:
            said.append(does)

    def out(self) -> tuple[FieldRead, ...]:
        return tuple(
            FieldRead(kind, field, ", ".join(said)) for (kind, field), said in self.held.items()
        )


def _source(library: Library, name: str) -> Source:
    if (figure := library.figure(name)) is not None:
        return _figure(library, figure)
    if (reading := library.reading(name)) is not None:
        return _reading(library, reading)
    if (projection := library.projection(name)) is not None:
        return _projection(library, projection)
    if (index := library.indexes.get(name)) is not None:
        fields = _Fields()
        _tested(fields, index, "whether it counts")
        return Source(name, "filter", fields.out(), (), " ".join(_index_clock(index)) or None)
    return Source(name, _kinds(library)[name], (), (), None)


def _figure(library: Library, plan: FigurePlan) -> Source:
    fields = _Fields()
    clocks: list[str] = []
    for name in sorted(plan.indexes, key=lambda n: n != plan.scope_index):
        index = library.indexes[name]
        if name == plan.scope_index:
            _grouped(fields, index)
        else:
            _tested(fields, index, "whether it counts")
        clocks += _index_clock(index)
    _measured(library, fields, plan.measures)
    _calculated(fields, plan.calculate, "the number")
    if plan.band is not None:
        _calculated(fields, plan.band, "the band")
    here = (plan.scope,) if plan.across is None else (plan.scope, plan.across)
    if plan.carried:
        clocks.append(f"Each new {plan.grain}, the last value is carried into it.")
    return Source(plan.name, "figure", fields.out(), here, " ".join(clocks) or None)


def _reading(library: Library, plan: ReadingPlan) -> Source:
    fields = _Fields()
    if plan.band is not None:
        _calculated(fields, plan.band, "the band")
    if plan.mode == "window":
        source = library.figure(plan.source or "")
        zone = None if source is None or source.scope_index is None else next(
            (part.zone for part in _parts(library.indexes[source.scope_index].spec) if part.zone),
            None,
        )
        if zone is not None and zone.kind is not None and zone.field is not None:
            fields.add(zone.kind, zone.field, "whose calendar")
        grain = None if source is None else source.grain
        clock = f"Each new {grain}, its window moves on."
        return Source(plan.name, "reading", fields.out(), (), clock)
    for name in plan.indexes:
        index = library.indexes[name]
        if index.bucketed:
            _grouped(fields, index)
        else:
            _tested(fields, index, "whether it counts")
    if plan.live_measure is not None:
        _measured(library, fields, (plan.live_measure,))
    return Source(plan.name, "reading", fields.out(), (plan.scope,), _ASKED)


_ASKED = "It is worked out when somebody asks, against the time it is then."


def _projection(library: Library, plan: ProjectPlan) -> Source:
    fields = _Fields()
    for name in plan.indexes:
        index = library.indexes[name]
        if name == plan.scoped_by:
            _grouped(fields, index)
        else:
            _tested(fields, index, "whether it has a row")
    for binding, path, _type, join in plan.fields:
        said = f"the column {binding}"
        if join is None:
            fields.add(plan.kind, path, said)
        else:
            fields.add(plan.kind, join.field, said)
            fields.add(join.kind, join.path, said)
            fields.add(join.kind, path, said)
    now = False
    for _binding, expr, _unit in plan.values:
        now = now or any(
            isinstance(leaf, DaysBetween) and "now" in (leaf.frm, leaf.to) for leaf in _leaves(expr)
        )
    return Source(plan.name, "projection", fields.out(), (plan.kind,), _ASKED if now else None)


def _parts(spec: IndexBy) -> tuple[IndexField, ...]:
    if isinstance(spec, ByField):
        return (spec.part,)
    return spec.parts if isinstance(spec, ByComposite) else ()


def _grouped(fields: _Fields, index: CompiledIndex) -> None:
    for n, part in enumerate(_parts(index.spec)):
        cut = part.truncate or part.select
        if cut is not None:
            said = f"which {cut}"
        else:
            said = "whose it is" if n == 0 else "which part it is in"
        fields.add(index.kind, part.field, said)
        if part.until is not None:
            fields.add(index.kind, part.until, said)
        if part.through is not None:
            fields.add(part.through.kind, part.through.path, said)
        if part.zone is not None and part.zone.kind is not None and part.zone.field is not None:
            fields.add(part.zone.kind, part.zone.field, "whose calendar")


def _tested(fields: _Fields, index: CompiledIndex, does: str) -> None:
    spec = index.spec
    field = getattr(spec, "field", None)
    if field is not None:
        fields.add(index.kind, field, does)
    if isinstance(spec, ByAge) and spec.read is not None:
        if spec.through is None:
            fields.add(index.kind, spec.read, does)
        else:
            assert spec.local is not None
            fields.add(index.kind, spec.local, does)
            fields.add(spec.through.kind, spec.through.path, does)
            fields.add(spec.through.kind, spec.read, does)


def _index_clock(index: CompiledIndex) -> list[str]:
    if isinstance(index.spec, ByAge):
        return ["Each midnight UTC, records are a day older."]
    return [
        f"Each midnight, the {part.truncate}s that have gone are worked out again."
        for part in _parts(index.spec)
        if part.ahead_only or part.overdue_to_current
    ]


def _measured(library: Library, fields: _Fields, names: tuple[str, ...]) -> None:
    for name in names:
        measure = library.measures[name]
        for path in (measure.later, measure.earlier, measure.field_path, measure.moment):
            if path is not None and path != "now":
                fields.add(measure.kind, path, "the number")


def _calculated(fields: _Fields, expr: CalcExpr, does: str) -> None:
    for leaf in _leaves(expr):
        if isinstance(leaf, SubjectField | FieldTotal | FieldPick):
            fields.add(leaf.kind, leaf.field, does)


def _leaves(expr: CalcExpr) -> list[CalcExpr]:
    if isinstance(expr, Ladder):
        inside = [expr.otherwise]
        for rung in expr.rungs:
            inside += [rung.left, rung.then, *([] if rung.right is None else [rung.right])]
        return [leaf for part in inside for leaf in _leaves(part)]
    if isinstance(expr, Arith | Pick):
        return [*_leaves(expr.left), *_leaves(expr.right)]
    return [expr]
