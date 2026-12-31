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
  loop, where the connection lives, and decoded in the thread. A caller who
  goes away does not stop it, so the turn is held until the thread is done.
- **So does every question about a run**, one at a time per run: laying out
  the answers of two hundred thousand subjects is a second of Python too.
- **What is served rather than stored is worked out on asking.** A reading's
  window is an argument, so changing it re-reads the run and never repeats it.
  Every question about one run is answered at the instant the run was made.
- **A run is refused past `RECORD_LIMIT`, never sampled.** An answer over some
  of the records is a wrong answer that looks like a right one.
- **Runs are a cache, not a record.** The last several are kept so that choosing
  another subject costs nothing and a re-run can say what moved. One that has
  been dropped answers 410 and the page runs it again.
- **It needs the edit grant**, like the dry-run check: it stores nothing, but
  it is drafting, and it is the one UI route that spends real compute.
"""

from __future__ import annotations

import asyncio
import dataclasses
import math
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, cast

import asyncpg
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from ..engine.explain import Explanation, _Explainer, explain, with_lines
from ..engine.explain_served import explain_served
from ..engine.moves import moves
from ..engine.serve import now_ms
from ..engine.tabulate import (
    Answered,
    Asked,
    Kind,
    Table,
    Target,
    comparable,
    tabulate,
)
from ..facade import Uratori
from ..lang.check import compile_source
from ..lang.draft import Assembled, DraftError, Origin, assemble, extract, locate, merged
from ..lang.lex import DefinitionError
from ..lang.plan import FigurePlan, Library, ProjectPlan, ReadingPlan, SummarisePlan, Value
from ..schema import Schema
from ..store.base import EngineStore, FactRow
from ..store.memory import MemoryEngineStore
from ..store.postgres import PostgresEngineStore, PostgresFactStore
from ..windows import WindowError, window_token
from . import db
from .runtime import State, World, compile_for_teach, fingerprint, ready, state_of

RECORD_LIMIT = 300_000
RUNS_KEPT = 12
RECORDS_KEPT = 900_000
"""Runs are let go oldest first past either: small ones are cheap to hold, and
one person's three must not push out another's."""
ROWS_KEPT = 200_000
ASKS_KEPT = 16
"""What a run remembers of the questions already asked of it. The window and
the subject are the caller's, so there is no end to the different ones."""
BOARD_FOR = 10.0
"""Seconds a board answer stands for the ones after it: typing in the search
box asks again with every letter, and the board has not moved."""
WAITING = 4
"""How many runs may queue behind the one going. Past it the answer is "busy":
a page that was closed leaves its run in the line."""
DRAFT_LIMIT = 100_000


class TooMuch(Exception):
    """This run would read more than a notebook run may."""

    def __init__(self, kind: str, count: int) -> None:
        super().__init__(kind)
        self.kind = kind
        self.count = count


class NotHeld(Exception):
    """A question about a run needs something the run may not have."""


class BoardStore:
    """The tenant's stored answers, read from a run's thread.

    Each call hops to the server's loop, where the pool lives. Only reading is
    passed on: a comparison has no business changing what it compares with.
    """

    READS = frozenset({
        "pointer", "pointers", "index_stamps", "legacy_index_set", "buckets_holding", "members",
        "all_buckets", "bucket_keys", "index_has_rows", "value", "values", "values_under",
        "values_citing", "values_in_range", "subjects",
    })

    def __init__(self, store: PostgresEngineStore, loop: asyncio.AbstractEventLoop) -> None:
        self._store = store
        self._loop = loop

    def __getattr__(self, name: str) -> Callable[..., Coroutine[Any, Any, Any]]:
        if name not in self.READS:
            raise NotHeld(name)
        method = getattr(self._store, name)

        async def call(*args: Any, **more: Any) -> Any:
            return await asyncio.wrap_future(
                asyncio.run_coroutine_threadsafe(method(*args, **more), self._loop)
            )

        return call


Question = tuple[str, str, str | None]
"""(target, window, scope)."""


