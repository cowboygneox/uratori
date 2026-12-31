"""The engine: index on write, recompute what moved, report all of it.

One entry point, `run`. Everything else is a step inside it.

The shape to hold on to: **the cheap incremental path may never narrow the
population a calculation is performed over, nor the population it is reported
over.** Both halves have bitten this product. The first produced a person
rebuilt from one account and written over their real record. The second produced
a screen that froze because the value moved and nothing said so.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..lang.ast import BucketScope, ByAge, SetExpr, SetIndex, SetRef, Zone
from ..lang.plan import CompiledIndex, FigurePlan, Library
from ..lang.source import declaration_source
from ..schema import Schema
from ..store import EngineStore, FactSource
from ..windows import usable_zone
from .buckets import (
    SEPARATOR,
    OwnerReader,
    ThroughResolver,
    buckets_of,
    measure_of,
    read_instant,
    read_number,
    read_path,
    subject_of,
    tail_of,
)
from .carry import CarryReachExceeded, materialise
from .change import Change, Moved, Outcome
from .evaluate import Parts, Readers, evaluate, same_value

log = logging.getLogger("uratori.engine")

ENGINE = 1
"""Raised when a fix here means what is already stored may be wrong. Every
group is then filed afresh, and every figure recalculated, by each tenant's
next pass."""


@dataclass
class _Walk:
    """What one pass still has to do, and what it has done."""

    touched: dict[str, set[str]]
    """figure -> the subjects something they read has moved for."""

    whole: set[str]
    """Figures to recompute for everybody."""

    changes: list[Change] = field(default_factory=list)
    carried: set[str] = field(default_factory=set)
    reached: set[str] = field(default_factory=set)


class Engine:
    def __init__(
        self, store: EngineStore, facts: FactSource, library: Library, schema: Schema
    ) -> None:
        self._store = store
        self._facts = facts
        self._library = library
        self._schema = schema
        self._refused: set[str] = set()
        """Keys already warned about, so a log says it once."""

    # ------------------------------------------------------------------ run --

    async def run(
        self,
        tenant: str,
        *,
        written: Mapping[str, Sequence[str]] | None = None,
        deleted: Mapping[str, Sequence[str]] | None = None,
        full: bool = False,
        at_ms: float | None = None,
    ) -> Outcome:
        """One pass. Raises on failure -- it never reports "nothing changed".

        v1 caught everything here and returned an empty list, on the reasoning
        that a debug surface must not break a sync. That was true when nothing
        rendered from the engine. Now the engine *is* the board, so a swallowed
        failure is a screen that silently stops updating, and the caller is the
        only thing that can decide what to do about it.
        """
        lib = self._library
        # The pass's own instant, read once. Every age bucket and every
        # carried extension in this pass answers to it, so a pass cannot
        # disagree with itself about what "now" is -- the same
        # one-instant rule a projection has always had, one layer up.
        # Injectable because "how far has the sequence been extended" is
        # otherwise untestable without waiting.
        now = at_ms if at_ms is not None else _now_ms()
        pending = {plan.name for plan in await self._pending(tenant)}
        # A definition that has gone takes its pointer with it. Kept, one put
        # back unchanged would look computed, over facts it never saw.
        # A reading that took its name does not keep it: that is held under
        # `serve:`, and a bare name is what stored rows were computed as.
        bare = {p.name for plans in (lib.figures, lib.projections, lib.summaries) for p in plans}
        served = {p.name for plans in (lib.figures, lib.readings, lib.bundles) for p in plans}
        for name in await self._store.pointers(tenant):
            shown = name.removeprefix("serve:")
            if shown not in (bare if shown == name else served):
                await self._store.drop_pointer(tenant, name)

        # A figure notices its indexes changed because their specs are hashed
        # into its version and the stale pointer forces a cold pass. An index
        # read only by a projection's `from` has no figure and therefore no
        # pointer -- so its arrival or redefinition has to be noticed here, or
        # nothing ever builds it and the projection filters through an empty
        # bucket: an empty-then-partial page with confident headline numbers
        # until the next *full* sync, over a population nobody chose. The
        # exact failure class this file's header names, through the rebuild
        # path instead of the calculation.
        #
        # Noticed PER GROUPING, deliberately. One stamp over the whole set
        # made any index change re-bucket every grouping over every record --
        # a million-fact tenant paid a rebuild of the world to answer a
        # one-line filter. Staleness is the unit of work, so each grouping
        # carries the spec version its stored buckets were built under, and
        # a pass rebuilds exactly the stale ones and retires exactly the
        # removed ones.
        built = await self._store.index_stamps(tenant)
        wanted = {
            name: _index_stamp(idx, now, await self._zones_in(tenant, idx))
            for name, idx in lib.indexes.items()
        }
        if not built:
            # A pre-0.7 store holds one stamp for the whole set. It says which
            # definitions the groupings were cut by and nothing about which
            # engine cut them, so it proves nothing here: it is retired, and
            # everything below reads as stale.
            await self._store.drop_legacy_index_set(tenant)
        # A grouping is stale when its own spec version moved -- which is the
        # whole of what can change about how its buckets are cut, now that
        # nothing in one reads a dial. It is compared per grouping rather than
        # through the figures above, because a grouping nobody's figure reads
        # (a filter kept for a projection) has no pointer to notice for it.
        stale = {name for name, stamp in wanted.items() if built.get(name) != stamp}
        for name in built:
            if name not in wanted:
                # Retired deliberately -- new behaviour, not preservation:
                # before per-index staleness nothing ever removed a dead
                # grouping's rows, they simply accumulated. (One corner
                # remains: a grouping removed in the same deploy as the 0.7
                # upgrade is invisible here, because `built` is empty or
                # freshly seeded. Its rows are unreachable -- every reader
                # resolves names through the library -- so they are storage
                # debt, cleaned by the row's tenant being removed.)
                await self._store.drop_index(tenant, name)

        # Not `not lib.figures`: a projection's `from` reads index buckets with
        # no figure anywhere near them, so a library of indexes and projections
        # alone still has indexing work to do -- returning early would serve
        # every such projection an empty page for ever.
        #
        # After the retiring above and never before it: a library emptied and
        # filled again must not find what it left behind and take it for
        # current.
        if not lib.figures and not lib.indexes:
            return Outcome(changes=(), covered=frozenset(), reindexed=(), rebuilt=())

        if pending or full:
            for plan in lib.figures:
                await self._store.ensure_definition(
                    plan.version,
                    plan.name,
                    "figure",
                    plan.doc,
                    plan.display,
                    declaration_source(lib, plan.name) or "",
                    {"unit": plan.unit, "scope": plan.scope, "depth": plan.depth},
                )

        # **What was written is filed whatever else this pass is doing.** A
        # pass with a changed definition to build used to build it and nothing
        # more, so the first facts after a deploy reached the figures that had
        # changed and none of the others, for good: the next pass was told
        # about the next facts.
        #
        # Before the groupings below are rebuilt, because the difference
        # between a record's old buckets and its new ones is what says whose
        # numbers moved, and a rebuild leaves no old half to compare.
        touched: dict[str, set[str]] = {}
        everybody: set[str] = set()
        kinds = set(written or {}) | set(deleted or {})
        refiled = {
            name for name, idx in lib.indexes.items()
            if full or name in stale or idx.kind in kinds
        }
        held = await self._collected(tenant, refiled)
        if full:
            await self._reindex(tenant, wanted, now_ms=now)
            stale = set(lib.indexes)
        else:
            if written or deleted:
                touched, everybody = await self._apply(
                    tenant, written or {}, deleted or {}, now_ms=now
                )
            if stale:
                await self._reindex(tenant, wanted, only=stale, now_ms=now)

        # A rebuilt grouping cannot say whose buckets moved, so everything
        # over it is recomputed outright, and everything over that: figures
        # are in dependency order, so one walk forward closes the set.
        whole = {plan.name for plan in lib.figures} if full else pending | everybody
        for plan in lib.figures:
            if set(plan.indexes) & stale or set(plan.reads) & whole:
                whole.add(plan.name)

        # A definition put back to what it once was finds its old rows where it
        # left them, so what changed on the screen is not a change to a row.
        walk = _Walk(touched=touched, whole=whole, reached=set(pending))
        await self._recalculate(
            tenant,
            walk,
            now_ms=now,
            # `is not None`: an empty scheduled batch still repairs what a
            # crashed pass left half-written. A definition-only pass wrote no
            # facts, so it can have opened no gap, and one that reaches
            # nothing should cost nothing.
            sweep=full or written is not None or deleted is not None,
            written=written or {},
        )
        # A figure over groupings holding nothing at all is served as "nothing
        # collected", not as a nought, so the first record to arrive in one
        # changes the answer even when it changes no number, and so does the
        # last one to leave.
        first_or_last = held ^ await self._collected(tenant, refiled)
        told: set[str] = set()
        for plan in lib.figures:
            if set(plan.indexes) & first_or_last or set(plan.reads) & told:
                told.add(plan.name)
        walk.reached |= told

        if pending or full:
            for plan in lib.figures:
                await self._store.set_pointer(tenant, plan.name, self._pointer_for(plan))

        # `covered` is what the host re-dates evidence on, so it must name
        # the kinds this pass *read*, not the kinds the batch happened to
        # mention. A full pass recomputed every figure from every fact its
        # definitions can see; reporting the batch instead tells the host a
        # batch-less reconcile confirmed nothing. The warm path stays exactly
        # the batch -- widening it there would re-date evidence that was
        # never checked, which is the narrowed-population sin in reverse.
        covered = frozenset(written or {}) | frozenset(deleted or {})
        if full:
            covered |= _kinds_read(lib)
        return Outcome(
            changes=tuple(walk.changes),
            covered=covered,
            reindexed=tuple(sorted(stale)),
            rebuilt=tuple(sorted(whole)),
            carried=tuple(sorted(walk.carried)),
            touched=frozenset(walk.reached),
        )

    async def _collected(self, tenant: str, indexes: set[str]) -> set[str]:
        return {name for name in indexes if await self._store.index_has_rows(tenant, name)}

    # -------------------------------------------------------------- pending --

    async def _pending(
        self, tenant: str
    ) -> list[FigurePlan]:
        held = await self._store.pointers(tenant)
        out: list[FigurePlan] = []
        for plan in self._library.figures:
            pointer = held.get(plan.name)
            wanted = self._pointer_for(plan)
            if (
                pointer is None
                or pointer.version != wanted.version
                or pointer.settings_fingerprint != wanted.settings_fingerprint
            ):
                out.append(plan)
        return out

    def _pointer_for(self, plan: FigurePlan) -> Any:
        """What a figure's stored rows were computed under: the definition's
        version, and beside it the one thing that shapes a row and is not in
        one, which field its subjects are named by."""
        from ..store import Pointer

        named_by = self._schema.name_fields.get(plan.scope) or ""
        return Pointer(version=plan.version, settings_fingerprint=named_by)

    async def _zones_in(self, tenant: str, index: CompiledIndex) -> set[str]:
        """The calendars a grouping that moves with the clock is cut in."""
        if not _clipped(index):
            return set()
        zones: set[str] = set()
        for part in _parts_of(index):
            if part.zone is not None and part.zone.named is not None:
                zones.add(part.zone.named)
            zones |= set((await subject_zones(self._facts, tenant, part.zone)).values())
        return zones

    # ------------------------------------------------------------ indexing --

    async def _resolver(
        self, tenant: str, only: set[str] | None = None
    ) -> tuple[ThroughResolver, OwnerReader, dict[tuple[str, str], dict[str, str]]]:
        """Resolve a value to the records that own it -- their ids, and, for
        an age filter reading a threshold off one, their bodies.

        Built once per pass and cached, because a join is asked for every record
        of every index that names one, and doing it per record is the shape that
        turns a sync into a minute. `only` narrows the hop tables to the
        groupings actually being rebuilt -- a narrow rebuild should not scan
        the hop kinds of the groupings it is leaving alone.
        """
        cache: dict[tuple[str, str], dict[str, list[str]]] = {}
        bodies: dict[tuple[str, str], dict[str, list[Mapping[str, Any]]]] = {}
        calendars: dict[tuple[str, str], dict[str, str]] = {}

        async def build(kind: str, path: str) -> dict[str, list[str]]:
            table: dict[str, list[str]] = {}
            for row in await self._facts.of_kind(tenant, kind):
                for value in read_path(row.value, path):
                    table.setdefault(value, []).append(row.key)
            return {k: sorted(set(v)) for k, v in table.items()}

        async def build_calendar(kind: str, field: str) -> dict[str, str]:
            """Every subject's calendar, by their record key.

            One fetch of the kind carrying it -- a roster kind, small by
            construction -- rather than a read per record, because bucketing
            asks for every record of the bucketed kind and a lookup per record
            is the shape that turns a sync into a minute.
            """
            out: dict[str, str] = {}
            for row in await self._facts.of_kind(tenant, kind):
                held = read_path(row.value, field)
                if len(held) == 1:
                    named = usable_zone(str(held[0]))
                    if named is not None:
                        out[row.key] = named
            return out

        async def build_bodies(kind: str, path: str) -> dict[str, list[Mapping[str, Any]]]:
            """The same join, keeping the records rather than their keys.

            Built only for the joins an age filter reads a threshold through,
            because holding every owner's body costs more than holding its id
            and the identity hop -- the common case by far -- needs only the
            id.
            """
            table: dict[str, list[Mapping[str, Any]]] = {}
            for row in await self._facts.of_kind(tenant, kind):
                for value in read_path(row.value, path):
                    table.setdefault(value, []).append(row.value)
            return table

        for index in self._library.indexes.values():
            if only is not None and index.name not in only:
                continue
            for part in _parts_of(index):
                if part.through is not None:
                    key = (part.through.kind, part.through.path)
                    if key not in cache:
                        cache[key] = await build(*key)
            spec = index.spec
            if isinstance(spec, ByAge) and spec.through is not None:
                key = (spec.through.kind, spec.through.path)
                if key not in bodies:
                    bodies[key] = await build_bodies(*key)
            for part in _parts_of(index):
                if part.zone is not None:
                    key = (part.zone.kind, part.zone.field)
                    if key not in calendars:
                        calendars[key] = await build_calendar(*key)

        def resolve(kind: str, path: str, value: str) -> list[str]:
            return cache.get((kind, path), {}).get(value, [])

        def owners(kind: str, path: str, value: str) -> list[Mapping[str, Any]]:
            return bodies.get((kind, path), {}).get(value, [])

        return resolve, owners, calendars

    async def _reindex(
        self,
        tenant: str,
        stamps: Mapping[str, Any],
        only: set[str] | None = None,
        *,
        now_ms: float,
    ) -> None:
        resolve, owners, calendars = await self._resolver(tenant, only=only)
        for index in self._library.indexes.values():
            if only is not None and index.name not in only:
                continue
            zones = _calendar_of(index, calendars)
            wanted: dict[str, list[str]] = {}
            for row in await self._facts.of_kind(tenant, index.kind):
                buckets = buckets_of(index, row.value, resolve, now_ms, owners, zones)
                if buckets:
                    wanted[row.key] = buckets
            await self._store.replace_index(tenant, index.name, wanted)
            # Recorded per grouping, after ITS rebuild ran: a pass that dies
            # mid-way leaves exactly the unbuilt ones stale, and the next
            # pass pays exactly the remaining debt.
            await self._store.set_index_stamp(tenant, index.name, stamps[index.name])

    # -------------------------------------------------------- incremental --

    async def _apply(
        self,
        tenant: str,
        written: Mapping[str, Sequence[str]],
        deleted: Mapping[str, Sequence[str]],
        *,
        now_ms: float,
    ) -> tuple[dict[str, set[str]], set[str]]:
        """File what was written, and say which subjects of which figures it
        could have moved, and which figures it could have moved for everybody."""
        resolve, owners, calendars = await self._resolver(tenant)
        touched: dict[str, set[str]] = {}
        everybody: set[str] = set()
        shared = [plan for plan in self._library.figures if _shared(plan)]

        def touch(subject: str, figure: str) -> None:
            touched.setdefault(figure, set()).add(subject)

        # Deletions first, and before any reindex: the buckets that held the key
        # are what say whose numbers move, and removing the rows first would
        # lose exactly that.
        for kind, keys in deleted.items():
            for index in self._indexes_over(kind):
                for key in keys:
                    if await self._store.buckets_holding(tenant, index.name, key):
                        everybody |= {p.name for p in shared if index.name in p.indexes}
                    await self._mark(tenant, touch, index, key, buckets=None)
                    await self._store.remove_member(tenant, index.name, key)

        for kind, keys in written.items():
            rows = await self._facts.some(tenant, kind, list(keys))
            for index in self._indexes_over(kind):
                wanted = {
                    row.key: buckets_of(
                        index,
                        row.value,
                        resolve,
                        now_ms,
                        owners,
                        _calendar_of(index, calendars),
                    )
                    for row in rows
                }
                # The buckets a record *left* have to be read before the write,
                # because they are what say whose numbers move, and after the
                # write they are gone.
                before = {
                    member: await self._store.buckets_holding(tenant, index.name, member)
                    for member in wanted
                }
                for change in await self._store.set_buckets_many(tenant, index.name, wanted):
                    moved = sorted(
                        set(before[change.member]) | set(change.added) | set(change.removed)
                    )
                    await self._mark(tenant, touch, index, change.member, buckets=moved)
                    if change.added or change.removed:
                        everybody |= {p.name for p in shared if index.name in p.indexes}

            # **A written record can change a figure's value while moving no
            # bucket**, because a measure -- or a declared-field read --
            # reads a field. Correcting a target from 30m to 25m is the most
            # ordinary edit an on-change stream gets and moves nothing: same
            # subject, same month. Missed here it is missed for ever on the
            # warm path, and a carry then spreads the stale number over every
            # later bucket. Typing an estimate into
            # Jira moves nothing -- same assignee, still active -- and is the most
            # ordinary thing that can happen to an effort figure. Unconditional,
            # because the store knows a record's old *buckets* and not its old
            # *fields*: a subject marked whose measure did not move costs a
            # recompute that reports nothing, and getting it wrong the other way
            # costs a stale number nobody can see.
            #
            # Two questions, and a figure can need both. Its subjects' **own
            # records** are read by a bare field, and the written keys are the
            # subjects themselves. Its **members** are read by a measure or a
            # field over a set, and the subjects are whoever's bucket holds
            # them. An issue that totals its children's estimates is scoped to
            # the kind it also counts, so a child's estimate moves its
            # parent's number: asked only the first question, it did not.
            subjects_written = set(keys)
            for plan in self._library.figures:
                own, members = _field_kinds(plan)
                members |= {self._library.measures[m].kind for m in plan.measures}
                if kind in own:
                    if plan.grain is None and plan.across is None:
                        for key in keys:
                            touch(key, plan.name)
                    else:
                        # Sequenced or dimensioned, the subjects are
                        # coordinates and the bare key is not one of them.
                        for subject in await self._scopes_of(tenant, plan):
                            if subject_of(subject) in subjects_written:
                                touch(subject, plan.name)
                if kind in members and plan.scope_index is not None:
                    for key in keys:
                        for bucket in await self._store.buckets_holding(
                            tenant, plan.scope_index, key
                        ):
                            touch(bucket, plan.name)
                if kind in members and plan in shared and plan.name not in everybody:
                    # It reads records that are not the subject's own, so one
                    # of them moving moves everybody, and nothing filed under
                    # anybody says so. One in none of its sets moves nobody.
                    for name in plan.indexes:
                        for key in keys:
                            if await self._store.buckets_holding(tenant, name, key):
                                everybody.add(plan.name)
                                break

        return touched, everybody

    async def _mark(
        self,
        tenant: str,
        touch: Any,
        index: CompiledIndex,
        member: str,
        buckets: Sequence[str] | None,
    ) -> None:
        """Say whose values a record's movement could have changed.

        Two cases, and getting the second wrong is the difference between a
        precise warm path and one that recomputes the board on every webhook.

        When the moved index is the one that *fans the figure out*, the bucket
        keys are subjects and the answer is exactly those.

        When it is not -- a predicate the figure intersects, say -- the bucket key
        means nothing to this figure. The subjects affected are the ones whose
        **scope** bucket holds this record, which is a lookup rather than a
        guess. Marking every subject instead is safe and turns each webhook into
        a full recompute, which is the cheap path wearing the expensive path's
        cost, and it would make the scoped-versus-full property pass for the
        wrong reason.
        """
        for plan in self._library.figures:
            if index.name not in plan.indexes:
                continue
            if plan.scope_index == index.name and buckets is not None:
                for bucket in buckets:
                    touch(bucket, plan.name)
                continue
            if plan.scope_index == index.name:
                for bucket in await self._store.buckets_holding(tenant, index.name, member):
                    touch(bucket, plan.name)
                continue
            if plan.scope_index is None:
                # A figure with an index it is not fanned out by, and no scope
                # index at all, cannot exist: the checker refuses a figure with
                # indexes unless exactly one is scope-bucketed, and a rollup has
                # no indexes so the `continue` above already fired. Asserted
                # rather than handled, because a silent branch here would mark
                # nobody and the figure would go stale with nothing to see.
                raise AssertionError(
                    f"{plan.name} reads {index.name} and has no scope index; the checker "
                    "should have refused it"
                )
            for bucket in await self._store.buckets_holding(tenant, plan.scope_index, member):
                touch(bucket, plan.name)

    async def _recalculate(
        self,
        tenant: str,
        walk: _Walk,
        *,
        now_ms: float,
        sweep: bool,
        written: Mapping[str, Sequence[str]],
    ) -> None:
        """Every figure that has to move, once each, parts before totals.

        **One walk, and it is the only thing that writes a figure.** There
        were four -- what a write touched, what a cold pass rebuilt, who had
        gone, what was carried forward -- run one after another, and each
        moved values the ones before it had already read. A total kept the
        share of a week that had just been retired; a word was reported as
        true from a sum nobody had computed yet. In one walk a figure's turn
        comes after everything it reads is final, so there is nothing for it
        to be wrong about and nothing to go back for.

        A figure's turn answers, from the same two lists -- who should have a
        value and who has one -- everything those four asked: compute whoever
        was touched, whoever is missing, or everybody where the figure is
        being rebuilt; remove whoever should no longer be here. Then every
        row that moved touches its readers, whichever of those moved it.
        """
        lib = self._library
        held_buckets: dict[str, tuple[dict[str, list[str]], dict[str, list[str]]]] = {}
        names: dict[str, dict[str, str]] = {}

        for plan in sorted(lib.figures, key=lambda p: p.depth):
            touched = walk.touched.get(plan.name, set())
            whole = plan.name in walk.whole
            if not (touched or whole or sweep or plan.carried):
                continue

            moves: list[Moved] = []
            if touched or whole or sweep:
                want = set(await self._scopes_of(tenant, plan))
                have = set(await self._store.subjects(tenant, plan.name, plan.version))
                gone = have - want
                if plan.carried:
                    # Its rows stand where no record does, so having no
                    # bucket is not being gone. `materialise` decides those.
                    here = await self._roster(tenant, plan.scope)
                    gone = {s for s in gone if subject_of(s) not in here}
                for subject in sorted(gone):
                    moves += await self._drop(tenant, plan, subject)
                todo = want if whole else (touched & want) | (want - have)
                if _spreads(plan) and not whole:
                    # Each bucket holds the whole divided by how many there
                    # are, so one coming or going moves all the others.
                    bases = {subject_of(s) for s in touched | (want ^ have)}
                    todo = {s for s in want if subject_of(s) in bases}
                if todo:
                    # One reader context per figure per pass, not per subject.
                    # Per-subject rebuilding is the quadratic shape that
                    # turned a season-sized bulk load into tens of minutes --
                    # tests/test_pass_cost.py holds the line.
                    readers = await self._readers(tenant, plan)
                    for subject in sorted(todo):
                        moves += await self._answer(tenant, plan, subject, readers)

            if plan.carried and plan.scope_index is not None:
                carried = await self._carry(tenant, plan, now_ms)
                if carried:
                    walk.carried.add(plan.name)
                moves += carried

            if written.get(plan.scope):
                if plan.scope not in names:
                    names[plan.scope] = await self._names(
                        tenant, plan.scope, written[plan.scope]
                    )
                if await self._rename(tenant, plan, names[plan.scope]):
                    walk.reached.add(plan.name)

            for move in moves:
                walk.reached.add(plan.name)
                # An absence that became a stored absence is somebody new on
                # the board and no movement: nothing was known before, and
                # nothing is now.
                if not same_value(move.before, move.after):
                    walk.changes.append(
                        Change(
                            figure=plan.name,
                            subject=move.subject,
                            kind="moved" if move.stands else "removed",
                            before=move.before,
                            after=move.after,
                            label=move.label,
                            display=plan.display,
                        )
                    )
                for other in lib.figures:
                    if plan.name in _totalled(other) and _shared(other):
                        walk.whole.add(other.name)
                    elif plan.name in other.reads:
                        walk.touched.setdefault(other.name, set()).update(
                            await self._reader_keys(
                                tenant, other, plan, move.subject, held_buckets
                            )
                        )

    async def _drop(self, tenant: str, plan: FigurePlan, subject: str) -> list[Moved]:
        """Somebody, or some bucket, this figure no longer answers for.

        A change like any other. A departed subject that vanished silently
        would leave a screen counting somebody who is gone, and a total
        holding their part.
        """
        held = await self._store.value(tenant, plan.name, plan.version, subject)
        await self._store.remove(tenant, plan.name, plan.version, subject)
        if held is None:
            return []
        return [Moved(subject, held.value, None, held.label, stands=False)]

    async def _carry(self, tenant: str, plan: FigurePlan, now_ms: float) -> list[Moved]:
        """Bring a carried figure up to the bucket this pass runs in.

        The pass is the event that notices time -- the clock itself never is
        one, which is the whole reason a stored value may not read it -- so
        this happens on every pass, whatever else it did, and a tenant that
        syncs daily gets a new bucket a day after it exists rather than never.

        For everybody here, not only whoever has a bucket: somebody whose one
        change has just gone has rows to retire and no bucket left to say so.
        """
        zone = zone_ref(self._library, plan)
        try:
            return await materialise(
                self._store,
                plan,
                tenant,
                await self._roster(tenant, plan.scope),
                at_ms=now_ms,
                zones=await subject_zones(self._facts, tenant, zone),
                written=zone.named if zone is not None else None,
                trigger="pass",
            )
        except CarryReachExceeded as refused:  # pragma: no cover - belt
            # `materialise` contains a reach refusal to the subject that
            # caused it, so this is the belt: whatever gets past that must
            # still not take every unrelated figure in the library down, write
            # no run report and push nothing -- identically on every pass
            # after, with no recovery short of editing the definition.
            log.warning("%s: %s", plan.name, refused)
            return []

    async def _names(
        self, tenant: str, kind: str, keys: Sequence[str]
    ) -> dict[str, str]:
        """What each of these records is called now, for a kind that has names."""
        field = self._schema.name_fields.get(kind)
        if field is None:
            return {}
        return {
            row.key: _name_of(row.value, field, row.key)
            for row in await self._facts.some(tenant, kind, list(keys))
        }

    async def _rename(
        self, tenant: str, plan: FigurePlan, names: Mapping[str, str]
    ) -> bool:
        """Head this figure's rows with what their subjects are called now.

        The name is stored beside the number and is read off a record like
        the number is, so a record that is written has to reach it whether or
        not the number moved. Left to the recompute, a renamed courier had two
        names on one card until the next full pass. Not a change in the
        stream: nobody's number did anything.
        """
        if not names:
            return False
        moved = False
        for row in await self._store.values(tenant, plan.name, plan.version):
            name = names.get(subject_of(row.subject))
            if name is not None and name != row.label:
                await self._store.save(
                    tenant, plan.name, plan.version, row.subject, row.value, row.members, name
                )
                moved = True
        return moved

    async def _roster(self, tenant: str, kind: str) -> set[str]:
        """Everybody of a kind who can be answered for. A key holding the
        separator is refused at the door (`verify_writes`); one a host let in
        some other way is nobody here, rather than a second name for whoever
        its first half spells."""
        keys = {row.key for row in await self._facts.of_kind(tenant, kind)}
        refused = {key for key in keys if SEPARATOR in key}
        if refused - self._refused:
            self._refused |= refused
            log.warning("%s: no figures for %d keys containing %r", kind, len(refused), SEPARATOR)
        return keys - refused

    async def _reader_keys(
        self,
        tenant: str,
        reader: FigurePlan,
        writer: FigurePlan,
        subject: str,
        held: dict[str, tuple[dict[str, list[str]], dict[str, list[str]]]],
    ) -> list[str]:
        """Which of a reader's own subjects a writer's moved subject makes stale.

        **In the reader's subject space, never the writer's**, and the four
        shapes are genuinely different questions rather than one with cases.

        - A **roster-keyed reader** holds one value per subject, so a moved
          coordinate makes the total for its base stale.
        - A **sequenced reader of a sequenced writer in the same scope** holds
          one value per coordinate and the coordinate passes straight through.
          Handing it the base instead asks for a subject it does not have, and
          `evaluate` finds every coordinate row under that base and aborts
          rather than pick one, taking the pass with it.
        - A **sequenced reader of an unsequenced writer** is what `spread`
          introduced, and it has no coordinate to pass through: the writer has
          one value per campaign and the reader one per campaign-week, so the
          coordinates have to be read off the reader's own grouping. Marking
          the bare key instead named a row that does not exist, and every week
          went on holding the number it was built with until the next full
          reconcile -- a stale value, which is worse than a missing one on a
          board claiming a figure moves when its records do.
        - A **sequenced reader in another scope** is what a total over a set
          introduced, and it is cross-scope by construction: the account's
          figure reads its campaigns'. `c1@2026-W33` is not a subject the
          account has, so what carries across is the *coordinate* -- every one
          of the reader's own buckets at that tail. Which member moved is not
          narrowed here deliberately: a total re-reads its whole set anyway,
          so the only thing a narrower answer would buy is a second place for
          set membership to be decided.
        """
        if writer.name in _totalled(reader):
            # `sum(<figure> over <set>)`: the writer's subject is a *member*
            # of the reader's set and never the reader's own subject, whatever
            # their scopes -- an account over its campaigns, and as much an
            # issue over the issues beneath it. Whoever holds the member, at
            # the member's own coordinate where there is one.
            assert reader.scope_index is not None
            holding = await self._store.buckets_holding(
                tenant, reader.scope_index, subject_of(subject)
            )
            tail = tail_of(subject)
            found = [b for b in holding if tail is None or tail_of(b) == tail]
            if writer.name not in _named(reader):
                return found
            return [*found, *await self._own_keys(tenant, reader, writer, subject, held)]
        return await self._own_keys(tenant, reader, writer, subject, held)

    async def _own_keys(
        self,
        tenant: str,
        reader: FigurePlan,
        writer: FigurePlan,
        subject: str,
        held: dict[str, tuple[dict[str, list[str]], dict[str, list[str]]]],
    ) -> list[str]:
        """The readers of a figure at their own subject, or a part of it."""
        if reader.across is not None and reader.across == writer.across:
            return [subject]
        if reader.grain is None:
            return [subject_of(subject)]
        if writer.grain is not None and reader.scope == writer.scope:
            return [subject]
        if reader.scope_index is None:
            # Nothing to enumerate buckets from. A sequenced figure with no
            # grouping takes its subjects from its sources, and the source
            # that just moved is this writer -- so the bare pass-through is
            # the honest answer and `_scopes_of` fills the rest on a full run.
            return [subject]

        # Once per index for the whole pass, and **indexed rather than
        # scanned**. The loop this feeds is the quadratic shape the comment
        # above it names: fetching the list per moved subject was one round
        # trip each, and walking it per moved subject was 5N comparisons each
        # -- 5N total, which is a fifth of a million on a four-hundred-subject
        # delta and a hundred million on a season-sized one. Grouped up front
        # both lookups are a dict hit. Nothing this reads moves mid-pass:
        # groupings are rebuilt before any recompute begins.
        grouped = held.get(reader.scope_index)
        if grouped is None:
            by_base: dict[str, list[str]] = {}
            by_tail: dict[str, list[str]] = {}
            for key in await self._store.bucket_keys(tenant, reader.scope_index):
                by_base.setdefault(subject_of(key), []).append(key)
                its_tail = tail_of(key)
                if its_tail is not None:
                    by_tail.setdefault(its_tail, []).append(key)
            grouped = (by_base, by_tail)
            held[reader.scope_index] = grouped
        by_base, by_tail = grouped
        if writer.grain is None:
            return by_base.get(subject_of(subject), [])
        tail = tail_of(subject)
        return [] if tail is None else by_tail.get(tail, [])

    async def _answer(
        self, tenant: str, plan: FigurePlan, subject: str, readers: Readers
    ) -> list[Moved]:
        """One subject's value, stored if anything about it moved."""
        result = evaluate(plan, subject, readers)
        held = await self._store.value(tenant, plan.name, plan.version, subject)

        if plan.grain is not None and isinstance(result.value, list) and not result.value:
            # A bucket every member was gated off is a bucket nothing happened
            # in, and a time-keyed figure's subjects are the buckets something
            # happened in -- so the subject is absent, not an empty list.
            # Time-keyed only: a roster-scoped subject exists regardless of
            # its population, so its empty list is a measured "none of it" and
            # is stored like any other nought.
            return [] if held is None else await self._drop(tenant, plan, subject)

        label = await self._label(tenant, plan, subject)
        if (
            held is not None
            and same_value(held.value, result.value)
            and held.members == result.members
            and held.label == label
        ):
            # **An unchanged recompute reports nothing and writes nothing.** A
            # sync in which nothing happened filling the log is how the log stops
            # being read.
            return []

        await self._store.save(
            tenant, plan.name, plan.version, subject, result.value, result.members, label
        )
        return [
            Moved(
                subject,
                held.value if held is not None else None,
                result.value,
                label,
                stands=True,
            )
        ]

    # -------------------------------------------------------------- roster --

    async def _scopes_of(
        self, tenant: str, plan: FigurePlan
    ) -> list[str]:
        """Every subject this figure should have a value for.

        Three shapes, and the differences are decisions rather than plumbing:

        - **A plain figure walks the scope's roster**, so a measured nought is
          written for everybody. That is what makes a nought an ordinary value
          and an absence mean *not computed*.
        - **A dimensioned figure takes its subjects from the index, never from a
          cross product.** Crossing every person with every source would write a
          nought against connections that categorically cannot hold the record.
          The consequence is that a pair reads nought once it has *ever*
          appeared and is absent until then. The index alone cannot say that:
          it forgets a pair when its last record leaves, so the pairs already
          answered for are asked too. Without them a full pass never revisits
          an emptied pair, and it goes on reporting the records it used to
          have.
        - **A rollup has no index at all**, so its subjects are the roster
          unioned with whatever its parts are stored under.
        """
        if plan.across is not None and plan.scope_index is not None:
            # A pair's roster is the index, and it is gated at **both** ends by
            # the facts that are actually still here. The index buckets whatever
            # the records name, and a record goes on naming a connection after
            # that connection has been deleted -- so without the gate a departed
            # source keeps its column on the board until every record that ever
            # named it ages out.
            alive = await self._roster(tenant, plan.scope)
            dimension = await self._roster(tenant, plan.across)
            out: list[str] = []
            pairs = set(await self._store.bucket_keys(tenant, plan.scope_index))
            pairs |= set(await self._store.subjects(tenant, plan.name, plan.version))
            for key in pairs:
                base, _, tail = key.partition(SEPARATOR)
                if base in alive and tail in dimension:
                    out.append(key)
            return sorted(out)

        roster = await self._roster(tenant, plan.scope)
        if plan.grain is not None and plan.scope_index is not None:
            # A time-keyed figure's subjects are the buckets something happened
            # in -- there is no roster of days or quarter-hours, and writing a
            # nought for every one would be a table of manufactured zeroes. Gated by the scope
            # roster for the reason the pair case is: the index goes on holding
            # a departed person's days, and the backfill would put them back
            # immediately after the removal pass took them out.
            return sorted(
                key
                for key in await self._store.bucket_keys(tenant, plan.scope_index)
                if subject_of(key) in roster
            )
        if plan.scope_index is None:
            keyed = plan.grain is not None or plan.across is not None
            held: set[str] = set() if keyed else set(roster)
            for source, _ in plan.combines.values():
                source_plan = self._library.figure(source)
                if source_plan is None:
                    continue
                for stored in await self._store.values(tenant, source, source_plan.version):
                    if keyed:
                        # A figure built on sources split by time, or across
                        # another kind, is keyed by coordinate, so its subjects are the coordinates its
                        # sources actually hold -- never the bare roster,
                        # which would write one row per site under a key that
                        # names no bucket. The union across sources is
                        # deliberate: a coordinate only one side has is a
                        # coordinate the answer is *absent* at, and it has to
                        # exist to say so.
                        if SEPARATOR in stored.subject and subject_of(stored.subject) in roster:
                            held.add(stored.subject)
                    else:
                        held.add(subject_of(stored.subject))
            return sorted(held)
        return sorted(roster)

    async def _label(self, tenant: str, plan: FigurePlan, subject: str) -> str:
        """The subject's rendered name, frozen at write time.

        Resolved from the fact, falling back to the raw id. A subject whose fact
        has just departed has no name to use, and printing the id is honest --
        inventing one would be worse.
        """
        base = subject_of(subject)
        field = self._schema.name_fields.get(plan.scope)
        if field is None:
            return base
        rows = await self._facts.some(tenant, plan.scope, [base])
        if not rows:
            return base
        return _name_of(rows[0].value, field, base)

    # -------------------------------------------------------------- readers --

    async def _readers(
        self, tenant: str, plan: FigurePlan
    ) -> Readers:
        bucket_cache: dict[tuple[str, str | None], frozenset[str]] = {}

        store = self._store
        facts = self._facts
        library = self._library

        loaded: dict[tuple[str, str | None], frozenset[str]] = {}
        for name in plan.indexes:
            spec = library.indexes[name]
            if spec.bucketed:
                for bucket, members in (await store.all_buckets(tenant, name)).items():
                    loaded[(name, bucket)] = members
            else:
                loaded[(name, None)] = await store.members(tenant, name, "")
        bucket_cache.update(loaded)

        # How many buckets of each grouping a given **subject** has -- the
        # divisor a `spread` needs. Counted off the table just loaded rather
        # than asked of the store, so it costs nothing: the buckets are in hand
        # because every figure over a bucketed grouping needs them anyway.
        #
        # Keyed by the bucket's *subject part*, not by its members, and the
        # difference is the whole correctness of it. The two coincide only when
        # a grouping's subject and its members are the same ids -- true of
        # `from (ref, <span>)`, false of `from (account_id, <span>)`, where the
        # buckets are an account's and the members are its campaigns. Counted
        # by membership, an account-level spread divides by nought members
        # found, takes the no-sequence branch, and the whole figure is blank
        # for ever with nothing thrown. A subject's divisor is how many buckets
        # it has, which is what it is being answered at.
        span_counts: dict[tuple[str, str], int] = {}
        for (index_name, held_bucket), _members in loaded.items():
            if held_bucket is None:
                continue
            counted = (index_name, subject_of(held_bucket))
            span_counts[counted] = span_counts.get(counted, 0) + 1

        records: dict[str, dict[str, Mapping[str, Any]]] = {}
        for measure_name in plan.measures:
            measure = library.measures[measure_name]
            if measure.kind not in records:
                records[measure.kind] = {
                    row.key: row.value for row in await facts.of_kind(tenant, measure.kind)
                }
        # A declared-field read loads its kind the same way a measure does --
        # once per figure per pass, not per subject, which is the shape
        # test_pass_cost.py holds the line on.
        for kind in set[str]().union(*_field_kinds(plan)):
            if kind not in records:
                records[kind] = {
                    row.key: row.value for row in await facts.of_kind(tenant, kind)
                }

        parts: dict[str, dict[str, list[tuple[str, float]]]] = {}
        for source, _ in plan.combines.values():
            source_plan = library.figure(source)
            if source_plan is None:
                continue
            table: dict[str, list[tuple[str, float]]] = {}
            for stored in await store.values(tenant, source, source_plan.version):
                if isinstance(stored.value, (int, float)):
                    # Filed under the subject's base *and* -- for a sequenced
                    # source -- under its full coordinate. A bare read looks
                    # up the base and a `:{bucket}` read looks up the
                    # coordinate; a key holding `@` can never collide with one
                    # that does not, so one table serves both without either
                    # having to know about the other.
                    table.setdefault(subject_of(stored.subject), []).append(
                        (stored.subject, float(stored.value))
                    )
                    if SEPARATOR in stored.subject:
                        table.setdefault(stored.subject, []).append(
                            (stored.subject, float(stored.value))
                        )
                elif stored.value is None:
                    # **A null part is skipped, not treated as corrupt.** A share
                    # figure answers nothing for an unmeasurable subject and a
                    # rollup above it must not abort the whole run over that -- v1
                    # threw here, and the exception froze a tenant's engine at its
                    # last values.
                    continue
                elif isinstance(stored.value, list):
                    raise ValueError(
                        f"{source} stores a list for {stored.subject}, which cannot be a part "
                        "of another figure. The checker refuses this, so reaching here means "
                        "the stored values disagree with the plan."
                    )
            parts[source] = table

        def read_bucket(index: str, bucket: str | None) -> frozenset[str]:
            return bucket_cache.get((index, bucket), frozenset())

        def read_measure(name: str, member: str) -> float | None:
            measure = library.measures[name]
            record = records.get(measure.kind, {}).get(member)
            if record is None:
                return None
            return measure_of(measure, record, None)

        def read_moment(name: str, member: str) -> float | None:
            measure = library.measures[name]
            record = records.get(measure.kind, {}).get(member)
            if record is None:
                return None
            return measure_of(measure, record, None)

        def read_spans(index: str, member: str) -> int:
            return span_counts.get((index, member), 0)

        def read_parts(figure: str, subject: str) -> Parts:
            held = parts.get(figure, {}).get(subject, [])
            return Parts(
                values=tuple(v for _, v in held), subjects=tuple(s for s, _ in held)
            )

        def read_setting(path: str) -> float:  # pragma: no cover - no plan holds one
            raise KeyError(
                f'"{path}" is a settings dial, and no compiled definition can name one: '
                "a threshold is a figure or a literal, a calendar is a field on a "
                "record. Reaching here means the checker let one through."
            )

        def read_subject_field(kind: str, field: str, subject: str) -> float | None:
            record = records.get(kind, {}).get(subject)
            return None if record is None else read_number(record, field)

        def read_field(kind: str, path: str, member: str) -> float | None:
            record = records.get(kind, {}).get(member)
            return None if record is None else read_number(record, path)

        def read_when(kind: str, path: str, member: str) -> float | None:
            record = records.get(kind, {}).get(member)
            return None if record is None else read_instant(record, path)

        return Readers(
            buckets=read_bucket,
            measures=read_measure,
            moments=read_moment,
            parts=read_parts,
            settings=read_setting,
            fields=read_field,
            instants=read_when,
            subject_fields=read_subject_field,
            spans=read_spans,
        )

    def _indexes_over(self, kind: str) -> list[CompiledIndex]:
        return [i for i in self._library.indexes.values() if i.kind == kind]



