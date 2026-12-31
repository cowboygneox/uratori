"""A changed fact recalculates everything it feeds, whichever way it feeds it.

The rule the engine rests on, asked of the whole language at once: make one
edit, update only what was written, and the stored answers must be the ones a
recalculation of everything would store. Each construct has tests of its own;
this is where a route nobody thought to test shows up.

A kind that a group resolves through, or takes its calendar from, escalates
every write to it to a full pass -- which would hide a missed route on that
kind. So the same figures are asked in two worlds, with those reads and
without them.
"""

from __future__ import annotations

import os
import random
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import fields, is_dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, get_args, get_type_hints

import asyncpg
import pytest

from uratori import (
    EngineStore,
    Library,
    MemoryEngineStore,
    MemoryFactStore,
    Schema,
    Uratori,
    compile_source,
)
from uratori.engine import serve
from uratori.engine.engine import ENGINE
from uratori.lang import ast
from uratori.lang.parse import parse
from uratori.store import Pointer
from uratori.store.postgres import PostgresEngineStore

WORLD = Schema(kinds=frozenset())
NOW = 1_793_000_000_000.0
ROUNDS = int(os.environ.get("RECALCULATION_ROUNDS", "10"))
"""Worlds per test. CI's share; set it higher to look harder."""
STEPS = 8

FACTS = """
# Somebody who carries orders.
fact courier:
    name name
    name as text
    limit as number
    timezone as text
    handles as text

# One order.
fact order:
    name ref
    ref as text
    courier as text
    depot as text
    status as text
    parent as text
    rush as flag
    weight as number
    score as number
    placed as moment
    due as moment

# Somebody handling an order.
fact touch:
    name ref
    ref as text
    order as text
    value as number
    at as moment

# The inspection of an order, under the order's own key.
fact inspection:
    name ref
    ref as text
    passed as flag

# Where an order leaves from.
fact depot:
    name name
    name as text
    stale_days as number
"""

FIGURES = """
filter order.recent where placed younger than 30 days
filter order.lapsed where placed older than score
filter order.open where status != "done"
filter order.scored where score is set
filter order.unscored where score is not set
filter order.old where placed older than 20 days
filter order.stale where placed older than {stale}
filter inspection.passed keyed as order where passed == true

# Open orders.
figure courier.carrying:
    display "x"
    select count(*)
    from order
    where open
    group by courier{hop}

# Every way of combining conditions.
figure courier.mixed:
    display "x"
    select count(*)
    from order
    where (scored or old) and not stale
    group by courier{hop}

# See above, and a condition on another kind under the same keys.
figure courier.mixed_good:
    display "x"
    select count(*)
    from order
    where (scored or old) and not stale and inspection.passed
    group by courier{hop}

# One of those less the other.
figure courier.mixed_bad:
    display "x"
    unit count
    select courier.mixed - courier.mixed_good

# Every way of comparing a record's number with a written one.
figure courier.heavy:
    display "x"
    select count(*)
    from order
    where weight > 2
    group by courier{hop}

# See above.
figure courier.not_light:
    display "x"
    select count(*)
    from order
    where weight >= 2
    group by courier{hop}

# See above.
figure courier.light:
    display "x"
    select count(*)
    from order
    where weight < 2
    group by courier{hop}

# See above, turned round.
figure courier.not_heavy:
    display "x"
    select count(*)
    from order
    where not weight <= 2
    group by courier{hop}

# A list to be in, and a yes-or-no field.
figure courier.listed:
    display "x"
    select count(*)
    from order
    where status in ("done", "open") and not rush
    group by courier{hop}

# A field, summed over some.
figure courier.load:
    display "x"
    unit count
    select sum(weight)
    from order
    where unscored
    group by courier{hop}

# A field, summed.
figure courier.weight:
    display "x"
    unit count
    select sum(weight)
    from order
    group by courier{hop}

# The subject's own record, beside a count.
figure courier.spare:
    display "x"
    unit count
    select courier.limit - count(*)
    from order
    group by courier{hop}

# The subject's own record, beside another figure and no records at all.
figure courier.room:
    display "x"
    unit count
    select courier.limit - courier.carrying

# A figure over that one.
figure courier.room_doubled:
    display "x"
    unit count
    select courier.room * 2

# A ladder that reads the record.
figure courier.level:
    display "x"
    select
        when courier.carrying > courier.limit then "over"
        otherwise "ok"

# An order's own weight, and what the ones beneath it add.
figure order.beside:
    display "x"
    unit count
    select order.weight + sum(weight)
    from order
    group by parent

# How often an order was handled at all.
figure order.handled:
    display "x"
    select count(*)
    from touch
    group by order

# That, over the orders a courier has.
figure courier.all_handled:
    display "x"
    select sum(order.handled)
    from order
    where open or scored
    group by courier{hop}

# What the orders weigh, shared across every week there are orders in: one
# order lasting longer thins every week's share.
figure courier.weekly_budget:
    display "x"
    select spread(courier.weight)
    from order
    group by courier, week(placed until due)

# A pair that reads the courier's own record, and a pair that reads that one.
figure courier.room_there:
    display "x"
    unit count
    select courier.limit - count(*)
    from order
    group by courier, depot as depot

# See above.
figure courier.room_there_twice:
    display "x"
    unit count
    select courier.room_there + count(*)
    from order
    group by courier, depot as depot

# A list carried forward, whose months can be emptied without leaving.
figure courier.times:
    display "x"
    select list(due - placed) carried forward
    from order
    group by courier, month(placed)

# A carried value, added up by somebody else: a month beginning moves both.
figure order.goal:
    display "x"
    unit count
    select latest(value) carried forward
    from touch
    group by order, month(at)

# See above.
figure courier.goals:
    display "x"
    select sum(order.goal)
    from order
    group by courier, month(placed until due)

# Days still to come, by a calendar that is not UTC.
figure courier.days_left:
    display "x"
    select count(*)
    from order
    group by courier, day(placed until due) excluding days gone in "Asia/Tokyo"

# Every way one number can be held against another.
figure courier.against_limit:
    display "x"
    select
        when courier.limit is nothing then "no limit"
        when courier.carrying == courier.limit then "at it"
        when courier.carrying <= 1 then "hardly any"
        when courier.carrying < courier.limit then "under"
        when courier.weight >= 5 then "heavy"
        when courier.weight != 0 then "over"
        when courier.weight is something then "over, and weightless"
        otherwise "over"

# Split across a second subject, and added back up.
figure courier.by_depot:
    display "{courier} {depot}"
    select count(*)
    from order
    where open
    group by courier, depot as depot

# The parts, added up.
figure courier.all_depots:
    display "x"
    select sum(courier.by_depot)

# One value a day.
figure courier.daily:
    display "x"
    select count(*)
    from order
    group by courier, day(placed){zone}

# One value a day, off the figure above and the subject's own record.
figure courier.daily_room:
    display "x"
    unit count
    select courier.limit - courier.daily

# One value a week, for every week an order spans.
figure courier.weekly:
    display "x"
    select count(*)
    from order
    where open
    group by courier, week(placed until due)

# The month's last weight, carried across the months without one.
figure courier.monthly:
    display "x"
    unit count
    select latest(weight) carried forward
    from order
    group by courier, month(placed)

# One value a month, off the figure above and the subject's own record.
figure courier.monthly_room:
    display "x"
    unit count
    select courier.limit - courier.monthly

# One value a month, and none carried.
figure courier.monthly_count:
    display "x"
    select count(*)
    from order
    group by courier, month(placed)

# See above, some of them.
figure courier.monthly_open:
    display "x"
    select count(*)
    from order
    where open
    group by courier, month(placed)

# One month over the same month.
figure courier.monthly_share:
    display "x"
    unit share
    select courier.monthly_open / courier.monthly_count

# One depot over the same depot.
figure courier.depot_share:
    display "x"
    unit share
    select courier.by_depot / courier.room_there
"""

