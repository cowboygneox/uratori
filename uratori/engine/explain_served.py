"""The steps behind an answer that is worked out when it is asked for.

`explain.py` follows a stored figure from its records. This does the same for
what is served rather than stored -- a reading, a projection's row, a summary
-- and for the parts a figure is made of, when one of those is run alone. The
steps have the same shape, so a page that can show one can show any.

Each function starts from what the serving path itself produced (its sample,
its projected row, its page) and lays that out; none recomputes an answer.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Literal

from ..lang import written
from ..lang.ast import (
    Arith,
    BucketAll,
    BucketScope,
    Condition,
    Coord,
    Count,
    DaysBetween,
    FigureRef,
    FlagDecl,
    Ladder,
    Number,
    Part,
    Pick,
    SetIndex,
    SetOp,
    SetRef,
    Statistic,
    SubjectField,
)
from ..lang.plan import FigurePlan, ProjectPlan, ReadingPlan, SummarisePlan, Value
from .buckets import SEPARATOR, measure_of, parse_instant, resolve_span, subject_of, tail_of
from .engine import subject_zones, zone_ref
from .evaluate import _band_operand, _band_word, _compare, band_of
from .explain import (
    ROWS,
    Check,
    Explained,
    Explanation,
    Listing,
    Row,
    Section,
    _cell,
    _code,
    _Explainer,
    _fmt,
    _joined,
    apart,
    measure_unit,
)
from .project import ProjectedRow, _eval, holds, ordered, summarise
from .read import Sample, delta_of, level_of, sample_over, statistics_of, threshold_of, unmet_of
from .tabulate import WHOLE, Asked, Page, one_window, page_of, row_name

ONE_LINE = 12
"""How many numbers a sum may have and still be written out in full."""


class _Bare:
    """Names in a projection stand for themselves; `_code` asks a plan."""

    combines: Mapping[str, Any] = {}
    sets: Mapping[str, Any] = {}
    scope_index: str | None = None


def _written(e: Any) -> str:
    if isinstance(e, DaysBetween):
        return f"days from {e.frm} to {e.to}"
    if isinstance(e, Arith):
        return _joined(e, _written(e.left), _written(e.right))
    if isinstance(e, Pick):
        return f"{e.which}({_written(e.left)}, {_written(e.right)})"
    return _code(e, _Bare)  # type: ignore[arg-type]


def _condition(c: Any, say: Callable[[Any], str]) -> str:
    if c.right is None:
        return f"{say(c.left)} is {c.op}"
    return f"{say(c.left)} {c.op} {say(c.right)}"


def _climb(
    ladder: Ladder, value_of: Callable[[Any], Value], say: Callable[[Any], str], write: Callable[[Any], str]
) -> tuple[Check, ...]:
    """Each rung with its numbers in, stopping where the engine stopped."""
    checks: list[Check] = []
    stopped = False
    for rung in ladder.rungs:
        text = f"when {_condition(rung, write)} then {write(rung.then)}"
        if stopped:
            checks.append(Check(text, None, "not-reached"))
            continue
        verdict = _compare(
            value_of(rung.left), rung.op, None if rung.right is None else value_of(rung.right)
        )
        stopped = verdict is not False
        if rung.right is None:
            worked = _condition(rung, say)
        else:
            sides = apart(
                say(rung.left), say(rung.right), value_of(rung.left), value_of(rung.right)
            )
            worked = f"{sides[0]} {rung.op} {sides[1]}"
        checks.append(
            Check(
                text,
                worked,
                "unknown" if verdict is None else "matched" if verdict else "failed",
            )
        )
    checks.append(
        Check(f"otherwise {write(ladder.otherwise)}", None, "not-reached" if stopped else "matched")
    )
    return tuple(checks)


class Served:
    def __init__(self, explainer: _Explainer, asked: Asked) -> None:
        self.x = explainer
        self.asked = asked

    def _whole(
        self, name: str, subject: str, title: str, doc: str, result: str | None,
        level: str | None, steps: Sequence[Explained],
    ) -> Explanation:
        section = Section(name, subject, title, doc, result, level, tuple(steps))
        return Explanation(
            figure=name, subject=subject, subject_name=title, sentence=doc,
            result=result, level=level, agrees=None, sections=(section,),
        )

    # ------------------------------------------------------------- reading --

    async def reading(self, plan: ReadingPlan, subject: str) -> Explanation | None:
        x = self.x
        source = x.library.figure(plan.source or "")
        assert source is not None
        spec = one_window(plan, x.library, self.asked.window)
        zone = zone_ref(x.library, source)
        where = (zone.named if zone is not None else None) or (
            await subject_zones(x.facts, x.tenant, zone)
        ).get(subject)
        grain = source.grain or "day"
        labels = resolve_span(self.asked.at_ms, where, spec, grain)
        covered = set(labels)

        async def buckets(of: FigurePlan) -> dict[str, Value]:
            return {
                tail: v.value
                for v in await x.store.values(x.tenant, of.name, of.version)
                if subject_of(v.subject) == subject and (tail := tail_of(v.subject)) is not None
            }

        everything = await buckets(source)
        held = [(label, everything[label]) for label in labels if label in everything]
        if not everything:
            return None
        sample = sample_over(held, labels)  # type: ignore[arg-type]
        unmet = unmet_of(plan, sample)
        binding = plan.calculate[0].set
        totals = any(s.fn in ("sum", "per_bucket", "mean") for s in plan.calculate)

        rows: list[Row] = []
        running = 0.0
        for label, value in held:
            for one in value if isinstance(value, list) else [value]:
                if isinstance(one, (int, float)):
                    running += one
                rows.append(
                    Row(
                        key=f"{subject}{SEPARATOR}{label}",
                        title=label,
                        value=_fmt(one, source.unit),
                        running=_fmt(running, source.unit) if totals else None,
                        figure=source.name,
                        subject=f"{subject}{SEPARATOR}{label}",
                    )
                )
        span = f"{labels[0]} to {labels[-1]}" if labels[0] != labels[-1] else labels[0]
        line = next((s.line for s in plan.calculate if s.line), None)
        steps = [
            Explained(
                kind="figures",
                code=(
                    f"from {source.name} in range" if binding == source.name
                    else f"{binding} = {source.name} in range"
                ),
                rule=f"{span}, {sample.buckets_covered} of {len(labels)} {grain}s held",
                line=line,
                value_column="value",
                running=totals,
                kept=Listing(tuple(rows[:ROWS]), len(rows)),
                result=f"{len(sample.values):,} value{'' if len(sample.values) == 1 else 's'}",
            )
        ]
        for need in plan.requires:
            n = len(sample.values)
            steps.append(
                Explained(
                    kind="check",
                    code=f"at least {need.count} value{'' if need.count == 1 else 's'} in {need.set}",
                    line=need.line or None,
                    worked=f"{n} >= {need.count}",
                    result="met" if n >= need.count else "not met",
                )
            )
        stats = statistics_of(plan, sample)
        if not unmet:
            steps += [self._statistic(plan, s, sample, stats) for s in plan.calculate if s.fn != "series"]
        level: str | None = None
        if plan.band is not None and not unmet:
            goals: dict[str, float | None] = {}
            for name in plan.band_reads:
                goal = x.library.figure(name)
                assert goal is not None
                points = [(d, v) for d, v in (await buckets(goal)).items() if d in covered]
                goals[name] = threshold_of(
                    plan.band_on or "mean", sample,
                    sample_over(points, labels),  # type: ignore[arg-type]
                    plan.band_on_rank,
                )
            level = level_of(plan, stats, goals)
            key = {"sum": "total"}.get(plan.band_on or "mean", plan.band_on or "mean")
            steps.append(
                self._band(plan.band, stats.get(key), goals, plan.unit, f"band on {plan.band_on or 'mean'}")
            )
        first = next((s for s in plan.calculate if s.fn not in ("series", "delta")), None)
        result = (
            None
            if first is None or unmet
            else self._stat(plan, first, stats)
        )
        title = await x.name_of(source.scope, subject)
        if first is None:
            result = steps[0].result
        return self._whole(plan.name, subject, title, plan.doc, result, level, steps)

    def _stat(self, plan: ReadingPlan, s: Statistic, stats: Mapping[str, float | None]) -> str | None:
        value = stats.get({"sum": "total"}.get(s.fn, s.fn))
        return _fmt(value, "count" if s.fn == "count" else plan.unit)

    def _statistic(
        self, plan: ReadingPlan, s: Statistic, sample: Sample, stats: Mapping[str, float | None]
    ) -> Explained:
        values = sample.values
        code = f"percentile {s.rank} of {s.set}" if s.fn == "percentile" else f"{s.fn}({s.set})"
        if s.fn == "delta":
            changes = delta_of(sample)
            rows = [
                Row(key=label, title=label, value=_fmt(change, plan.unit))
                for (label, held), change in zip(sample.points, changes, strict=True)
                if held is not None
            ]
            return Explained(
                kind="figures", code=code, line=s.line or None, value_column="change",
                kept=Listing(tuple(rows[:ROWS]), len(rows)),
            )

        def say(v: float) -> str:
            return _fmt(v, plan.unit) or "nothing"

        n = len(values)
        total = say(sum(values))
        in_order = sorted(values)
        worked = f"{n} value{'' if n == 1 else 's'}"
        if s.fn == "sum" and 0 < n <= ONE_LINE:
            worked = " + ".join(say(v) for v in values)
        elif s.fn == "mean":
            worked = f"{total} / {n}"
        elif s.fn == "per_bucket":
            worked = f"{total} / {sample.buckets_requested}"
        elif s.fn == "median" and n:
            mid = n // 2
            worked = (
                f"number {mid + 1} of {n} in order"
                if n % 2
                else f"({say(in_order[mid - 1])} + {say(in_order[mid])}) / 2"
            )
        elif s.fn == "worst":
            worked = f"largest of {n}"
        elif s.fn == "percentile" and n and s.rank is not None:
            worked = f"number {min(max(-(-s.rank * n // 100), 1), n)} of {n} in order"
        return Explained(
            kind="work", code=code, line=s.line or None, worked=worked, result=self._stat(plan, s, stats)
        )

    def _band(
        self, ladder: Ladder, value: Value, goals: Mapping[str, Value], unit: Any, code: str
    ) -> Explained:
        def value_of(e: Any) -> Value:
            return _band_operand(e, value, goals)

        def say(e: Any) -> str:
            held = value_of(e)
            return held if isinstance(held, str) else _fmt(held, unit) or "nothing"

        def write(e: Any) -> str:
            if isinstance(e, Number):
                return _fmt(e.value, unit) or ""
            if isinstance(e, (Part, FigureRef, Coord)):
                return e.name
            if isinstance(e, SubjectField):
                return f"{e.kind}.{e.field}"
            return f'"{_band_word(e)}"'

        checks = _climb(ladder, value_of, say, write)
        return Explained(
            kind="band", code=code, line=ladder.line or None,
            worked=next((c.worked for c in checks if c.verdict == "matched"), None),
            result=band_of(ladder, value, goals) if value is not None else None,
            checks=checks,
        )

    # ---------------------------------------------------------- projection --

    async def _population(self, plan: ProjectPlan, page: Page) -> list[Explained]:
        """Which records get a row at all."""
        x = self.x
        everything = await x.records(plan.kind)
        steps: list[Explained] = []
        if plan.frm is not None:
            standing = _stand_in(plan.kind, {"from": plan.frm})
            steps += await x._sets(standing, "", {"from"}, set())
            count = steps[-1].after or 0
        else:
            count = len(everything)
            steps.append(
                Explained(
                    kind="choose", code=f"every {plan.kind}", line=None, record_kind=plan.kind,
                    before=count, after=count,
                    kept=await x._listing(plan.kind, frozenset(everything), ()),
                )
            )
        if page.scope is not None:
            index, bucket = page.scope
            members = await x.store.members(x.tenant, index, bucket)
            if plan.frm is not None:
                standing = _stand_in(plan.kind, {"from": plan.frm})
                inside = await x.members_of(standing, plan.frm, "")
                members = members & inside
            steps.append(
                Explained(
                    kind="keep", code=f"scoped by {written.scope(index)}",
                    rule=await x._rule(x.library.indexes[index].spec, bucket, _stand_in("", {})),
                    line=None, record_kind=plan.kind, before=count, after=len(members),
                    kept=await x._listing(plan.kind, members, x._tested(x.library.indexes[index].spec)),
                )
            )
            count = len(members)
        if plan.omit is not None:
            steps.append(
                Explained(
                    kind="drop", code=f"omit when {_condition(plan.omit, _written)}",
                    line=getattr(plan.omit.left, "line", 0) or None,
                    record_kind=plan.kind, before=count, after=len(page.rows),
                    kept=self._rows(plan, page.rows, _names_in(plan.omit)),
                    columns=_names_in(plan.omit),
                )
            )
        return steps

    def _rows(
        self, plan: ProjectPlan, rows: Sequence[ProjectedRow], columns: Sequence[str]
    ) -> Listing:
        return Listing(
            tuple(
                Row(
                    key=row.id, title=row_name(row),
                    cells=tuple(_fmt(row.values.get(c), row.units.get(c, "count")) for c in columns),
                    figure=plan.name, subject=row.id, of="projection",
                )
                for row in rows[:ROWS]
            ),
            len(rows),
        )

    def _sayer(self, values: Mapping[str, Value], units: Mapping[str, Any]) -> Callable[[Any], str]:
        def say(e: Any) -> str:
            if isinstance(e, Part):
                held = values.get(e.name)
                if held is None:
                    return "nothing"
                if isinstance(held, str) and units.get(e.name) != "moment":
                    return f'"{held}"'
                return _fmt(held, units.get(e.name, "count")) or "nothing"
            if isinstance(e, DaysBetween):
                now = _fmt(self.asked.at_ms, "moment")
                ends = [
                    now if end == "now" else _fmt(values.get(end), "moment") or "nothing"
                    for end in (e.frm, e.to)
                ]
                return f"{ends[0]} to {ends[1]}"
            if isinstance(e, Arith):
                return _joined(e, say(e.left), say(e.right))
            if isinstance(e, Pick):
                return f"{e.which}({say(e.left)}, {say(e.right)})"
            return _written(e)

        return say

    def _computed(
        self, declared: Sequence[tuple[str, Any, Any]], values: Mapping[str, Value], units: Mapping[str, Any]
    ) -> list[Explained]:
        """Each `value:` line, with its numbers written in."""
        say = self._sayer(values, units)
        moments = {
            name: parse_instant(held) if isinstance(held, str)
            else held if isinstance(held, (int, float)) else None
            for name, held in values.items()
            if units.get(name) == "moment"
        }
        out: list[Explained] = []
        for name, expr, unit in declared:
            checks: tuple[Check, ...] = ()
            if isinstance(expr, Ladder):
                checks = _climb(
                    expr, lambda e: _eval(e, values, moments, self.asked.at_ms), say, _written
                )
            out.append(
                Explained(
                    kind="work",
                    code=name if checks else f"{name} = {_written(expr)}",
                    line=getattr(expr, "line", 0) or None,
                    worked=next((c.worked for c in checks if c.verdict == "matched"), None)
                    if checks
                    else say(expr),
                    result=_fmt(values.get(name), unit),
                    checks=checks,
                )
            )
        return out

    def _flags(
        self, flags: Sequence[FlagDecl], fired: Mapping[str, str],
        values: Mapping[str, Value], units: Mapping[str, Any],
    ) -> list[Explained]:
        say = self._sayer(values, units)
        return [
            Explained(
                kind="check", code=f"flag {flag.name} when {_condition(flag.when, _written)}",
                line=getattr(flag, "line", 0) or None,
                worked=_condition(flag.when, say), result="yes" if flag.name in fired else "no",
                rule=fired.get(flag.name),
            )
            for flag in flags
        ]

    async def row(self, plan: ProjectPlan, subject: str) -> Explanation | None:
        x = self.x
        page = await page_of(x.store, x.facts, x.library, x.tenant, plan, self.asked)
        row = next((r for r in page.rows if r.id == subject), None)
        if row is None:
            return None
        steps = await self._population(plan, page)
        if plan.omit is not None:
            steps[-1] = replace(
                steps[-1], rule=f"this row: {_condition(plan.omit, self._sayer(row.values, row.units))}"
            )
        if plan.fields:
            steps.append(
                Explained(
                    kind="fields", code="field:", line=None, columns=("from",), value_column="value",
                    record_kind=plan.kind,
                    kept=Listing(
                        tuple(
                            Row(
                                key=subject, title=name,
                                cells=(
                                    path if join is None
                                    else f"{path} from {join.field} through {join.kind}.{join.path}",
                                ),
                                value=_fmt(row.values.get(name), row.units.get(name, "count")),
                            )
                            for name, path, _type, join in plan.fields
                        ),
                        len(plan.fields),
                    ),
                )
            )
        if plan.reads:
            steps.append(
                Explained(
                    kind="figures", code="read:", line=None, columns=("from",), value_column="value",
                    kept=Listing(
                        tuple(
                            Row(
                                key=name, title=name,
                                cells=(f"band of {figure}" if band else figure,),
                                value=_fmt(row.values.get(name), row.units.get(name, "count")),
                                figure=figure if row.values.get(name) is not None else None,
                                subject=subject,
                            )
                            for name, figure, _unit, band in plan.reads
                        ),
                        len(plan.reads),
                    ),
                )
            )
        steps += self._computed(plan.values, row.values, row.units)
        steps += self._flags(plan.flags, {f.name: f.detail for f in row.flags}, row.values, row.units)
        place: str | None = None
        if plan.sort is not None:
            at = next(n for n, r in enumerate(ordered(plan, page.rows), 1) if r.id == subject)
            place = f"#{at:,} of {len(page.rows):,}"
            limit = f", limit {plan.limit}" if plan.limit is not None else ""
            steps.append(
                Explained(
                    kind="check", code=f"order by {plan.sort.name} {plan.sort.direction}{limit}",
                    line=plan.sort.line or None,
                    worked=_fmt(row.sort_key, row.units.get(plan.sort.name, "count")),
                    result=place,
                    warnings=("past the limit, so not on the page",)
                    if plan.limit is not None and at > plan.limit else (),
                )
            )
        return self._whole(
            plan.name, subject, row_name(row), plan.doc, place,
            ", ".join(f.label for f in row.flags) or None, steps,
        )

    # ------------------------------------------------------------- summary --

    async def summary(self, plan: SummarisePlan) -> Explanation | None:
        x = self.x
        over = x.library.projection(plan.over)
        assert over is not None
        page = await page_of(x.store, x.facts, x.library, x.tenant, over, self.asked)
        found = summarise(plan, page.rows, self.asked.at_ms)
        steps = await self._population(over, page)

        def split(when: Condition | None) -> tuple[list[ProjectedRow], list[ProjectedRow]]:
            inside: list[ProjectedRow] = []
            outside: list[ProjectedRow] = []
            for row in page.rows:
                fits = when is None or holds(when, row.values, self.asked.at_ms) is True
                (inside if fits else outside).append(row)
            return inside, outside

        for name, when in plan.counts:
            inside, outside = split(when)
            columns = _names_in(when) if when is not None else ()
            steps.append(
                Explained(
                    kind="keep",
                    code=f"count {name}" + (f" where {_condition(when, _written)}" if when else ""),
                    line=getattr(when.left, "line", 0) or None if when else None,
                    before=len(page.rows), after=len(inside), columns=columns,
                    kept=self._rows(over, inside, columns),
                    left_out=self._rows(over, outside, columns),
                    result=_fmt(found.values[name], "count"),
                )
            )
        for name, of, unit, when in plan.totals:
            inside, _ = split(when)
            rows: list[Row] = []
            running = 0.0
            blank = 0
            for row in inside:
                value = row.values.get(of)
                if isinstance(value, (int, float)):
                    running += value
                else:
                    blank += 1
                if len(rows) < ROWS:
                    rows.append(
                        Row(
                            key=row.id, title=row_name(row), value=_fmt(value, unit),
                            running=_fmt(running, unit) if value is not None else None,
                            figure=over.name, subject=row.id, of="projection",
                        )
                    )
            steps.append(
                Explained(
                    kind="figures",
                    code=f"total {name} = {of}" + (f" where {_condition(when, _written)}" if when else ""),
                    line=None, value_column=of, running=True,
                    kept=Listing(tuple(rows), len(inside)),
                    warnings=(f"{blank:,} rows with no {of}, so there is no total",) if blank else (),
                    result=_fmt(found.values[name], unit),
                )
            )
        steps += self._computed(plan.values, found.values, found.units)
        steps += self._flags(plan.flags, {f.name: f.detail for f in found.flags}, found.values, found.units)
        return self._whole(
            plan.name, WHOLE, f"All {len(page.rows):,} rows", plan.doc, None,
            ", ".join(f.label for f in found.flags) or None, steps,
        )

    # --------------------------------------------- groups, filters, measures --

    async def index(self, name: str, bucket: str) -> Explanation | None:
        x = self.x
        index = x.library.indexes[name]
        held = await x.store.members(x.tenant, name, bucket if index.bucketed else "")
        if index.bucketed and not held:
            return None
        node = SetIndex(name, BucketScope("subject") if index.bucketed else BucketAll())
        step = await x._first(_stand_in("", {}), "", node, bucket, held)
        step = replace(step, code=name, set=None)
        rule = step.rule or name
        title = rule if index.bucketed else "Kept"
        return self._whole(name, bucket, title, "", f"{len(held):,} records", None, [step])

    async def measure(self, name: str, key: str) -> Explanation | None:
        x = self.x
        measure = x.library.measures[name]
        record = (await x.records(measure.kind)).get(key)
        if record is None:
            return None
        fields = [
            f for f in (measure.field_path, measure.moment, measure.later, measure.earlier)
            if f is not None and f != "now"
        ]
        result = _fmt(measure_of(measure, record, self.asked.at_ms), measure_unit(measure))
        steps = [
            Explained(
                kind="fields", code=measure.kind, line=None, record_kind=measure.kind, value_column="value",
                kept=Listing(
                    tuple(Row(key=key, title=f, value=_cell(record, f)) for f in fields), len(fields)
                ),
            )
        ]
        if measure.shape == "duration":
            later = "now" if measure.clock else str(measure.later)
            ends = [
                _fmt(self.asked.at_ms, "moment") if f == "now" else _cell(record, f) or "nothing"
                for f in (later, str(measure.earlier))
            ]
            steps.append(
                Explained(
                    kind="work", code=f"{later} - {measure.earlier}", line=None,
                    worked=f"{ends[0]} - {ends[1]}", result=result,
                )
            )
        title = x._title(measure.kind, record) or key
        return self._whole(name, key, title, "", result, None, steps)


def _names_in(c: Condition) -> tuple[str, ...]:
    out: list[str] = []

    def walk(e: Any) -> None:
        if isinstance(e, Part) and e.name not in out:
            out.append(e.name)
        if isinstance(e, (Arith, Pick)):
            walk(e.left)
            walk(e.right)

    walk(c.left)
    if c.right is not None:
        walk(c.right)
    return tuple(out)


def _stand_in(kind: str, sets: Mapping[str, SetIndex | SetRef | SetOp]) -> FigurePlan:
    """A figure's shape around a set that belongs to no figure, so one walker
    lays out every set in the language. `kind` is whose key a bucket is named
    by, and is empty where the definition does not say."""
    return FigurePlan(
        name="", scope=kind, doc="", display="", unit="count", calculate=Count("from"), sets=dict(sets)
    )


async def explain_served(
    explainer: _Explainer,
    kind: Literal["reading", "projection", "summary", "group", "filter", "measure"],
    name: str,
    subject: str,
    asked: Asked,
) -> Explanation | None:
    served = Served(explainer, asked)
    library = explainer.library
    if kind == "reading":
        reading = library.reading(name)
        return None if reading is None else await served.reading(reading, subject)
    if kind == "projection":
        projection = library.projection(name)
        return None if projection is None else await served.row(projection, subject)
    if kind == "summary":
        summary = library.summary(name)
        return None if summary is None else await served.summary(summary)
    if kind == "measure":
        return await served.measure(name, subject) if name in library.measures else None
    return await served.index(name, subject) if name in library.indexes else None

