"""`select ... from ... where ... group by ...`, in the terms the engine runs.

A figure written as a query says everything it reads in one place. The engine
does not run queries: it files records into groups and filters as they arrive,
and works out from the filing which subjects a changed record touches. That
filing is why a changed fact recalculates everything downstream of it and
nothing else, so this translates into it and adds nothing to it. There is no
construct here that the engine meets as anything but a group, a filter, a
measure or a figure somebody could have written out by hand.

Two rules hold for every query, by construction rather than by a check:

- **A figure sees only its own records.** Every set starts as the subject's
  group, and a condition only ever takes away from it. A condition cannot name
  a record the `group by` did not already give this subject.
- **One spelling, one name.** What a query needs is named by what it says, so
  two figures grouping the same records the same way share one group, and
  moving a line or a space changes no version.
"""

from __future__ import annotations

from dataclasses import replace

from .ast import (
    Agg,
    And,
    Arith,
    BucketAll,
    BucketScope,
    BucketStat,
    ByAge,
    ByCompare,
    ByComposite,
    ByEverything,
    ByField,
    ByPredicate,
    ByPresence,
    CalcExpr,
    Cond,
    Coord,
    Count,
    Decl,
    DurationMeasure,
    Extreme,
    FactDecl,
    FactField,
    FieldMeasure,
    FigureDecl,
    IndexBy,
    IndexDecl,
    IndexField,
    Ladder,
    ListOf,
    LiveSource,
    MeasureDecl,
    MomentMeasure,
    Named,
    NamedSet,
    Not,
    Or,
    Pick,
    ProjectDecl,
    Query,
    ReadingDecl,
    ReadingQuery,
    ReadingSet,
    Requirement,
    SetExpr,
    SetIndex,
    SetOp,
    Setting,
    Spread,
    Statistic,
    Sum,
    WindowedSource,
)
from .lex import CheckError

ROWS = "rows"
"""What a query's one set is called where the engine needs it to have a name."""


def lower(decls: list[Decl]) -> list[Decl]:
    return _Lowering(decls).run()


