"""`select / from / where / group by`: the same figures, said in one place.

Each is written both ways, and both are held to the same stored values through
the same random edits. What it means is the older spelling's business, tested
where that is; this is about the two agreeing.
"""

from __future__ import annotations

import random
import re
from typing import Any

import pytest

from uratori import CheckError, MemoryEngineStore, MemoryFactStore, Schema, Uratori, compile_source
from uratori.engine.explain import explain
from uratori.engine.serve import project_rows
from uratori.lang.lex import DefinitionError

WORLD = Schema(kinds=frozenset())
NOW = 1_793_000_000_000.0

FACTS = """
# Somebody who carries orders.
fact courier:
    name name
    name as text
    limit as number
    timezone as text
    many handles:
        login as text

# Where orders leave from.
fact depot:
    name name
    name as text

# One order.
fact order:
    name ref
    ref as text
    courier as text
    handle as text
    depot as text
    status as text
    rush as flag
    weight as number
    placed as moment
    due as moment

filter order.open where status != "done"
filter order.stale where placed older than 20 days
"""

HEADS = """
group order.of from courier
group order.of_handle from handle through courier.handles.login
group order.months from (courier, placed by month)
group order.days from (courier, placed by day in courier.timezone)
group order.slots from (courier, placed by 15 minutes)
group order.weeks from (courier, placed until due by week excluding weeks gone in "Asia/Tokyo")
group order.mondays from (courier, placed by first monday of month)
group order.depots from (courier, depot)
filter order.rushed where rush == true
filter order.done where status == "done"
filter order.lost where status == "lost"
filter order.weighed where weight is set
measure order.taken = due - placed
measure order.when = moment placed
measure order.kilos = weight in count
"""

PAIRS: list[tuple[str, str, str]] = [
    # name and head, the older body, the query
    ("count", "depends:\n mine = order.of:{courier}\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\ngroup by courier"),
    ("where", "depends:\n mine = order.of:{courier} & order.open & order.rushed\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\nwhere open and rush\ngroup by courier"),
    ("either", "depends:\n mine = order.of:{courier} & (order.done | order.lost | order.stale)\ncalculate:\n count(mine)",
     'select count(*)\nfrom order\nwhere status in ("done", "lost") or stale\ngroup by courier'),
    ("neither", "depends:\n mine = order.of:{courier} - (order.done | order.rushed)\ncalculate:\n count(mine)",
     'select count(*)\nfrom order\nwhere not (status = "done" or rush = true)\ngroup by courier'),
    ("negated_side", "depends:\n g = order.of:{courier}\n mine = g & (order.rushed | (g - order.open))\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\nwhere rush or not open\ngroup by courier"),
    ("nested", "depends:\n mine = order.of:{courier} & order.open & (order.rushed | (order.weighed - order.stale))\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\nwhere open and (rush or weight is set and not stale)\ngroup by courier"),
    ("through", "depends:\n mine = order.of_handle:{courier}\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\ngroup by handle through courier.handles.login"),
    ("total", "unit count\ndepends:\n mine = order.of:{courier}\ncalculate:\n sum(order.weight over mine)",
     "unit count\nselect sum(weight)\nfrom order\ngroup by courier"),
    ("spare", "unit count\ndepends:\n mine = order.of:{courier}\ncalculate:\n courier.limit - count(mine) * 2",
     "unit count\nselect courier.limit - count(*) * 2\nfrom order\ngroup by courier"),
    ("last", "depends:\n mine = order.of:{courier}\ncalculate:\n latest(order.when over mine)",
     "select latest(placed)\nfrom order\ngroup by courier"),
    ("gaps", "depends:\n mine = order.of:{courier}\ncalculate:\n list(order.taken over mine)",
     "select list(due - placed)\nfrom order\ngroup by courier"),
    ("ladder", 'depends:\n mine = order.of:{courier}\ncalculate:\n when count(mine) > courier.limit then "over"\n otherwise "ok"',
     'select\n when count(*) > courier.limit then "over"\n otherwise "ok"\nfrom order\ngroup by courier'),
    ("typical bucketed", "depends:\n mine = order.months:{courier}\ncalculate:\n median(order.kilos over mine)",
     "unit count\nselect median(weight)\nfrom order\ngroup by courier, month(placed)"),
    ("in_force bucketed", "unit count\ndepends:\n mine = order.months:{courier}\ncalculate:\n latest(order.weight over mine) carried forward",
     "unit count\nselect latest(weight) carried forward\nfrom order\ngroup by courier, month(placed)"),
    ("daily bucketed", "depends:\n mine = order.days:{courier}\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\ngroup by courier, day(placed) in courier.timezone"),
    ("slots bucketed", "depends:\n mine = order.slots:{courier}\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\ngroup by courier, 15 minutes(placed)"),
    ("weeks_left bucketed", "depends:\n mine = order.weeks:{courier}\ncalculate:\n count(mine)",
     'select count(*)\nfrom order\ngroup by courier, week(placed until due) excluding weeks gone in "Asia/Tokyo"'),
    ("mondays bucketed", "depends:\n mine = order.mondays:{courier}\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\ngroup by courier, first monday of month(placed)"),
    ("there across depot", "depends:\n mine = order.depots:{courier}\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\ngroup by courier, depot as depot"),
    ("rushed_there across depot", "depends:\n mine = order.depots:{courier} & order.rushed\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\nwhere rush\ngroup by courier, depot as depot"),
    ("rushed_monthly bucketed", "depends:\n mine = order.months:{courier} & order.rushed\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\nwhere rush\ngroup by courier, month(placed)"),
    ("monthly bucketed", "depends:\n mine = order.months:{courier}\ncalculate:\n count(mine)",
     "select count(*)\nfrom order\ngroup by courier, month(placed)"),
    # Ratios: one figure over two sets, against two figures and one over them.
    ("rate", "unit share\ndepends:\n mine = order.of:{courier}\n some = mine & order.open & order.rushed\ncalculate:\n count(some) / count(mine)",
     "unit share\nselect courier.where / courier.count"),
    ("monthly_rate bucketed", "unit share\ndepends:\n mine = order.months:{courier}\n some = mine & order.rushed\ncalculate:\n count(some) / count(mine)",
     "unit share\nselect courier.rushed_monthly / courier.monthly"),
    ("rate_there across depot", "unit share\ndepends:\n mine = order.depots:{courier}\n some = mine & order.rushed\ncalculate:\n count(some) / count(mine)",
     "unit share\nselect courier.rushed_there / courier.there"),
    ("all_there", "calculate:\n sum(courier.there)", "select sum(courier.there)"),
    ("shared bucketed", "depends:\n mine = order.months:{courier}\ncalculate:\n spread(courier.total over mine)",
     "select spread(courier.total)\nfrom order\ngroup by courier, month(placed)"),
]


