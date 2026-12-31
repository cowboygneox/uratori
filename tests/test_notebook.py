"""The notebook: a figure nobody has saved, run and shown step by step.

What has to be true for a person to trust it:

- **It is the real engine's answer**, so running a taught figure unchanged
  gives exactly what the board stores.
- **It changes nothing.** Not a definition, not a value, not the run log.
- **Every record is accounted for.** Each step says what it kept and what it
  left out, and the last count is the answer.
- **A fault points at the line the reader wrote**, never at a line of the
  source assembled around it.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from uratori import compile_source
from uratori.engine.explain import apart
from uratori.engine.tabulate import Answered, Table, tabulate
from uratori.lang.draft import DraftError, assemble, extract, merged
from uratori.schema import Schema
from uratori.server import notebook

from .test_ui import serve

TAUGHT = """
# A courier.
fact shop_courier:
    name name
    name as text
    max_orders as number

# An order.
fact shop_order:
    name ref
    ref as text
    courier_id as text
    status as text
    seconds as number

group shop_order.carried_by from courier_id

# Not handed over yet.
filter shop_order.open where status != "delivered"

# Orders in hand.
figure shop_courier.carrying:
    display "{value} in hand"

    depends:
        mine = shop_order.carried_by:{shop_courier} & shop_order.open

    calculate:
        count(mine)

# Room left.
figure shop_courier.room:
    display "room for {value}"
    unit count

    calculate:
        shop_courier.max_orders - shop_courier.carrying

    band:
        when value <= 0 then "full"
        otherwise "has room"
"""

FACTS: dict[str, dict[str, dict[str, Any]]] = {
    "shop_courier": {
        "c1": {"name": "Aki", "max_orders": 4},
        "c2": {"name": "Bo", "max_orders": 1},
    },
    "shop_order": {
        "o1": {"ref": "A-1", "courier_id": "c1", "status": "riding", "seconds": 600},
        "o2": {"ref": "A-2", "courier_id": "c1", "status": "delivered", "seconds": 300},
        "o3": {"ref": "A-3", "courier_id": "c1", "seconds": 60},
        "o4": {"ref": "A-4", "courier_id": "c2", "status": "riding"},
        "o5": {"ref": "A-5", "status": "riding", "seconds": 10},
    },
}

LOAD = """
# Seconds of work in hand.
figure shop_courier.load:
    display "{value}"
    unit count

    depends:
        mine = shop_order.carried_by:{shop_courier} & shop_order.open

    calculate:
        sum(shop_order.seconds over mine)