class _Lowering:
    def __init__(self, decls: list[Decl]) -> None:
        self._decls = decls
        self._facts = {d.name: d for d in decls if isinstance(d, FactDecl)}
        self._filters = {d.name: d.spec for d in decls if isinstance(d, IndexDecl)}
        self._figures: dict[str, FigureDecl] = {
            d.name: d for d in decls if isinstance(d, FigureDecl)
        }
        self._made: dict[str, IndexDecl | MeasureDecl] = {}

    def run(self) -> list[Decl]:
        out: list[Decl] = []
        for d in self._decls:
            if isinstance(d, FigureDecl) and d.query is not None:
                d = self._figure(d, d.query)
                # Later figures take their `group by` from this one.
                self._figures[d.name] = d
            elif isinstance(d, ReadingDecl) and d.query is not None:
                d = self._reading(d, d.query)
            elif isinstance(d, ProjectDecl):
                d = self._projection(d)
            out.append(d)
        return [*self._made.values(), *out]

    # ----------------------------------------------------------- figures --

    def _figure(self, d: FigureDecl, q: Query) -> FigureDecl:
        if q.kind is None:
            return self._over_figures(d, q)
        subject = d.name.split(".", 1)[0]
        if not q.group:
            raise CheckError(
                f"figure {d.name} has no `group by`, so nothing says which {q.kind} "
                f"records are whose. Write the field that names the {subject}, e.g. "
                f"`group by {subject}`. One number for everybody is not a figure: any "
                "record moving would move it for everyone at once.",
                q.line,
            )
        first, *rest = q.group
        if first.truncate is not None or first.select is not None:
            raise CheckError(
                f"figure {d.name} groups by time first. Name whose record it is and then "
                f"when: `group by <the field naming the {subject}>, "
                f"{_part_text(first)}`.",
                q.line,
            )
        if len(rest) > 1:
            raise CheckError(
                f"figure {d.name} groups by {len(q.group)} things. It can be split by the "
                f"{subject} and one more: a time, or another kind of record.",
                q.line,
            )
        tail = rest[0] if rest else None
        timed = tail is not None and (tail.truncate is not None or tail.select is not None)
        across = q.dimension
        if tail is not None and not timed and across is None:
            across = tail.through.kind if tail.through is not None else None
            if across is None:
                raise CheckError(
                    f"figure {d.name} is split by {tail.field}, and nothing says what kind "
                    f"of record that names. Write `{tail.field} as <kind>`.",
                    q.line,
                )
        spec: IndexBy = (
            ByField(part=first) if tail is None else ByComposite(parts=(first, tail))
        )
        group = self._index(
            f"{q.kind}.by({', '.join(_part_text(p) for p in q.group)})", q.kind, spec, q.line
        )
        mine = SetIndex(index=group, bucket=BucketScope(variable=subject), line=q.line)
        rows = mine if q.where is None else self._kept(q.where, mine, mine, q.kind)
        for e in _leaves(d.calculate):
            source = self._figures.get(e.path) if isinstance(e, Setting) else None
            if source is None or source.query is not None:
                continue
            if (source.across, source.bucketed) != (across, timed):
                raise CheckError(
                    f"figure {d.name} is grouped {_grouped_text(across, timed)} and reads "
                    f"{source.name}, which is grouped "
                    f"{_grouped_text(source.across, source.bucketed)}. There is no one value "
                    "of each to put side by side. Group both the same way.",
                    e.line,
                )
        unit = d.unit
        calculate, spent = self._select(d, d.calculate, q.kind)
        return replace(
            d,
            query=None,
            calculate=calculate,
            band=self._band(d),
            sets=(NamedSet(name=ROWS, expr=rows, line=q.line),),
            across=across,
            bucketed=timed,
            # Said once by the author and needed by the engine on the measure:
            # what a field's number is a number *of*.
            unit=None if spent else unit,
        )

    def _over_figures(self, d: FigureDecl, q: Query) -> FigureDecl:
        """`select nfl_team.wins / nfl_team.games`: grouped as what it reads."""
        if q.where is not None or q.group:
            clause = "where" if q.where is not None else "group by"
            raise CheckError(
                f"figure {d.name} has a `{clause}` and no `from`. Without `from` a figure "
                "is arithmetic over other figures, and it is grouped the way they are.",
                q.line,
            )
        read = [
            self._figures[e.path]
            for e in _leaves(d.calculate)
            if isinstance(e, Setting) and e.path in self._figures
            # One declared further down is refused by name, later on.
            and self._figures[e.path].query is None
        ]
        grouped = {f.name: (f.across, f.bucketed) for f in read}
        if len(set(grouped.values())) > 1:
            said = "; ".join(f"{n} {_grouped_text(*g)}" for n, g in sorted(grouped.items()))
            raise CheckError(
                f"figure {d.name} reads figures that are not grouped alike: {said}. There "
                "is no one value of each to put side by side.",
                q.line,
            )
        across, bucketed = next(iter(grouped.values()), (None, False))
        calculate, _ = self._select(d, d.calculate, None)
        return replace(
            d,
            query=None,
            calculate=calculate,
            band=self._band(d),
            across=across,
            bucketed=bucketed,
        )

    def _band(self, d: FigureDecl) -> Ladder | None:
        """A threshold kept by the month is this figure's own month of it."""
        if d.band is None:
            return None
        band, _ = self._select(d, d.band, None)
        assert isinstance(band, Ladder)
        return band

    # ------------------------------------------ readings and projections --

    def _reading(self, d: ReadingDecl, q: ReadingQuery) -> ReadingDecl:
        if q.source is None:
            raise CheckError(
                f"reading {d.name} has no `from`. Name the figure whose stored values it "
                "summarises, or the kind of record it measures as things stand.",
                d.line,
            )
        if "." in q.source:
            name = q.source
            if q.where is not None or q.group:
                raise CheckError(
                    f"reading {d.name} summarises {name}, which has already chosen its "
                    "records. Put the `where` and `group by` in that figure, or in another "
                    "like it.",
                    d.line,
                )
            for s in q.select:
                if s.of is not None or s.counted:
                    raise CheckError(
                        f"reading {d.name} summarises the values of {name}, so write "
                        f"`{s.fn}` alone.",
                        s.line,
                    )
            source = ReadingSet(
                name=name, windowed=WindowedSource(figure=name, line=d.line), line=d.line
            )
        else:
            name, source = self._live(d, q, q.source)
        return replace(
            d,
            query=None,
            sets=(source,),
            calculate=tuple(
                Statistic(fn=s.fn, set=name, rank=s.rank, line=s.line) for s in q.select
            ),
            requires=(
                (Requirement(count=q.least, set=name, line=d.line),)
                if q.least is not None
                else ()
            ),
        )

    def _live(self, d: ReadingDecl, q: ReadingQuery, kind: str) -> tuple[str, ReadingSet]:
        subject = d.name.split(".", 1)[0]
        gaps = {s.of for s in q.select if s.of is not None}
        for s in q.select:
            if s.of is None and not s.counted:
                raise CheckError(
                    f"reading {d.name} does not say what the {s.fn} is of. Over records it "
                    f"measures how long: `{s.fn}(now - <a time>)`.",
                    s.line,
                )
        if len(gaps) != 1:
            raise CheckError(
                f"reading {d.name} measures {len(gaps)} different lengths of time. It is one "
                "claim about one of them, so it needs exactly one. To count records and "
                "nothing else, write a figure.",
                d.line,
            )
        if len(q.group) != 1 or q.group[0].truncate or q.group[0].select:
            raise CheckError(
                f"reading {d.name} needs a `group by` naming the {subject} and nothing "
                "more, so that each has an answer of their own.",
                d.line,
            )
        later, earlier = next(iter(gaps))
        gap = f"{later} - {earlier}"
        measure = f"{kind}.({gap})"
        self._made.setdefault(
            measure,
            DurationMeasure(measure, kind, later, earlier, clock=later == "now", line=d.line),
        )
        group = self._index(
            f"{kind}.by({_part_text(q.group[0])})", kind, ByField(part=q.group[0]), d.line
        )
        mine = SetIndex(index=group, bucket=BucketScope(variable=subject), line=d.line)
        rows = mine if q.where is None else self._kept(q.where, mine, mine, kind)
        return gap, ReadingSet(
            name=gap, live=LiveSource(measure=measure, set=rows, line=d.line), line=d.line
        )

    def _projection(self, d: ProjectDecl) -> ProjectDecl:
        kind = d.name.split(".", 1)[0]
        if d.source is not None and d.source != kind:
            raise CheckError(
                f"projection {d.name} has a row for each {kind}, so it reads `from {kind}`. "
                f"For a row for each {d.source}, name it {d.source}.{d.name.split('.', 1)[1]}.",
                d.line,
            )
        if d.where is not None and d.source is None:
            raise CheckError(
                f"projection {d.name} has a `where` and no `from`. Write `from {kind}`.",
                d.line,
            )
        frm, scoped_by = d.frm, d.scoped_by
        if d.where is not None:
            everyone = SetIndex(index=f"{kind}.all()", bucket=BucketAll(), line=d.where.line)
            frm = self._population(d.where, everyone, kind)
            if _reads(frm, everyone.index):
                self._index(everyone.index, kind, ByEverything(), d.where.line)
        if d.scope:
            spec: IndexBy = (
                ByField(part=d.scope[0]) if len(d.scope) == 1 else ByComposite(parts=d.scope)
            )
            scoped_by = self._index(
                f"{kind}.by({', '.join(_part_text(p) for p in d.scope)})",
                kind, spec, d.scoped_by_line,
            )
        return replace(d, frm=frm, scoped_by=scoped_by, source=None, where=None, scope=())

    def _population(self, c: Cond, everyone: SetExpr, kind: str) -> SetExpr:
        """The rows of a projection: `where` with nobody's records to start from."""
        if isinstance(c, And):
            return self._kept(c.right, self._population(c.left, everyone, kind), everyone, kind)
        return self._met(c, everyone, kind)

    # ------------------------------------------------------------- where --

    def _kept(self, c: Cond, among: SetExpr, mine: SetExpr, kind: str) -> SetExpr:
        """The records of `among` that meet a condition."""
        if isinstance(c, And):
            return self._kept(c.right, self._kept(c.left, among, mine, kind), mine, kind)
        if isinstance(c, Not):
            return SetOp("difference", among, self._met(c.of, mine, kind), c.line)
        return SetOp("intersect", among, self._met(c, mine, kind), c.line)

    def _met(self, c: Cond, mine: SetExpr, kind: str) -> SetExpr:
        """The records meeting a condition, to be intersected with others."""
        if isinstance(c, Or):
            return SetOp(
                "union", self._met(c.left, mine, kind), self._met(c.right, mine, kind), c.line
            )
        if isinstance(c, And):
            return self._kept(c.right, self._met(c.left, mine, kind), mine, kind)
        if isinstance(c, Not):
            return SetOp("difference", mine, self._met(c.of, mine, kind), c.line)
        if isinstance(c, Named):
            return SetIndex(index=self._filter(c, kind), bucket=BucketAll(), line=c.line)
        text = f"{kind}.where({_test_text(c.spec)})"
        return SetIndex(
            index=self._index(text, kind, c.spec, c.line), bucket=BucketAll(), line=c.line
        )

    def _filter(self, c: Named, kind: str) -> str:
        """A bare word: a declared filter, or a yes-or-no field."""
        name = c.name if "." in c.name else f"{kind}.{c.name}"
        field = self._field(kind, c.name)
        if name in self._filters:
            means = self._filters[name]
            same = isinstance(means, ByPredicate) and (
                (means.field, means.op, means.value) == (c.name, "==", "true")
            )
            if field is not None and not same:
                raise CheckError(
                    f'"{c.name}" is both a filter and a field of {kind}. Write '
                    f"`{c.name} = true` for the field, or rename the filter.",
                    c.line,
                )
            return name
        if field is not None and field.type == "flag":
            spec = ByPredicate(field=c.name, op="==", value="true")
            return self._index(f"{kind}.where({_test_text(spec)})", kind, spec, c.line)
        if field is not None:
            raise CheckError(
                f'"{c.name}" is a {field.type} on {kind}, so on its own it is not a '
                f"condition. Compare it, as in `{c.name} = ...`, or ask whether it is "
                f"there: `{c.name} is set`.",
                c.line,
            )
        known = sorted(n.split(".", 1)[1] for n in self._filters if n.startswith(f"{kind}."))
        raise CheckError(
            f'"{c.name}" is neither a field of {kind} nor a filter over it.'
            + (f" Its filters: {', '.join(known)}." if known else ""),
            c.line,
        )

    # ------------------------------------------------------------ select --

    def _select(self, d: FigureDecl, e: CalcExpr, kind: str | None) -> tuple[CalcExpr, bool]:
        """The calculation over the query's rows, and whether the figure's
        `unit` has been handed on to the fields it reads."""
        spent = False

        def walk(e: CalcExpr) -> CalcExpr:
            nonlocal spent
            if isinstance(e, Agg):
                done, used = self._agg(d, e, kind)
                spent = spent or used
                return done
            if isinstance(e, Setting):
                source = self._figures.get(e.path)
                if source is not None and source.bucketed:
                    return Coord(name=e.path, line=e.line)
                return e
            if isinstance(e, Ladder):
                return replace(
                    e,
                    rungs=tuple(
                        replace(
                            r,
                            left=walk(r.left),
                            then=walk(r.then),
                            right=walk(r.right) if r.right is not None else None,
                        )
                        for r in e.rungs
                    ),
                    otherwise=walk(e.otherwise),
                )
            if isinstance(e, (Arith, Pick)):
                return replace(e, left=walk(e.left), right=walk(e.right))
            return e

        out = walk(e)
        return out, spent

    def _agg(self, d: FigureDecl, e: Agg, kind: str | None) -> tuple[CalcExpr, bool]:
        if kind is None:
            if e.fn == "sum" and e.field is not None and e.minus is None:
                return Sum(set=e.field, measure=None, line=e.line), False
            raise CheckError(
                f"figure {d.name} has {_agg_text(e)} and no `from`, so there are no records "
                "to take it over.",
                e.line,
            )
        if e.fn == "count":
            return Count(set=ROWS, line=e.line), False
        assert e.field is not None
        for path in (e.field, e.minus or ""):
            if path not in self._figures:
                self._bare(kind, path, e.line)
        if e.minus is not None:
            gap = f"{kind}.({e.field} - {e.minus})"
            self._made.setdefault(
                gap,
                DurationMeasure(gap, kind, e.field, e.minus, clock=e.field == "now", line=e.line),
            )
            return _over(e, gap), False
        if e.field in self._figures:
            if e.fn == "sum":
                return Sum(set=ROWS, measure=e.field, line=e.line), False
            if e.fn == "spread":
                return Spread(figure=e.field, set=ROWS, line=e.line), False
            raise CheckError(
                f"figure {d.name} takes the {e.fn} of another figure, {e.field}. A figure "
                "read over records can be added up (`sum`) or shared out (`spread`).",
                e.line,
            )
        if e.fn == "spread":
            raise CheckError(
                f'figure {d.name} spreads "{e.field}", which is not a figure. `spread` '
                "shares one figure's value out over the buckets its subject has records in.",
                e.line,
            )
        if e.fn == "list":
            raise CheckError(
                f"figure {d.name} lists {e.field}. `list` keeps lengths of time, for a "
                "reading to take the mean or the median of: `list(<later> - <earlier>)`. To "
                f"add a field up, use `sum({e.field})`.",
                e.line,
            )
        field = self._field(kind, e.field)
        if e.fn in ("latest", "earliest"):
            # A kind with no `fact` has no types to go by, so there it is the
            # figure's `unit` that says a number is meant. A moment takes none.
            typed = kind in self._facts
            if d.unit is not None or (typed and (field is None or field.type != "moment")):
                return _over(e, f"{kind}.{e.field}"), False
            when = f"{kind}.({e.field})"
            self._made.setdefault(when, MomentMeasure(when, kind, e.field, line=e.line))
            return _over(e, when), False
        if e.fn == "sum" and kind in self._facts:
            return _over(e, f"{kind}.{e.field}"), False
        if d.unit not in ("effort", "count", "amount"):
            raise CheckError(
                f"figure {d.name} takes the {e.fn} of {e.field} and does not say what it is "
                "a number of. Add `unit count`, `unit amount` or `unit effort`.",
                e.line,
            )
        name = f"{kind}.({e.field} in {d.unit})"
        self._made.setdefault(name, FieldMeasure(name, kind, e.field, d.unit, line=e.line))
        return _over(e, name), True

    # ----------------------------------------------------------- lookups --

    def _index(self, name: str, kind: str, spec: IndexBy, line: int) -> str:
        parts = spec.parts if isinstance(spec, ByComposite) else (
            (spec.part,) if isinstance(spec, ByField) else ()
        )
        for path in [p.field for p in parts] + [getattr(spec, "field", "")]:
            self._bare(kind, path, line)
        made = self._made.setdefault(name, IndexDecl(name=name, kind=kind, spec=spec, line=line))
        if not isinstance(made, IndexDecl) or made.spec != spec:
            raise CheckError(f"Two different conditions are both called {name}.", line)
        return name

    def _bare(self, kind: str, path: str, line: int) -> None:
        """One spelling: the `from` has already said whose field it is."""
        if path.startswith(f"{kind}."):
            if kind in self._facts and self._field(kind, path[len(kind) + 1 :]) is None:
                raise CheckError(
                    f'"{path}" is neither a figure declared before this one nor a field '
                    f"of {kind}.",
                    line,
                )
            raise CheckError(
                f"Leave out `{kind}.`: this reads `from {kind}`, so `{path}` is "
                f"`{path[len(kind) + 1:]}`.",
                line,
            )

    def _field(self, kind: str, path: str) -> FactField | None:
        fact = self._facts.get(kind)
        fields: tuple[FactField, ...] = fact.fields if fact is not None else ()
        found: FactField | None = None
        for part in path.split("."):
            found = next((f for f in fields if f.name == part), None)
            if found is None:
                return None
            fields = found.children
        return found