class Asks:
    """The latest answers, by question, within a bound."""

    def __init__(self) -> None:
        self._held: OrderedDict[Question, tuple[float, Table | None]] = OrderedDict()

    def get(self, question: Question, within: float = math.inf) -> tuple[Table | None] | None:
        found = self._held.get(question)
        if found is None or time.monotonic() - found[0] > within:
            return None
        self._held.move_to_end(question)
        return (found[1],)

    def put(self, question: Question, table: Table | None) -> None:
        self._held[question] = (time.monotonic(), table)
        self._held.move_to_end(question)
        while len(self._held) > 1 and (
            len(self._held) > ASKS_KEPT
            or sum(len(t.rows) for _, t in self._held.values() if t is not None) > ROWS_KEPT
        ):
            self._held.popitem(last=False)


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

    async def _load(self, kind: str) -> list[Any]:
        count = await db.count_kind(self._connection, self._tenant, kind)
        if self.held + count > RECORD_LIMIT:
            raise TooMuch(kind, count)
        self.held += count
        return await self._source.raw_of_kind(self._tenant, kind)

    async def _kind(self, kind: str) -> dict[str, FactRow]:
        if kind not in self._kinds:
            if self._closed:
                # The snapshot's transaction has gone, and loading a kind now
                # would mix two moments.
                raise NotHeld(kind)
            loading: Coroutine[Any, Any, list[Any]] = self._load(kind)
            if asyncio.get_running_loop() is self._loop:
                rows = await loading
            else:
                rows = await asyncio.wrap_future(
                    asyncio.run_coroutine_threadsafe(loading, self._loop)
                )
            self._kinds[kind] = {row.key: row for row in self._source.decoded(rows)}
        return self._kinds[kind]

    async def of_kind(self, tenant: str, kind: str) -> list[FactRow]:
        return list((await self._kind(kind)).values())

    async def some(self, tenant: str, kind: str, keys: Sequence[str]) -> list[FactRow]:
        held = await self._kind(kind)
        return [held[key] for key in keys if key in held]

    async def any_of_kind(self, tenant: str, kind: str) -> bool:
        return bool(await self._kind(kind))


@dataclass
class Run:
    id: str
    tenant: str
    library: Library
    schema: Schema
    store: MemoryEngineStore
    facts: Snapshot
    assembled: Assembled
    targets: tuple[Target, ...] = ()
    at_ms: float = 0.0
    tables: Asks = field(default_factory=Asks)
    boards: Asks = field(default_factory=Asks)
    turn: asyncio.Lock = field(default_factory=asyncio.Lock)
    """One question at a time: reading a carried figure fills it in, in this
    run's own store, and two threads must not do that at once."""

    before: Run | None = None
    """The run this one replaced, so an answer can say what moved."""

    def target(self, name: str) -> Target | None:
        return next((t for t in self.targets if t.id == name), None)

    async def work_out(self, target: Target, asked: Asked) -> Table:
        """From a thread of the run's own: see `table`."""
        question = (target.id, asked.window, asked.scope)
        known = self.tables.get(question)
        if known is not None and known[0] is not None:
            return known[0]
        table = await tabulate(
            self.store, self.facts, self.library, self.schema, self.tenant, target, asked
        )
        self.tables.put(question, table)
        return table

    async def ask[T](self, work: Callable[[], Coroutine[Any, Any, T]]) -> T:
        async def alone() -> T:
            async with self.turn:
                return await asyncio.to_thread(lambda: asyncio.run(work()))

        # Shielded for the reason a run is: the thread goes on regardless.
        return await asyncio.shield(asyncio.create_task(alone()))

    async def table(self, target: Target, asked: Asked) -> Table:
        known = self.tables.get((target.id, asked.window, asked.scope))
        if known is not None and known[0] is not None:
            return known[0]
        return await self.ask(lambda: self.work_out(target, asked))


class Runs:
    def __init__(self) -> None:
        self._held: OrderedDict[str, Run] = OrderedDict()
        self.turn = asyncio.Lock()
        """One evaluation at a time: each may hold a few hundred thousand
        records, and two people pressing Run must queue rather than double it."""

        self.waiting = 0

    def get(self, run: str | None) -> Run | None:
        held = self._held.get(run) if run is not None else None
        if held is not None and run is not None:
            self._held.move_to_end(run)
        return held

    def keep(self, run: Run) -> None:
        self._held[run.id] = run
        while len(self._held) > RUNS_KEPT or (
            len(self._held) > 1 and self._records() > RECORDS_KEPT
        ):
            self._held.popitem(last=False)

    def _records(self) -> int:
        """Counting what a held run still compares itself with."""
        every = {r.id: r for run in self._held.values() for r in (run, run.before) if r}
        return sum(run.facts.held for run in every.values())