MORE = """
# Orders that week.
figure courier.week_tokyo:
    display "x"
    select count(*)
    from order
    group by courier, week(placed) in "Asia/Tokyo"

# Orders that quarter.
figure courier.quarterly:
    display "x"
    select count(*)
    from order
    group by courier, quarter(placed)

# Orders that hour.
figure courier.hourly:
    display "x"
    select count(*)
    from order
    group by courier, hour(placed)

# Orders that quarter of an hour.
figure courier.slots:
    display "x"
    select count(*)
    from order
    group by courier, 15 minutes(placed)

# Orders that minute.
figure courier.minutes:
    display "x"
    select count(*)
    from order
    group by courier, minute(placed)

# Orders on the first Monday.
figure courier.mondays:
    display "x"
    select count(*)
    from order
    group by courier, first monday of month(placed)

# Weeks still to run.
figure courier.ahead:
    display "x"
    select count(*)
    from order
    group by courier, week(placed until due) excluding weeks gone

# Overdue, in the week it is now.
figure courier.late:
    display "x"
    select count(*)
    from order
    group by courier, week(placed until due) carrying overdue weeks

# Filters whose line is on the clock, and on the record.
figure courier.aged:
    display "x"
    select count(*)
    from order
    where recent or lapsed
    group by courier{hop}

# How long each order that day took.
figure courier.took:
    display "x"
    select list(due - placed)
    from order
    group by courier, day(placed){zone}

# The middle one that month.
figure courier.typical:
    display "x"
    select median(due - placed)
    from order
    group by courier, month(placed)

# The middle weight that month.
figure courier.typical_weight:
    display "x"
    unit count
    select median(weight)
    from order
    group by courier, month(placed)

# The newest order.
figure courier.newest:
    display "x"
    select latest(placed)
    from order
    group by courier{hop}

# The oldest order.
figure courier.oldest:
    display "x"
    select earliest(placed)
    from order
    group by courier{hop}

# The larger of two figures.
figure courier.most:
    display "x"
    unit count
    select max(courier.carrying, min(courier.load, courier.limit))

# One order's weight.
figure order.own_weight:
    display "x"
    unit count
    select sum(weight)
    from order
    group by ref

# What the orders beneath this one weigh: its own kind, counted by itself.
figure order.beneath:
    display "x"
    unit count
    select sum(weight)
    from order
    group by parent

# The same, off each one's own figure, and its own beside it.
figure order.family:
    display "x"
    unit count
    select sum(order.own_weight) + order.own_weight
    from order
    group by parent

# Another kind's figure, added up for whoever holds them.
figure courier.own_weights:
    display "x"
    select sum(order.own_weight)
    from order
    where open
    group by courier{hop}

# That weight, shared across the weeks the order spans.
figure order.weekly_weight:
    display "x"
    select spread(order.own_weight)
    from order
    group by ref, week(placed until due)

# How often an order was handled, each week.
figure order.touched:
    display "x"
    select count(*)
    from touch
    group by order, week(at)

# Those shares, added up for the courier.
figure courier.weekly_weight:
    display "x"
    select sum(order.weekly_weight)
    from order
    group by courier, week(placed until due)

# Every handling of a courier's orders, each week.
figure courier.weekly_touches:
    display "x"
    select sum(order.touched)
    from order
    group by courier, week(placed until due)

# A word judged against the subject's own record.
figure courier.pressure:
    display "x"
    select count(*)
    from order
    group by courier{hop}
    band:
        when value > courier.limit then "over"
        otherwise "ok"

# A word judged against another figure.
figure courier.against:
    display "x"
    select count(*)
    from order
    where open
    group by courier{hop}
    band:
        when value >= courier.room then "over"
        otherwise "ok"

# Orders a day, over a range.
reading courier.pace(range):
    display "x"
    band on per_bucket:
        when value > courier.daily_room then "over"
        otherwise "ok"
    select per_bucket
    from courier.daily

# Orders, over a range.
reading courier.total(range):
    display "x"
    select sum
    from courier.daily

# Orders a day, day by day.
reading courier.shape(range):
    display "x"
    select series, delta
    from courier.daily

# How long orders took, over a range.
reading courier.speed(range):
    display "x"
    select median, mean, worst, percentile 90
    from courier.took
    requires at least 2 values

# The carried value, month by month.
reading courier.history(range):
    display "x"
    select series
    from courier.monthly

# The goal, month by month.
reading order.goal_trend(range):
    display "x"
    select series
    from order.goal

# One row per order.
projection order.item:
    from order
    where open and not scored
    field:
        label = ref as text
        weight = weight as number
        depot = name from depot through depot.name as text
    read:
        own = order.own_weight
    value:
        heavy in count =
            when own > 1 then 1
            otherwise 0
    flag heavy when heavy == 1:
        label "Heavy"
        detail "{label} is heavy."
        severity info
    order by weight descending
    limit 5

# One row per courier.
projection courier.card:
    field:
        name = name as text
    read:
        carrying = courier.carrying
        word = band of courier.pressure
        other = band of courier.against

# The open orders, in one row.
summarise order.backlog over order.item:
    count items
    count heavies where heavy == 1

# The tile.
bundle courier.tile:
    pressure = figure courier.pressure
    against = figure courier.against
    pace = reading courier.pace over 30
    items = projection order.item
    backlog = summarise order.backlog
"""