def _calendar_of(
    index: CompiledIndex, calendars: Mapping[tuple[str, str], dict[str, str]]
) -> dict[str, str] | None:
    """The subject-key-to-calendar map this grouping needs, or None where it
    declares no calendar and every bucket is cut in UTC."""
    for part in _parts_of(index):
        if part.zone is not None:
            return calendars.get((part.zone.kind, part.zone.field), {})
    return None


def zone_ref(lib: Library, plan: FigurePlan) -> Zone | None:
    """Which record and field carry the calendar a figure's buckets were
    written in.

    Resolved from the scope group's own zone clause, which is the only thing
    that decided the labels at write time -- so extension and reading walk
    the same sequence. A second answer here would materialise labels a
    window never asks for.
    """
    if plan.scope_index is None:
        return None
    for part in _parts_of(lib.indexes[plan.scope_index]):
        zone: Zone | None = part.zone
        if zone is not None:
            return zone
    return None


async def subject_zones(
    facts: FactSource, tenant: str, zone: Zone | None
) -> dict[str, str]:
    """Every subject's calendar, by key. Empty where none is declared.

    Shared by the pass and the serving path deliberately: the labels a window
    counts back through have to be cut the same way the stored ones were, and
    two answers to "whose calendar" would be a window walking a sequence that
    does not exist.
    """
    if zone is None or zone.kind is None or zone.field is None:
        # None at all, or one written in the definition: there is no record to
        # read and every subject shares it, so there is no map to build.
        return {}
    out: dict[str, str] = {}
    for row in await facts.of_kind(tenant, zone.kind):
        held = read_path(row.value, zone.field)
        if len(held) == 1:
            named = usable_zone(str(held[0]))
            if named is not None:
                out[row.key] = named
    return out