# -------------------------------------------------------------------- wire --


class OpenOut(BaseModel):
    """A taught declaration as the notebook opens it."""

    draft: str
    uses: list[UseOut]


class UseOut(BaseModel):
    """A taught declaration a draft leans on and could bring in to change."""

    name: str
    kind: Kind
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


class FieldReadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: str
    field: str
    does: str


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    kind: Kind
    fields: list[FieldReadOut]
    arrivals: list[str]
    clock: str | None


class FeedOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    kind: Kind | Literal["bundle"]
    """A bundle is never run as itself, but it is something a number feeds."""

    through: str


class MovesOut(BaseModel):
    """What recalculates a definition, and what it recalculates in turn, over
    the whole library with this draft in it."""

    model_config = ConfigDict(from_attributes=True)

    sources: list[SourceOut]
    feeds: list[FeedOut]
    everything: list[str]


class TargetOut(BaseModel):
    """One thing this run can be asked for."""

    id: str
    kind: Kind
    name: str
    windows: list[str]
    """The spans a bundle fixed. Empty for a reading whose window is the
    reader's to choose, and for everything that takes none."""

    windowed: bool
    moves: MovesOut


class RunOut(BaseModel):
    ok: bool
    refusal: DraftRefusal | None = None
    run: str | None = None
    targets: list[TargetOut] = []
    uses: list[UseOut] = []
    records: int = 0
    seconds: float = 0.0


class AnswerOut(BaseModel):
    subject: str
    name: str
    cells: list[str | None]
    level: str | None
    live: list[str | None] | None
    """What the board answers today, cell for cell, where it answers."""

    differs: bool
    """From the board's own answer today. False where there is none."""

    was: list[str | None] | None
    """The previous run's answer, when it is not this one's."""

    live_level: str | None = None
    was_level: str | None = None
    """The words that went with those. A band can move with every number still."""


class ScopeOut(BaseModel):
    subject: str
    name: str


class AnswersOut(BaseModel):
    of: str
    columns: list[str]
    paged: bool
    compared: bool
    """Whether the board has current answers of its own to compare with."""

    note: str | None
    total: int
    matching: int
    differing: int
    moved: int
    answers: list[AnswerOut]
    scopes: list[ScopeOut]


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
    of: Kind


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

    kind: Literal[
        "choose", "keep", "drop", "add", "read", "figures", "fields", "work", "check", "band", "carry"
    ]
    code: str
    rule: str | None
    unfiled: bool
    line: int | None
    record_kind: str | None
    before: int | None
    after: int | None
    columns: list[str]
    value_column: str | None
    running: bool
    kept: ListingOut | None
    left_out: ListingOut | None
    warnings: list[str]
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
    fingerprint: str | None = None
    """Of the library this was written into, so a save made meanwhile is
    refused by the Editor instead of overwritten."""

    refusal: DraftRefusal | None = None


OpenOut.model_rebuild()


# ------------------------------------------------------------------ the run --


def _refused(
    refusal: DefinitionError, home: Callable[[int | None], Origin | None] | None
) -> DraftRefusal:
    """`home` finds the reader's own line; None when the line is theirs already."""
    message = getattr(refusal, "message", None) or str(refusal)
    line = getattr(refusal, "line", None)
    if home is None:
        return DraftRefusal(message=message, line=line)
    origin = home(line)
    if origin is None:
        return DraftRefusal(message=message, line=None)
    if origin.drafted:
        return DraftRefusal(message=message, line=origin.line)
    return DraftRefusal(message=message, line=None, elsewhere=origin.declaration)


TOO_DEEP = DraftRefusal(message="This is nested too deeply to work through.", line=None)


def _scoped(library: Library, target: Target) -> bool:
    summary = library.summary(target.name) if target.kind == "summary" else None
    plan = library.projection(summary.over if summary else target.name)
    return target.kind in ("projection", "summary") and plan is not None and plan.scoped_by is not None