def _block(header: str, body: str) -> str:
    lines = [f"    {'    ' * (len(line) - len(line.lstrip()))}{line.lstrip()}" for line in body.split("\n")]
    return "\n".join(["", "# Why.", f"figure {header}:", '    display "x"', *lines, ""])


OLD = compile_source(
    FACTS + HEADS + "".join(_block(f"courier.{h}", old) for h, old, _ in PAIRS), WORLD
)
NEW_SOURCE = FACTS + "".join(_block(f"courier.{h.split()[0]}", new) for h, _, new in PAIRS)
NEW = compile_source(NEW_SOURCE, WORLD)


def _edit(r: random.Random) -> tuple[str, str, dict[str, Any] | None]:
    kind = r.choice(["order"] * 6 + ["courier", "depot"])
    key = f"{kind[0]}{r.randrange(8 if kind == 'order' else 3)}"
    if r.random() < 0.1:
        return kind, key, None
    if kind == "depot":
        return kind, key, {"name": f"D{r.random()}"}
    if kind == "courier":
        return kind, key, {
            "name": f"C{r.random()}",
            "limit": r.choice([None, 1, 3]),
            "timezone": r.choice(["UTC", "Asia/Tokyo", "America/New_York"]),
            "handles": [{"login": f"h{r.randrange(4)}"}],
        }

    def when() -> str:
        return f"2026-{r.randrange(8, 12):02}-{r.randrange(1, 28):02}T{r.randrange(24):02}:30:00Z"

    return kind, key, {
        "ref": key,
        "courier": f"c{r.randrange(3)}",
        "handle": f"h{r.randrange(4)}",
        "depot": r.choice(["d0", "d1", None]),
        "status": r.choice(["open", "done", "lost", None]),
        "rush": r.choice([True, False, None]),
        "weight": r.choice([None, 0, 2, 5]),
        "placed": r.choice([None, when()]),
        "due": r.choice([None, when()]),
    }