def source(*, through: bool) -> str:
    text = FACTS + FIGURES + MORE
    for slot, joined, plain in (
        ("{zone}", " in courier.timezone", ""),
        ("{hop}", " through courier.handles", ""),
        ("{stale}", "stale_days from depot through depot.name", "9 days"),
    ):
        text = text.replace(slot, joined if through else plain)
    return text


KEYS = {
    "courier": ["c0", "c1", "c2", "c3", "c1@x"],
    "order": [f"o{n}" for n in range(14)],
    "inspection": [f"o{n}" for n in range(14)],
    "touch": [f"t{n}" for n in range(24)],
    "depot": ["d0", "d1"],
}


def instant(r: random.Random) -> datetime:
    """Two months back to one ahead, and now and then a first Monday."""
    if r.random() < 0.15:
        return r.choice([datetime(2026, 9, 7, 9, tzinfo=UTC), datetime(2026, 10, 5, tzinfo=UTC)])
    return datetime.fromtimestamp(NOW / 1000 + r.randrange(-60 * 86400, 30 * 86400), UTC)


def record(kind: str, key: str, r: random.Random) -> dict[str, Any]:
    if kind == "courier":
        return {
            "name": r.choice([key, f"{key} renamed", "", None]),
            "limit": r.choice([None, 0, 3, 5]),
            "timezone": r.choice(["UTC", "Asia/Tokyo", "America/Chicago"]),
            "handles": r.choice(["c0", "c1", "c2", "nobody"]),
        }
    if kind == "depot":
        return {"name": key, "stale_days": r.choice([None, 5, 30])}
    if kind == "touch":
        return {
            "ref": key,
            "order": r.choice(KEYS["order"]),
            "value": r.choice([None, 0, 1, 7]),
            "at": r.choice([instant(r).isoformat(), instant(r).isoformat(), None]),
        }
    if kind == "inspection":
        return {"ref": key, "passed": r.choice([True, False, None])}
    start = instant(r)
    placed, due = start.isoformat(), (start + timedelta(days=r.choice([0, 3, 12, 40]))).isoformat()
    return {
        "ref": key,
        "courier": r.choice(["c0", "c1", "c2", "c0", "c1", "c2", "c1@x", None]),
        "depot": r.choice(["d0", "d1", None]),
        "parent": r.choice(["o0", "o1", "o2", None]),
        "status": r.choice(["done", "open", "", None]),
        "rush": r.choice([True, False, None]),
        "weight": r.choice([None, 0, 1, 2.5]),
        "score": r.choice([None, 0, 4]),
        "placed": r.choice([placed, placed, None]),
        "due": r.choice([due, due, None]),
    }


KINDS = ["order", "order", "courier", "inspection", "depot", "touch"]