def _targets(library: Library, names: Sequence[str]) -> tuple[Target, ...]:
    out: list[Target] = []
    for name in names:
        bundle = library.bundle(name)
        if bundle is not None:
            # A bundle computes nothing: what there is to look at is its
            # members, each at the windows the bundle fixed.
            out += [
                Target(
                    f"{name}.{m.slot}", m.kind, m.name,
                    tuple(window_token(w) for w in m.windows or ()),
                )
                for m in bundle.members
            ]
            continue
        kind: Kind
        if library.figure(name) is not None:
            kind = "figure"
        elif library.reading(name) is not None:
            kind = "reading"
        elif library.projection(name) is not None:
            kind = "projection"
        elif library.summary(name) is not None:
            kind = "summary"
        else:
            kind = "filter"
        out.append(Target(name, kind, name))
    return tuple(out)


def _reached(library: Library, targets: Sequence[Target]) -> Library:
    """The library cut down to what these rest on, so a run neither computes
    nor loads anything its answers do not need."""
    figures: dict[str, FigurePlan] = {}
    readings: dict[str, ReadingPlan] = {}
    projections: dict[str, ProjectPlan] = {}
    summaries: dict[str, SummarisePlan] = {}
    indexes = {t.name for t in targets if t.kind == "filter"}
    measures: set[str] = set()
    todo = [t.name for t in targets]
    while todo:
        name = todo.pop()
        if (figure := library.figure(name)) is not None and name not in figures:
            figures[name] = figure
            todo += [*figure.reads, *figure.band_reads, *(s for s, _ in figure.combines.values())]
            indexes |= {*figure.indexes, *([figure.scope_index] if figure.scope_index else [])}
            measures |= set(figure.measures)
        if (reading := library.reading(name)) is not None and name not in readings:
            readings[name] = reading
            todo += [*([reading.source] if reading.source else []), *reading.band_reads]
        if (projection := library.projection(name)) is not None and name not in projections:
            projections[name] = projection
            todo += projection.figures
            indexes |= {*projection.indexes, *([projection.scoped_by] if projection.scoped_by else [])}
        if (summary := library.summary(name)) is not None and name not in summaries:
            summaries[name] = summary
            todo.append(summary.over)
    return dataclasses.replace(
        library,
        figures=tuple(p for p in library.figures if p.name in figures),
        indexes={n: i for n, i in library.indexes.items() if n in indexes},
        measures={n: m for n, m in library.measures.items() if n in measures},
        readings=tuple(readings.values()),
        projections=tuple(projections.values()),
        summaries=tuple(summaries.values()),
        bundles=(),
    )


def _kinds(library: Library) -> set[str]:
    """Every kind an answer or its explanation may ask about. The pass has no
    reason to look some of them up, and they belong to the same moment."""
    out: set[str] = set()
    for plan in library.figures:
        out |= {plan.scope, *([plan.across] if plan.across else [])}
    for projection in library.projections:
        out |= {projection.kind, *(j.kind for j in projection.joins)}
    for measure in library.measures.values():
        out.add(measure.kind)
    for index in library.indexes.values():
        out.add(index.kind)
        parts = getattr(index.spec, "parts", None) or [getattr(index.spec, "part", None)]
        out |= {p.through.kind for p in parts if p is not None and p.through is not None}
    return out


async def _live(s: State, world: World, run: Run, target: Target, asked: Asked) -> Table | None:
    """The board's own answer to the same question, at the same instant and
    over the same records, or None where it has none that is current."""
    library = world.library
    if library is None or target.kind == "filter":
        return None
    question = (target.id, asked.window, asked.scope)
    known = run.boards.get(question, BOARD_FOR)
    if known is not None:
        return known[0]
    store = cast(EngineStore, BoardStore(PostgresEngineStore(s.pool), asyncio.get_running_loop()))
    schema = world.schema.taught_by(library)

    async def compare() -> Table | None:
        try:
            if not await comparable(store, library, run.tenant, target):
                return None
            return await tabulate(store, run.facts, library, schema, run.tenant, target, asked)
        except (NotHeld, WindowError):
            # It reads something the draft no longer does.
            return None

    table = await run.ask(compare)
    run.boards.put(question, table)
    return table


def _same(a: Value, b: Value) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def _alike(a: Answered, b: Answered) -> bool:
    return (
        len(a.values) == len(b.values)
        and a.level == b.level
        and all(_same(x, y) for x, y in zip(a.values, b.values, strict=True))
    )