@pytest.mark.parametrize("seed", range(12))
async def test_both_spellings_hold_the_same_values_through_the_same_edits(seed: int) -> None:
    r = random.Random(seed)
    facts = MemoryFactStore()
    sides = []
    for library in (OLD, NEW):
        store = MemoryEngineStore()
        engine = Uratori(schema=WORLD, library=library, store=store, facts=facts)
        await engine.execute("t", full=True, at_ms=NOW)
        sides.append((engine, store))
    now = NOW
    for _ in range(12):
        written: dict[str, list[str]] = {}
        gone: dict[str, list[str]] = {}
        for _ in range(r.randrange(1, 5)):
            kind, key, body = _edit(r)
            for lot in (written, gone):
                lot[kind] = [k for k in lot.get(kind, []) if k != key]
            if body is None:
                facts.drop("t", kind, key)
                gone[kind].append(key)
            else:
                facts.put("t", kind, key, body)
                written[kind].append(key)
        now += r.choice([0, 0, 1, 9]) * 86_400_000
        held = []
        for engine, store in sides:
            await engine.execute("t", written=written, deleted=gone, at_ms=now)
            held.append(
                {(k[1], k[3]): (v.value, v.label) for k, v in store._values.items()}
            )
        old, new = held
        # A ratio takes its rows from the figures under it; a row that says
        # nothing and no row at all are the same answer.
        differ = {
            k: (old.get(k), new.get(k))
            for k in old.keys() | new.keys()
            if old.get(k, (None,))[0] != new.get(k, (None,))[0]
        }
        assert not differ
        again = await sides[1][0].execute("t", full=True, at_ms=now)
        assert not again.changes


def test_everything_said_both_ways_is_grouped_and_banded_alike() -> None:
    for h, _, _ in PAIRS:
        old, new = (lib.figure(f"courier.{h.split()[0]}") for lib in (OLD, NEW))
        assert old is not None and new is not None
        for part in ("scope", "across", "grain", "unit", "carried", "display"):
            assert getattr(old, part) == getattr(new, part), (h, part)


def test_figures_grouped_alike_share_a_group_and_spacing_changes_nothing() -> None:
    assert sum(name.startswith("order.by(courier)") for name in NEW.indexes) == 1
    loose = NEW_SOURCE.replace("where open and rush\n", "where   open   and  rush\n")
    assert loose != NEW_SOURCE
    versions = [{f.name: f.version for f in lib.figures} for lib in (NEW, compile_source(loose, WORLD))]
    assert versions[0] == versions[1]


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ("select count(*)\nfrom order", "no `group by`"),
        ("select *\nfrom order\ngroup by courier", "every field of every record"),
        ("select count(rush)\nfrom order\ngroup by courier", "count(*)"),
        ("select sum(weight where rush)\nfrom order\ngroup by courier", "second figure"),
        ("select count(*)\nfrom order, depot\ngroup by courier", "one kind of record"),
        ("select count(*)\nfrom order\ngroup by month(placed)", "groups by time first"),
        ("select count(*)\nfrom order\ngroup by courier, depot", "depot as <kind>"),
        ("select count(*)\nfrom order\ngroup by courier, month(placed) as depot", "end of the line"),
        ("select count(*)\nfrom order\ngroup by courier, depot as depot, status", "3 things"),
        ("select count(*)\nfrom order\nwhere nonsense\ngroup by courier", "open, stale"),
        ("select count(*)\nfrom order\nwhere weight\ngroup by courier", "weight is set"),
        ("select median(weight)\nfrom order\ngroup by courier", "unit count"),
        ("select count(*)", "no `from`"),
        ("select courier.count\nwhere rush", "no `from`"),
        ("unit count\nselect courier.monthly - courier.count", "not grouped alike"),
        ("from order\ngroup by courier", "no `select`"),
        ("select count(*)\nfrom order\ngroup by courier\ncalculate:\n 1", "two ways at once"),
        ("select count(*)\nfrom order\nwhere weight > limit\ngroup by courier", "a written number"),
        ('select count(*)\nfrom order\nwhere weight > "3"\ngroup by courier', "a written number"),
        ("select count(*)\nfrom order\nwhere status > 3\ngroup by courier", "a text, with a number"),
        ("select count(*)\nfrom order\nwhere placed > 3\ngroup by courier", "older than 20 days"),
        ("select max(count(*), count(*) )\nfrom depot\ngroup by nothing", "nothing"),
    ],
)
def test_what_is_refused_says_what_to_write(body: str, said: str) -> None:
    with pytest.raises(DefinitionError) as refused:
        compile_source(NEW_SOURCE + _block("courier.refused", body), WORLD)
    assert said in str(refused.value)