class World:
    """Records, and a store kept in step with them by ordinary updates."""

    def __init__(
        self,
        library: Library,
        seed: int,
        store: EngineStore | None = None,
        tenant: str = "t",
    ) -> None:
        self.library, self.tenant, self.now = library, tenant, NOW
        self.r = random.Random(seed)
        self.facts = MemoryFactStore()
        self.store: EngineStore = store if store is not None else MemoryEngineStore()
        self.engine = self.over(self.store)
        self.held: dict[tuple[str, str], dict[str, Any]] = {}
        for kind, keys in KEYS.items():
            for key in keys:
                if self.r.random() < 0.8:
                    self.put(kind, key, record(kind, key, self.r))

    def over(self, store: EngineStore) -> Uratori:
        return Uratori(schema=WORLD, library=self.library, store=store, facts=self.facts)

    def learn(self, library: Library) -> None:
        self.library = library
        self.engine = self.over(self.store)

    def put(self, kind: str, key: str, body: dict[str, Any]) -> None:
        self.held[kind, key] = body
        self.facts.put(self.tenant, kind, key, body)

    def edit(self) -> tuple[dict[str, list[str]], dict[str, list[str]], list[str]]:
        """One field of one record, usually. Now and then several, or a
        deletion: the smaller the edit, the less there is to bring the right
        figures along by accident."""
        r, said = self.r, []
        written: dict[str, list[str]] = {}
        gone: dict[str, list[str]] = {}
        for _ in range(r.choice([1, 1, 1, 1, 3, 6])):
            kind = r.choice(KINDS)
            key = r.choice(KEYS[kind])
            fresh = record(kind, key, r)
            field = r.choice(sorted(fresh))
            self.put(kind, key, {**self.held.get((kind, key), fresh), field: fresh[field]})
            if key not in written.setdefault(kind, []):
                written[kind].append(key)
            said.append(f"{kind}.{field}")
        if r.random() < 0.1:
            kind, key = r.choice(sorted(self.held))
            if key not in written.get(kind, []):
                del self.held[kind, key]
                self.facts.drop(self.tenant, kind, key)
                gone[kind] = [key]
                said.append(f"{kind} deleted")
        return written, gone, said

    async def stored(self, store: EngineStore | None = None) -> dict[tuple[str, str], Any]:
        store = store if store is not None else self.store
        return {
            (plan.name, row.subject): (row.value, row.members, row.label)
            for plan in self.library.figures
            for row in await store.values(self.tenant, plan.name, plan.version)
        }

    async def filed(self, store: EngineStore) -> dict[str, dict[str, frozenset[str]]]:
        """Every group and filter, and who is in it."""
        return {
            name: await store.all_buckets(self.tenant, name) for name in self.library.indexes
        }

    async def screens(self, store: EngineStore | None = None) -> dict[str, Any]:
        """Every answer a screen can ask for, as it is sent."""
        engine = self.over(store if store is not None else self.store)
        out: dict[str, Any] = {}
        for plan in (
            *self.library.figures,
            *self.library.readings,
            *self.library.projections,
            *self.library.summaries,
            *self.library.bundles,
        ):
            answer = await engine.answer(self.tenant, plan.name)
            assert answer is not None, plan.name
            out[plan.name] = answer.model_dump()
        return out


def differing(one: Mapping[Any, Any], other: Mapping[Any, Any]) -> dict[Any, Any]:
    missing = object()
    return {
        key: (one.get(key), other.get(key))
        for key in one.keys() | other.keys()
        if one.get(key, missing) != other.get(key, missing)
    }


async def check(
    world: World,
    steps: int,
    *,
    screens: bool,
    meanwhile: Callable[[World], Awaitable[None]] | None = None,
) -> None:
    """Edit, update only what was written, and hold the result to four things.

    `meanwhile` is what else happens between one pass and the next.
    """
    await world.engine.execute(world.tenant, full=True, at_ms=world.now)
    shown = await world.screens() if screens else {}
    for _ in range(steps):
        if meanwhile is not None:
            await meanwhile(world)
        before = await world.stored()
        written, gone, edits = world.edit()
        report = await world.engine.run(
            world.tenant, written=written, deleted=gone, at_ms=world.now, serve=False
        )
        after = await world.stored()

        # One: from nothing, the same answers and the same filing. A pair
        # keeps its row once it has ever appeared, which a new store cannot
        # know, so a pair no record is filed under any more is the one thing
        # left out. (Its value is still held to the fourth thing below.)
        new = MemoryEngineStore()
        await world.over(new).execute(world.tenant, full=True, at_ms=world.now)
        fresh = await world.stored(new)
        filed = {
            (plan.name, key)
            for plan in world.library.figures
            if plan.across is not None and plan.scope_index is not None
            for key in await new.bucket_keys(world.tenant, plan.scope_index)
        }
        for plan in world.library.figures:
            # One over figures alone has the pairs they have, and is listed
            # after every one of them.
            if plan.across is not None and plan.scope_index is None:
                filed |= {(plan.name, key) for name, key in filed if name in plan.reads}
        pairs = {plan.name for plan in world.library.figures if plan.across is not None}
        updated = {k: v for k, v in after.items() if k[0] not in pairs or k in filed}
        wrong = differing(updated, fresh)
        wrong = {k: v for k, v in wrong.items() if not _only_empty_parts(world.library, k, v)}
        assert not wrong, f"{edits}: (updated, from nothing) {wrong}"
        assert not differing(await world.filed(world.store), await world.filed(new)), edits

        # Two: what it said moved is what moved: once each, from what was
        # there to what is, and nothing that did not. Being there with no
        # answer and not being there are one thing to it, since neither is a
        # number anybody was shown.
        said = [(change.figure, change.subject) for change in report.outcome.changes]
        assert len(said) == len(set(said)), f"{edits}: reported twice {said}"
        numbers = [
            {key: row[0] for key, row in rows.items() if row[0] is not None}
            for rows in (before, after)
        ]
        told = {
            at: (change.before, change.after)
            for at, change in zip(said, report.outcome.changes, strict=True)
        }
        unsaid = differing(told, differing(*numbers))
        assert not unsaid, f"{edits}: (reported, happened) {unsaid}"
        for change in report.outcome.changes:
            assert (change.kind == "moved") == ((change.figure, change.subject) in after)

        # Three: every screen whose answer changed is told to ask again.
        if screens:
            now = await world.screens()
            untold = (differing(shown, now).keys() & now.keys()) - report.moved
            assert not untold, f"{edits}: changed without being sent {untold}"
            shown = now

        # Four: recalculating everything over it finds nothing to do.
        again = await world.engine.execute(world.tenant, full=True, at_ms=world.now)
        assert not again.changes, f"{edits}: a full pass then moved {again.changes}"
        assert not differing(after, await world.stored()), edits


