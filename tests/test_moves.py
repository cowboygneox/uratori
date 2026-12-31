"""What the notebook says recalculates a definition, against what does.

The panel is a promise about the engine, so the engine is what judges it: one
field of one record changes, and everything whose answer moved must have named
that field. Then the other way round, because a panel naming every field there
is would pass that: each field it names is seen to move the thing it is named
under.
"""

from __future__ import annotations

import random
from typing import Any

import pytest

from uratori import MemoryEngineStore, compile_source
from uratori.engine import serve
from uratori.engine.moves import Moves, moves, refiling_kinds
from uratori.lang.plan import Library

from .test_recalculation import KEYS, NOW, WORLD, World, differing, record, source

WORLDS = 3


def bare(answer: Any) -> Any:
    """An answer without what its subjects are called, or the order that puts
    them in: a name heads a row and is no part of the number."""
    if isinstance(answer, dict):
        heading = {"label", "at", *(("name", "dimension") if "windows" in answer else ())}
        out = {k: bare(v) for k, v in answer.items() if k not in heading}
        if answer.get("subjects") and answer.get("kind") != "projection":
            out["subjects"] = sorted(out["subjects"], key=lambda s: str(s["id"]))
        return out
    return [bare(v) for v in answer] if isinstance(answer, list) else answer


async def answers(world: World) -> dict[str, Any]:
    """What every name says: its screen, and for a figure each number it
    stores. A figure kept by the day or the depot has numbers no screen of
    its own lists one by one."""
    out = {name: bare(answer) for name, answer in (await world.screens()).items()}
    kept: dict[str, dict[str, Any]] = {}
    for (name, subject), (value, _members, _label) in (await world.stored()).items():
        kept.setdefault(name, {})[subject] = value
    for plan in world.library.figures:
        out[plan.name] = (out[plan.name], kept.get(plan.name, {}))
    return out


def everything(library: Library) -> dict[str, Moves]:
    names = [
        plan.name
        for plans in (
            library.figures, library.readings, library.projections, library.summaries, library.bundles,
        )
        for plan in plans
    ]
    found = {name: moves(library, name) for name in names}
    assert None not in found.values()
    return {name: what for name, what in found.items() if what is not None}


def fields_of(what: Moves) -> set[tuple[str, str]]:
    return {(f.kind, f.field) for source in what.sources for f in source.fields}


@pytest.fixture(autouse=True)
def one_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(serve, "now_ms", lambda: NOW)


COLUMNS_IT_DOES_NOT_COUNT = {("order", "ref"), ("order", "depot"), ("depot", "name")}
"""Read by `order.item` for its page. `order.backlog` is over that page and is
said to rest on it, though what it counts is other columns."""


def changed(kind: str, field: str, r: random.Random) -> Any:
    """Another value for one field. A record's own name for itself never
    varies in the world, and here it has to."""
    if (kind, field) in {("order", "ref"), ("depot", "name")}:
        return r.choice([*KEYS[kind], None])
    return record(kind, KEYS[kind][0], r)[field]


@pytest.mark.parametrize("through", [True, False], ids=["joined", "plain"])
async def test_the_fields_it_names_are_the_ones_that_move_it(through: bool) -> None:
    library = compile_source(source(through=through), WORLD)
    said = everything(library)
    unseen = {name: fields_of(what) for name, what in said.items()}
    unseen["order.backlog"] -= COLUMNS_IT_DOES_NOT_COUNT
    every = [(kind, field) for kind in KEYS for field in record(kind, KEYS[kind][0], random.Random(0))]
    for seed in range(400):
        # Everything, at first; then whatever has not been seen to matter yet.
        asked = [at for at in every if seed < WORLDS or any(at in left for left in unseen.values())]
        if not asked:
            break
        world = World(library, 20_000 + seed)
        await world.engine.execute(world.tenant, full=True, at_ms=NOW)
        shown = await answers(world)
        r = random.Random(seed)
        # Every record of the kind: a calendar moving takes an order to another
        # day only when that order was placed near midnight.
        for kind, field, key in [(k, f, key) for k, f in asked for key in KEYS[k]]:
            if (kind, key) not in world.held:
                continue
            world.put(kind, key, {**world.held[kind, key], field: changed(kind, field, r)})
            await world.engine.execute(world.tenant, written={kind: [key]}, at_ms=NOW)
            now = await answers(world)
            for name in differing(shown, now):
                assert (kind, field) in fields_of(said[name]), (
                    f"{kind}.{field} moved {name}, which does not say it would"
                )
                unseen[name].discard((kind, field))
            shown = now
    never = sorted(f"{k}.{f} under {name}" for name, left in unseen.items() for k, f in left)
    assert not never, f"named, and never seen to move it: {never}"