def test_a_filter_named_after_the_field_it_tests_is_no_second_meaning() -> None:
    text = FACTS + "filter order.rush where rush = true\n"
    asked = _block("courier.n", "select count(*)\nfrom order\nwhere rush\ngroup by courier")
    assert compile_source(text + asked, WORLD).figure("courier.n") is not None


def test_a_word_that_is_a_filter_and_a_field_is_not_guessed_at() -> None:
    text = FACTS + "filter order.rush where status == \"rush\"\n"
    with pytest.raises(CheckError, match="both a filter and a field"):
        compile_source(
            text + _block("courier.n", "select count(*)\nfrom order\nwhere rush\ngroup by courier"),
            WORLD,
        )


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ("SELECT count(*)\nfrom order\ngroup by courier", "in lowercase"),
        ("select count(*) from order\ngroup by courier", "Start a new line before `from`"),
        ("select count(*)\nfrom order group by courier", "Start a new line before `group`"),
        ("select count(*)\nfrom order\nwhere rush = true AND weight = 1\ngroup by courier", "in lowercase"),
        ("select count(*)\nfrom order join depot\ngroup by courier", "no `join`"),
        ("select count(*)\nfrom order\nleft join depot\ngroup by courier", "no `join`"),
        ("select count(*)\nfrom order\ngroup by courier\nhaving weight = 1", "no `having`"),
        ("select count(*)\nfrom order\ngroup by courier\norder by weight", "A projection sorts"),
        ("select count(*)\nfrom order\ngroup by courier\nlimit 3", "no `limit`"),
        ("select count(*)\nfrom (select courier)\ngroup by courier", "no subqueries"),
    ],
)
def test_sql_that_is_not_here_is_answered_with_what_to_write(body: str, said: str) -> None:
    with pytest.raises(DefinitionError, match=re.escape(said)):
        compile_source(FACTS + _block("courier.n", body), WORLD)


def test_a_bare_query_is_told_it_needs_a_name() -> None:
    with pytest.raises(DefinitionError, match="has a name"):
        compile_source(FACTS + "select count(*)\nfrom order\n", WORLD)


async def test_an_answer_is_explained_in_the_authors_words() -> None:
    """What `where` and `group by` are filed under is the engine's business."""
    r = random.Random(5)
    facts, store = MemoryFactStore(), MemoryEngineStore()
    for n in range(300):
        kind, key, body = _edit(r)
        if body is not None:
            # Orders enough that every figure has something to explain.
            facts.put("t", kind, f"{key}-{n}" if kind == "order" else key, body)
    engine = Uratori(schema=WORLD, library=NEW, store=store, facts=facts)
    await engine.execute("t", full=True, at_ms=NOW)
    told = set()
    for (_, name, _, subject), _held in list(store._values.items()):
        plan = NEW.figure(name)
        assert plan is not None
        for said in (
            await explain(store, facts, NEW, WORLD, "t", plan, subject),
            await engine.working("t", name, subject),
        ):
            assert said is not None
            text = repr(said)
            assert not re.search(r"\.by\(|\.where\(|order\.\(|rows = |over rows|set='", text), (
                name, re.findall(r".{40}(?:\.by\(|\.where\(|order\.\(|over rows|rows =|set=').{60}", text)[:3],
            )
        told.add(name)
    assert told == {f"courier.{h.split()[0]}" for h, _, _ in PAIRS}