def _only_empty_parts(library: Library, key: tuple[str, str], rows: tuple[Any, Any]) -> bool:
    """A total over pairs cites its parts, so it cites the empty ones too."""
    plan = library.figure(key[0])
    assert plan is not None
    return bool(plan.combines) and None not in rows and rows[0][0] == rows[1][0]


@pytest.fixture(autouse=True)
def one_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """What is served is anchored on the same instant as what is stored."""
    monkeypatch.setattr(serve, "now_ms", lambda: NOW)


@pytest.mark.parametrize("part", range(4))
@pytest.mark.parametrize("through", [True, False], ids=["joined", "plain"])
async def test_an_edit_leaves_what_recalculating_everything_would(
    through: bool, part: int
) -> None:
    library = compile_source(source(through=through), WORLD)
    for seed in range(ROUNDS):
        await check(World(library, 1000 * part + seed), STEPS, screens=True)


@pytest.mark.parametrize("through", [True, False], ids=["joined", "plain"])
async def test_those_edits_move_every_figure(through: bool) -> None:
    """The control on the test above, over the very edits it makes: a figure
    none of them moves is one it says nothing about."""
    library = compile_source(source(through=through), WORLD)
    alone: set[tuple[str, str]] = set()
    moved: set[str] = set()
    for part in range(4):
        for seed in range(10):
            world = World(library, 1000 * part + seed)
            await world.engine.execute(world.tenant, full=True, at_ms=NOW)
            for _ in range(STEPS):
                written, gone, edits = world.edit()
                outcome = await world.engine.execute(
                    world.tenant, written=written, deleted=gone, at_ms=NOW
                )
                names = {change.figure for change in outcome.changes}
                moved |= names
                if len(edits) == 1:
                    alone |= {(edits[0], name) for name in names}
    idle = {plan.name for plan in library.figures} - moved
    assert not idle, f"no edit ever moved {idle}, so nothing was compared"
    # A limit is read off the courier's own record and nowhere else, so these
    # move only if that route works.
    for figure in ("room", "room_doubled", "monthly_room", "daily_room", "level"):
        assert ("courier.limit", f"courier.{figure}") in alone


REWORDINGS = [
    ('status != "done"', 'status != "open"'),
    ("score is set", "weight is set"),
    ("group by ref\n", "group by parent\n"),
    ("median(weight)", "median(score)"),
    ("not weight <= 2", "weight <= 2"),
    ("group by courier, month(placed)\n", "group by courier, month(due)\n"),
    ("courier.room * 2", "courier.room * 3"),
    ("courier.limit - count(*)", "count(*) - courier.limit"),
    ("older than 20 days", "older than 5 days"),
    ("latest(weight)", "earliest(weight)"),
    ("spread(order.own_weight)", "count(*)"),
]
"""Edits to the definitions, each reaching some figures and not others."""


def reworded(r: random.Random, *, through: bool) -> Library:
    text = source(through=through)
    for name in ("courier.against_limit", "courier.mixed_bad", "courier.typical"):
        if r.random() < 0.3:
            # Taken out, and by a later deploy put back as it was.
            text, found = re.subn(rf"(# .*\n)+figure {name}\b[^#]*", "", text)
            assert found == 1, name
    for was, now in REWORDINGS:
        assert was in text, was
        if r.random() < 0.3:
            text = text.replace(was, now)
    return compile_source(text, WORLD)


