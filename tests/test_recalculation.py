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

import copy
import random
from datetime import UTC, datetime
from typing import Any

import pytest

from uratori import (
    Library,
    MemoryEngineStore,
    MemoryFactStore,
    Schema,
    Uratori,
    compile_source,
)

WORLD = Schema(kinds=frozenset())
NOW = 1_793_000_000_000.0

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
    weight as number
    score as number
    placed as moment
    due as moment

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
group order.by_day from (courier, placed by day{zone})
group order.by_month from (courier, placed by month)
group order.by_depot from (courier, depot)
group order.weeks from (courier, placed until due by week)
group order.by_courier from courier{hop}
filter order.open where status != "done"
filter order.scored where score is set
filter order.unscored where score is not set
filter order.old where placed older than 20 days
filter order.stale where placed older than {stale}
filter inspection.passed keyed as order where passed == true
measure order.kilos = weight in count

# Open orders.
figure courier.carrying:
    display "x"
    depends:
        mine = order.by_courier:{courier} & order.open
    calculate:
        count(mine)

# Every way of combining sets.
figure courier.mixed:
    display "x"
    unit count
    depends:
        mine = order.by_courier:{courier} & (order.scored | order.old) - order.stale
        good = mine & inspection.passed
    calculate:
        count(mine) - count(good)

# A measure, summed.
figure courier.load:
    display "x"
    depends:
        mine = order.by_courier:{courier} & order.unscored
    calculate:
        sum(order.kilos over mine)

# A field, summed.
figure courier.weight:
    display "x"
    unit count
    depends:
        mine = order.by_courier:{courier}
    calculate:
        sum(order.weight over mine)

# The subject's own record, beside a set.
figure courier.spare:
    display "x"
    unit count
    depends:
        mine = order.by_courier:{courier}
    calculate:
        courier.limit - count(mine)

# The subject's own record, beside another figure and no set at all.
figure courier.room:
    display "x"
    unit count
    calculate:
        courier.limit - courier.carrying

# A figure over that one.
figure courier.room_doubled:
    display "x"
    unit count
    calculate:
        courier.room * 2

# A ladder that reads the record.
figure courier.level:
    display "x"
    calculate:
        when courier.carrying > courier.limit then "over"
        otherwise "ok"

# Split across a second subject, and added back up.
figure courier.by_depot across depot:
    display "{courier} {depot}"
    depends:
        mine = order.by_depot:{courier} & order.open
    calculate:
        count(mine)

# The parts, added up.
figure courier.all_depots:
    display "x"
    calculate:
        sum(courier.by_depot)

# One value a day.
figure courier.daily bucketed:
    display "x"
    depends:
        mine = order.by_day:{courier}
    calculate:
        count(mine)

# One value a day, off the figure above and the subject's own record.
figure courier.daily_room bucketed:
    display "x"
    unit count
    calculate:
        courier.limit - courier.daily:{bucket}

# One value a week, for every week an order spans.
figure courier.weekly bucketed:
    display "x"
    depends:
        mine = order.weeks:{courier} & order.open
    calculate:
        count(mine)

# The month's last weight, carried across the months without one.
figure courier.monthly bucketed:
    display "x"
    unit count
    depends:
        mine = order.by_month:{courier}
    calculate:
        latest(order.weight over mine) carried forward

# One value a month, off the figure above and the subject's own record.
figure courier.monthly_room bucketed:
    display "x"
    unit count
    calculate:
        courier.limit - courier.monthly:{bucket}
