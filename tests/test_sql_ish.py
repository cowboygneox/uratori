"""`select / from / where / group by`, held to what it says.

Every query below has its answer written beside it in plain Python, and the two
are compared after every random edit. Then what is refused, and whether the
refusal says what to write instead.
"""

from __future__ import annotations

import random
import re
from datetime import datetime
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from uratori import CheckError, MemoryEngineStore, MemoryFactStore, Schema, Uratori, compile_source
from uratori.engine.explain import explain
from uratori.engine.serve import project_rows
from uratori.lang.ast import BucketAll, BucketScope, SetIndex, SetOp
from uratori.lang.check import _own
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

QUERIES: dict[str, str] = {
    "count":
        "select count(*)\nfrom order\ngroup by courier",
    "where":
        "select count(*)\nfrom order\nwhere open and rush\ngroup by courier",
    "either":
        'select count(*)\nfrom order\nwhere status in ("done", "lost") or stale\ngroup by courier',
    "neither":
        'select count(*)\nfrom order\nwhere not (status = "done" or rush = true)\ngroup by courier',
    "negated_side":
        "select count(*)\nfrom order\nwhere rush or not open\ngroup by courier",
    "nested":
        "select count(*)\nfrom order\nwhere open and (rush or weight is set and not stale)\ngroup by courier",
    "through":
        "select count(*)\nfrom order\ngroup by handle through courier.handles.login",
    "total":
        "unit count\nselect sum(weight)\nfrom order\ngroup by courier",
    "spare":
        "unit count\nselect courier.limit - count(*) * 2\nfrom order\ngroup by courier",
    "last":
        "select latest(placed)\nfrom order\ngroup by courier",
    "gaps":
        "select list(due - placed)\nfrom order\ngroup by courier",
    "ladder":
        'select\n when count(*) > courier.limit then "over"\n otherwise "ok"\nfrom order\ngroup by courier',
    "typical":
        "unit count\nselect median(weight)\nfrom order\ngroup by courier, month(placed)",
    "in_force":
        "unit count\nselect latest(weight) carried forward\nfrom order\ngroup by courier, month(placed)",
    "daily":
        "select count(*)\nfrom order\ngroup by courier, day(placed) in courier.timezone",
    "slots":
        "select count(*)\nfrom order\ngroup by courier, 15 minutes(placed)",
    "weeks_left":
        'select count(*)\nfrom order\ngroup by courier, week(placed until due) excluding weeks gone in "Asia/Tokyo"',
    "mondays":
        "select count(*)\nfrom order\ngroup by courier, first monday of month(placed)",
    "there":
        "select count(*)\nfrom order\ngroup by courier, depot as depot",
    "rushed_there":
        "select count(*)\nfrom order\nwhere rush\ngroup by courier, depot as depot",
    "rushed_monthly":
        "select count(*)\nfrom order\nwhere rush\ngroup by courier, month(placed)",
    "monthly":
        "select count(*)\nfrom order\ngroup by courier, month(placed)",
    "rate":
        "unit share\nselect courier.where / courier.count",
    "monthly_rate":
        "unit share\nselect courier.rushed_monthly / courier.monthly",
    "rate_there":
        "unit share\nselect courier.rushed_there / courier.there",
    "all_there":
        "select sum(courier.there)",
    "shared":
        "select spread(courier.total)\nfrom order\ngroup by courier, month(placed)",
}


def _block(header: str, body: str) -> str:
    lines = [f"    {'    ' * (len(line) - len(line.lstrip()))}{line.lstrip()}" for line in body.split("\n")]
    return "\n".join(["", "# Why.", f"figure {header}:", '    display "x"', *lines, ""])


NEW_SOURCE = FACTS + "".join(_block(f"courier.{name}", body) for name, body in QUERIES.items())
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


Order = dict[str, Any]

ELSEWHERE = {"in_force", "weeks_left", "shared"}
"""Carrying, spans and spreading: held to theirs in the files about them."""


def _month(record: Order) -> str | None:
    return None if record["placed"] is None else record["placed"][:7]


def _instant(text: str | None) -> float | None:
    return None if text is None else datetime.fromisoformat(text).timestamp() * 1000