"""


async def _taught(http: httpx.AsyncClient) -> None:
    assert (await http.put("/schema", json={})).status_code == 200
    put = await http.put("/definitions", json={"source": TAUGHT})
    assert put.status_code == 200, put.text
    pushed = await http.post("/tenants/t1/facts", json={"writes": FACTS})
    assert pushed.status_code == 200, pushed.text


async def _run(http: httpx.AsyncClient, draft: str, previous: str | None = None) -> dict[str, Any]:
    answer = await http.post(
        "/ui/api/tenants/t1/notebook", json={"draft": draft, "previous": previous}
    )
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


async def _answers(http: httpx.AsyncClient, run: str, figure: str, **query: str) -> dict[str, Any]:
    answer = await http.get(
        f"/ui/api/notebook/runs/{run}/answers", params={"of": figure, **query}
    )
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


async def _steps(http: httpx.AsyncClient, run: str, figure: str, subject: str, **query: str) -> dict[str, Any]:
    answer = await http.get(
        f"/ui/api/notebook/runs/{run}/steps", params={"of": figure, "subject": subject, **query}
    )
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


# ------------------------------------------------------------ the draft --


def test_a_redefined_filter_reaches_a_taught_figure_and_order_is_kept() -> None:
    """`room` is taught after `carrying`; drafting `carrying` must not leave
    it declared after the figure that reads it."""
    draft = extract(TAUGHT, ["shop_courier.room"]) + extract(TAUGHT, ["shop_courier.carrying"])
    assembled = assemble(TAUGHT, draft)
    library = compile_source(assembled.source, Schema(kinds=frozenset()))
    assert {f.name for f in library.figures} == {"shop_courier.room", "shop_courier.carrying"}
    assert assembled.asked == ("shop_courier.room", "shop_courier.carrying")


def test_every_line_of_an_assembled_draft_finds_its_way_home() -> None:
    assembled = assemble(TAUGHT, LOAD)
    lines = assembled.source.split("\n")
    drafted = LOAD.split("\n")
    for at, origin in enumerate(assembled.origins, 1):
        if origin is not None:
            source = drafted if origin.drafted else TAUGHT.split("\n")
            assert lines[at - 1] == source[origin.line - 1]


def test_merging_replaces_in_place_and_appends_what_is_new() -> None:
    assert merged(TAUGHT, extract(TAUGHT, ["shop_order.open"])).strip() == TAUGHT.strip()
    changed = merged(TAUGHT, 'filter shop_order.open where status == "riding"\n' + LOAD)
    assert 'status != "delivered"' not in changed
    assert changed.index("filter shop_order.open") < changed.index("shop_courier.carrying:")
    assert changed.index("shop_courier.room:") < changed.index("shop_courier.load:")
    compile_source(changed, Schema(kinds=frozenset()))


def test_a_draft_may_not_redefine_the_facts() -> None:
    with pytest.raises(DraftError, match="Editor"):
        assemble(TAUGHT, "# Mine.\nfact shop_courier:\n    name as text\n")


# -------------------------------------------------------------- running --


async def test_a_taught_figure_run_unchanged_gives_the_boards_own_answers(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        ran = await _run(http, extract(TAUGHT, ["shop_courier.carrying"]))
        assert ran["ok"] and [t["id"] for t in ran["targets"]] == ["shop_courier.carrying"]
        page = await _answers(http, ran["run"], "shop_courier.carrying")
        assert [(a["name"], a["cells"], a["live"]) for a in page["answers"]] == [
            ("Aki", ["2"], ["2"]),
            ("Bo", ["1"], ["1"]),
        ]
        assert page["compared"]
        assert page["differing"] == 0


async def test_a_run_saves_nothing(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        before = (
            (await http.get("/definitions")).json(),
            (await http.get("/tenants/t1/results")).json(),
            (await http.get("/ui/api/tenants/t1/activity")).json(),
        )
        assert (await _run(http, 'filter shop_order.open where status == "riding"\n' + LOAD))["ok"]
        after = (
            (await http.get("/definitions")).json(),
            (await http.get("/tenants/t1/results")).json(),
            (await http.get("/ui/api/tenants/t1/activity")).json(),
        )

        def untimed(value: Any) -> Any:
            if isinstance(value, dict):
                return {k: untimed(v) for k, v in value.items() if k not in ("at", "as_of")}
            return [untimed(v) for v in value] if isinstance(value, list) else value

        assert untimed(list(after)) == untimed(list(before))


async def test_changing_a_filter_says_what_moved_and_what_differs(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        figure = extract(TAUGHT, ["shop_courier.carrying"])
        first = await _run(http, figure)
        second = await _run(
            http, 'filter shop_order.open where status == "riding"\n' + figure, first["run"]
        )
        page = await _answers(http, second["run"], "shop_courier.carrying", only="moved")
        assert (page["moved"], page["differing"]) == (1, 1)
        assert page["answers"] == [
            {
                "subject": "c1", "name": "Aki", "cells": ["1"], "level": None,
                "live": ["2"], "differs": True, "was": ["2"],
                "live_level": None, "was_level": None,
            }
        ]


async def test_the_steps_account_for_every_record(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        ran = await _run(http, LOAD)
        found = await _steps(http, ran["run"], "shop_courier.load", "c1")
        [section] = found["sections"]
        choose, keep, read = section["steps"]

        assert (choose["before"], choose["after"]) == (5, 3)
        assert [r["key"] for r in choose["left_out"]["rows"]] == ["o5"], (
            "an order with no courier counts for nobody, and nobody's total "
            "shows it missing -- so the step has to"
        )
        assert choose["rule"] == "courier_id = Aki" and choose["unfiled"]

        assert (keep["before"], keep["after"]) == (3, 2)
        assert [(r["key"], r["cells"]) for r in keep["left_out"]["rows"]] == [
            ("o2", ["delivered"])
        ]
        assert "with no status kept" in keep["warnings"][0]
        assert keep["line"] == LOAD.split("\n").index(
            "        mine = shop_order.carried_by:{shop_courier} & shop_order.open"
        ) + 1

        assert [(r["value"], r["running"]) for r in read["kept"]["rows"]] == [
            ("600", "600"),
            ("60", "660"),
        ]
        assert read["result"] == found["result"] == "660"


async def test_a_figure_on_figures_is_explained_from_the_facts_up(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        ran = await _run(http, extract(TAUGHT, ["shop_courier.room"]))
        found = await _steps(http, ran["run"], "shop_courier.room", "c1")
        assert [s["figure"] for s in found["sections"]] == [
            "shop_courier.carrying",
            "shop_courier.room",
        ]
        work, band = found["sections"][-1]["steps"][-2:]
        assert (work["worked"], work["result"]) == ("4 - 2", "2")
        assert [c["verdict"] for c in band["checks"]] == ["failed", "matched"]
        assert found["level"] == "has room"
        assert found["sections"][0]["steps"][0]["line"] is None, (
            "a step the library wrote has no line in the draft to point at"
        )


async def test_a_missing_number_is_said_not_counted_as_nought(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        ran = await _run(http, LOAD)
        read = (await _steps(http, ran["run"], "shop_courier.load", "c2"))["sections"][0]["steps"][-1]
        assert read["kept"]["rows"][0]["value"] is None
        assert "with no seconds" in read["warnings"][0]


async def test_a_figure_read_twice_is_filed_once(pg_dsn: str) -> None:
    """Two rungs over one figure used to file its value twice, and the
    workings of such a figure -- on this page and on the figure's own --
    refused the answer the board was already showing."""
    word = """