"""


def source(*, through: bool) -> str:
    text = FACTS + FIGURES
    for slot, joined, plain in (
        ("{zone}", " in courier.timezone", ""),
        ("{hop}", " through courier.handles", ""),
        ("{stale}", "stale_days from depot through depot.name", "9 days"),
    ):
        text = text.replace(slot, joined if through else plain)
    return text


KEYS = {
    "courier": ["c0", "c1", "c2", "c3"],
    "order": [f"o{n}" for n in range(14)],
    "inspection": [f"o{n}" for n in range(14)],
    "depot": ["d0", "d1"],
}


def record(kind: str, key: str, r: random.Random) -> dict[str, Any]:
    if kind == "courier":
        return {
            "name": key,
            "limit": r.choice([None, 0, 3, 5]),
            "timezone": r.choice(["UTC", "Asia/Tokyo", "America/Chicago"]),
            "handles": r.choice(["c0", "c1", "c2", "nobody"]),
        }
    if kind == "depot":
        return {"name": key, "stale_days": r.choice([None, 5, 30])}
    if kind == "inspection":
        return {"ref": key, "passed": r.choice([True, False, None])}
    placed, due = sorted(
        datetime.fromtimestamp(NOW / 1000 - r.randrange(90 * 86400), UTC).isoformat()
        for _ in range(2)
    )
    return {
        "ref": key,
        "courier": r.choice(["c0", "c1", "c2", None]),
        "depot": r.choice(["d0", "d1", None]),
        "status": r.choice(["done", "open", "", None]),
        "weight": r.choice([None, 0, 1, 2.5]),
        "score": r.choice([None, 0, 4]),
        "placed": r.choice([placed, placed, None]),
        "due": r.choice([due, due, None]),
    }


def answers(store: MemoryEngineStore) -> dict[Any, Any]:
    return {key: (row.value, row.members, row.label) for key, row in store._values.items()}


def numbers(store: MemoryEngineStore) -> dict[Any, Any]:
    return {
        key: row.value
        for key, row in store._values.items()
        if not (key[1] == "courier.by_depot" and row.value == 0)
    }


def differing(updated: dict[Any, Any], recalculated: dict[Any, Any]) -> dict[Any, Any]:
    return {
        key[1:]: {"updated": updated.get(key), "recalculated": recalculated.get(key)}
        for key in updated | recalculated
        if key not in updated
        or key not in recalculated
        or updated[key] != recalculated[key]
    }


async def run_all(library: Library, facts: MemoryFactStore, store: MemoryEngineStore) -> None:
    engine = Uratori(schema=WORLD, library=library, store=store, facts=facts)
    await engine.execute("t", full=True, at_ms=NOW)


@pytest.mark.parametrize("through", [True, False], ids=["joined", "plain"])
async def test_an_edit_leaves_what_recalculating_everything_would(through: bool) -> None:
    library = compile_source(source(through=through), WORLD)
    moved: set[tuple[str, str]] = set()
    for seed in range(60):
        r = random.Random(seed)
        facts, store = MemoryFactStore(), MemoryEngineStore()
        engine = Uratori(schema=WORLD, library=library, store=store, facts=facts)
        held = {
            (kind, key): record(kind, key, r)
            for kind, keys in KEYS.items()
            for key in keys
            if r.random() < 0.8
        }
        for (kind, key), body in held.items():
            facts.put("t", kind, key, body)
        await engine.execute("t", full=True, at_ms=NOW)

        for _ in range(8):
            written: dict[str, list[str]] = {}
            edits = []
            for _ in range(r.choice([1, 1, 1, 3])):
                kind = r.choice(["order", "order", "courier", "inspection", "depot"])
                key = r.choice(KEYS[kind])
                fresh = record(kind, key, r)
                # One field of a record already held, so nothing else about
                # the edit can bring the right figures along by accident.
                field = r.choice(sorted(fresh))
                body = {**held.get((kind, key), fresh), field: fresh[field]}
                held[kind, key] = body
                facts.put("t", kind, key, body)
                if key not in written.setdefault(kind, []):
                    written[kind].append(key)
                edits.append(f"{kind}.{field}")
            gone: dict[str, list[str]] = {}
            if r.random() < 0.15:
                kind, key = r.choice(sorted(held))
                if key not in written.get(kind, []):
                    del held[kind, key]
                    facts.drop("t", kind, key)
                    gone[kind] = [key]
                    edits.append(f"{kind} deleted")
            outcome = await engine.execute("t", written=written, deleted=gone, at_ms=NOW)
            if len(edits) == 1:
                moved |= {(edits[0], change.figure) for change in outcome.changes}

            # Everything recalculated over the same store: exactly equal.
            again = copy.deepcopy(store)
            await run_all(library, facts, again)
            assert differing(answers(store), answers(again)) == {}, f"seed {seed}: {edits}"
            # And from nothing, where a mistake an earlier pass left behind
            # has nowhere to hide. A pair keeps its nought once it has ever
            # appeared, which a new store cannot know, so those are left out.
            new = MemoryEngineStore()
            await run_all(library, facts, new)
            assert differing(numbers(store), numbers(new)) == {}, f"seed {seed}: {edits}"

    # The control: a run in which nothing moved would agree with anything.
    assert {figure for _, figure in moved} == {plan.name for plan in library.figures}
    assert ("courier.limit", "courier.room") in moved
    assert ("courier.limit", "courier.room_doubled") in moved
    assert ("courier.limit", "courier.monthly_room") in moved


# ------------------------------------------------- each route, on its own --


class Board:
    """The plain world, edited one record at a time by an ordinary update."""

    def __init__(self) -> None:
        self.library = compile_source(source(through=False), WORLD)
        self.facts, self.store = MemoryFactStore(), MemoryEngineStore()
        self.engine = Uratori(
            schema=WORLD, library=self.library, store=self.store, facts=self.facts
        )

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
