"""The notebook: run a definition nobody has saved, and show every step.

A run compiles the draft beside the taught library, evaluates it with the real
engine over the tenant's stored facts, and keeps the result in memory only.
Nothing here writes: not a definition, not a value, not a run-log row.

Decisions a reader should not have to rediscover:

- **One snapshot per run.** Every fact is read inside one repeatable-read,
  read-only transaction, so a push landing mid-run cannot leave a run holding
  half of it -- and the database, not this module's good manners, is what
  guarantees that a run changes nothing.
- **The evaluation runs in a thread of its own.** A pass is minutes of Python
  on a big enough world, and on the server's loop it would freeze every other
  request for as long as it took. The facts are still fetched on the server's
  loop, where the connection lives.
- **A run is refused past `RECORD_LIMIT`, never sampled.** An answer over some
  of the records is a wrong answer that looks like a right one.
- **Runs are a cache, not a record.** The last few are kept so that choosing
  another subject costs nothing and a re-run can say what moved. One that has
  been dropped answers 410 and the page runs it again.
- **It needs the edit grant**, like the dry-run check: it stores nothing, but
  it is drafting, and it is the one UI route that spends real compute.
"""

from __future__ import annotations

import asyncio
import dataclasses
import secrets
import time
from collections import OrderedDict
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

import asyncpg
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from ..engine.buckets import read_path, subject_of, tail_of
from ..engine.evaluate import band_of
from ..engine.explain import explain, with_lines
from ..engine.project import format_value
from ..engine.serve import availability, band_thresholds, thresholds_for
from ..facade import Uratori
from ..lang.check import compile_source
from ..lang.draft import Assembled, assemble, extract, merged
from ..lang.lex import DefinitionError
from ..lang.plan import FigurePlan, Library, Value
from ..results import Ok
from ..schema import Schema
from ..store.base import FactRow
from ..store.memory import MemoryEngineStore
from ..store.postgres import PostgresEngineStore, PostgresFactStore
from . import db
from .runtime import State, World, compile_for_teach, ready, state_of

RECORD_LIMIT = 300_000
RUNS_KEPT = 3
DRAFT_LIMIT = 100_000


class TooMuch(Exception):
    """This run would read more than a notebook run may."""

    def __init__(self, kind: str, count: int) -> None:
        super().__init__(kind)
        self.kind = kind
        self.count = count


class Snapshot:
    """The tenant's facts as one run sees them, loaded a kind at a time.

    Used from the run's thread while the connection belongs to the server's
    loop, so each load hops across and back. Once the run is over everything it
    read is held here, and later questions about it touch no database.
    """

    def __init__(
        self, connection: Any, tenant: str, loop: asyncio.AbstractEventLoop
    ) -> None:
        self._source = PostgresFactStore(connection)
        self._connection = connection
        self._tenant = tenant
        self._loop = loop
        self._kinds: dict[str, dict[str, FactRow]] = {}
        self._closed = False
        self.held = 0

    def close(self) -> None:
        self._closed = True

    async def _load(self, kind: str) -> dict[str, FactRow]:
        count = await db.count_kind(self._connection, self._tenant, kind)
        if self.held + count > RECORD_LIMIT:
            raise TooMuch(kind, count)
        rows = await self._source.of_kind(self._tenant, kind)
        return {row.key: row for row in rows}

    async def _kind(self, kind: str) -> dict[str, FactRow]:
        if kind not in self._kinds:
            if self._closed:
                # A kind only an explanation asks about, after the snapshot's
                # transaction has gone. Loading it now would mix two moments.
                return {}
            loading: Coroutine[Any, Any, dict[str, FactRow]] = self._load(kind)
            if asyncio.get_running_loop() is self._loop:
                rows = await loading
            else:
                rows = await asyncio.wrap_future(
                    asyncio.run_coroutine_threadsafe(loading, self._loop)
                )
            self._kinds[kind] = rows
            self.held += len(rows)
        return self._kinds[kind]

    async def of_kind(self, tenant: str, kind: str) -> list[FactRow]:
        return list((await self._kind(kind)).values())

    async def some(self, tenant: str, kind: str, keys: Sequence[str]) -> list[FactRow]:
        held = await self._kind(kind)
        return [held[key] for key in keys if key in held]

    async def any_of_kind(self, tenant: str, kind: str) -> bool:
        return bool(await self._kind(kind))