def _leaves(plan: FigurePlan) -> list[Any]:
    """Everything the calculation reads, wherever in it the read is written."""
    from ..lang.ast import Arith, Ladder, Pick

    found: list[Any] = []

    def walk(e: Any) -> None:
        if isinstance(e, Ladder):
            for rung in e.rungs:
                walk(rung.left)
                walk(rung.then)
                if rung.right is not None:
                    walk(rung.right)
            walk(e.otherwise)
        elif isinstance(e, (Arith, Pick)):
            walk(e.left)
            walk(e.right)
        else:
            found.append(e)

    walk(plan.calculate)
    return found


def _field_kinds(plan: FigurePlan) -> tuple[set[str], set[str]]:
    """Fact kinds a figure reads declared fields off: its subjects' own
    records (`kind.field` bare), and its members' (`latest(kind.field over
    set)`). Distinct from `plan.measures` because a field read names no
    measure -- that is the whole point of it."""
    from ..lang.ast import FieldPick, FieldTotal, SubjectField

    leaves = _leaves(plan)
    return (
        {e.kind for e in leaves if isinstance(e, SubjectField)},
        {e.kind for e in leaves if isinstance(e, (FieldPick, FieldTotal))},
    )


def _spreads(plan: FigurePlan) -> bool:
    from ..lang.ast import Spread

    return any(isinstance(e, Spread) for e in _leaves(plan))