# How loaded.
figure shop_courier.word:
    display "{value}"

    calculate:
        when shop_courier.carrying >= 9 then "swamped"
        when shop_courier.carrying >= 2 then "busy"
        otherwise "free"
"""
    async with serve(pg_dsn) as http:
        await _taught(http)
        ran = await _run(http, word)
        found = await _steps(http, ran["run"], "shop_courier.word", "c1")
        assert found["result"] == "busy"
        steps = found["sections"][-1]["steps"]
        assert [s["kind"] for s in steps] == ["figures", "work"]
        assert [c["verdict"] for c in steps[-1]["checks"]] == ["failed", "matched", "not-reached"]

        assert (await http.put("/definitions", json={"source": TAUGHT + word})).status_code == 200
        assert (await http.post("/tenants/t1/runs", json={})).status_code == 200
        page = await http.get(
            "/ui/api/tenants/t1/working/shop_courier.word", params={"subject": "c1"}
        )
        assert page.status_code == 200 and page.json()["stored"] == "busy"


async def test_each_count_follows_the_records_it_counts(pg_dsn: str) -> None:
    share = """
# Share in hand.
figure shop_courier.share:
    display "{value}"
    unit share

    depends:
        all = shop_order.carried_by:{shop_courier}
        held = shop_order.carried_by:{shop_courier} & shop_order.open

    calculate:
        count(held) / count(all)
"""
    async with serve(pg_dsn) as http:
        await _taught(http)
        ran = await _run(http, share)
        found = await _steps(http, ran["run"], "shop_courier.share", "c1")
        assert [(s["set"], s["kind"]) for s in found["sections"][0]["steps"]] == [
            ("held", "choose"), ("held", "keep"), ("held", "read"),
            ("all", "choose"), ("all", "read"),
            (None, "work"),
        ]
        assert found["sections"][0]["steps"][-1]["worked"] == "2 / 3"


# ------------------------------------------------------- every other kind --

SERVED = """
# Orders handed over, by day.
group shop_order.by_day from (courier_id, done_at by day)

# Orders by month.
group shop_order.by_month from (courier_id, done_at by month)

measure shop_order.wait = done_at - placed_at

# Deliveries a day.
figure shop_courier.done_by_day bucketed:
    display "{value}"

    depends:
        mine = shop_order.by_day:{shop_courier}

    calculate:
        count(mine)

# Deliveries over a window.
reading shop_courier.pace(range):
    display "{value}"
    band on sum:
        when value >= 3 then "good"
        otherwise "warn"

    depends:
        days = shop_courier.done_by_day in range

    calculate:
        sum(days)
        series(days)

# How long each took.
figure shop_courier.waits_by_day bucketed:
    display "{value}"

    depends:
        mine = shop_order.by_day:{shop_courier}

    calculate:
        list(shop_order.wait over mine)

# The usual wait.
reading shop_courier.usual(range):
    display "{value}"

    depends:
        waits = shop_courier.waits_by_day in range

    calculate:
        mean(waits)
        median(waits)
        worst(waits)
        percentile 90 of waits

# Every order.
projection shop_order.page:
    from shop_order.open
    sort by late descending
    limit 2

    field:
        ref = ref as text
        seconds = seconds as number

    value:
        late in count = seconds - 60
        size =
            when seconds > 100 then "big"
            otherwise "small"

    omit when seconds == 10

    flag slow when late > 100:
        label "Slow"
        detail "{ref} is {late} late."
        severity info

# All of them.
summarise shop_order.all over shop_order.page:
    count orders
    count big where size == "big"

    value:
        share in share = big / orders

# One courier's month.
projection shop_order.month scoped by shop_order.by_month:
    field:
        ref = ref as text

# The tile.
bundle shop_courier.tile:
    pace = reading shop_courier.pace over 7, 30
    all = summarise shop_order.all