def _condition(r: random.Random, deep: int = 0) -> tuple[str, Any]:
    """A condition as written, and the same one as plain Python."""
    pick = r.random()
    if deep < 3 and pick < 0.5:
        a, left = _condition(r, deep + 1)
        if pick < 0.12:
            return f"not ({a})", lambda o: not left(o)
        b, right = _condition(r, deep + 1)
        if pick < 0.31:
            return f"({a} and {b})", lambda o: left(o) and right(o)
        return f"({a} or {b})", lambda o: left(o) or right(o)
    kind = r.randrange(5)
    if kind == 0:
        op, n = r.choice([">", ">=", "<", "<="]), r.choice([-2, 0, 2, 2.5, 5])
        test = {">": lambda w: w > n, ">=": lambda w: w >= n, "<": lambda w: w < n, "<=": lambda w: w <= n}[op]
        return f"weight {op} {n}", lambda o: o.get("weight") is not None and test(o["weight"])
    if kind == 1:
        n = r.choice([-2, 0, 2, 5])
        return (
            (f"weight = {n}", lambda o: o.get("weight") == n)
            if r.random() < 0.5
            else (f"weight != {n}", lambda o: o.get("weight") != n)
        )
    if kind == 2:
        words = r.sample(["open", "done", "lost"], 2)
        return f'status in ("{words[0]}", "{words[1]}")', lambda o: o.get("status") in words
    if kind == 3:
        return "status is set", lambda o: o.get("status") is not None
    return "rush", lambda o: o.get("rush") is True


@pytest.mark.parametrize("seed", range(20))
async def test_a_condition_keeps_exactly_the_records_it_says(seed: int) -> None:
    """Held to plain Python, through edits, and every number said to have moved."""
    r = random.Random(seed)
    asked = [_condition(r) for _ in range(8)]
    library = compile_source(
        FACTS.replace("filter order.rush", "filter order.rushing")
        + "".join(
            _block(f"courier.f{n}", f"select count(*)\nfrom order\nwhere {said}\ngroup by courier")
            for n, (said, _) in enumerate(asked)
        ),
        WORLD,
    )
    facts, store = MemoryFactStore(), MemoryEngineStore()
    held: dict[str, dict[str, Any]] = {}
    for c in ("c0", "c1"):
        facts.put("t", "courier", c, {"name": c})
    engine = Uratori(schema=WORLD, library=library, store=store, facts=facts)
    await engine.execute("t", full=True, at_ms=NOW)
    for _ in range(25):
        key = f"o{r.randrange(6)}"
        written, gone = {"order": [key]}, {}
        if r.random() < 0.15:
            held.pop(key, None)
            facts.drop("t", "order", key)
            written, gone = {}, {"order": [key]}
        else:
            held[key] = {
                "ref": key,
                "courier": r.choice(["c0", "c1"]),
                "status": r.choice(["open", "done", "lost", None]),
                "rush": r.choice([True, False, None]),
                "weight": r.choice([None, -2, -0.5, 0, 2, 2.5, 5]),
            }
            facts.put("t", "order", key, held[key])
        await engine.execute("t", written=written, deleted=gone, at_ms=NOW)
        got = {(k[1], k[3]): v.value for k, v in store._values.items()}
        for n, (said, test) in enumerate(asked):
            for c in ("c0", "c1"):
                mine = [o for o in held.values() if o["courier"] == c]
                assert got[f"courier.f{n}", c] == sum(bool(test(o)) for o in mine), said


READINGS = [
    (
        "days(range)",
        "depends:\n d = courier.daily in range\nrequires:\n at least 2 values in d\n"
        "calculate:\n sum(d)\n series(d)",
        "select sum, series\nfrom courier.daily\nrequires at least 2 values",
    ),
    (
        "waiting()",
        "depends:\n w = order.waits over (order.of:{courier} & order.open - order.rushed)\n"
        "calculate:\n count(w)\n worst(w)\n percentile 90 of w",
        "select count(*), worst(now - placed), percentile 90(now - placed)\nfrom order\n"
        "where open and not rush\ngroup by courier",
    ),
]


def _reading(header: str, body: str) -> str:
    return _block(f"courier.{header}", body).replace("figure ", "reading ")


def test_a_reading_said_both_ways_reads_the_same() -> None:
    for header, old, new in READINGS:
        name = f"courier.{header.split('(')[0]}"
        heads = FACTS + HEADS + "measure order.waits = now - placed\n"
        daily = _block("courier.daily", "select count(*)\nfrom order\ngroup by courier, day(placed)")
        before = compile_source(heads + daily + _reading(header, old), WORLD).reading(name)
        after = compile_source(FACTS + daily + _reading(header, new), WORLD).reading(name)
        assert before is not None and after is not None
        assert [(s.fn, s.rank) for s in before.calculate] == [(s.fn, s.rank) for s in after.calculate]
        assert [r.count for r in before.requires] == [r.count for r in after.requires]
        assert (before.mode, before.unit, before.source) == (after.mode, after.unit, after.source)
        assert (before.live_set is None) == (after.live_set is None)