async def test_records_coming_and_going_move_only_what_reads_their_kind() -> None:
    library = compile_source(source(through=False), WORLD)
    said = everything(library)
    for seed in range(3 * len(KEYS)):
        world = World(library, 30_000 + seed)
        await world.engine.execute(world.tenant, full=True, at_ms=NOW)
        shown = await answers(world)
        # Each kind in turn: a depot going matters only to what is split by one.
        kind = sorted(KEYS)[seed % len(KEYS)]
        key = world.r.choice(sorted(k for held, k in world.held if held == kind))
        world.facts.drop(world.tenant, kind, key)
        await world.engine.execute(world.tenant, deleted={kind: [key]}, at_ms=NOW)
        now = await answers(world)
        for name in differing(shown, now):
            sources = said[name].sources
            assert kind in {k for s in sources for k in s.arrivals} | {
                f.kind for s in sources for f in s.fields
            }, f"a {kind} going moved {name}"


@pytest.mark.parametrize("days", [1 / 24, 1, 8, 31])
async def test_only_what_says_so_moves_with_the_clock(
    days: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = compile_source(source(through=False), WORLD)
    timed = {
        name for name, what in everything(library).items() if any(s.clock for s in what.sources)
    }
    assert timed and timed < everything(library).keys()
    moved: set[str] = set()
    for seed in range(24):
        world = World(library, 40_000 + seed)
        await world.engine.execute(world.tenant, full=True, at_ms=NOW)
        shown = await answers(world)
        later = NOW + days * 86_400_000
        monkeypatch.setattr(serve, "now_ms", lambda later=later: later)
        await world.engine.execute(world.tenant, written={}, at_ms=later)
        now = await answers(world)
        monkeypatch.setattr(serve, "now_ms", lambda: NOW)
        moved |= differing(shown, now).keys()
    assert moved <= timed, f"moved with no record changing, and did not say so: {moved - timed}"
    if days == 31:
        assert timed <= moved, f"said the clock moves it, and it did not: {timed - moved}"


def test_what_it_feeds_is_what_reads_it() -> None:
    """Asked from either end, one relation."""
    said = everything(compile_source(source(through=True), WORLD))
    above = {(name, s.name) for name, what in said.items() for s in what.sources[1:]}
    below = {(feed.name, name) for name, what in said.items() for feed in what.feeds}
    assert above == below and above
    room = said["courier.room"]
    assert [s.name for s in room.sources] == ["courier.room", "courier.carrying"]
    assert ("courier.against", "courier.room") in {(f.name, f.through) for f in room.feeds}
    assert ("courier.tile", "courier.against") in {(f.name, f.through) for f in room.feeds}


async def test_a_kind_said_to_recalculate_everything_does() -> None:
    for through in (True, False):
        library = compile_source(source(through=through), WORLD)
        kinds = refiling_kinds(library)
        assert kinds == (frozenset({"courier", "depot"}) if through else frozenset())
        for kind in KEYS:
            world = World(library, 1, MemoryEngineStore())
            await world.engine.execute(world.tenant, full=True, at_ms=NOW)
            outcome = await world.engine.execute(world.tenant, written={kind: ["none"]}, at_ms=NOW)
            assert (len(outcome.rebuilt) == len(library.figures)) == (kind in kinds)


def test_a_filter_says_what_it_tests_and_who_uses_it() -> None:
    found = moves(compile_source(source(through=False), WORLD), "order.old")
    assert found is not None
    [only] = found.sources
    assert [(f.kind, f.field) for f in only.fields] == [("order", "placed")] and only.clock
    direct = {feed.name for feed in found.feeds if feed.through == "order.old"}
    assert direct == {"courier.mixed", "courier.mixed_good"}


def test_nothing_is_said_of_a_name_that_answers_nothing() -> None:
    library = compile_source(source(through=False), WORLD)
    assert moves(library, "order") is None
    assert moves(library, "nobody") is None