@dataclass
class Answered:
    label: str
    value: Value
    display: str | None
    level: str | None


@dataclass
class Run:
    id: str
    tenant: str
    library: Library
    schema: Schema
    store: MemoryEngineStore
    facts: Snapshot
    assembled: Assembled
    answers: dict[str, dict[str, Answered]] = field(default_factory=dict)
    """figure -> subject -> what this run answered."""

    live: dict[str, dict[str, str | None]] = field(default_factory=dict)
    """figure -> subject -> what the board shows today, where it shows one."""

    before: dict[str, dict[str, str | None]] = field(default_factory=dict)
    """figure -> subject -> what the run this one replaced answered."""


class Runs:
    def __init__(self) -> None:
        self._held: OrderedDict[str, Run] = OrderedDict()
        self.turn = asyncio.Lock()
        """One evaluation at a time: each may hold a few hundred thousand
        records, and two people pressing Run must queue rather than double it."""

    def get(self, run: str | None) -> Run | None:
        held = self._held.get(run) if run is not None else None
        if held is not None and run is not None:
            self._held.move_to_end(run)
        return held

    def keep(self, run: Run) -> None:
        self._held[run.id] = run
        while len(self._held) > RUNS_KEPT:
            self._held.popitem(last=False)


# -------------------------------------------------------------------- wire --


class OpenOut(BaseModel):
    """A taught figure as the notebook opens it."""

    draft: str
    uses: list[UseOut]


class UseOut(BaseModel):
    """A taught declaration a draft leans on and could bring in to change."""

    name: str
    kind: Literal["group", "filter", "measure", "figure"]
    source: str


class RunIn(BaseModel):
    draft: str
    previous: str | None = None
    """The run this one replaces, so the answers can say what moved."""


class DraftRefusal(BaseModel):
    message: str
    line: int | None
    elsewhere: str | None = None
    """The taught declaration that no longer compiles because of this draft,
    when the fault is not on one of the draft's own lines."""


class RanFigure(BaseModel):
    name: str
    subjects: int
    live: bool
    """Whether the board has current answers of its own to compare with."""


class RunOut(BaseModel):
    ok: bool
    refusal: DraftRefusal | None = None
    run: str | None = None
    figures: list[RanFigure] = []
    uses: list[UseOut] = []
    records: int = 0
    seconds: float = 0.0


class AnswerOut(BaseModel):
    subject: str
    name: str
    display: str | None
    level: str | None
    live: str | None
    differs: bool
    """From the board's own answer today. False where there is none."""

    was: str | None
    """The previous run's answer, when it is not this one's."""


class AnswersOut(BaseModel):
    figure: str
    total: int
    matching: int
    differing: int
    moved: int
    answers: list[AnswerOut]


class RowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    title: str | None
    cells: list[str | None]
    value: str | None
    running: str | None
    picked: bool
    figure: str | None
    subject: str | None


class ListingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    rows: list[RowOut]
    total: int


class CheckOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    text: str
    worked: str | None
    verdict: Literal["matched", "failed", "unknown", "not-reached"]


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: Literal["choose", "keep", "drop", "add", "read", "figures", "work", "band"]
    title: str
    code: str
    line: int | None
    set: str | None
    record_kind: str | None
    before: int | None
    after: int | None
    columns: list[str]
    value_column: str | None
    running: bool
    kept: ListingOut | None
    left_out: ListingOut | None
    warnings: list[str]
    written: str | None
    worked: str | None
    result: str | None
    checks: list[CheckOut]


class SectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    figure: str
    subject: str
    title: str
    doc: str
    result: str | None
    level: str | None
    steps: list[StepOut]


class ExplanationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    figure: str
    subject: str
    subject_name: str
    sentence: str
    result: str | None
    level: str | None
    agrees: bool | None
    sections: list[SectionOut]


class MergeOut(BaseModel):
    ok: bool
    source: str | None = None
    refusal: DraftRefusal | None = None


OpenOut.model_rebuild()


# ------------------------------------------------------------------ the run --