@pytest.mark.parametrize(
    ("header", "body", "said"),
    [
        ("r(range)", "select mean(now - placed)\nfrom courier.daily", "`mean` alone"),
        ("r(range)", "select sum\nfrom courier.daily\nwhere rush", "already chosen its records"),
        ("r(range)", "from courier.daily", "no `select`"),
        ("r(range)", "select sum", "no `from`"),
        ("r()", "select sum\nfrom courier.daily", "(range)"),
        ("r()", "select worst\nfrom order\ngroup by courier", "what the worst is of"),
        ("r()", "select worst(placed)\nfrom order\ngroup by courier", "worst(now - placed)"),
        ("r()", "select count(*)\nfrom order\ngroup by courier", "write a figure"),
        ("r()", "select worst(now - placed)\nfrom order", "needs a `group by`"),
        ("r()", "select best\nfrom order", "not a statistic"),
        ("r(range)", "select sum\nfrom courier.daily\ncalculate:\n sum(d)", "two ways at once"),
        ("r(range)", "select sum\nfrom courier.daily\nlimit 3", "no `limit`"),
    ],
)
def test_a_reading_refused_says_what_to_write(header: str, body: str, said: str) -> None:
    with pytest.raises(DefinitionError, match=re.escape(said)):
        compile_source(NEW_SOURCE + _reading(header, body), WORLD)


PAGE = """
# Orders.
projection order.page:
    {clauses}

    field:
        ref = ref as text
        weight = weight as number
"""


@pytest.mark.parametrize(
    ("clauses", "said"),
    [
        ("from depot", "has a row for each order"),
        ("where open", "no `from`"),
        ("from order\n    where stale", "clock"),
        ("from order\n    where placed younger than 3 days", "clock"),
        ("from order\n    order by weight desc", "`descending`"),
        ("from order\n    order by weight, ref", "by one value"),
        ("from order\n    group by courier", "expected"),
    ],
)
def test_a_projection_refused_says_what_to_write(clauses: str, said: str) -> None:
    with pytest.raises(DefinitionError, match=re.escape(said)):
        compile_source(FACTS + PAGE.format(clauses=clauses), WORLD)


@pytest.mark.parametrize("seed", range(20))
async def test_a_projection_shows_exactly_the_rows_it_says(seed: int) -> None:
    r = random.Random(1000 + seed)
    asked = [_condition(r) for _ in range(8)]
    asked.append((f"not ({asked[0][0]})", lambda o: not asked[0][1](o)))
    library = compile_source(
        FACTS.replace("filter order.rush", "filter order.rushing")
        + "".join(
            PAGE.replace("order.page", f"order.p{n}").format(
                clauses=f"from order\n    where {said}\n    order by ref descending"
            )
            for n, (said, _) in enumerate(asked)
        ),
        WORLD,
    )
    facts, store = MemoryFactStore(), MemoryEngineStore()
    held: dict[str, dict[str, Any]] = {}
    engine = Uratori(schema=WORLD, library=library, store=store, facts=facts)
    await engine.execute("t", full=True, at_ms=NOW)
    for _ in range(20):
        key = f"o{r.randrange(7)}"
        written, gone = {"order": [key]}, {}
        if r.random() < 0.15:
            held.pop(key, None)
            facts.drop("t", "order", key)
            written, gone = {}, {"order": [key]}
        else:
            held[key] = {
                "ref": key,
                "status": r.choice(["open", "done", "lost", None]),
                "rush": r.choice([True, False, None]),
                "weight": r.choice([None, -2, -0.5, 0, 2, 2.5, 5]),
            }
            facts.put("t", "order", key, held[key])
        await engine.execute("t", written=written, deleted=gone, at_ms=NOW)
        for n, (said, test) in enumerate(asked):
            plan = library.projection(f"order.p{n}")
            assert plan is not None
            rows, _, _ = await project_rows(store, facts, library, "t", plan, NOW)
            assert {row.id for row in rows} == {k for k, o in held.items() if test(o)}, said