"""


def _served_facts() -> dict[str, dict[str, dict[str, Any]]]:
    def ago(days: int, seconds: int = 0) -> str:
        at = datetime.now(UTC) - timedelta(days=days) + timedelta(seconds=seconds)
        return at.isoformat()

    facts = {kind: {k: dict(v) for k, v in held.items()} for kind, held in FACTS.items()}
    for key, days in (("o1", 0), ("o2", 0), ("o3", 2), ("o4", 10)):
        facts["shop_order"][key] |= {"placed_at": ago(days, -60 * int(key[1])), "done_at": ago(days)}
    return facts


async def _served(http: httpx.AsyncClient) -> str:
    source = TAUGHT.replace(
        "    seconds as number\n",
        "    seconds as number\n    placed_at as moment\n    done_at as moment\n",
    ) + SERVED
    assert (await http.put("/schema", json={})).status_code == 200
    put = await http.put("/definitions", json={"source": source})
    assert put.status_code == 200, put.text
    pushed = await http.post("/tenants/t1/facts", json={"writes": _served_facts()})
    assert pushed.status_code == 200, pushed.text
    return source


async def test_a_reading_shows_its_buckets_its_sums_and_its_band(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        source = await _served(http)
        ran = await _run(http, extract(source, ["shop_courier.pace"]))
        assert [(t["kind"], t["windowed"]) for t in ran["targets"]] == [("reading", True)]
        page = await _answers(http, ran["run"], "shop_courier.pace")
        assert page["columns"] == ["sum", "days held"]
        aki = page["answers"][0]
        assert aki["cells"] == ["3", "2 of 30"] and aki["level"] == "good"
        assert page["compared"] and page["differing"] == 0

        steps = (await _steps(http, ran["run"], "shop_courier.pace", "c1"))["sections"][0]["steps"]
        assert [r["value"] for r in steps[0]["kept"]["rows"]] == ["1", "2"]
        worked = {s["code"]: (s["worked"], s["result"]) for s in steps if s["kind"] == "work"}
        assert worked == {"sum(days)": ("1 + 2", "3")}
        assert (steps[-1]["worked"], steps[-1]["result"]) == ("3 >= 3", "good")

        # The window is a question, so asking another needs no other run.
        narrow = await _answers(http, ran["run"], "shop_courier.pace", window="1-1")
        assert [a["cells"][0] for a in narrow["answers"]] == ["2"]
        bad = await http.get(
            f"/ui/api/notebook/runs/{ran['run']}/answers",
            params={"of": "shop_courier.pace", "window": "soon"},
        )
        assert bad.status_code == 422


async def test_each_statistic_says_how_it_was_taken(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        source = await _served(http)
        ran = await _run(http, extract(source, ["shop_courier.usual"]))
        page = await _answers(http, ran["run"], "shop_courier.usual")
        steps = (await _steps(http, ran["run"], "shop_courier.usual", "c1"))["sections"][0]["steps"]
        assert len(steps[0]["kept"]["rows"]) == 3, "one line per value, not one per day"
        work = [s for s in steps if s["kind"] == "work"]
        assert [s["result"] for s in work] == page["answers"][0]["cells"][:-1]
        assert work[0]["worked"].endswith(" / 3")
        assert [s["worked"] for s in work[1:]] == [
            "number 2 of 3 in order", "largest of 3", "number 3 of 3 in order",
        ]


async def test_a_projections_row_shows_who_is_on_the_page_and_why(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        source = await _served(http)
        ran = await _run(http, extract(source, ["shop_order.page"]))
        page = await _answers(http, ran["run"], "shop_order.page")
        assert page["columns"] == ["ref", "seconds", "late", "size"]
        assert [a["cells"][0] for a in page["answers"]] == ["A-1", "A-3"], "in the page's own order"
        assert "2 of 3" in page["note"]
        assert page["compared"] and page["differing"] == 0

        found = await _steps(http, ran["run"], "shop_order.page", "o1")
        steps = {s["code"]: s for s in found["sections"][0]["steps"]}
        assert (steps["shop_order.open"]["before"], steps["shop_order.open"]["after"]) == (5, 4)
        assert not steps["shop_order.open"]["unfiled"], "a filter turned these away; no group missed them"
        assert steps["omit when seconds == 10"]["after"] == 3
        assert steps["late = seconds - 60"]["worked"] == "600 - 60"
        assert steps["size"]["checks"][0]["verdict"] == "matched"
        assert steps["flag slow when late > 100"]["rule"] == "A-1 is 540 late."
        assert steps["sort by late descending, limit 2"]["result"] == "#1 of 3"


async def test_a_summary_counts_every_row_and_not_the_page(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        source = await _served(http)
        ran = await _run(http, extract(source, ["shop_order.all"]))
        page = await _answers(http, ran["run"], "shop_order.all")
        assert [a["cells"] for a in page["answers"]] == [["3", "1", "33.3%"]]
        found = await _steps(http, ran["run"], "shop_order.all", "all")
        steps = {s["code"]: s for s in found["sections"][0]["steps"]}
        big = steps['count big where size == "big"']
        assert (big["before"], big["after"]) == (3, 1)
        row = big["kept"]["rows"][0]
        assert (row["of"], row["figure"], row["subject"]) == ("projection", "shop_order.page", "o1")
        below = await _steps(http, ran["run"], row["figure"], row["subject"], kind=row["of"])
        assert below["subject"] == "o1"


async def test_a_bundle_runs_as_its_members_at_its_own_windows(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        source = await _served(http)
        ran = await _run(http, extract(source, ["shop_courier.tile"]))
        assert [(t["id"], t["kind"], t["windows"]) for t in ran["targets"]] == [
            ("shop_courier.tile.pace", "reading", ["7", "30"]),
            ("shop_courier.tile.all", "summary", []),
        ]
        page = await _answers(http, ran["run"], "shop_courier.tile.pace")
        assert page["answers"][0]["cells"][-1] == "2 of 7"


async def test_a_scoped_projection_is_one_subjects_bucket(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        source = await _served(http)
        ran = await _run(http, extract(source, ["shop_order.month"]))
        page = await _answers(http, ran["run"], "shop_order.month", scope="c1")
        assert {s["subject"] for s in page["scopes"]} == {"c1", "c2"}
        mine = {a["subject"] for a in page["answers"]}
        assert {"o1", "o2"} <= mine <= {"o1", "o2", "o3"}
        found = await _steps(http, ran["run"], "shop_order.month", "o1", scope="c1")
        assert found["sections"][0]["steps"][1]["code"] == "scoped by shop_order.by_month"


@pytest.mark.parametrize(
    ("name", "kind", "subject", "cell"),
    [
        ("shop_order.carried_by", "group", "c1", "3"),
        ("shop_order.open", "filter", "all", "4"),
        ("shop_order.wait", "measure", "o1", "1.5m"),
    ],
)
async def test_the_parts_of_a_figure_run_alone(
    pg_dsn: str, name: str, kind: str, subject: str, cell: str
) -> None:
    async with serve(pg_dsn) as http:
        source = await _served(http)
        ran = await _run(http, extract(source, [name]))
        assert [t["kind"] for t in ran["targets"]] == [kind]
        page = await _answers(http, ran["run"], name)
        held = {a["subject"]: a["cells"][0] for a in page["answers"]}
        if kind != "measure":
            assert held[subject] == cell
        found = await _steps(http, ran["run"], name, subject)
        assert found["sections"][0]["steps"]
        if kind == "measure":
            assert held[subject] == found["result"]


# ------------------------------------------------- what review turned up --


def test_an_explanation_a_blank_line_away_comes_with_its_figure() -> None:
    apart = TAUGHT.replace("# Room left.\n", "# Room left.\n\n")
    draft = extract(apart, ["shop_courier.room"])
    assert "# Room left." in draft
    compile_source(assemble(apart, draft).source, Schema(kinds=frozenset()))


def test_a_new_part_is_merged_above_the_figure_that_now_reads_it() -> None:
    half = LOAD.replace("shop_courier.load", "shop_courier.half")
    room = extract(TAUGHT, ["shop_courier.room"]).replace(
        "max_orders - shop_courier.carrying", "max_orders - shop_courier.half"
    )
    text = merged(TAUGHT, room + half)
    assert text.index("shop_courier.half:") < text.index("shop_courier.room:")
    compile_source(text, Schema(kinds=frozenset()))


def test_merging_keeps_banners_and_refuses_a_name_written_twice() -> None:
    banner = "# ------------------------------ room --\n"
    held = TAUGHT.replace("# Room left.", banner + "\n# Room left.")
    assert banner in merged(held, extract(held, ["shop_courier.room"]))
    with pytest.raises(DraftError, match="twice"):
        merged(TAUGHT, LOAD + LOAD)


def test_a_figure_that_reads_itself_is_told_so() -> None:
    draft = extract(TAUGHT, ["shop_courier.carrying"]).replace("count(mine)", "shop_courier.room + 1")
    with pytest.raises(DraftError, match=r"reading itself, through shop_courier\.room"):
        assemble(TAUGHT, draft)


async def test_records_and_subtotals_are_in_their_own_unit(pg_dsn: str) -> None:
    share = """