def _refused(refusal: DefinitionError, assembled: Assembled | None) -> DraftRefusal:
    message = getattr(refusal, "message", None) or str(refusal)
    line = getattr(refusal, "line", None)
    if assembled is None:
        return DraftRefusal(message=message, line=line)
    origin = assembled.origin(line)
    if origin is None:
        return DraftRefusal(message=message, line=None)
    if origin.drafted:
        return DraftRefusal(message=message, line=origin.line)
    return DraftRefusal(message=message, line=None, elsewhere=origin.declaration)


def _only(library: Library, wanted: Sequence[str]) -> Library:
    """The library cut down to these figures and whatever they read, so a run
    neither computes nor loads anything its answer does not rest on."""
    figures: dict[str, FigurePlan] = {}
    todo = list(wanted)
    while todo:
        name = todo.pop()
        plan = library.figure(name)
        if plan is None or name in figures:
            continue
        figures[name] = plan
        todo += [*plan.reads, *plan.band_reads, *(s for s, _ in plan.combines.values())]
    indexes: set[str] = set()
    measures: set[str] = set()
    for plan in figures.values():
        indexes |= set(plan.indexes)
        if plan.scope_index is not None:
            indexes.add(plan.scope_index)
        measures |= set(plan.measures)
    return dataclasses.replace(
        library,
        figures=tuple(p for p in library.figures if p.name in figures),
        indexes={n: i for n, i in library.indexes.items() if n in indexes},
        measures={n: m for n, m in library.measures.items() if n in measures},
        readings=(),
        projections=(),
        summaries=(),
        bundles=(),
    )


async def _answers(run: Run, plan: FigurePlan) -> dict[str, Answered]:
    thresholds = await band_thresholds(run.store, run.library, run.tenant, plan, run.facts)
    across: dict[str, str] = {}
    name_field = run.schema.name_fields.get(plan.across) if plan.across else None
    if plan.across is not None and name_field is not None:
        for row in await run.facts.of_kind(run.tenant, plan.across):
            found = read_path(row.value, name_field)
            if found:
                across[row.key] = found[0]
    out: dict[str, Answered] = {}
    for stored in await run.store.values(run.tenant, plan.name, plan.version):
        label = stored.label or subject_of(stored.subject)
        tail = tail_of(stored.subject)
        if tail is not None:
            label = f"{label}, {across.get(tail, tail)}"
        out[stored.subject] = Answered(
            label=label,
            value=stored.value,
            display=_display(stored.value, plan),
            level=(
                band_of(plan.band, stored.value, thresholds_for(thresholds, stored.subject))
                if plan.band is not None
                else None
            ),
        )
    return out


def _display(value: Any, plan: FigurePlan) -> str | None:
    return None if value is None else format_value(value, plan.unit)


async def _live(
    s: State, world: World, tenant: str, name: str
) -> dict[str, str | None] | None:
    """The board's own answers, only where they are current: comparing a draft
    with a number an older definition left behind would report a difference the
    draft did not make."""
    library = world.library
    plan = library.figure(name) if library is not None else None
    if library is None or plan is None:
        return None
    store = PostgresEngineStore(s.pool)
    if not isinstance(await availability(store, library, tenant, plan), Ok):
        return None
    return {
        v.subject: _display(v.value, plan) for v in await store.values(tenant, name, plan.version)
    }


async def _evaluate(s: State, world: World, tenant: str, assembled: Assembled, library: Library) -> Run:
    library = _only(library, assembled.figures)
    schema = world.schema.taught_by(library)
    store = MemoryEngineStore()
    async with (
        s.pool.acquire() as connection,
        connection.transaction(isolation="repeatable_read", readonly=True),
    ):
        facts = Snapshot(connection, tenant, asyncio.get_running_loop())
        run = Run(
            id=secrets.token_hex(8),
            tenant=tenant,
            library=library,
            schema=schema,
            store=store,
            facts=facts,
            assembled=assembled,
        )

        async def work() -> None:
            engine = Uratori(schema=schema, library=library, store=store, facts=facts)
            await engine.execute(tenant, full=True)
            for name in assembled.figures:
                plan = library.figure(name)
                assert plan is not None
                run.answers[name] = await _answers(run, plan)
            # An explanation names people and coordinates the pass itself had
            # no reason to look up; they belong to the same moment.
            for plan in library.figures:
                for kind in (plan.scope, plan.across):
                    if kind is not None:
                        await facts.of_kind(tenant, kind)

        await asyncio.to_thread(lambda: asyncio.run(work()))
        facts.close()
    for name in assembled.figures:
        live = await _live(s, world, tenant, name)
        if live is not None:
            run.live[name] = live
    return run