def _totalled(plan: FigurePlan) -> set[str]:
    """The figures it adds up over a set, each read at the set's members."""
    from ..lang.ast import FigureTotal

    return {e.figure for e in _leaves(plan) if isinstance(e, FigureTotal)}


def _named(plan: FigurePlan) -> set[str]:
    """The figures it reads at its own subject."""
    totals = _totalled(plan)
    others = {
        name
        for e in _leaves(plan)
        for name in (getattr(e, "figure", None), getattr(e, "name", None))
        if name in plan.reads and type(e).__name__ != "FigureTotal"
    }
    return others | (set(plan.reads) - totals)


def _shared(plan: FigurePlan) -> bool:
    """Whether it reads a set that can hold somebody else's records.

    `mine & open` is always the subject's own. `mine | open` and a bare
    `open` -- this courier's share of every open order -- are not.
    """

    def own(expr: SetExpr) -> bool:
        if isinstance(expr, SetIndex):
            return isinstance(expr.bucket, BucketScope)
        if isinstance(expr, SetRef):
            return own(plan.sets[expr.name])
        if expr.op == "intersect":
            return own(expr.left) or own(expr.right)
        return own(expr.left) and (expr.op == "difference" or own(expr.right))

    read = {getattr(e, "set", None) for e in _leaves(plan)}
    return any(not own(expr) for name, expr in plan.sets.items() if name in read)