measure shop_order.work = seconds in effort

# Share of the work still open.
figure shop_courier.open_share:
    display "{value}"
    unit share

    depends:
        all = shop_order.carried_by:{shop_courier}
        held = shop_order.carried_by:{shop_courier} & shop_order.open

    calculate:
        sum(shop_order.work over held) / sum(shop_order.work over all)
"""
    async with serve(pg_dsn) as http:
        await _taught(http)
        ran = await _run(http, share)
        found = await _steps(http, ran["run"], "shop_courier.open_share", "c1")
        steps = found["sections"][0]["steps"]
        assert steps[-1]["result"] == "68.8%"
        shown = [r["value"] for s in steps if s["kind"] == "read" for r in s["kept"]["rows"]]
        assert shown and not any("%" in v for v in [*shown, steps[-1]["worked"]])


async def test_a_bracketed_set_keeps_its_brackets_and_shows_its_own_steps(pg_dsn: str) -> None:
    nested = """
filter shop_order.long where seconds == 600
filter shop_order.gone where status == "delivered"

# Open, less the long ones not gone.
figure shop_courier.short:
    display "{value}"

    depends:
        mine = shop_order.carried_by:{shop_courier} - (shop_order.long - shop_order.gone)

    calculate:
        count(mine)
"""
    async with serve(pg_dsn) as http:
        await _taught(http)
        ran = await _run(http, nested)
        steps = (await _steps(http, ran["run"], "shop_courier.short", "c1"))["sections"][0]["steps"]
        assert steps[-2]["code"] == "- (shop_order.long - shop_order.gone)"
        assert steps[0]["set"] == "(shop_order.long - shop_order.gone)"
        assert steps[-1]["result"] == "2"


async def test_a_small_change_to_a_big_number_is_still_a_change(pg_dsn: str) -> None:
    big = LOAD.replace("sum(shop_order.seconds over mine)", "sum(shop_order.seconds over mine) + 2000000")
    async with serve(pg_dsn) as http:
        await _taught(http)
        first = await _run(http, big)
        second = await _run(http, big.replace("2000000", "2000002"), first["run"])
        page = await _answers(http, second["run"], "shop_courier.load")
        aki = page["answers"][0]
        assert page["moved"] >= 1 and aki["was"] is not None and aki["was"] != aki["cells"]


CARRIED = """
# A room.
fact shop_room:
    name name
    name as text