def _expected(
    orders: list[Order], couriers: dict[str, Any], depots: dict[str, Any], now: float
) -> dict[tuple[str, str], Any]:
    """What each query says, worked out the long way round."""

    def is_open(o: Order) -> bool:
        return bool(o["status"] != "done")

    def stale(o: Order) -> bool:
        placed = _instant(o["placed"])
        midnight = now - now % 86_400_000
        return placed is not None and midnight - placed >= 20 * 86_400_000

    out: dict[tuple[str, str], Any] = {}
    for c, body in couriers.items():
        mine = [o for o in orders if o["courier"] == c]
        weights = [o["weight"] for o in mine if o["weight"] is not None]
        placed = [at for o in mine if (at := _instant(o["placed"])) is not None]
        gaps = [
            (due - at) / 1000
            for o in sorted(mine, key=lambda o: str(o["ref"]))
            if (at := _instant(o["placed"])) is not None
            and (due := _instant(o["due"])) is not None
        ]
        rushed = [o for o in mine if o["rush"] is True]
        handles = {h["login"] for h in body["handles"]}
        wanted = [o for o in mine if is_open(o) and o["rush"] is True]
        limit = body["limit"]
        out |= {
            ("count", c): len(mine),
            ("where", c): len(wanted),
            ("either", c): sum(o["status"] in ("done", "lost") or stale(o) for o in mine),
            ("neither", c): sum(not (o["status"] == "done" or o["rush"] is True) for o in mine),
            ("negated_side", c): sum(o["rush"] is True or not is_open(o) for o in mine),
            ("nested", c): sum(
                # `is set` takes a nought for nobody having said.
                is_open(o) and (o["rush"] is True or bool(o["weight"] and not stale(o)))
                for o in mine
            ),
            ("through", c): sum(o["handle"] in handles for o in orders),
            ("total", c): sum(weights),
            ("spare", c): None if limit is None else limit - len(mine) * 2,
            ("last", c): max(placed, default=None),
            ("gaps", c): gaps,
            ("ladder", c): None if limit is None else "over" if len(mine) > limit else "ok",
            ("rate", c): len(wanted) / len(mine) if mine else None,
        }
        for month in {m for o in mine if (m := _month(o)) is not None}:
            then = [o for o in mine if _month(o) == month]
            quick = [o for o in rushed if _month(o) == month]
            row = f"{c}@{month}"
            out["monthly", row] = len(then)
            if quick:
                out["rushed_monthly", row] = len(quick)
                out["monthly_rate", row] = len(quick) / len(then)
            weighed = [o["weight"] for o in then if o["weight"] is not None]
            out["typical", row] = median(weighed) if weighed else None
        for d in {o["depot"] for o in mine if o["depot"] in depots}:
            row, there = f"{c}@{d}", [o for o in mine if o["depot"] == d]
            quick = [o for o in there if o["rush"] is True]
            out["there", row], out["rushed_there", row] = len(there), len(quick)
            out["rate_there", row] = len(quick) / len(there)
        out["all_there", c] = sum(o["depot"] in depots for o in mine)
        for day in {str(o["placed"])[:10] for o in mine if o["placed"] is not None}:
            on = datetime.fromisoformat(day)
            if on.weekday() == 0 and on.day <= 7:
                out["mondays", f"{c}@{day}"] = sum(str(o["placed"])[:10] == day for o in mine)
        for zone, name, width in ((body["timezone"], "daily", 10), ("UTC", "slots", 16)):
            for o in mine:
                if o["placed"] is not None:
                    at = datetime.fromisoformat(o["placed"]).astimezone(ZoneInfo(zone))
                    at = at.replace(minute=at.minute // 15 * 15)
                    key = (name, f"{c}@{at.strftime('%Y-%m-%dT%H:%M')[:width]}")
                    out[key] = out.get(key, 0) + 1
    return out


@pytest.mark.parametrize("seed", range(12))
async def test_a_query_answers_what_it_says_through_every_edit(seed: int) -> None:
    r = random.Random(seed)
    facts, store = MemoryFactStore(), MemoryEngineStore()
    engine = Uratori(schema=WORLD, library=NEW, store=store, facts=facts)
    held: dict[str, dict[str, dict[str, Any]]] = {"order": {}, "courier": {}, "depot": {}}
    await engine.execute("t", full=True, at_ms=NOW)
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
                held[kind].pop(key, None)
                gone[kind].append(key)
            else:
                facts.put("t", kind, key, body)
                held[kind][key] = body
                written[kind].append(key)
        now += r.choice([0, 0, 1, 9]) * 86_400_000
        await engine.execute("t", written=written, deleted=gone, at_ms=now)
        stored = {(k[1].split(".")[1], k[3]): v.value for k, v in store._values.items()}
        right = _expected(list(held["order"].values()), held["courier"], held["depot"], now)
        # A row that says nothing or counts nothing, and no row, are one answer
        # here: `_expected` lists only what has a record in it.
        differ = {
            key: (stored.get(key), right.get(key))
            for key in stored.keys() | right.keys()
            if key[0] not in ELSEWHERE and (stored.get(key) or None) != (right.get(key) or None)
        }
        assert not differ, "(stored, what the query says)"
        again = await engine.execute("t", full=True, at_ms=now)
        assert not again.changes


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
        ("select count(*)\nfrom order\ngroup by courier, month(placed) as depot", "a time is not a record"),
        ("select count(*)\nfrom order\ngroup by courier, depot as depot, status", "3 things"),
        ("select count(*)\nfrom order\nwhere nonsense\ngroup by courier", "open, stale"),
        ("select count(*)\nfrom order\nwhere weight\ngroup by courier", "weight is set"),
        ("select median(weight)\nfrom order\ngroup by courier", "unit count"),
        ("select count(*)", "no `from`"),
        ("select courier.count\nwhere rush", "no `from`"),
        ("unit count\nselect courier.monthly - courier.count", "not grouped alike"),
        ("from order\ngroup by courier", "no `select`"),
        ("select count(*)\nfrom order\ngroup by courier\ncalculate:\n 1", "`calculate:` is now `select`"),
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


def test_a_figure_that_is_not_there_is_not_called_a_field() -> None:
    """"Leave out `order.`" would send somebody looking for a field that does
    not exist either: what they named is a figure, misspelt or declared later."""
    with pytest.raises(DefinitionError, match="neither a figure declared before this one nor"):
        compile_source(
            FACTS
            + "# n\nfigure courier.n:\n    display \"n\"\n"
            + "    select sum(order.effrot)\n    from order\n    group by courier\n",
            WORLD,
        )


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
    assert told == {f"courier.{name}" for name in QUERIES}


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


def _reading(header: str, body: str) -> str:
    return _block(f"courier.{header}", body).replace("figure ", "reading ")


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
        ("r(range)", "select sum\nfrom courier.daily\ncalculate:\n sum(d)", "`calculate:` is now `select`"),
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
        ("from order\n    where stale", "keeps rows by age"),
        ("from order\n    where placed younger than 3 days", "keeps rows by age"),
        ("from order\n    order by weight desc", "`descending`"),
        ("from order\n    order by weight, ref", "by one value"),
        ("from order\n    group by courier", "in the figure that needs it"),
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


@pytest.mark.parametrize(
    "body",
    [
        "select sum(order.weight)\nfrom order\ngroup by courier",
        "select count(*)\nfrom order\ngroup by order.courier",
        "select count(*)\nfrom order\ngroup by courier, month(order.placed)",
        "select count(*)\nfrom order\nwhere order.weight > 2\ngroup by courier",
        "select list(due - order.placed)\nfrom order\ngroup by courier",
    ],
)
def test_a_field_is_written_without_the_kind_it_is_read_from(body: str) -> None:
    """Accepted, it would be a field called `order` inside the record: nothing
    has one, and the figure would read nought for everybody."""
    with pytest.raises(DefinitionError, match=re.escape("Leave out `order.`")):
        compile_source(NEW_SOURCE + _block("courier.n", "unit count\n" + body), WORLD)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("group by courier", "group by courier, month(placed)"),
        ("group by courier, day(placed)", "group by courier, month(placed)"),
        ("group by courier, depot as depot", "group by courier, month(placed)"),
        ('group by courier, day(placed) in "Asia/Tokyo"', "group by courier, week(placed)"),
    ],
)
def test_figures_grouped_unalike_are_never_put_in_one_sum(one: str, other: str) -> None:
    """There is no row the two share, and taking one from each side would be
    whichever sorted first."""
    halves = "".join(
        _block(f"courier.{name}", f"select count(*)\nfrom order\n{by}")
        for name, by in (("one", one), ("other", other))
    )
    for sum_ in ("courier.one / courier.other", "courier.other / courier.one"):
        with pytest.raises(DefinitionError) as refused:
            compile_source(
                FACTS + halves + _block("courier.n", f"unit share\nselect {sum_}"), WORLD
            )
        assert re.search(r"kept by|not grouped alike|split by", str(refused.value)), refused.value


@pytest.mark.parametrize("by", ["courier", "courier, day(placed)", "courier, depot as depot"])
def test_a_figure_over_records_reads_only_figures_grouped_its_own_way(by: str) -> None:
    body = f"unit count\nselect count(*) - courier.monthly\nfrom order\ngroup by {by}"
    with pytest.raises(DefinitionError, match=r"Group both the same way|No day is also a month"):
        compile_source(NEW_SOURCE + _block("courier.n", body), WORLD)


def test_a_set_that_could_hold_somebody_elses_records_is_not_a_figures() -> None:
    """Nothing written today can make one. What an edit costs, and whether it
    reaches everybody it should, both rest on that staying so."""
    mine = SetIndex("order.by(courier)", BucketScope("courier"))
    everybodys = SetIndex("order.open", BucketAll())
    assert _own(mine)
    assert _own(SetOp("intersect", mine, everybodys))
    assert _own(SetOp("difference", mine, everybodys))
    assert not _own(everybodys)
    assert not _own(SetOp("union", mine, everybodys))
    assert not _own(SetOp("difference", everybodys, mine))