def _beside(old: Answered, new: Answered) -> list[str | None]:
    """An earlier answer's cells, written out in full where rounding would
    print two different numbers the same."""
    return [
        f"{was:.12g}"
        if cell == new.cells[n]
        and isinstance(was, (int, float))
        and not _same(was, new.values[n])
        else cell
        for n, (cell, was) in enumerate(zip(old.cells, old.values, strict=False))
        if n < len(new.cells)
    ]


def _page(
    of: str, table: Table, board: Table | None, before: Table | None,
    *, order: str, only: str, q: str, limit: int,
) -> AnswersOut:
    live = {a.subject: a for a in board.rows} if board is not None else {}
    was = {a.subject: a for a in before.rows} if before is not None else {}
    differing = {
        a.subject for a in table.rows
        if board is not None and ((b := live.get(a.subject)) is None or not _alike(a, b))
    }
    moved = {
        a.subject for a in table.rows if (b := was.get(a.subject)) is not None and not _alike(a, b)
    }
    wanted = q.strip().lower()
    matching = [
        a
        for a in table.rows
        if (not wanted or wanted in a.label.lower() or wanted in a.subject.lower())
        and (only != "differing" or a.subject in differing)
        and (only != "moved" or a.subject in moved)
    ]
    if order != "given" or not table.paged:
        matching.sort(key=lambda a: (a.label.lower(), a.subject))
    if order in ("high", "low"):
        # Stable over the name order, and an absent answer is last either
        # way: it is neither the highest nor the lowest of anything.
        sign = -1.0 if order == "high" else 1.0

        def rank(a: Answered) -> tuple[int, float]:
            value = next((v for v in a.values if isinstance(v, (int, float))), None)
            return (1, 0.0) if value is None else (0, sign * value)

        matching.sort(key=rank)

    def out(a: Answered) -> AnswerOut:
        now, old = live.get(a.subject), was[a.subject] if a.subject in moved else None
        return AnswerOut(
            subject=a.subject,
            name=a.label,
            cells=list(a.cells),
            level=a.level,
            live=_beside(now, a) if now is not None else None,
            live_level=now.level if now is not None else None,
            differs=a.subject in differing,
            was=_beside(old, a) if old is not None else None,
            was_level=old.level if old is not None else None,
        )

    return AnswersOut(
        of=of,
        columns=list(table.columns),
        paged=table.paged,
        compared=board is not None,
        note=table.note,
        total=len(table.rows),
        matching=len(matching),
        differing=len(differing),
        moved=len(moved),
        answers=[out(a) for a in matching[:limit]],
        scopes=[ScopeOut(subject=k, name=n) for k, n in table.scopes[:500]],
    )


async def _evaluate(
    s: State, world: World, tenant: str, assembled: Assembled, library: Library
) -> Run:
    targets = _targets(library, assembled.asked)
    for target in targets:
        reading = library.reading(target.name) if target.kind == "reading" else None
        if reading is not None and reading.mode == "live":
            raise DraftError(
                f"{reading.name} is a live reading, and nothing serves one yet: not the board, "
                "and not the notebook."
            )
    library = _reached(library, targets)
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
            targets=targets,
            at_ms=now_ms(),
        )

        async def work() -> None:
            engine = Uratori(schema=schema, library=library, store=store, facts=facts)
            await engine.execute(tenant, full=True)
            for kind in sorted(_kinds(library)):
                await facts.of_kind(tenant, kind)
            for target in targets:
                await run.work_out(target, Asked(run.at_ms, _window(target, None)))

        await asyncio.to_thread(lambda: asyncio.run(work()))
        facts.close()
    return run


def _window(target: Target, asked: str | None) -> str:
    if target.windows and asked not in target.windows:
        return target.windows[0]
    return asked or ("1-1" if target.kind in ("projection", "summary") else "30")