# A goal somebody set.
fact shop_goal:
    room_id as text
    value as number
    set_at as moment

group shop_goal.by_month from (room_id, set_at by month)

# The goal in force.
figure shop_room.goal bucketed:
    display "{value}"
    unit count

    depends:
        sets = shop_goal.by_month:{shop_room}

    calculate:
        latest(shop_goal.value over sets) carried forward
"""


def _set_on() -> datetime:
    return (datetime.now(UTC).replace(day=1) - timedelta(days=40)).replace(day=5)


async def _room(http: httpx.AsyncClient, taught: str) -> None:
    then = _set_on()
    await http.put("/schema", json={})
    put = await http.put("/definitions", json={"source": taught})
    assert put.status_code == 200, put.text
    writes = {
        "shop_room": {"r1": {"name": "Blue"}},
        "shop_goal": {
            "g1": {"room_id": "r1", "value": 30, "set_at": then.isoformat()},
            "g2": {"room_id": "r1", "value": 20, "set_at": (then - timedelta(days=2)).isoformat()},
        },
    }
    assert (await http.post("/tenants/t1/facts", json={"writes": writes})).status_code == 200


async def test_a_carried_value_names_the_change_it_carries(pg_dsn: str) -> None:
    now, then = datetime.now(UTC), _set_on()
    async with serve(pg_dsn) as http:
        await _room(http, CARRIED)
        ran = await _run(http, extract(CARRIED, ["shop_room.goal"]))
        found = await _steps(http, ran["run"], "shop_room.goal", f"r1@{now:%Y-%m}")
        steps = found["sections"][0]["steps"]
        assert steps[-1]["kind"] == "carry" and f"{then:%Y-%m}" in steps[-1]["rule"]
        assert found["result"] == "30" and found["agrees"] is not False
        picked = [r["key"] for s in steps if s["kind"] == "read" for r in s["kept"]["rows"] if r["picked"]]
        assert picked == ["g1"], "the one record the value came from"


async def test_faults_below_the_run_are_said_and_not_a_crash(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        deep = LOAD.replace("sum(", "(" * 3000 + "sum(").rstrip() + ")" * 3000 + "\n"
        refused = await _run(http, deep)
        assert not refused["ok"] and "deep" in refused["refusal"]["message"]
        odd = await http.post("/ui/api/tenants/a%00b/notebook", json={"draft": LOAD})
        assert odd.status_code == 404

        async def slow(*_: Any) -> Any:
            raise TimeoutError

        monkeypatch.setattr(notebook.Snapshot, "_load", slow)
        assert (
            await http.post("/ui/api/tenants/t1/notebook", json={"draft": LOAD})
        ).status_code == 503


# -------------------------------------------------------------- refusals --


async def test_a_fault_points_at_the_drafts_own_line(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        bad = LOAD.replace("shop_order.seconds", "shop_order.secnds")
        refusal = (await _run(http, bad))["refusal"]
        assert refusal["line"] == next(
            n for n, line in enumerate(bad.split("\n"), 1) if "secnds" in line
        )
        broken = (await _run(http, "figure shop_courier.x:\n    calculate\n"))["refusal"]
        assert broken["line"] is not None


async def test_an_empty_draft_and_an_unknown_tenant_are_refused(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        assert "nothing here to run" in (await _run(http, "# nothing yet\n"))["refusal"]["message"]
        nobody = await http.post("/ui/api/tenants/nobody/notebook", json={"draft": LOAD})
        assert nobody.status_code == 404


async def test_too_many_records_is_refused_rather_than_sampled(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        monkeypatch.setattr(notebook, "RECORD_LIMIT", 3)
        answer = await http.post("/ui/api/tenants/t1/notebook", json={"draft": LOAD})
        assert answer.status_code == 413
        assert "5 shop_order records" in answer.json()["detail"]


async def test_an_old_run_is_gone_and_says_so(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        first = await _run(http, LOAD)
        for _ in range(notebook.RUNS_KEPT):
            await _run(http, LOAD)
        gone = await http.get(
            f"/ui/api/notebook/runs/{first['run']}/answers", params={"of": "shop_courier.load"}
        )
        assert gone.status_code == 410


async def test_every_route_needs_the_edit_grant(pg_dsn: str) -> None:
    async with serve(pg_dsn, ui_edit=False) as http:
        await _taught(http)
        answers = [
            await http.post("/ui/api/tenants/t1/notebook", json={"draft": LOAD}),
            await http.post("/ui/api/notebook/merge", json={"draft": LOAD}),
            await http.get("/ui/api/notebook/open/shop_courier.room"),
            await http.get("/ui/api/notebook/runs/x/answers", params={"of": "a.b"}),
            await http.get("/ui/api/notebook/runs/x/steps", params={"of": "a.b", "subject": "c"}),
        ]
        assert [a.status_code for a in answers] == [403] * 5


async def test_the_merged_source_is_what_the_editor_would_save(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        body = (await http.post("/ui/api/notebook/merge", json={"draft": LOAD})).json()
        check = (await http.post("/ui/api/check", json={"source": body["source"]})).json()
        assert [d["name"] for d in check["declarations"] if d["change"] != "unchanged"] == [
            "shop_courier.load"
        ]
        now = (await http.get("/ui/api/source")).json()
        assert body["fingerprint"] == now["fingerprint"], "a save in between must be refused"
        assert (await http.get("/ui/notebook.js")).status_code == 200


# ------------------------------------------------------- what review caught --


async def test_a_summary_over_one_subjects_page_is_about_somebody(pg_dsn: str) -> None:
    """With nobody chosen it said "All 0 rows" and called that the board's answer."""
    async with serve(pg_dsn) as http:
        source = await _served(http)
        extra = "\n# A month in one row.\nsummarise shop_order.months over shop_order.month:\n    count orders\n"
        put = await http.put("/definitions", json={"source": source + extra})
        assert put.status_code == 200, put.text
        ran = await _run(http, extract(source + extra, ["shop_order.months"]))
        page = await _answers(http, ran["run"], "shop_order.months")
        assert [s["subject"] for s in page["scopes"]] == ["c1", "c2"]
        steps = await _steps(http, ran["run"], "shop_order.months", "all")
        counted = [s["result"] for s in steps["sections"][0]["steps"] if s["code"] == "count orders"]
        assert counted == page["answers"][0]["cells"]
        assert page["differing"] == 0
        first = await _answers(http, ran["run"], "shop_order.months", scope="c1")
        assert first["answers"] == page["answers"]
        assert int(first["answers"][0]["cells"][0]) >= 1