def _name_of(record: Mapping[str, Any], field: str, key: str) -> str:
    """What to call a record: its name, or its id where it has none.

    `read_path`, not `read_values`, and load-bearing: a name field holding
    `""` is missing in exactly the sense that makes printing the raw id
    honest. Swap the reader and a cleared name renders blank.
    """
    found = read_path(record, field)
    return found[0] if found else key


def _kinds_read(lib: Library) -> frozenset[str]:
    """Every fact kind a full pass over this library reads: each index's
    source kind, each kind an index resolves `through`, each measure's kind.
    Subject kinds appear only if something reads them -- names resolve at
    serve time, so a kind nobody indexes or measures is genuinely unread."""
    from ..lang.check import _index_fields

    kinds = {index.kind for index in lib.indexes.values()}
    kinds |= {
        part.through.kind
        for index in lib.indexes.values()
        for part in _index_fields(index.spec)
        if part.through is not None
    }
    kinds |= {measure.kind for measure in lib.measures.values()}
    return frozenset(kinds)


def _parts_of(index: CompiledIndex) -> list[Any]:
    from ..lang.check import _index_fields  # local import: avoids a cycle at import time

    return _index_fields(index.spec)


def _index_version(index: CompiledIndex) -> str:
    """One grouping's spec, as a version -- the unit of membership staleness.

    The same `_index_hash` a figure's version is built from, so the two ways
    of noticing an index changed cannot disagree about what "changed" means.
    Prose (a label) is not in it, and nothing else needs to be: a grouping
    reads no dial, so a spec version is the whole of what can change about
    how its buckets are cut.
    """
    from ..lang.check import _index_hash  # local import: avoids a cycle at import time
    from ..lang.hash import version_of

    return version_of(_index_hash(index))