def _reads(e: SetExpr, index: str) -> bool:
    if isinstance(e, SetOp):
        return _reads(e.left, index) or _reads(e.right, index)
    return isinstance(e, SetIndex) and e.index == index


def _over(e: Agg, measure: str) -> CalcExpr:
    if e.fn == "sum":
        return Sum(set=ROWS, measure=measure, line=e.line)
    if e.fn == "list":
        return ListOf(measure=measure, set=ROWS, line=e.line)
    if e.fn == "latest" or e.fn == "earliest":
        return Extreme(which=e.fn, measure=measure, set=ROWS, line=e.line)
    assert e.fn == "mean" or e.fn == "median" or e.fn == "worst", e.fn
    return BucketStat(fn=e.fn, measure=measure, set=ROWS, line=e.line)


def _leaves(e: CalcExpr) -> list[CalcExpr]:
    if isinstance(e, Ladder):
        inside = [e.otherwise]
        for r in e.rungs:
            inside += [r.left, r.then, *([r.right] if r.right is not None else [])]
        return [leaf for i in inside for leaf in _leaves(i)]
    if isinstance(e, (Arith, Pick)):
        return [*_leaves(e.left), *_leaves(e.right)]
    return [e]


# ------------------------------------------------------- one spelling each --


def _part_text(p: IndexField) -> str:
    rule = p.truncate or p.select
    text = p.field
    if p.through is not None:
        text += f" through {p.through.kind}.{p.through.path}"
    if rule is None:
        return text
    text = f"{rule}({text}{f' until {p.until}' if p.until is not None else ''})"
    if p.ahead_only:
        text += f" excluding {p.truncate}s gone"
    if p.overdue_to_current:
        text += f" carrying overdue {p.truncate}s"
    if p.zone is not None:
        zone = f'"{p.zone.named}"' if p.zone.named else f"{p.zone.kind}.{p.zone.field}"
        text += f" in {zone}"
    return text