def _uses(
    library: Library, taught: str, names: Sequence[str], drafted: frozenset[str]
) -> list[UseOut]:
    """What these read directly that the draft does not hold, nearest first."""
    out: list[UseOut] = []
    seen: set[str] = set(drafted)

    def add(name: str | None) -> None:
        if name is not None and name not in seen:
            seen.add(name)
            source = extract(taught, [name]).strip("\n")
            if source:
                [target, *_] = _targets(library, [name])
                out.append(UseOut(name=name, kind=target.kind, source=source))

    for name in names:
        if (figure := library.figure(name)) is not None:
            for read in (*figure.indexes, *figure.measures, *figure.reads, *figure.band_reads):
                add(read)
        if (reading := library.reading(name)) is not None:
            add(reading.source)
            for read in reading.band_reads:
                add(read)
        if (projection := library.projection(name)) is not None:
            add(projection.scoped_by)
            for read in (*projection.indexes, *projection.figures):
                add(read)
        if (summary := library.summary(name)) is not None:
            add(summary.over)
        if (bundle := library.bundle(name)) is not None:
            for member in bundle.members:
                add(member.name)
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
        try:
            draft.encode()
        except UnicodeEncodeError as fault:
            raise HTTPException(
                status_code=422, detail="This draft holds half a character, and cannot be read."
            ) from fault

    def target_of(found: Run, name: str) -> Target:
        target = found.target(name)
        if target is None:
            raise HTTPException(status_code=404, detail=f"This run did not compute {name}")
        return target

    async def asked_of(
        found: Run, target: Target, window: str | None, scope: str | None
    ) -> Asked:
        """The question, with what this target takes no notice of left out and
        a subject chosen where it needs one and none was."""
        scoped = _scoped(found.library, target)
        asked = Asked(
            found.at_ms, _window(target, window if scoped or target.kind == "reading" else None)
        )
        if not scoped:
            return asked
        try:
            scopes = [subject for subject, _ in (await found.table(target, asked)).scopes]
        except WindowError as refusal:
            raise HTTPException(status_code=422, detail=str(refusal)) from refusal
        if scope and scope not in scopes:
            raise HTTPException(status_code=404, detail=f"{target.name} has nothing for {scope!r}")
        return dataclasses.replace(asked, scope=scope or next(iter(scopes), None))

    @notebook.get("/ui/api/notebook/open/{name}", response_model=OpenOut, include_in_schema=False)
    async def open_declaration(name: str, request: Request) -> OpenOut:
        granted()
        world, library = ready(state_of(request))
        taught = world.source or ""
        draft = extract(taught, [name])
        if not draft.strip() or name in library.facts:
            raise HTTPException(status_code=404, detail=f"Nothing the notebook runs is called {name}")
        return OpenOut(draft=draft, uses=_uses(library, taught, [name], frozenset([name])))

    @notebook.post(
        "/ui/api/tenants/{tenant}/notebook", response_model=RunOut, include_in_schema=False
    )
    async def run_draft(tenant: str, body: RunIn, request: Request) -> RunOut:
        granted()
        sized(body.draft)
        s = state_of(request)
        world, board = ready(s)
        taught = world.source or ""
        assembled: Assembled | None = None
        try:
            assembled = assemble(taught, body.draft)
            if not assembled.asked:
                return RunOut(
                    ok=False,
                    refusal=DraftRefusal(
                        message="There is nothing here to run. Write a definition, or open "
                        "one from the library.",
                        line=None,
                    ),
                )
            library = compile_source(assembled.source, world.schema)
        except DefinitionError as refusal:
            return RunOut(ok=False, refusal=_refused(refusal, assembled.origin if assembled else None))
        except RecursionError:
            return RunOut(ok=False, refusal=TOO_DEEP)
        if "\0" in tenant or not await db.tenant_exists(s.pool, tenant):
            raise HTTPException(
                status_code=404, detail="No tenant of that name holds any facts here"
            )
        if runs.waiting >= WAITING:
            raise HTTPException(
                status_code=429, detail="Several runs are already waiting. Try again in a moment."
            )
        started = time.monotonic()
        draft = assembled

        async def turn() -> Run:
            runs.waiting += 1
            try:
                async with runs.turn:
                    return await _evaluate(s, world, tenant, draft, library)
            finally:
                runs.waiting -= 1

        try:
            # Shielded: cancelling this request cannot stop the thread, so it
            # must not hand the turn, or the connection, to anybody else.
            run = await asyncio.shield(asyncio.create_task(turn()))
        except DefinitionError as refusal:
            return RunOut(ok=False, refusal=_refused(refusal, assembled.origin if assembled else None))
        except RecursionError:
            return RunOut(ok=False, refusal=TOO_DEEP)
        except TooMuch as refusal:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"This reads {refusal.count:,} {refusal.kind} records, and a "
                    f"notebook run may read {RECORD_LIMIT:,} in all. It was not run on "
                    "a sample, because an answer over some of the records is wrong."
                ),
            ) from refusal
        except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError) as failure:
            raise HTTPException(
                status_code=503,
                detail=f"The facts could not be read: {failure or type(failure).__name__}",
            ) from failure
        previous = runs.get(body.previous)
        if previous is not None and previous.tenant == tenant:
            # One step back only: a chain would keep every run there has been.
            previous.before = None
            run.before = previous
        runs.keep(run)
        return RunOut(
            ok=True,
            run=run.id,
            targets=[
                TargetOut(
                    id=t.id, kind=t.kind, name=t.name, windows=list(t.windows),
                    windowed=t.kind == "reading" or _scoped(run.library, t),
                    moves=MovesOut.model_validate(moves(library, t.name, board)),
                )
                for t in run.targets
            ],
            uses=_uses(library, taught, assembled.asked, assembled.drafted),
            records=run.facts.held,
            seconds=round(time.monotonic() - started, 2),
        )

    @notebook.get(
        "/ui/api/notebook/runs/{run}/answers", response_model=AnswersOut, include_in_schema=False
    )
    async def answers(
        run: str,
        of: str,
        request: Request,
        window: str | None = None,
        scope: str | None = None,
        order: Literal["given", "name", "high", "low"] = "given",
        only: Literal["all", "differing", "moved"] = "all",
        q: str = "",
        limit: Annotated[int, Query(ge=1, le=500)] = 200,
    ) -> AnswersOut:
        found = held(run)
        target = target_of(found, of)
        asked = await asked_of(found, target, window, scope)
        s = state_of(request)
        world, _library = ready(s)
        try:
            table = await found.table(target, asked)
        except WindowError as refusal:
            raise HTTPException(status_code=422, detail=str(refusal)) from refusal
        board = await _live(s, world, found, target, asked)
        if board is not None and board.columns != table.columns:
            board = None
        before: Table | None = None
        if found.before is not None and (old := found.before.target(of)) is not None:
            # Asked at the earlier run's own instant, which is what it answered.
            then = dataclasses.replace(asked, at_ms=found.before.at_ms)
            before = await found.before.table(old, then)
            if before.columns != table.columns:
                before = None
        return await asyncio.to_thread(
            _page, of, table, board, before, order=order, only=only, q=q, limit=limit
        )

    @notebook.get(
        "/ui/api/notebook/runs/{run}/steps", response_model=ExplanationOut, include_in_schema=False
    )
    async def steps(
        run: str,
        of: str,
        subject: str,
        kind: Kind | None = None,
        window: str | None = None,
        scope: str | None = None,
    ) -> ExplanationOut:
        """How one answer came about. `kind` names a definition the run rests
        on, for a row that is itself an answer; without it `of` is one of the
        run's own targets."""
        found = held(run)
        target = target_of(found, of) if kind is None else Target(of, kind, of)
        asked = await asked_of(found, target, window, scope)

        async def work() -> Explanation | None:
            if target.kind == "figure":
                plan = found.library.figure(target.name)
                return None if plan is None else await explain(
                    found.store, found.facts, found.library, found.schema, found.tenant, plan, subject
                )
            explainer = _Explainer(
                found.store, found.facts, found.library, found.schema, found.tenant
            )
            return await explain_served(explainer, target.kind, target.name, subject, asked)

        try:
            explanation = await found.ask(work)
        except WindowError as refusal:
            raise HTTPException(status_code=422, detail=str(refusal)) from refusal
        if explanation is None:
            raise HTTPException(
                status_code=404, detail=f"{of} has no answer for {subject} in this run"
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
        taught = world.source or ""
        source: str | None = None
        try:
            source = merged(taught, body.draft)
            compile_for_teach(source, world)
        except DefinitionError as refusal:
            written = source
            return MergeOut(
                ok=False,
                refusal=_refused(
                    refusal,
                    None if written is None else lambda line: locate(written, body.draft, line),
                ),
            )
        except RecursionError:
            return MergeOut(ok=False, refusal=TOO_DEEP)
        return MergeOut(ok=True, source=source, fingerprint=fingerprint(taught))

    return notebook