@pytest.mark.parametrize("scope", ["nobody", "a@b", "\0"])
async def test_a_subject_the_page_cannot_be_about_is_not_found(pg_dsn: str, scope: str) -> None:
    async with serve(pg_dsn) as http:
        source = await _served(http)
        ran = await _run(http, extract(source, ["shop_order.month"]))
        for path, more in (("answers", {}), ("steps", {"subject": "o1"})):
            got = await http.get(
                f"/ui/api/notebook/runs/{ran['run']}/{path}",
                params={"of": "shop_order.month", "scope": scope, **more},
            )
            assert got.status_code == 404, got.text


async def test_a_bad_window_is_refused_by_the_steps_too(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        source = await _served(http)
        ran = await _run(http, extract(source, ["shop_order.month"]))
        got = await http.get(
            f"/ui/api/notebook/runs/{ran['run']}/steps",
            params={"of": "shop_order.month", "subject": "o1", "window": "soon"},
        )
        assert got.status_code == 422, got.text


async def test_half_a_character_is_refused(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        for path in ("tenants/t1/notebook", "notebook/merge"):
            got = await http.post(
                f"/ui/api/{path}", content=b'{"draft": "# \\ud800"}',
                headers={"content-type": "application/json"},
            )
            assert got.status_code == 422, got.text


async def test_a_band_that_moves_says_the_word_it_moved_from(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        draft = extract(TAUGHT, ["shop_courier.room"])
        first = await _run(http, draft)
        second = await _run(http, draft.replace("value <= 0", "value <= 100"), first["run"])
        page = await _answers(http, second["run"], "shop_courier.room")
        aki = page["answers"][0]
        assert aki["cells"] == aki["was"] and aki["level"] == "full"
        assert aki["was_level"] == aki["live_level"] == "has room"


async def test_a_reading_over_a_carried_figure_is_not_compared(pg_dsn: str) -> None:
    taught = CARRIED + """
# The goal over a window.
reading shop_room.goals(range):
    display "{value}"

    depends:
        goals = shop_room.goal in range

    calculate:
        sum(goals)
"""
    async with serve(pg_dsn) as http:
        await _room(http, taught)
        ran = await _run(http, extract(taught, ["shop_room.goals"]))
        page = await _answers(http, ran["run"], "shop_room.goals", window="3")
        assert page["answers"] and page["compared"] is False


def test_a_comparison_can_only_read() -> None:
    store = notebook.BoardStore(None, None)  # type: ignore[arg-type]
    for write in ("save", "save_if_absent", "remove", "set_buckets", "drop_index"):
        with pytest.raises(notebook.NotHeld):
            getattr(store, write)


def test_what_a_run_remembers_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(notebook, "ROWS_KEPT", 5)
    row = Answered("s", "s", (1.0,), ("1",))
    asks = notebook.Asks()
    for n in range(40):
        asks.put(("t", str(n), None), Table(("Answer",), (row, row)))
    assert [asks.get(("t", str(n), None)) is not None for n in (37, 38, 39)] == [False, True, True]
    for n in range(40):
        asks.put(("t", str(n), None), None)
    assert sum(asks.get(("t", str(n), None)) is not None for n in range(40)) == notebook.ASKS_KEPT


async def test_a_question_does_not_hold_up_the_server(
    pg_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    where: list[bool] = []

    async def watched(*args: Any) -> Table:
        where.append(threading.current_thread() is threading.main_thread())
        return await tabulate(*args)

    monkeypatch.setattr(notebook, "tabulate", watched)
    async with serve(pg_dsn) as http:
        source = await _served(http)
        ran = await _run(http, extract(source, ["shop_courier.pace"]))
        await _answers(http, ran["run"], "shop_courier.pace", window="7")
    assert len(where) == 3 and not any(where), "the run, the answer, and the board's own"


def test_a_figure_now_reading_a_later_one_is_merged_below_it() -> None:
    later = TAUGHT + """
# A spare.
figure shop_courier.spare:
    display "{value}"
    unit count

    calculate:
        shop_courier.carrying + 1
"""
    draft = extract(TAUGHT, ["shop_courier.room"]).replace(
        "shop_courier.max_orders - shop_courier.carrying", "shop_courier.spare - shop_courier.carrying"
    )
    source = merged(later, draft)
    compile_source(source, Schema(kinds=frozenset()))
    assert source.index("figure shop_courier.spare") < source.index("figure shop_courier.room")
    assert source.count("figure shop_courier.spare") == source.count("# A spare.") == 1


def test_merging_keeps_a_closing_comment_once() -> None:
    draft = extract(TAUGHT, ["shop_courier.room"]) + "\n# Ask Aki about the cap.\n"
    once = merged(TAUGHT, draft)
    assert once.endswith("\n\n# Ask Aki about the cap.\n")
    assert merged(once, draft) == once


async def test_a_fault_found_in_merging_points_at_the_drafts_line(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        draft = "\n" + extract(TAUGHT, ["shop_courier.room"]).replace("max_orders", "nothing_here")
        got = (await http.post("/ui/api/notebook/merge", json={"draft": draft})).json()
        assert got["ok"] is False and got["refusal"]["elsewhere"] is None
        assert "nothing_here" in draft.split("\n")[got["refusal"]["line"] - 1]
        ran = await _run(http, draft)
        assert ran["refusal"]["line"] == got["refusal"]["line"]


async def test_a_group_keyed_by_an_address_shows_all_of_it(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        writes = {"shop_order": {
            "e1": {"courier_id": "a@one.test"}, "e2": {"courier_id": "b@two.test"},
        }}
        assert (await http.post("/tenants/t1/facts", json={"writes": writes})).status_code == 200
        ran = await _run(http, extract(TAUGHT, ["shop_order.carried_by"]))
        page = await _answers(http, ran["run"], "shop_order.carried_by")
        assert {"a@one.test", "b@two.test"} <= {a["name"] for a in page["answers"]}
        found = await _steps(http, ran["run"], "shop_order.carried_by", "a@one.test")
        assert found["sections"][0]["steps"][0]["rule"] == "courier_id = a@one.test"


async def test_a_group_does_not_borrow_a_record_of_its_own_kinds_name(pg_dsn: str) -> None:
    async with serve(pg_dsn) as http:
        await _taught(http)
        writes = {"shop_order": {"c1": {"ref": "WRONG", "courier_id": "c2"}}}
        assert (await http.post("/tenants/t1/facts", json={"writes": writes})).status_code == 200
        ran = await _run(http, extract(TAUGHT, ["shop_order.carried_by"]))
        found = await _steps(http, ran["run"], "shop_order.carried_by", "c1")
        assert found["sections"][0]["steps"][0]["rule"] == "courier_id = c1"


def test_a_close_comparison_is_written_out() -> None:
    assert apart("5.0h", "5.0h", 18001.0, 18000.0) == ("18001", "18000")
    assert apart("5.0h", "5.0h", 18000.0, 18000.0) == ("5.0h", "5.0h")
    assert apart("5.0h", "6.0h", 18000.0, 21600.0) == ("5.0h", "6.0h")


def test_a_banner_is_kept_though_the_same_words_stand_elsewhere() -> None:
    taught = "# Checked weekly.\n\n\n" + TAUGHT.lstrip("\n")
    new = (
        "# Checked weekly.\n\n\n# A spare.\nfigure shop_courier.spare:\n    display \"{value}\"\n"
        "    unit count\n\n    calculate:\n        shop_courier.carrying + 1\n"
    )
    once = merged(taught, new)
    assert once.count("# Checked weekly.") == 2
    assert merged(once, new) == once


def test_a_loop_is_refused_when_merging_as_it_is_when_running() -> None:
    draft = extract(TAUGHT, ["shop_courier.carrying"]).replace("count(mine)", "shop_courier.room + 1")
    with pytest.raises(DraftError, match=r"ends up reading itself, through shop_courier\.room"):
        merged(TAUGHT, draft)
