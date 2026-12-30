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

from typing import Any

import httpx
import pytest

from uratori import compile_source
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
        f"/ui/api/notebook/runs/{run}/answers", params={"figure": figure, **query}
    )
    assert answer.status_code == 200, answer.text
    body: dict[str, Any] = answer.json()
    return body


async def _steps(http: httpx.AsyncClient, run: str, figure: str, subject: str) -> dict[str, Any]:
    answer = await http.get(
        f"/ui/api/notebook/runs/{run}/steps", params={"figure": figure, "subject": subject}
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
    assert assembled.figures == ("shop_courier.room", "shop_courier.carrying")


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
        assert ran["ok"] and ran["figures"] == [
            {"name": "shop_courier.carrying", "subjects": 2, "live": True}
        ]
        page = await _answers(http, ran["run"], "shop_courier.carrying")
        assert [(a["name"], a["display"], a["live"]) for a in page["answers"]] == [
            ("Aki", "2", "2"),
            ("Bo", "1", "1"),
        ]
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
                "subject": "c1", "name": "Aki", "display": "1", "level": None,
                "live": "2", "differs": True, "was": "2",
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
        assert "courier_id is Aki" in choose["title"]

        assert (keep["before"], keep["after"]) == (3, 2)
        assert [(r["key"], r["cells"]) for r in keep["left_out"]["rows"]] == [
            ("o2", ["delivered"])
        ]
        assert "no status" in keep["warnings"][0]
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
        assert "no seconds" in read["warnings"][0]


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
        assert "no figure" in (await _run(http, "# nothing yet\n"))["refusal"]["message"]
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
            f"/ui/api/notebook/runs/{first['run']}/answers", params={"figure": "shop_courier.load"}
        )
        assert gone.status_code == 410


async def test_every_route_needs_the_edit_grant(pg_dsn: str) -> None:
    async with serve(pg_dsn, ui_edit=False) as http:
        await _taught(http)
        answers = [
            await http.post("/ui/api/tenants/t1/notebook", json={"draft": LOAD}),
            await http.post("/ui/api/notebook/merge", json={"draft": LOAD}),
            await http.get("/ui/api/notebook/open/shop_courier.room"),
            await http.get("/ui/api/notebook/runs/x/answers", params={"figure": "a.b"}),
            await http.get("/ui/api/notebook/runs/x/steps", params={"figure": "a.b", "subject": "c"}),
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
        assert (await http.get("/ui/notebook.js")).status_code == 200