def _exact(value: float) -> str:
    """Every digit: two numbers written alike would be one condition, and the
    second figure to use it would keep the first one's records."""
    return str(int(value)) if value.is_integer() else repr(value)


def _test_text(spec: IndexBy) -> str:
    if isinstance(spec, ByPredicate):
        value = f'"{spec.value}"' if spec.quoted else spec.value
        return f"{spec.field} {'=' if spec.op == '==' else spec.op} {value}"
    if isinstance(spec, ByCompare):
        return f"{spec.field} {spec.op} {_exact(spec.value)}"
    if isinstance(spec, ByPresence):
        return f"{spec.field} is {'not ' if spec.negated else ''}set"
    assert isinstance(spec, ByAge)
    line = f"{_exact(spec.days)} days" if spec.days is not None else spec.read
    if spec.through is not None:
        line = f"{line} from {spec.local} through {spec.through.kind}.{spec.through.path}"
    return f"{spec.field} {spec.direction} than {line}"


def _agg_text(e: Agg) -> str:
    inside = "*" if e.field is None else e.field
    return f"`{e.fn}({inside}{f' - {e.minus}' if e.minus else ''})`"


def _grouped_text(across: str | None, bucketed: bool) -> str:
    if bucketed:
        return "by time"
    return f"by {across} as well" if across is not None else "by its subject alone"


__all__ = ["ROWS", "lower"]