def _uses(library: Library, taught: str, names: Sequence[str], drafted: frozenset[str]) -> list[UseOut]:
    """What these figures read that the draft does not hold, nearest first."""
    out: list[UseOut] = []
    seen: set[str] = set(drafted)

    def add(name: str, kind: Literal["group", "filter", "measure", "figure"]) -> None:
        if name not in seen:
            seen.add(name)
            source = extract(taught, [name]).strip("\n")
            if source:
                out.append(UseOut(name=name, kind=kind, source=source))

    for name in names:
        plan = library.figure(name)
        if plan is None:
            continue
        for index in plan.indexes:
            add(index, "group" if library.indexes[index].bucketed else "filter")
        for measure in plan.measures:
            add(measure, "measure")
        for figure in (*plan.reads, *plan.band_reads):
            add(figure, "figure")
    return out


def router(*, edit: bool) -> APIRouter:
    notebook = APIRouter()
    runs = Runs()

    def granted() -> None:
        if not edit:
            raise HTTPException(
                status_code=403,
                detail=(
                    "This deployment does not grant editing from the UI, and the notebook "
                    "is part of it. Set URATORI_UI_EDIT=on to enable both."
                ),
            )

    def held(run: str) -> Run:
        granted()
        found = runs.get(run)
        if found is None:
            raise HTTPException(
                status_code=410, detail="This run is no longer held. Run it again."
            )
        return found

    def sized(draft: str) -> None:
        if len(draft) > DRAFT_LIMIT:
            raise HTTPException(
                status_code=413,
                detail=f"A notebook draft may be {DRAFT_LIMIT:,} characters at most.",
            )

    @notebook.get("/ui/api/notebook/open/{figure}", response_model=OpenOut, include_in_schema=False)
    async def open_figure(figure: str, request: Request) -> OpenOut:
        granted()
        world, library = ready(state_of(request))
        if library.figure(figure) is None:
            raise HTTPException(status_code=404, detail=f"No figure called {figure}")
        taught = world.source or ""
        return OpenOut(
            draft=extract(taught, [figure]),
            uses=_uses(library, taught, [figure], frozenset([figure])),
        )

    @notebook.post(
        "/ui/api/tenants/{tenant}/notebook", response_model=RunOut, include_in_schema=False
    )
    async def run_draft(tenant: str, body: RunIn, request: Request) -> RunOut:
        granted()
        sized(body.draft)
        s = state_of(request)
        world, _library = ready(s)
        taught = world.source or ""
        assembled: Assembled | None = None
        try:
            assembled = assemble(taught, body.draft)
            if not assembled.figures:
                return RunOut(
                    ok=False,
                    refusal=DraftRefusal(
                        message="There is no figure here to run. Write one, or open one "
                        "from the library.",
                        line=None,
                    ),
                )
            library = compile_source(assembled.source, world.schema)
        except DefinitionError as refusal:
            return RunOut(ok=False, refusal=_refused(refusal, assembled))
        if not await db.tenant_exists(s.pool, tenant):
            raise HTTPException(
                status_code=404, detail=f"No tenant called {tenant} holds any facts here"
            )
        started = time.monotonic()
        async with runs.turn:
            try:
                run = await _evaluate(s, world, tenant, assembled, library)
            except TooMuch as refusal:
                raise HTTPException(
                    status_code=413,
                    detail=(
                        f"This reads {refusal.count:,} {refusal.kind} records, and a "
                        f"notebook run may read {RECORD_LIMIT:,} in all. It was not run on "
                        "a sample, because an answer over some of the records is wrong."
                    ),
                ) from refusal
            except asyncpg.PostgresError as failure:
                raise HTTPException(
                    status_code=503, detail=f"The facts could not be read: {failure}"
                ) from failure
        previous = runs.get(body.previous)
        if previous is not None and previous.tenant == tenant:
            run.before = {
                name: {subject: a.display for subject, a in answers.items()}
                for name, answers in previous.answers.items()
            }
        runs.keep(run)
        return RunOut(
            ok=True,
            run=run.id,
            figures=[
                RanFigure(name=n, subjects=len(run.answers[n]), live=n in run.live)
                for n in assembled.figures
            ],
            uses=_uses(run.library, taught, assembled.figures, assembled.drafted),
            records=run.facts.held,
            seconds=round(time.monotonic() - started, 2),
        )

    @notebook.get(
        "/ui/api/notebook/runs/{run}/answers", response_model=AnswersOut, include_in_schema=False
    )
    async def answers(
        run: str,
        figure: str,
        order: Literal["name", "high", "low"] = "name",
        only: Literal["all", "differing", "moved"] = "all",
        q: str = "",
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
    ) -> AnswersOut:
        found = held(run)
        if figure not in found.answers:
            raise HTTPException(status_code=404, detail=f"This run did not compute {figure}")
        live = found.live.get(figure)
        before = found.before.get(figure, {})
        rows: list[tuple[Answered, AnswerOut]] = []
        for subject, a in found.answers[figure].items():
            shown = live.get(subject) if live is not None else None
            was = before.get(subject)
            rows.append(
                (
                    a,
                    AnswerOut(
                        subject=subject,
                        name=a.label,
                        display=a.display,
                        level=a.level,
                        live=shown,
                        differs=live is not None and shown != a.display,
                        was=was if subject in before and was != a.display else None,
                    ),
                )
            )
        differing = sum(1 for _, r in rows if r.differs)
        moved = sum(1 for _, r in rows if r.was is not None)
        wanted = q.strip().lower()
        matching = [
            (a, r)
            for a, r in rows
            if (not wanted or wanted in r.name.lower() or wanted in r.subject.lower())
            and (only != "differing" or r.differs)
            and (only != "moved" or r.was is not None)
        ]
        matching.sort(key=lambda pair: (pair[1].name.lower(), pair[1].subject))
        if order != "name":
            # Stable over the name order, and an absent answer is last either
            # way: it is neither the highest nor the lowest of anything.
            sign = -1.0 if order == "high" else 1.0

            def rank(pair: tuple[Answered, AnswerOut]) -> tuple[int, float]:
                value = pair[0].value
                return (0, sign * value) if isinstance(value, (int, float)) else (1, 0.0)

            matching.sort(key=rank)
        return AnswersOut(
            figure=figure,
            total=len(rows),
            matching=len(matching),
            differing=differing,
            moved=moved,
            answers=[r for _, r in matching[:limit]],
        )

    @notebook.get(
        "/ui/api/notebook/runs/{run}/steps", response_model=ExplanationOut, include_in_schema=False
    )
    async def steps(run: str, figure: str, subject: str) -> ExplanationOut:
        found = held(run)
        plan = found.library.figure(figure)
        if plan is None:
            raise HTTPException(status_code=404, detail=f"This run did not compute {figure}")
        explanation = await explain(
            found.store, found.facts, found.library, found.schema, found.tenant, plan, subject
        )
        if explanation is None:
            raise HTTPException(
                status_code=404, detail=f"{figure} has no answer for {subject} in this run"
            )

        def home(line: int | None) -> int | None:
            origin = found.assembled.origin(line)
            return origin.line if origin is not None and origin.drafted else None

        return ExplanationOut.model_validate(with_lines(explanation, home))

    @notebook.post("/ui/api/notebook/merge", response_model=MergeOut, include_in_schema=False)
    async def merge(body: RunIn, request: Request) -> MergeOut:
        """The library's source with this draft written into it. Nothing is
        saved: the Editor shows what would change, and its save is the save."""
        granted()
        sized(body.draft)
        world, _library = ready(state_of(request))
        try:
            source = merged(world.source or "", body.draft)
            compile_for_teach(source, world)
        except DefinitionError as refusal:
            return MergeOut(ok=False, refusal=DraftRefusal(message=str(refusal), line=None))
        return MergeOut(ok=True, source=source)

    return notebook