@pytest.mark.parametrize("through", [True, False], ids=["joined", "plain"])
async def test_facts_that_arrive_with_new_definitions_reach_the_old_ones_too(
    through: bool,
) -> None:
    """The first facts after a deploy used to reach the figures the deploy
    changed and none of the others."""

    async def deploy(world: World) -> None:
        if world.r.random() < 0.5:
            world.learn(reworded(world.r, through=through))

    for seed in range(ROUNDS):
        world = World(compile_source(source(through=through), WORLD), 5000 + seed)
        await check(world, STEPS // 2, screens=True, meanwhile=deploy)


@pytest.mark.parametrize("through", [True, False], ids=["joined", "plain"])
async def test_an_edit_is_right_whenever_the_pass_runs(
    through: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hours, days or a month after the one before: carried buckets to add,
    weeks that have left, orders that have aged. Somebody reads the board
    first, now and then, which must make no difference."""

    async def wait(world: World) -> None:
        world.now += world.r.choice([0, 1 / 24, 1, 8, 31]) * 86_400_000
        monkeypatch.setattr(serve, "now_ms", lambda: world.now)
        if world.r.random() < 0.5:
            for reading in world.library.readings:
                await world.engine.answer(world.tenant, reading.name)

    library = compile_source(source(through=through), WORLD)
    for seed in range(ROUNDS):
        await check(World(library, 6000 + seed), STEPS, screens=False, meanwhile=wait)


@pytest.mark.parametrize("through", [True, False], ids=["joined", "plain"])
async def test_a_pass_that_dies_anywhere_is_made_good_and_told(through: bool) -> None:
    """The next pass finds some rows already right, and screens that never
    heard about them."""
    library = compile_source(source(through=through), WORLD)
    died = 0
    for seed in range(ROUNDS):
        world = World(library, 8000 + seed)
        await world.engine.run(world.tenant, full=True, at_ms=NOW, serve=False)
        for _ in range(STEPS // 2):
            shown = await world.screens()
            written, gone, edits = world.edit()
            save, left = world.store.save, world.r.randrange(12)

            async def dies(*args: Any, save: Any = save) -> None:
                nonlocal left
                left -= 1
                if left < 0:
                    raise ConnectionError("the database went away")
                await save(*args)

            world.store.save = dies  # type: ignore[method-assign]
            try:
                await world.engine.run(
                    world.tenant, written=written, deleted=gone, at_ms=NOW, serve=False
                )
            except ConnectionError:
                died += 1
            else:
                world.store.save = save  # type: ignore[method-assign]
                continue
            world.store.save = save  # type: ignore[method-assign]
            report = await world.engine.run(
                world.tenant, written={}, at_ms=NOW, serve=False, owed=True
            )
            untold = differing(shown, await world.screens()).keys() - report.moved
            assert not untold, f"{edits}: changed without being sent {untold}"
            again = await world.engine.execute(world.tenant, full=True, at_ms=NOW)
            assert not again.changes, edits
    assert died > ROUNDS


async def test_postgres_keeps_up_the_same_way(pg_pool: asyncpg.Pool[Any]) -> None:
    library = compile_source(source(through=False), WORLD)
    for seed in range(max(1, ROUNDS // 5)):
        store = PostgresEngineStore(pg_pool)
        await check(World(library, 7000 + seed, store, str(uuid.uuid4())), STEPS, screens=True)


NEVER_STORED = {
    "DaysBetween": "reads the clock, and only a projection may",
    "ByEverything": "a figure takes away from its `group by`; only a projection starts from all",
    "FigureRef": "a band's threshold, judged when served; the bands above have them",
}
"""Parts of the language no stored figure can hold, and why."""

ONLY_IN_READINGS = ("mean", "worst")


def test_the_world_above_uses_everything_a_figure_can_be_written_with() -> None:
    """A part of the language added without being added to the world above is
    a part nobody has shown is recalculated. This fails until it is."""
    parts: set[str] = set()
    words: set[str] = set()
    compared: set[str] = set()
    asked: set[str] = set()

    def inside(node: object) -> list[object]:
        if isinstance(node, (tuple, list)):
            return [found for part in node for found in inside(part)]
        if not is_dataclass(node):
            return []
        return [node, *(f for part in fields(node) for f in inside(getattr(node, part.name)))]

    def walk(node: object) -> None:
        if isinstance(node, str):
            words.add(node)
        elif isinstance(node, (tuple, list)):
            for part in node:
                walk(part)
        elif is_dataclass(node):
            parts.add(type(node).__name__)
            if isinstance(node, ast.ByCompare):
                compared.add(node.op)
            for part in fields(node):
                walk(getattr(node, part.name))

    for through in (True, False):
        # As written, then as the engine is given it.
        for decl in parse(source(through=through)).decls:
            if isinstance(decl, ast.FigureDecl):
                walk([decl.calculate, decl.query])
                asked |= {part.fn for part in inside(decl.calculate) if isinstance(part, ast.Agg)}
        library = compile_source(source(through=through), WORLD)
        for plan in library.figures:
            walk([plan.calculate, *plan.sets.values()])
        for index in library.indexes.values():
            walk(index.spec)
    wanted = {
        part.__name__
        for union in (ast.CalcExpr, ast.SetExpr, ast.IndexBy, ast.Cond)
        for part in get_args(union)
    }
    assert wanted - parts == set(NEVER_STORED), "add it to a figure above, or say why not"
    for vocabulary in (ast.Truncation, ast.ArithOperator, ast.Comparison, ast.AbsenceTest):
        assert not set(get_args(vocabulary)) - words
    assert compared == {">", ">=", "<", "<="}
    aggregates = set(get_args(get_type_hints(ast.Agg)["fn"]))
    assert aggregates - asked == set(ONLY_IN_READINGS)


# ------------------------------------------------- each route, on its own --


class Board:
    """The plain world, edited one record at a time by an ordinary update."""

    def __init__(self) -> None:
        self.library = compile_source(source(through=False), WORLD)
        self.facts, self.store = MemoryFactStore(), MemoryEngineStore()
        self.engine = Uratori(
            schema=WORLD, library=self.library, store=self.store, facts=self.facts
        )

    def taught(self, library: Library) -> Uratori:
        return Uratori(schema=WORLD, library=library, store=self.store, facts=self.facts)

    async def write(self, kind: str, key: str, *, full: bool = False, **body: Any) -> None:
        self.facts.put("t", kind, key, body)
        await self.engine.execute("t", written={kind: [key]}, full=full, at_ms=NOW)

    def value(self, figure: str) -> dict[str, Any]:
        return {key[3]: row.value for key, row in self.store._values.items() if key[1] == figure}


async def test_a_figure_with_no_set_follows_the_subjects_own_record() -> None:
    board = Board()
    await board.write("courier", "c1", name="Aki", limit=3)
    await board.write("order", "o1", ref="A", courier="c1", status="open")
    assert board.value("courier.room") == {"c1": 2.0}
    await board.write("courier", "c1", name="Aki", limit=5)
    assert board.value("courier.room") == {"c1": 4.0}
    assert board.value("courier.room_doubled") == {"c1": 8.0}


async def test_every_pass_in_a_day_draws_an_age_filters_line_in_one_place() -> None:
    """An order turns twenty days old at noon. A pass that afternoon, about
    something else, neither refiles it nor would have if asked to."""
    board = Board()
    noon = NOW - NOW % 86_400_000 + 12 * 3_600_000
    turns = datetime.fromtimestamp(noon / 1000 - 20 * 86_400, UTC).isoformat()
    board.facts.put("t", "order", "o1", {"ref": "A", "placed": turns})
    await board.engine.execute("t", full=True, at_ms=noon - 3_600_000)
    old: list[frozenset[str]] = []
    for hours, full in ((1, False), (2, True), (24, False)):
        board.facts.put("t", "courier", "c1", {"name": f"Aki {hours}"})
        await board.engine.execute(
            "t", written={"courier": ["c1"]}, full=full, at_ms=noon + hours * 3_600_000
        )
        old.append(await board.store.members("t", "order.old", ""))
    assert old == [frozenset(), frozenset(), frozenset({"o1"})]


async def test_a_change_dated_out_of_reach_leaves_nothing_carried_behind() -> None:
    board = Board()
    await board.write("courier", "c1", name="Aki")
    august = "2026-08-05T09:00:00+00:00"
    await board.write("order", "o1", ref="A", courier="c1", weight=2, placed=august)
    assert "c1@2026-09" in board.value("courier.monthly")
    await board.write("order", "o1", ref="A", courier="c1", weight=2, placed="1601-08-05T09:00:00Z")
    assert "c1@2026-09" not in board.value("courier.monthly")


@pytest.mark.parametrize("wrong", ["everything", "courier.room_doubled"])
async def test_what_an_older_engine_left_wrong_is_put_right_by_the_next_pass(wrong: str) -> None:
    """Its rows, and the filing under them: recalculated over a grouping that
    had left an order out, a count comes to the same wrong number. Wrong on its
    own, a figure over figures has nothing moving below it to put it right."""
    board = Board()
    await board.write("courier", "c1", name="Aki")
    for key in ("o1", "o2"):
        await board.write("order", key, ref=key, courier="c1", status="open")
    right = {plan.name: board.value(plan.name) for plan in board.library.figures}
    for name, stamp in (await board.store.index_stamps("t")).items():
        was = stamp.settings_fingerprint
        old = Pointer(stamp.version, was.replace(f"{ENGINE}:", f"{ENGINE - 1}:"))
        await board.store.set_index_stamp("t", name, old)
    for (tenant, name, version, subject), row in list(board.store._values.items()):
        if wrong in ("everything", name):
            await board.store.save(tenant, name, version, subject, 99.0, row.members, row.label)
    if wrong == "everything":
        await board.store.remove_member("t", "order.by(courier)", "o2")
    await board.write("depot", "d1", name="North")
    assert {plan.name: board.value(plan.name) for plan in board.library.figures} == right


async def test_calling_couriers_something_else_renames_every_row() -> None:
    board = Board()
    await board.write("courier", "c1", name="Aki", timezone="Asia/Tokyo")
    plan = board.library.figure("courier.room")
    assert plan is not None
    text = source(through=False).replace(
        "fact courier:\n    name name\n", "fact courier:\n    name timezone\n"
    )
    await board.taught(compile_source(text, WORLD)).execute("t", written={}, at_ms=NOW)
    row = await board.store.value("t", plan.name, plan.version, "c1")
    assert row is not None and row.label == "Asia/Tokyo"


async def test_a_library_emptied_and_filled_again_starts_over() -> None:
    board = Board()
    await board.write("courier", "c1", name="Aki", limit=3)
    board.facts.put("t", "courier", "c1", {"name": "Aki", "limit": 9})
    empty = board.taught(compile_source(FACTS, WORLD))
    await empty.execute("t", written={"courier": ["c1"]}, at_ms=NOW)
    await board.engine.execute("t", written={}, at_ms=NOW)
    assert board.value("courier.room") == {"c1": 9.0}


async def test_a_name_lent_to_a_reading_comes_back_as_a_new_figure() -> None:
    figure = """
# Lent.
figure courier.lent:
    display "x"
    unit count
    select sum(weight)
    from order
    group by courier, month(placed)
"""
    other = figure.replace("courier.lent", "courier.kept")
    reading = """
# Borrowed.
reading courier.lent(range):
    display "x"
    select sum
    from courier.kept
"""
    base = source(through=False)
    first, lent = (compile_source(base + t, WORLD) for t in (figure + other, other + reading))
    board = Board()
    board.facts.put("t", "courier", "c1", {"name": "Aki"})
    order = {"ref": "A", "courier": "c1", "placed": "2026-08-05T09:00:00+00:00"}
    for weight, library in ((5, first), (50, lent), (50, first)):
        board.facts.put("t", "order", "o1", {**order, "weight": weight})
        written = {"order": ["o1"]} if library is lent else {}
        await board.taught(library).execute("t", written=written, at_ms=NOW)
    plan = first.figure("courier.lent")
    assert plan is not None
    row = await board.store.value("t", plan.name, plan.version, "c1@2026-08")
    assert row is not None and row.value == 50.0


async def test_an_edit_reaches_whoever_it_is_about_and_nobody_else() -> None:
    """The cost of an edit is the records of whoever it names, however many
    others there are. Nothing can be written that would make it everybody's."""
    board = Board()
    for n in range(4):
        await board.write("courier", f"c{n}", name="Aki", limit=3)
    body = {"courier": "c1", "status": "open", "weight": 2, "placed": "2026-08-05T09:00:00Z"}
    await board.write("order", "o1", ref="A", **body)
    asked: set[str] = set()
    save = board.store.save

    async def saves(*args: Any) -> None:
        asked.add(args[3].split("@")[0])
        await save(*args)

    board.store.save = saves  # type: ignore[method-assign]
    await board.write("order", "o1", ref="A", **{**body, "status": "done", "weight": 7})
    assert asked == {"c1", "o1"}
    asked.clear()
    await board.write("order", "o1", ref="A", **{**body, "courier": "c2"})
    assert asked == {"c1", "c2", "o1"}


@pytest.mark.parametrize("zone", ['"Asia/Tokyo"', "courier.timezone"], ids=["written", "theirs"])
async def test_a_day_is_over_when_it_is_over_where_the_orders_are(zone: str) -> None:
    """Midnight in Tokyo is mid-afternoon in UTC. Two alike orders, and only
    one of them written after it."""
    board = Board()
    text = source(through=False)
    was = 'excluding days gone in "Asia/Tokyo"'
    assert was in text
    text = text.replace(was, f"excluding days gone in {zone}")
    engine = board.taught(compile_source(text, WORLD))
    ten = datetime(2026, 8, 20, 10, tzinfo=UTC).timestamp() * 1000
    span = {"courier": "c1", "placed": "2026-08-19T00:00:00Z", "due": "2026-08-21T23:00:00Z"}
    board.facts.put("t", "courier", "c1", {"name": "Aki", "timezone": "Asia/Tokyo"})
    for key in ("o1", "o2"):
        board.facts.put("t", "order", key, {"ref": key, **span})
    await engine.execute("t", full=True, at_ms=ten)
    assert "c1@2026-08-20" in board.value("courier.days_left")
    board.facts.put("t", "order", "o2", {"ref": "again", **span})
    await engine.execute("t", written={"order": ["o2"]}, at_ms=ten + 6 * 3_600_000)
    assert board.value("courier.days_left") == {"c1@2026-08-21": 2.0, "c1@2026-08-22": 2.0}


async def test_nobody_is_answered_for_before_their_record_arrives() -> None:
    board = Board()
    await board.write("courier", "c2", name="Bo", limit=3)
    await board.write("order", "o1", ref="A", courier="c1", status="open", weight=2)
    assert board.value("courier.carrying") == {"c2": 0.0}
    await board.write("courier", "c1", name="Aki", limit=3)
    assert board.value("courier.carrying") == {"c1": 1.0, "c2": 0.0}


async def test_a_part_that_arrives_late_reaches_the_total_already_there() -> None:
    board = Board()
    await board.write("courier", "c1", name="Aki")
    await board.write("order", "o1", ref="A", courier="c1", status="open", depot="d1")
    assert board.value("courier.all_depots") == {"c1": 0.0}
    await board.write("depot", "d1", name="North")
    assert board.value("courier.by_depot") == {"c1@d1": 1.0}
    assert board.value("courier.all_depots") == {"c1": 1.0}


async def test_a_full_pass_empties_a_pair_whose_last_record_left() -> None:
    board = Board()
    await board.write("courier", "c1", name="Aki")
    await board.write("depot", "d1", name="North")
    await board.write("order", "o1", ref="A", courier="c1", status="open", depot="d1")
    assert board.value("courier.by_depot") == {"c1@d1": 1.0}
    await board.write("order", "o1", full=True, ref="A", courier="c1", status="open", depot=None)
    assert board.value("courier.by_depot") == {"c1@d1": 0.0}
    assert board.value("courier.all_depots") == {"c1": 0.0}


async def test_a_bucket_a_source_loses_is_lost_above_it_too() -> None:
    board = Board()
    day = "2026-08-05T09:00:00+00:00"
    await board.write("courier", "c1", name="Aki", limit=3)
    await board.write("order", "o1", ref="A", courier="c1", placed=day)
    assert board.value("courier.daily_room") == {"c1@2026-08-05": 2.0}
    await board.write("order", "o1", ref="A", courier="c1", placed=None)
    assert board.value("courier.daily") == board.value("courier.daily_room") == {}


async def test_a_value_is_not_carried_from_a_change_that_has_gone() -> None:
    """The only change moves to somebody else. Every month after it was carried
    from it, and no pass, full or not, went back for them."""
    board = Board()
    august = "2026-08-05T09:00:00+00:00"
    await board.write("courier", "c1", name="Aki", limit=3)
    await board.write("order", "o1", ref="A", courier="c1", placed=august, weight=2)
    carried = {f"c1@2026-{month}": 2.0 for month in ("08", "09", "10")}
    assert board.value("courier.monthly") == carried
    await board.write("order", "o1", ref="A", courier=None, placed=august, weight=2)
    assert board.value("courier.monthly") == board.value("courier.monthly_room") == {}
