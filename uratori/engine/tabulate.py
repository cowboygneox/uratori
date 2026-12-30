"""One declaration's answers as a table, whatever kind of declaration it is.

A figure answers one value per subject, a reading several statistics, a
projection a row, a summary one row about them all; a group, a filter and a
measure answer too, though nothing serves them by name. The notebook runs any
of them, so this puts each in one shape -- named rows, named columns -- by
calling the code that serves it. **Nothing is computed here that the serving
path does not compute**: a second way to work a number out would be a second
answer to it.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from ..lang.ast import ByComposite, ByField
from ..lang.plan import (
    CompiledIndex,
    CompiledMeasure,
    FigurePlan,
    Library,
    ProjectPlan,
    ReadingPlan,
    SummarisePlan,
    Value,
)
from ..results import Ok, Unavailable
from ..schema import Schema
from ..store.base import EngineStore, FactSource
from ..windows import WindowError, WindowSpec, expand_window_args, refuse_reach
from .buckets import (
    SEPARATOR,
    compose,
    measure_of,
    read_path,
    resolve_span,
    subject_of,
    tail_of,
)
from .evaluate import band_of
from .explain import measure_unit
from .project import ProjectedRow, format_value, ordered, summarise
from .serve import (
    availability,
    band_thresholds,
    project_rows,
    serve_reading,
    thresholds_for,
)

Kind = Literal["figure", "reading", "projection", "summary", "group", "filter", "measure"]

WHOLE = "all"
"""The one subject of an answer that is about everything at once."""


@dataclass(frozen=True)
class Target:
    """One thing a run can be asked for."""

    id: str
    """What a caller names it by: its own name, or `<bundle>.<slot>`."""

    kind: Kind
    name: str
    windows: tuple[str, ...] = ()
    """The spans a bundle fixed for a reading; empty where a reader chooses."""


@dataclass(frozen=True)
class Asked:
    """The arguments that belong to the question rather than the definition."""

    at_ms: float
    window: str = "30"
    scope: str | None = None
    """The subject a `scoped by` projection is about."""


@dataclass(frozen=True)
class Answered:
    subject: str
    label: str
    values: tuple[Value, ...]
    cells: tuple[str | None, ...]
    level: str | None = None


@dataclass(frozen=True)
class Table:
    columns: tuple[str, ...]
    rows: tuple[Answered, ...]
    paged: bool = False
    """Whether the definition put the rows in an order of its own."""

    note: str | None = None
    scopes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Page:
    """A projection evaluated: the whole population, and what a page shows."""

    rows: tuple[ProjectedRow, ...]
    shown: tuple[ProjectedRow, ...]
    state: Ok | Unavailable
    scope: tuple[str, str] | None


def shown(value: Value, unit: Any) -> str | None:
    return None if value is None else format_value(value, unit)


def one_window(plan: ReadingPlan, library: Library, window: str) -> WindowSpec:
    specs = expand_window_args([window])
    if len(specs) != 1:
        raise WindowError("the notebook shows one window at a time, such as 30 or 31-60.")
    source = library.figure(plan.source or "")
    refusal = refuse_reach(specs[0], (source.grain if source else None) or "day")
    if refusal is not None:
        raise WindowError(refusal)
    return specs[0]


def statistic_label(fn: str, rank: int | None) -> str:
    return f"p{rank}" if fn == "percentile" else fn.replace("_", " ")


def row_name(row: ProjectedRow) -> str:
    return str(row.values.get("name") or row.values.get("key") or row.id)


async def names(facts: FactSource, schema: Schema, tenant: str, kind: str | None) -> dict[str, str]:
    field = schema.name_fields.get(kind) if kind else None
    if kind is None or field is None:
        return {}
    return {
        row.key: found[0]
        for row in await facts.of_kind(tenant, kind)
        if (found := read_path(row.value, field))
    }


async def page_of(
    store: EngineStore,
    facts: FactSource,
    library: Library,
    tenant: str,
    plan: ProjectPlan,
    asked: Asked,
) -> Page:
    scope: tuple[str, str] | None = None
    if plan.scoped_by is not None:
        if asked.scope is None:
            return Page((), (), Ok(), None)
        # The same single bucket `answer_scoped_projection` resolves.
        spec = library.indexes[plan.scoped_by].spec
        assert isinstance(spec, ByComposite)
        grain = spec.parts[1].truncate
        assert grain is not None
        specs = expand_window_args([asked.window])
        if len(specs) != 1 or specs[0].first != specs[0].last:
            raise WindowError(
                f"{plan.name} is about one {grain} at a time: 1-1 is the current one, "
                "2-2 the one before."
            )
        refusal = refuse_reach(specs[0], grain)
        if refusal is not None:
            raise WindowError(refusal)
        [label] = resolve_span(asked.at_ms, None, specs[0], grain)
        scope = (plan.scoped_by, compose([asked.scope, label]))
    rows, state, _missing = await project_rows(
        store, facts, library, tenant, plan, asked.at_ms, scope=scope
    )
    page = ordered(plan, rows)
    if plan.limit is not None:
        page = page[: plan.limit]
    return Page(tuple(rows), tuple(page), state, scope)


async def tabulate(
    store: EngineStore,
    facts: FactSource,
    library: Library,
    schema: Schema,
    tenant: str,
    target: Target,
    asked: Asked,
) -> Table:
    if target.kind == "figure":
        figure = library.figure(target.name)
        assert figure is not None
        return await _figure(store, facts, library, schema, tenant, figure)
    if target.kind == "reading":
        reading = library.reading(target.name)
        assert reading is not None
        return await _reading(store, facts, library, tenant, reading, asked)
    if target.kind == "projection":
        projection = library.projection(target.name)
        assert projection is not None
        return await _projection(store, facts, library, schema, tenant, projection, asked)
    if target.kind == "summary":
        summary = library.summary(target.name)
        assert summary is not None
        return await _summary(store, facts, library, schema, tenant, summary, asked)
    if target.kind == "measure":
        return await _measure(facts, schema, tenant, library.measures[target.name], asked)
    return await _index(store, facts, schema, tenant, library.indexes[target.name])


async def _figure(
    store: EngineStore,
    facts: FactSource,
    library: Library,
    schema: Schema,
    tenant: str,
    plan: FigurePlan,
) -> Table:
    thresholds = await band_thresholds(store, library, tenant, plan, facts)
    across = await names(facts, schema, tenant, plan.across)
    rows: list[Answered] = []
    for stored in await store.values(tenant, plan.name, plan.version):
        label = stored.label or subject_of(stored.subject)
        tail = tail_of(stored.subject)
        if tail is not None:
            label = f"{label}, {across.get(tail, tail)}"
        rows.append(
            Answered(
                subject=stored.subject,
                label=label,
                values=(stored.value,),
                cells=(shown(stored.value, plan.unit),),
                level=band_of(plan.band, stored.value, thresholds_for(thresholds, stored.subject))
                if plan.band is not None
                else None,
            )
        )
    return Table(("Answer",), tuple(rows))


async def _reading(
    store: EngineStore,
    facts: FactSource,
    library: Library,
    tenant: str,
    plan: ReadingPlan,
    asked: Asked,
) -> Table:
    spec = one_window(plan, library, asked.window)
    result = await serve_reading(
        store, library, tenant, plan, [spec], at_ms=asked.at_ms, facts=facts
    )
    stats = [s for s in plan.calculate if s.fn not in ("series", "delta")]
    keys = [{"sum": "total"}.get(s.fn, s.fn) for s in stats]
    rows: list[Answered] = []
    for subject in result.subjects:
        assert subject.windows
        window = subject.windows[0]
        rows.append(
            Answered(
                subject=subject.id,
                label=subject.name,
                values=(
                    *(getattr(window, key) for key in keys),
                    float(window.buckets_covered),
                    # Not a column: without it a reading that only draws a
                    # series could change every point and be called the same.
                    *((repr((window.series, window.delta)),) if window.series or window.delta else ()),
                ),
                cells=(
                    *(window.display.get(key) for key in keys),
                    f"{window.buckets_covered} of {window.buckets_requested}",
                ),
                level=window.level if plan.band is not None else None,
            )
        )
    source = library.figure(plan.source or "")
    grain = (source.grain if source else None) or "day"
    return Table(
        (*(statistic_label(s.fn, s.rank) for s in stats), f"{grain}s held"),
        tuple(rows),
        note=result.state.detail
        if isinstance(result.state, Unavailable)
        else None
        if rows
        else f"No {grain} in this window holds a value. Try a wider one.",
    )


async def _scopes(
    store: EngineStore,
    facts: FactSource,
    library: Library,
    schema: Schema,
    tenant: str,
    plan: ProjectPlan,
    asked: Asked,
) -> tuple[tuple[tuple[str, str], ...], Asked]:
    """Who a `scoped by` page can be about, and the question with one chosen:
    a page about nobody would read as a page that is empty."""
    if plan.scoped_by is None:
        return (), asked
    spec = library.indexes[plan.scoped_by].spec
    assert isinstance(spec, ByComposite)
    part = spec.parts[0]
    named = await names(facts, schema, tenant, part.through.kind if part.through else None)
    held = {subject_of(key) for key in await store.bucket_keys(tenant, plan.scoped_by)}
    scopes = tuple(sorted(((k, named.get(k, k)) for k in held), key=lambda s: (s[1].lower(), s[0])))
    if asked.scope is None and scopes:
        asked = dataclasses.replace(asked, scope=scopes[0][0])
    return scopes, asked


async def _projection(
    store: EngineStore,
    facts: FactSource,
    library: Library,
    schema: Schema,
    tenant: str,
    plan: ProjectPlan,
    asked: Asked,
) -> Table:
    scopes, asked = await _scopes(store, facts, library, schema, tenant, plan, asked)
    page = await page_of(store, facts, library, tenant, plan, asked)
    columns = (
        # `name` is what the row is already called; see `row_name`.
        *(name for name, *_ in plan.fields if name != "name"),
        *(name for name, *_ in plan.reads),
        *(name for name, *_ in plan.values),
    )
    return Table(
        columns,
        tuple(
            Answered(
                subject=row.id,
                label=row_name(row),
                values=tuple(row.values.get(c) for c in columns),
                cells=tuple(shown(row.values.get(c), row.units.get(c, "count")) for c in columns),
                level=", ".join(f.label for f in row.flags) or None,
            )
            for row in page.shown
        ),
        paged=plan.sort is not None,
        note=page.state.detail
        if isinstance(page.state, Unavailable)
        else f"The page shows {len(page.shown):,} of {len(page.rows):,} rows."
        if len(page.shown) < len(page.rows)
        else None,
        scopes=scopes,
    )


async def _summary(
    store: EngineStore,
    facts: FactSource,
    library: Library,
    schema: Schema,
    tenant: str,
    plan: SummarisePlan,
    asked: Asked,
) -> Table:
    over = library.projection(plan.over)
    assert over is not None
    scopes, asked = await _scopes(store, facts, library, schema, tenant, over, asked)
    page = await page_of(store, facts, library, tenant, over, asked)
    columns = (
        *(name for name, *_ in plan.counts),
        *(name for name, *_ in plan.totals),
        *(name for name, *_ in plan.values),
    )
    if isinstance(page.state, Unavailable):
        return Table(columns, (), note=page.state.detail, scopes=scopes)
    found = summarise(plan, page.rows, asked.at_ms)
    return Table(
        columns,
        (
            Answered(
                subject=WHOLE,
                label=f"All {len(page.rows):,} rows",
                values=tuple(found.values.get(c) for c in columns),
                cells=tuple(shown(found.values.get(c), found.units.get(c, "count")) for c in columns),
                level=", ".join(f.label for f in found.flags) or None,
            ),
        ),
        scopes=scopes,
    )


async def _index(
    store: EngineStore, facts: FactSource, schema: Schema, tenant: str, index: CompiledIndex
) -> Table:
    if not index.bucketed:
        held = await store.members(tenant, index.name, "")
        return Table(("records",), (Answered(WHOLE, "Kept", (float(len(held)),), (f"{len(held):,}",)),))
    assert isinstance(index.spec, (ByComposite, ByField))
    parts = index.spec.parts if isinstance(index.spec, ByComposite) else (index.spec.part,)
    named = [await names(facts, schema, tenant, p.through.kind if p.through else None) for p in parts]
    rows = []
    for bucket, members in (await store.all_buckets(tenant, index.name)).items():
        if members:
            # A key of one part is whole, whatever is in it: an email is.
            keys = bucket.split(SEPARATOR) if len(parts) > 1 else [bucket]
            label = ", ".join(n.get(k, k) for n, k in zip(named, keys, strict=False))
            rows.append(Answered(bucket, label, (float(len(members)),), (f"{len(members):,}",)))
    return Table(("records",), tuple(rows))


async def _measure(
    facts: FactSource, schema: Schema, tenant: str, measure: CompiledMeasure, asked: Asked
) -> Table:
    named = await names(facts, schema, tenant, measure.kind)
    rows = []
    for row in await facts.of_kind(tenant, measure.kind):
        value = measure_of(measure, row.value, asked.at_ms)
        rows.append(
            Answered(row.key, named.get(row.key, row.key), (value,), (shown(value, measure_unit(measure)),))
        )
    return Table(("Answer",), tuple(rows))


async def comparable(
    store: EngineStore, library: Library, tenant: str, target: Target
) -> bool:
    """Whether the stored answers behind this are current ones. A draft set
    beside numbers an older definition left would show a difference the draft
    did not make -- and a carried figure is filled in *by* being read, which a
    comparison has no business causing."""
    figures: Sequence[str]
    if target.kind == "figure":
        figures = (target.name,)
    elif target.kind == "reading":
        reading = library.reading(target.name)
        if reading is None:
            return False
        figures = (reading.source or "", *reading.band_reads)
    elif target.kind in ("projection", "summary"):
        summary = library.summary(target.name) if target.kind == "summary" else None
        projection = library.projection(summary.over if summary else target.name)
        if projection is None:
            return False
        figures = projection.figures
    else:
        return False
    for name in figures:
        plan = library.figure(name)
        if plan is None or not isinstance(await availability(store, library, tenant, plan), Ok):
            return False
        if plan.carried and target.kind == "reading":
            return False
    return True