def _clipped(index: CompiledIndex) -> bool:
    """Whether this grouping's membership moves with the clock.

    True for an age filter, and for a span written `excluding <grain>s gone`
    or `carrying overdue <grain>s`, and for nothing else. An unclipped span is a
    fact about two dates on a record -- it moves when the record moves, which
    the change stream already notices. Derived from the spec rather than
    declared, so it cannot disagree with what the rule actually does: a keyword
    saying "refresh me" could be written on a grouping that needs no refresh,
    or left off one that does, and the second of those is silent.
    """
    from ..lang.ast import ByComposite, ByField

    spec = index.spec
    if isinstance(spec, ByAge):
        return True
    if isinstance(spec, ByField):
        return spec.part.ahead_only or spec.part.overdue_to_current
    if isinstance(spec, ByComposite):
        return any(part.ahead_only or part.overdue_to_current for part in spec.parts)
    return False


def _index_stamp(index: CompiledIndex, now_ms: float, zones: set[str]) -> Any:
    """What a grouping's buckets are built under.

    A figure pointer's two-part discipline, applied to membership: the spec
    version, and a fingerprint of what else could move the buckets. For almost
    every grouping the second part is empty -- an age threshold is a number in
    the definition or a field on the record's owner, and a calendar is a field
    on the subject's record, so both move with *records*, which the change
    stream and the through-kind escalation already notice.

    A **clipped span** is the exception, and the reason this argument exists.
    Its membership moves with the calendar and nothing writes a fact when
    Monday arrives, so without the day in here it would be rebuilt only by a
    full pass and a board would keep last week's chart until one happened. With
    it, the grouping reads as stale on the first pass of a new day, the existing
    per-index rebuild picks up exactly that grouping, and the cascade recomputes
    what reads it. The cron this feature needs is the pass that already runs.

    **The day rather than the instant**, and the cost decides it: a wholesale
    rebuild is diffless -- `replace_index` cannot say whose buckets moved -- so
    every figure over a rebuilt grouping recomputes outright. Stamping the
    instant would rebuild and recompute on every pass for ever. Stamping the
    hour would do it twenty-four times a day to move a bar a week wide.

    **The day in every calendar the grouping is cut in**, so a board ahead of
    UTC turns its week when its own Monday comes. Named one by one rather than
    as a set of days, which two zones can pass between without it changing.
    """
    from ..store import Pointer
    from .buckets import day_in

    if not _clipped(index):
        days = ""
    elif not zones:
        days = day_in(now_ms, None)
    else:
        days = ",".join(f"{zone}={day_in(now_ms, zone)}" for zone in sorted(zones))
    # `ENGINE` here and not on the figures: one recalculated over a grouping an
    # older engine left a record out of comes to the same wrong number, and
    # every figure is recalculated whole when a grouping it reads is refiled.
    return Pointer(version=_index_version(index), settings_fingerprint=f"{ENGINE}:{days}")


def _versions_if_legacy_current(legacy: str | None, library: Library) -> dict[str, str] | None:
    """The one legacy rule, shared by the pass's seed and every read-only
    consumer (the projection gate, the UI's membership state): a pre-0.7
    whole-set stamp equal to this library's proves every grouping current.
    One function so the writer and the readers cannot drift into accepting
    different proofs during the upgrade window.
    """
    if legacy is None or legacy != _index_set_version(library):
        return None
    return {name: _index_version(idx) for name, idx in library.indexes.items()}


def _index_set_version(library: Library) -> str:
    """Every index's name and spec, as one version -- the pre-0.7 stamp.

    Alive only for the upgrade seed: a stored whole-set stamp equal to this
    proves the tenant was fully built under exactly these specs, so its
    per-index versions can be written without a rebuild. Nothing else may
    grow a dependency on it; the per-index versions are the truth now.
    """
    from ..lang.check import _index_hash  # local import: avoids a cycle at import time
    from ..lang.hash import version_of

    return version_of([[name, _index_hash(idx)] for name, idx in sorted(library.indexes.items())])


def _now_ms() -> float:
    import time

    return time.time() * 1000.0
