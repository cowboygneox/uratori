"""The language, and every rule it enforces.

Each refusal in `check.py` exists because the alternative *compiles, runs and
produces a plausible number*. So each test here asserts the refusal and, in its
name, says what the mistake would have done -- because a test called
`test_rejects_bad_input` teaches nobody why the rule is there, and the next
person to find the rule inconvenient deletes it.

Every test that asserts a refusal is paired with a control asserting the
near-identical *correct* definition compiles. Without the control, a checker
that refused everything would pass this file.
"""

from __future__ import annotations

import pytest

from uratori.lang.ast import ByPredicate
from uratori.lang.check import CheckError
from uratori.lang.lex import SyntaxError_

from .world import compile_source

# A minimal preamble every fixture can build on.
BASE = """
filter work_issue.active where active == true
filter work_issue.sized where estimateSeconds is set
filter work_issue.stuck where statusChangedAt older than 14 days
filter code_change.open where state == "open"
filter code_review_request.pending where pending == true


# In progress.
figure team_person.wip:
    display "{team_person} wip"
    select count(*)
    from work_issue
    where active
    group by assigneeAccountId through team_person.accounts.accountId

# Time to merge.
figure team_person.time_to_merge:
    display "{team_person} to merge"
    select list(mergedAt - createdAt)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt)
"""


def compile_ok(extra: str = ""):
    return compile_source(BASE + extra)


def refuses(extra: str, *fragments: str) -> str:
    with pytest.raises(CheckError) as caught:
        compile_source(BASE + extra)
    message = caught.value.message
    for fragment in fragments:
        assert fragment in message, f"expected {fragment!r} in {message!r}"
    return message


# ------------------------------------------------------------- baseline --


def test_the_base_library_compiles() -> None:
    """The control for every refusal below. Without it a checker that rejected
    everything would pass this file."""
    lib = compile_ok()
    assert lib.figure("team_person.wip") is not None
    assert lib.figure("team_person.time_to_merge") is not None


# ------------------------------------------------------------------ lex --


def test_a_hash_inside_a_string_is_not_a_comment() -> None:
    """Naive comment stripping would truncate the label and still compile, so
    the sentence would simply be cut in half on screen."""
    lib = compile_source(BASE + '\nfilter code_change.hashed where title == "fix #12"\n')
    spec = lib.indexes["code_change.hashed"].spec
    assert isinstance(spec, ByPredicate)
    assert spec.value == "fix #12"


def test_even_an_unterminated_docstring_is_refused_with_directions() -> None:
    """Half-typed old syntax must not fall through to "unclosed string": the
    refusal fires at the opening quotes, so termination never matters."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source('figure a.b:\n    """unterminated\n')
    assert "not inside the block" in caught.value.message


def test_indentation_that_matches_no_block_is_refused_rather_than_guessed() -> None:
    """Guessing turns a typo into a silently different block."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(
            "figure work_issue.a:\n"
            "        display \"x\"\n"
            "     unit share\n"
        )
    assert "does not match any enclosing block" in caught.value.message


# ----------------------------------------------------------- vocabulary --


@pytest.mark.parametrize(
    ("line", "word", "says"),
    [
        ("group work_issue.late from containerId", "group", "`group by courier`"),
        ("measure work_issue.lead = doneAt - createdAt", "measure", "`select list("),
        ("index work_issue.late where active == true", "index", "with `filter`"),
        ("depends:", "depends", "`from order`, `where open`, `group by courier`"),
        ("calculate:", "calculate", "`select count(*)`"),
        ("combine:", "combine", "`select sum(<figure>)`"),
        ("sort by key", "sort", "`order by`"),
    ],
)
@pytest.mark.parametrize("before", ["", BASE])
def test_a_word_this_language_used_to_have_says_what_replaced_it(
    line: str, word: str, says: str, before: str
) -> None:
    """A `.fig` written against the old spelling should say what to change, not
    fail as "expected a declaration". Checked at the top of a file and after
    other declarations, because the parser arrives by a different path."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(f"{before}\n{line}\n")
    assert f"`{word}" in caught.value.message
    assert says in caught.value.message


@pytest.mark.parametrize(
    ("lines", "says"),
    [
        ("    depends:\n        m = work_issue.active\n", "`from order`"),
        ("    calculate:\n        count(m)\n", "`select count(*)`"),
        ("    combine:\n        sum(team_person.wip)\n", "`select sum(<figure>)`"),
    ],
)
def test_the_old_blocks_say_what_replaced_them_inside_a_figure(lines: str, says: str) -> None:
    with pytest.raises(SyntaxError_) as caught:
        compile_source(BASE + '\n# d\nfigure team_person.old:\n    display "x"\n' + lines)
    assert says in caught.value.message


def test_a_filter_asks_one_thing_and_never_groups() -> None:
    """`filter x from ...` would file by every value of the field under a word
    that promises one answer: kept or not."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source("filter work_issue.broken from containerId\n")
    assert 'expected "where"' in caught.value.message


def test_a_filter_carries_its_label() -> None:
    lib = compile_ok('\nfilter work_issue.extra_open where active == true label "open"\n')
    assert not lib.indexes["work_issue.extra_open"].bucketed
    assert lib.indexes["work_issue.extra_open"].label == "open"


# ---------------------------------------------------------------- kinds --


def test_a_figure_over_a_kind_nobody_stores_is_refused_with_the_list() -> None:
    refuses(
        """
# d
figure nonsense_thing.count:
    display "x"
    select count(*)
    from work_issue
    where active
    group by assigneeAccountId through team_person.accounts.accountId
""",
        "is not a fact kind",
    )


# ------------------------------------------------------------- group/filter --


def test_an_age_filter_may_not_name_a_dial() -> None:
    """The hardest position to take a dial out of: a filter runs over records
    before anything buckets them by subject, so there is no subject whose goal
    figure could be looked up. The refusal carries both answers -- read the
    threshold off the record's owner, or write the days here."""
    with pytest.raises(SyntaxError_) as caught:
        compile_ok("\nfilter code_change.late where mergedAt older than flow.leadTimeDays\n")
    assert "tenant dial" in str(caught.value) and "owner" in str(caught.value)


def test_the_control_an_age_filter_over_a_written_threshold_compiles() -> None:
    compile_ok("\nfilter code_change.late where mergedAt older than 3 days\n")


def test_two_declarations_may_not_disagree_about_a_kinds_id_space() -> None:
    """Otherwise the guard is defeated by writing a second index and leaving the
    clause off, which is the quietest possible way to lose it."""
    refuses(
        """
filter code_review.a keyed as code_change where wasApproved == true
filter code_review.b keyed as work_issue where wasApproved == false
""",
        "has one id space",
    )


# --------------------------------------------------------------- figure --


def test_a_figure_with_no_scope_index_has_no_subjects() -> None:
    """It would compute one number, for nobody, and render as a board-wide
    total attributed to no one."""
    refuses(
        """
# d
figure team_person.loose:
    display "x"
    select count(*)
    from work_issue
    where active
""",
        "has no `group by`",
    )


def test_a_figure_may_not_have_both_depends_and_a_rollup() -> None:
    """A population of records beside a total of another figure's parts, with
    no rule for how they relate. Reading one figure's *value* beside a
    population is fine and expected -- that is a number, not a second
    population."""
    refuses(
        """
# d
figure team_person.pairs:
    display "{team_person} in {data_connection}"
    select count(*)
    from code_change
    where open
    group by authorAccountId through team_person.accounts.accountId, connectionId as data_connection

# d
figure team_person.mixed:
    display "x"
    unit count
    select count(*) + sum(team_person.pairs)
    from work_issue
    group by assigneeAccountId through team_person.accounts.accountId
""",
        "split by data_connection",
    )


def test_a_pair_index_without_across_is_refused_because_every_reader_is_silently_wrong() -> None:
    refuses(
        """
# d
figure team_person.pairs:
    display "x"
    select count(*)
    from code_change
    where open
    group by authorAccountId through team_person.accounts.accountId, connectionId
""",
        "nothing says what kind of record that names",
    )


def test_the_control_the_same_figure_with_across_compiles() -> None:
    lib = compile_ok(
        """
# d
figure team_person.pairs:
    display "{team_person} in {data_connection}"
    select count(*)
    from code_change
    where open
    group by authorAccountId through team_person.accounts.accountId, connectionId as data_connection
"""
    )
    plan = lib.figure("team_person.pairs")
    assert plan is not None and plan.across == "data_connection"


def test_a_day_may_not_be_a_dimension() -> None:
    """A day has no roster and no name, and whether a figure is day-keyed is
    what decides if a reading may roll it up over a range."""
    with pytest.raises(SyntaxError_) as caught:
        compile_ok(
            """
# d
figure team_person.days:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt) as data_connection
"""
        )
    assert "a time is not a record" in caught.value.message


@pytest.mark.parametrize("rule", ["day", "month", "first monday of month"])
def test_a_time_may_not_come_first_in_a_group_by(rule: str) -> None:
    """The first part of a `group by` names the subject -- who or what the
    figure is about. A time there splits the figure by date instead, and a day
    has no roster and no name, so there is nothing for the figure to be *of*.

    Both kinds of rule, because the check reads the truncation and the
    selective rule separately."""
    refuses(
        f"""
# d
figure team_person.upside_down:
    display "x"
    select count(*)
    from code_change
    group by {rule}(mergedAt), authorAccountId through team_person.accounts.accountId
""",
        "groups by time first",
        f"{rule}(mergedAt)",
    )


def test_a_bare_read_of_a_split_figure_is_split_the_same_way() -> None:
    """Reading one value out of several would take whichever part sorted first.
    So the figure that reads it has a value for each part too."""
    lib = compile_ok(
        """
# d
figure team_person.pairs:
    display "{team_person} in {data_connection}"
    select count(*)
    from code_change
    where open
    group by authorAccountId through team_person.accounts.accountId, connectionId as data_connection

# d
figure team_person.doubled:
    display "{team_person} in {data_connection}"
    unit count
    select team_person.pairs + team_person.pairs
"""
    )
    plan = lib.figure("team_person.doubled")
    assert plan is not None
    assert plan.across == "data_connection"


def test_a_rollup_of_an_undimensioned_figure_totals_one_value_and_looks_right() -> None:
    refuses(
        """
# d
figure team_person.total:
    display "x"
    select sum(team_person.wip)
""",
        "only one value per team_person",
    )


def test_a_rollups_depth_is_deeper_than_its_parts_so_a_cold_build_orders_them() -> None:
    """Declaration order is not dependency order. On a cold build the wrong
    order stores a nought for everybody and never revisits it."""
    lib = compile_ok(
        """
# d
figure team_person.pairs:
    display "{team_person} in {data_connection}"
    select count(*)
    from code_change
    where open
    group by authorAccountId through team_person.accounts.accountId, connectionId as data_connection

# d
figure team_person.total:
    display "x"
    select sum(team_person.pairs)
"""
    )
    parts = lib.figure("team_person.pairs")
    total = lib.figure("team_person.total")
    assert parts is not None and total is not None
    assert total.depth > parts.depth


def test_a_figure_may_not_read_one_declared_after_it() -> None:
    """A cycle has no line number, so it is refused at the point the name
    cannot be resolved."""
    refuses(
        """
# d
figure team_person.first:
    display "x"
    select team_person.second

# d
figure team_person.second:
    display "x"
    select count(*)
    from work_issue
    group by assigneeAccountId through team_person.accounts.accountId
""",
        "not a figure declared before it",
    )


def test_a_figure_may_not_read_itself() -> None:
    refuses(
        """
# d
figure team_person.loop:
    display "x"
    select team_person.loop
""",
        "not a figure declared before it",
    )


# ------------------------------------------------------- clock and time --


def test_a_figure_may_not_list_a_clock_measure() -> None:
    """A stored value computed from the clock is stale the instant it is written
    and nothing would ever move it: every number would be real exactly once."""
    refuses(
        """
# d
figure team_person.waits:
    display "x"
    select list(now - requestedAt)
    from code_review_request
    group by reviewerAccountId through team_person.accounts.accountId
""",
        "measured to now",
    )


def test_a_figure_may_not_measure_a_span_of_days() -> None:
    refuses(
        """
# d
figure team_person.span:
    display "x"
    unit days
    select days from createdAt to now
    from work_issue
    group by assigneeAccountId through team_person.accounts.accountId
""",
        "reads the clock",
    )


def test_an_age_index_is_allowed_because_membership_crosses_a_line_once() -> None:
    """The control for the two above: a clock *measure* decays continuously, and
    membership does not -- it changes on a knowable day, and until it does the
    answer is unchanged."""
    lib = compile_ok(
        """
# d
figure team_person.stuck_count:
    display "x"
    select count(*)
    from work_issue
    where stuck
    group by assigneeAccountId through team_person.accounts.accountId
"""
    )
    assert lib.figure("team_person.stuck_count") is not None


# ------------------------------------------------------- units and kinds --


def test_arithmetic_must_declare_a_unit_because_the_same_operands_mean_two_things() -> None:
    refuses(
        """
# d
figure team_person.ratio:
    display "x"
    select team_person.wip / team_person.wip
""",
        "produces a number nothing can name",
    )


def test_a_count_may_not_declare_a_unit_because_a_second_place_is_a_place_to_disagree() -> None:
    refuses(
        """
# d
figure team_person.counted:
    display "x"
    unit count
    select count(*)
    from work_issue
    group by assigneeAccountId through team_person.accounts.accountId
""",
        "already says what the number is",
    )


def test_an_amount_measure_declares_its_unit_and_a_sum_over_it_infers_amount() -> None:
    """A field measure must say what its number is -- `in amount` alongside
    `in effort` and `in count` -- and a sum over it must come out as an
    amount rather than falling back to count, the same way a sum over an
    effort measure comes out as effort. Without the inference a spend figure
    would render through the `%g` fallback and disagree by row with its own
    units. `amount` is deliberately not called `money`: the engine holds a
    general "magnitude over precision" quantity, and a currency belongs to
    whoever is billing, not to the engine."""
    lib = compile_ok(
        """

# d
figure team_person.spend:
    display "x"
    unit amount
    select sum(costCents)
    from work_issue
    group by assigneeAccountId through team_person.accounts.accountId
"""
    )
    plan = lib.figure("team_person.spend")
    assert plan is not None
    assert plan.unit == "amount"


def test_an_unknown_unit_names_amount_as_a_valid_choice() -> None:
    with pytest.raises(SyntaxError_) as caught:
        compile_ok(
            """
# d
figure work_container.cost:
    display "x"
    unit dollars
    select sum(costCents)
    from work_issue
    group by containerId
"""
        )
    assert '"dollars" is not a unit' in caught.value.message
    assert "amount" in caught.value.message


def test_an_unknown_unit_lists_amount_among_the_valid_ones() -> None:
    with pytest.raises(SyntaxError_) as caught:
        compile_source(
            BASE
            + """
# d
figure team_person.ratio:
    display "x"
    unit dollars
    calculate:
        team_person.wip / team_person.wip
"""
        )
    assert "amount" in caught.value.message
    assert '"dollars" is not a unit' in caught.value.message


def test_unit_amount_is_accepted_wherever_a_declared_unit_is() -> None:
    """The control for the two refusals above: `unit amount` compiles on
    arithmetic exactly as `unit share` does."""
    lib = compile_ok(
        """
# d
figure team_person.balance:
    display "x"
    unit amount
    select team_person.wip - team_person.wip
"""
    )
    plan = lib.figure("team_person.balance")
    assert plan is not None
    assert plan.unit == "amount"


def test_an_amount_figure_may_be_read_over_a_range_and_answers_amount() -> None:
    """The whole reason the unit exists: a board's spend is a day-bucketed
    amount figure summed over a trailing window, and the reading path has to
    carry `amount` through rather than refusing it the way it refuses effort
    (which would be banded as elapsed time -- an amount has no tenant dial
    in the way, so there is nothing here for the reading path to get
    wrong)."""
    lib = compile_ok(
        """

# d
figure team_person.spend_by_day:
    display "x"
    unit amount
    select sum(costCents)
    from work_issue
    group by assigneeAccountId through team_person.accounts.accountId, day(completedAt)

# d
reading team_person.spend(range):
    display "x"
    select sum, series, delta
    from team_person.spend_by_day
"""
    )
    reading = lib.reading("team_person.spend")
    assert reading is not None
    assert reading.unit == "amount"


def test_an_amount_readings_band_takes_a_plain_number() -> None:
    """An amount has no scale words the way a duration does -- `3 days`
    names a span in something other than seconds, but there is only one way
    to write an amount. So an amount band's threshold is a bare number,
    resolved exactly like a share's or a count's rather than going through
    the seconds conversion `_scaled` applies to duration and effort."""
    lib = compile_ok(
        """

# d
figure team_person.spend_by_day:
    display "x"
    unit amount
    select sum(costCents)
    from work_issue
    group by assigneeAccountId through team_person.accounts.accountId, day(completedAt)

# d
reading team_person.spend(range):
    display "x"
    band on sum:
        when value > 10000 then "high"
        otherwise "ok"
    select sum
    from team_person.spend_by_day
"""
    )
    reading = lib.reading("team_person.spend")
    assert reading is not None
    assert reading.band is not None


def test_a_ladder_must_return_a_word_not_a_number() -> None:
    """A numeric ladder would carry an absence out under a numeric unit, where
    nothing downstream can hold it."""
    refuses(
        """
# d
figure team_person.numeric_ladder:
    display "x"
    select
        when team_person.wip >= 5 then 1
        otherwise 0
""",
        "returns a number from its when ladder",
    )


def test_a_ladder_may_not_mix_words_and_numbers() -> None:
    refuses(
        """
# d
figure team_person.mixed_ladder:
    display "x"
    select
        when team_person.wip >= 5 then "over"
        otherwise 0
""",
        "a number from one branch and a word from another",
    )


def test_a_ladder_must_end_in_otherwise() -> None:
    """Falling off the end and stopping on an unknown both render as a dash, and
    only one of them is a claim the definition makes."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(
            BASE
            + """
# d
figure team_person.open_ladder:
    display "x"
    select
        when team_person.wip >= 5 then "over"
"""
        )
    assert "otherwise" in caught.value.message


def test_a_word_may_not_be_combined_arithmetically() -> None:
    refuses(
        """
# d
figure team_person.level:
    display "x"
    select
        when team_person.wip >= 5 then "over"
        otherwise "ok"

# d
figure team_person.uses_level:
    display "x"
    unit count
    select team_person.level + 1
""",
        "stores a word rather than a number",
    )


def test_a_field_measure_may_not_be_listed_and_a_duration_may_not_be_totalled() -> None:
    """Two halves of one rule: a list is the evidence behind a span, and a field
    total is a sum."""
    refuses(
        """
# d
figure team_person.listed_field:
    display "x"
    unit effort
    select list(estimateSeconds)
    from work_issue
    group by assigneeAccountId through team_person.accounts.accountId
""",
        "use `sum(estimateSeconds)`",
    )
    refuses(
        """
# d
figure team_person.summed_duration:
    display "x"
    select sum(mergedAt - createdAt)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt)
""",
        "a length of time",
    )


def test_an_extreme_needs_a_moment_measure() -> None:
    """Otherwise it is a general maximum over a column, which is a construct no
    definition has asked for."""
    refuses(
        """
# d
figure work_container.biggest:
    display "x"
    unit effort
    select latest(estimateSeconds)
    from work_issue
    group by containerId
""",
        "nothing says what makes a record the latest",
    )


def test_both_extreme_directions_exist_and_produce_a_moment() -> None:
    """v1 shipped `latest` alone because the two directions disagree about an
    unreadable timestamp. Both ship here, so the disagreement is a test rather
    than a paragraph."""
    lib = compile_ok(
        """
# d
figure work_container.last_moved:
    display "x"
    select latest(updatedAt)
    from work_issue
    group by containerId

# d
figure work_container.first_moved:
    display "x"
    select earliest(updatedAt)
    from work_issue
    group by containerId
"""
    )
    for name in ("work_container.last_moved", "work_container.first_moved"):
        plan = lib.figure(name)
        assert plan is not None and plan.unit == "moment"


def test_a_figure_may_only_name_a_figure_setting() -> None:
    refuses(
        """
# d
figure team_person.banded:
    display "x"
    select
        when team_person.wip >= flow.leadTimeDays then "over"
        otherwise "ok"
""",
        "tenant dial",
    )


# -------------------------------------------------------------- reading --


def test_a_reading_may_not_read_a_reading() -> None:
    """Composing them is how a team number becomes a mean of means, weighting
    each person equally instead of each record."""
    refuses(
        """
# d
reading team_person.first(range):
    display "x"
    select mean
    from team_person.time_to_merge

# d
reading team_person.second(range):
    display "x"
    select mean
    from team_person.first
""",
        "a reading may only read a figure",
    )


def test_a_windowed_reading_needs_a_time_keyed_source() -> None:
    refuses(
        """
# d
reading team_person.nope(range):
    display "x"
    select mean
    from team_person.wip
""",
        "is not kept by time",
    )


def test_a_mean_over_daily_counts_is_a_mean_per_day_wearing_the_wrong_label() -> None:
    refuses(
        """
# d
figure team_person.merges:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt)

# d
reading team_person.per_day(range):
    display "x"
    select mean
    from team_person.merges
""",
        "per *day* wearing a label that says per record",
    )


def test_the_control_a_sum_over_daily_counts_is_allowed() -> None:
    """`sum` says which of the two readings was meant, which is exactly what
    made counts readable at all."""
    lib = compile_ok(
        """
# d
figure team_person.merges:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt)

# d
reading team_person.shipped(range):
    display "x"
    select sum
    from team_person.merges
"""
    )
    assert lib.reading("team_person.shipped") is not None


def test_per_bucket_over_daily_counts_is_allowed_where_a_mean_is_not() -> None:
    """The other control on the same refusal, and the reason `per_bucket`
    earns an exemption the distributions do not.

    The objection to `mean` over daily counts is not arithmetic, it is
    labelling: the number is per *day* and the word says per record. This one
    says per bucket in its name, so the label cannot lie -- and "merges per
    day over the last thirty" is the question a reader most often had in mind
    when they reached for `mean` and were refused.
    """
    lib = compile_ok(
        """
# d
figure team_person.merges:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt)

# d
reading team_person.daily_merges(range):
    display "x"
    select per_bucket
    from team_person.merges
"""
    )
    assert lib.reading("team_person.daily_merges") is not None


def test_per_bucket_on_a_live_reading_has_no_window_to_divide_by() -> None:
    """A live reading counts what is true now and stores nothing, so there is
    no span of buckets to spread a total across. Served rather than refused,
    it would answer a permanent dash whose reason lived in a divisor nobody
    can see; the author is told at compile time instead."""
    refuses(
        """
# d
reading team_person.owed():
    display "x"
    select per_bucket(now - requestedAt)
    from code_review_request
    where pending
    group by reviewerAccountId through team_person.accounts.accountId
""",
        "has no window to spread its total across",
    )


def test_a_sum_may_not_sit_beside_a_distribution() -> None:
    """Two numbers a reader can divide produce a third that no definition
    claims."""
    refuses(
        """
# d
reading team_person.both(range):
    display "x"
    select sum, mean
    from team_person.time_to_merge
""",
        "a third that no definition claims",
    )


def test_a_sum_may_not_sit_beside_a_per_bucket_of_that_same_sum() -> None:
    """The sharper case of the rule above, and the one easiest to talk
    yourself into: `per_bucket`'s numerator *is* the sum, so a reading
    declaring both puts one quantity on the wire under two names and their
    ratio is the length of the window -- a third number that reads like a
    finding. Two readings, if a screen genuinely wants both."""
    refuses(
        """
# d
reading team_person.both_rates(range):
    display "x"
    select sum, per_bucket
    from team_person.time_to_merge
""",
        "a third that no definition claims",
    )


# ----------------------------------------------------------- percentile --


def test_percentile_parses_a_rank_and_a_set_as_words() -> None:
    lib = compile_ok(
        """
# d
reading team_person.p90(range):
    display "x"
    select percentile 90
    from team_person.time_to_merge
"""
    )
    plan = lib.reading("team_person.p90")
    assert plan is not None
    assert [(s.fn, s.rank) for s in plan.calculate] == [("percentile", 90)]


def test_percentile_refuses_call_syntax() -> None:
    with pytest.raises(SyntaxError_) as caught:
        compile_ok(
            """
# d
reading team_person.p90(range):
    display "x"
    select percentile(90)
    from team_person.time_to_merge
"""
        )
    assert "names its rank" in caught.value.message


@pytest.mark.parametrize("rank", ["0", "100", "2.5"])
def test_percentile_refuses_a_rank_outside_1_to_99(rank: str) -> None:
    with pytest.raises(SyntaxError_) as caught:
        compile_ok(
            f"""
# d
reading team_person.p90(range):
    display "x"
    select percentile {rank}
    from team_person.time_to_merge
"""
        )
    assert "not a percentile rank" in caught.value.message


def test_a_reading_may_declare_at_most_one_percentile() -> None:
    refuses(
        """
# d
reading team_person.both_ranks(range):
    display "x"
    select percentile 50, percentile 90
    from team_person.time_to_merge
""",
        "declares two percentiles",
    )


def test_percentile_over_daily_counts_is_refused_like_mean() -> None:
    """The same worded reason `mean` gets: a percentile of daily counts is a
    percentile per *day* wearing a label that says per record."""
    refuses(
        """
# d
figure team_person.merges:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt)

# d
reading team_person.p90_merges(range):
    display "x"
    select percentile 90
    from team_person.merges
""",
        "per record",
    )


def test_a_sum_may_not_sit_beside_a_percentile_of_that_same_sum() -> None:
    refuses(
        """
# d
reading team_person.both_shapes(range):
    display "x"
    select sum, percentile 90
    from team_person.time_to_merge
""",
        "a third that no definition claims",
    )


def test_two_readings_differing_only_in_rank_get_different_versions() -> None:
    """The rank is part of what the statistic means, not an argument a
    version can ignore -- two readings differing only in rank must not share
    one, or two different definitions would cite identically."""

    def ranked(rank: int):
        return compile_ok(
            f"""
# d
reading team_person.p(range):
    display "x"
    select percentile {rank}
    from team_person.time_to_merge
"""
        ).reading("team_person.p")

    p50, p90 = ranked(50), ranked(90)
    assert p50 is not None and p90 is not None
    assert p50.version != p90.version


def test_a_band_on_percentile_carries_the_same_rank_to_the_plan() -> None:
    """`band_on_rank` is how the served window and the goal figure's
    reduction find the rank without re-scanning `calculate` -- it must equal
    the rank the matching `calculate` line declared."""
    lib = compile_ok(
        """
# d
reading team_person.p90_banded(range):
    display "x"
    band on percentile:
        when value > 21 days then "over"
        otherwise "ok"
    select percentile 90
    from team_person.time_to_merge
"""
    )
    plan = lib.reading("team_person.p90_banded")
    assert plan is not None
    assert plan.band_on == "percentile"
    assert plan.band_on_rank == 90


# -------------------------------------------------------- minimum sample --


def test_an_unwritten_minimum_is_one_value_rather_than_no_floor() -> None:
    """Without the default, a distribution over an empty window returns silent
    nulls -- a dash with no written reason, when every absence must say why.

    All three distribution statistics trigger it, each asserted alone: a filter
    narrowed to `mean` would leave a worst-only reading dashing silently."""
    lib = compile_ok(
        """
# d
reading team_person.to_merge(range):
    display "x"
    select mean
    from team_person.time_to_merge

# d
reading team_person.slowest(range):
    display "x"
    select worst
    from team_person.time_to_merge

# d
reading team_person.typical(range):
    display "x"
    select median
    from team_person.time_to_merge
"""
    )
    for name in ("to_merge", "slowest", "typical"):
        plan = lib.reading(f"team_person.{name}")
        assert plan is not None
        assert [r.count for r in plan.requires] == [1], name


def test_the_default_minimum_hashes_like_a_written_one() -> None:
    """Applied at read time instead, two engines could render the same version
    differently -- the definition's meaning would live outside its hash."""
    bare = compile_ok(
        """
# d
reading team_person.to_merge(range):
    display "x"
    select mean
    from team_person.time_to_merge
"""
    ).reading("team_person.to_merge")
    written = compile_ok(
        """
# d
reading team_person.to_merge(range):
    display "x"
    select mean
    from team_person.time_to_merge
    requires at least 1 values
"""
    ).reading("team_person.to_merge")
    assert bare is not None and written is not None
    assert bare.version == written.version


def test_the_floor_is_in_the_version_because_a_looser_one_reads_differently() -> None:
    """The control for the test above, which would pass vacuously if
    requirements fell out of the hash entirely -- `at least 1` and `at least 3`
    sharing a version is two different definitions citing identically."""

    def floored(count: int):
        return compile_ok(
            f"""
# d
reading team_person.to_merge(range):
    display "x"
    select mean
    from team_person.time_to_merge
    requires at least {count} values
"""
        ).reading("team_person.to_merge")

    one, three = floored(1), floored(3)
    assert one is not None and three is not None
    assert one.version != three.version


def test_a_written_minimum_overrides_the_default_rather_than_stacking() -> None:
    lib = compile_ok(
        """
# d
reading team_person.to_merge(range):
    display "x"
    select mean
    from team_person.time_to_merge
    requires at least 3 values
"""
    )
    plan = lib.reading("team_person.to_merge")
    assert plan is not None
    assert [r.count for r in plan.requires] == [3]


def test_a_sum_reading_takes_no_default_minimum() -> None:
    """Injected here, a person who shipped nothing would read unmet instead of
    nought -- and a sum of nothing is nought, deliberately."""
    lib = compile_ok(
        """
# d
figure team_person.merges:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt)

# d
reading team_person.shipped(range):
    display "x"
    select sum
    from team_person.merges
"""
    )
    plan = lib.reading("team_person.shipped")
    assert plan is not None
    assert plan.requires == ()


def test_a_live_reading_takes_no_default_minimum() -> None:
    """An empty queue is a real reading of nought pending, not a shortfall."""
    lib = compile_ok(
        """
# d
reading team_person.queue():
    display "x"
    select count(*), worst(now - requestedAt)
    from code_review_request
    where pending
    group by reviewerAccountId through team_person.accounts.accountId
"""
    )
    plan = lib.reading("team_person.queue")
    assert plan is not None
    assert plan.requires == ()


def test_a_live_reading_takes_no_argument() -> None:
    """Written (range) it would accept a window, ignore it, and return today's
    answer under a heading saying thirty days."""
    refuses(
        """
# d
reading team_person.queue(range):
    display "x"
    select worst(now - requestedAt)
    from code_review_request
    where pending
    group by reviewerAccountId through team_person.accounts.accountId
""",
        "there is no window to ask for",
    )


def test_a_windowed_reading_must_declare_range() -> None:
    refuses(
        """
# d
reading team_person.nowindow():
    display "x"
    select mean
    from team_person.time_to_merge
""",
        "must declare (range)",
    )


def test_count_is_live_only_because_a_windowed_sample_already_reports_it() -> None:
    refuses(
        """
# d
reading team_person.counted(range):
    display "x"
    select count
    from team_person.time_to_merge
""",
        "already reported as the sample",
    )


def test_a_live_reading_needs_exactly_one_scope_bucketed_group() -> None:
    """With none there are no subjects at all, and the empty case -- what
    somebody with nothing looks like -- would hold the whole board's answer."""
    refuses(
        """
# d
reading team_person.unscoped():
    display "x"
    select worst(now - requestedAt)
    from code_review_request
    where pending
""",
        "needs a `group by`",
    )


def test_a_live_readings_band_may_not_compare_against_a_sequence() -> None:
    """A live reading has no window, so there is nothing to reduce a sequenced
    goal over -- the comparison would have to pick a bucket, and whichever it
    picked would be a fabrication.

    This replaces the old `on count ... in minutes` refusal. That rule existed
    because a dial is a bare number: left to the duration path a count of 3
    became 3/86400 against a threshold in days, and every queue on every board
    banded good for ever. A threshold is a figure now, and it carries its own
    unit for the checker to compare, so the mistake is unwritable rather than
    refused.
    """
    refuses(
        """
# d
figure team_person.merges_a_day:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt)

# d
reading team_person.queue():
    display "x"
    band on count:
        when value > team_person.merges_a_day then "over"
        otherwise "ok"
    select count(*), worst(now - requestedAt)
    from code_review_request
    where pending
    group by reviewerAccountId through team_person.accounts.accountId
""",
        "no window",
    )


def test_a_band_may_only_colour_a_statistic_the_reading_calculates() -> None:
    refuses(
        """
# d
reading team_person.to_merge(range):
    display "x"
    band on median:
        when value > 7 days then "over"
        otherwise "ok"
    select mean
    from team_person.time_to_merge
""",
        "which it does not calculate",
    )


def test_an_effort_figure_read_over_a_range_answers_effort() -> None:
    """Effort used to be refused as a reading source because it rendered
    against a tenant working-day dial the reading path did not have. That
    dial is gone -- effort now goes through the same `format_value` every
    window cell already calls, so the plan an effort reading compiles to
    says `unit == "effort"`, the same way an amount measure's sum infers
    `unit == "amount"` (see the amount-inference test above)."""
    lib = compile_ok(
        """
# d
figure team_person.effort_by_day:
    display "x"
    unit effort
    select sum(estimateSeconds)
    from work_issue
    group by assigneeAccountId through team_person.accounts.accountId, day(completedAt)

# d
reading team_person.effort(range):
    display "x"
    select sum
    from team_person.effort_by_day
"""
    )
    plan = lib.reading("team_person.effort")
    assert plan is not None
    assert plan.unit == "effort"


# ----------------------------------------------------------- projection --

PROJECTION = """
# One row per issue.
projection work_issue.item:
    field:
        key = key as text
        status_changed = statusChangedAt as date
        active = active as flag
    value:
        age_days in days = days from status_changed to now
        stuck in count =
            when active == 0 then 0
            when age_days >= 14 then 1
            otherwise 0
    flag issue-long-wip when stuck == 1:
        label "Stuck {age_days}"
        detail "Has not changed status in {age_days}."
        severity attention
    order by age_days descending
    limit 300
"""


def test_a_projection_compiles_and_carries_its_flag() -> None:
    lib = compile_ok(PROJECTION)
    plan = lib.projection("work_issue.item")
    assert plan is not None
    assert [f.name for f in plan.flags] == ["issue-long-wip"]


def test_the_old_project_keyword_says_what_to_write_instead() -> None:
    """`project` read as an imperative where every other keyword here names the
    thing declared. Renamed -- and the old spelling is refused *by name*, because
    falling through to "expected a declaration" points at a line whose problem is
    one word and does not say which."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(BASE + PROJECTION.replace("projection ", "project "))
    assert 'the keyword is "projection"' in caught.value.message


def test_a_projection_is_still_refused_when_it_is_not_a_keyword_at_all() -> None:
    """The control. A parser that answered the rename message for anything
    unrecognised would pass the test above while telling somebody who typed
    `projct` to write `projection` -- true, unhelpful, and hiding the typo."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(BASE + PROJECTION.replace("projection ", "projekt "))
    assert 'expected "fact"' in caught.value.message
    assert '"projection"' in caught.value.message


def test_a_projection_may_not_aggregate() -> None:
    """Those are figures, and offering them here would be a second way to
    compute a number this product claims has exactly one."""
    with pytest.raises(SyntaxError_) as caught:
        compile_ok(
            """
# d
projection work_issue.counting:
    field:
        key = key as text
    value:
        n in count = count(everything)
"""
        )
    assert "is taken over records" in caught.value.message


def test_a_span_needs_two_declared_moments() -> None:
    """`as date` is what says a field holds an instant; without it the binding
    is not in the moment namespace and the span would read a value that is not
    there."""
    refuses(
        """
# d
projection work_issue.spanless:
    field:
        opened = createdAt as text
    value:
        age in days = days from opened to now
""",
        "is not a moment",
    )


def test_a_limit_without_a_sort_returns_an_arbitrary_subset_that_looks_complete() -> None:
    refuses(
        """
# d
projection work_issue.capped:
    field:
        key = key as text
    limit 10
""",
        "does not say in what order",
    )


OMITTED = """
# One row per change, with the parked ones off the page.
projection code_change.active_board:
    field:
        key = title as text
        parked = parked as flag
    omit when parked == 1
"""


def test_an_omit_gate_moves_the_projection_version() -> None:
    """`omit` is the definition of *on the page* as surely as `from` is, so a
    projection that starts omitting rows must cite differently -- otherwise two
    different pages carry one version on library.json, the surface a review
    reads, and the row that vanished is traceable to nothing.

    Two comparisons, deliberately. Gated-vs-gateless alone would pass a hash
    that recorded only the gate's *presence* -- under which `parked == 1` and
    `parked == 0` cite identically, and inverting the entire page ships with
    an unmoved version. The second comparison is the one that pins the
    condition itself."""
    gated = compile_ok(OMITTED).projection("code_change.active_board")
    control = compile_ok(
        OMITTED.replace("    omit when parked == 1\n", "")
    ).projection("code_change.active_board")
    inverted = compile_ok(
        OMITTED.replace("omit when parked == 1", "omit when parked == 0")
    ).projection("code_change.active_board")
    assert gated is not None and control is not None and inverted is not None
    assert gated.omit is not None
    assert gated.version != control.version
    assert gated.version != inverted.version


def test_an_omit_naming_nothing_would_judge_every_row_by_a_missing_value() -> None:
    refuses(
        """
# d
projection work_issue.ghosted:
    field:
        key = key as text
    omit when ghost == 1
""",
        '"ghost", which nothing binds',
    )


def test_an_omit_gates_on_a_number_written_here_and_refuses_a_dial() -> None:
    """A gate decides which rows are *on the page*, so a threshold it cannot
    show is a narrowing nobody can see. A number written in the definition is
    visible and forks the version when it moves; a dial varies invisibly.

    (This used to assert `plan.settings == ()` for the accepted half, which
    the checker set unconditionally -- a projection with no `omit` at all
    reported the same, so nothing about the gate was being tested.)
    """
    lib = compile_ok(
        """
# d
projection work_issue.aged:
    field:
        status_changed = statusChangedAt as date
    value:
        age_days in days = days from status_changed to now
    omit when age_days >= 14
"""
    )
    plan = lib.projection("work_issue.aged")
    assert plan is not None
    assert plan.omit is not None, "the gate did not reach the plan"

    refuses(
        """
# d
projection work_issue.misdialed:
    field:
        status_changed = statusChangedAt as date
    value:
        age_days in days = days from status_changed to now
    omit when age_days >= thresholds.longWipDays
""",
        "tenant dial",
    )


def test_a_second_omit_would_leave_two_gates_racing_for_the_page() -> None:
    """Two conditions that must both hold are a `value` that is a ladder,
    tested by its word -- the same answer the flag grammar gives."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(
            BASE
            + OMITTED
            + "    omit when parked == 0\n"
        )
    assert 'more than one "omit"' in caught.value.message


def test_a_flag_placeholder_naming_nothing_would_print_the_word_undefined() -> None:
    refuses(
        """
# d
projection work_issue.badflag:
    field:
        key = key as text
    flag issue-bad when key is something:
        label "{nope}"
        detail "d"
        severity info
""",
        "which nothing here binds",
    )


def test_a_projection_may_not_read_a_figure_scoped_to_another_kind() -> None:
    """Every row would be looked up under an id from another space and find
    nothing -- a column of dashes, on every row, for ever."""
    refuses(
        """
# d
projection work_issue.wrong:
    field:
        key = key as text
    read:
        w = team_person.wip
""",
        "another space",
    )


def test_a_join_is_hashed_because_it_decides_which_record_a_path_is_read_off() -> None:
    a = compile_ok(
        """
# d
projection work_issue.joined:
    field:
        key = key as text
        epic_start = startDate from containerId through work_container.id as text
"""
    ).projection("work_issue.joined")
    b = compile_ok(
        """
# d
projection work_issue.joined:
    field:
        key = key as text
        epic_start = startDate as text
"""
    ).projection("work_issue.joined")
    assert a is not None and b is not None
    assert a.version != b.version


def test_a_projection_may_declare_the_population_it_is_over() -> None:
    """`from` is the definition of "on the page", written in the projection
    where a reader can check it. The plan must carry both the expression and
    the indexes it reads, because the engine loads exactly those buckets to
    resolve the population."""
    lib = compile_ok(
        PROJECTION.replace(
            "    field:", "    from work_issue\n    where active or sized\n    field:", 1
        )
    )
    plan = lib.projection("work_issue.item")
    assert plan is not None
    assert plan.frm is not None
    assert set(plan.indexes) == {"work_issue.active", "work_issue.sized"}


def test_a_projection_population_may_only_name_a_filter() -> None:
    """A projection has no depends block, so a bare name in `from` can only be
    a typo -- and resolving it to the empty set would empty the page while
    looking like a complete one."""
    refuses(
        PROJECTION.replace("    field:", "    from live\n    field:", 1),
        "has a row for each work_issue",
    )


def test_a_projection_population_needs_a_filter_that_exists() -> None:
    refuses(
        PROJECTION.replace("    field:", "    from work_issue\n    where imaginary\n    field:", 1),
        "nor a filter over it",
    )


def test_a_projection_population_must_hold_ids_of_its_own_kind() -> None:
    """Ids from another space match no record of this kind, so every row would
    be filtered away and the page would be empty for ever, with nothing
    thrown."""
    refuses(
        PROJECTION.replace("    field:", "    from work_issue\n    where code_change.open\n    field:", 1),
        "is about code_change records",
    )


def test_a_population_refusal_reaches_the_right_operand_of_a_set_op() -> None:
    """The walker must descend both sides: checked left-only, `a or wrong`
    compiles, the union resolves against ids of another space, and the page
    is empty while looking complete -- the exact failure class every arm
    exists to refuse."""
    refuses(
        PROJECTION.replace(
            "    field:", "    from work_issue\n    where active or code_change.open\n    field:", 1
        ),
        "is about code_change records",
    )


def test_a_projection_population_refuses_an_age_filter() -> None:
    """An age bucket is resolved against the clock at reindex time, so a
    population read from one is as stale as the last reconcile -- and no
    pointer covers an index only a `from` reads, so moving the dial it names
    would change nothing until the next full sync."""
    refuses(
        PROJECTION.replace("    field:", "    from work_issue\n    where stuck\n    field:", 1),
        "keeps rows by age",
    )


# ------------------------------------------------------------- summary --

SUMMARY = (
    PROJECTION
    + """
# The backlog, in one row.
summarise work_issue.backlog over work_issue.item:
    count items
    count items_stuck where stuck == 1
    total days_waiting in days = age_days where stuck == 1
    value:
        verdict =
            when items_stuck > 0 then "attention"
            otherwise "clear"
    flag backlog-stuck when items_stuck > 0:
        label "Stuck work"
        detail "{items_stuck} {items_stuck|item is:items are} sat still"
        severity attention
"""
)


def test_a_summary_compiles_over_its_projection() -> None:
    lib = compile_ok(SUMMARY)
    plan = lib.summary("work_issue.backlog")
    assert plan is not None
    assert [n for n, _ in plan.counts] == ["items", "items_stuck"]


def test_a_summary_hashes_its_projections_version() -> None:
    """Rename what a row value means and every count moves, so a version that
    did not follow would claim nothing had changed."""
    first = compile_ok(SUMMARY).summary("work_issue.backlog")
    second = compile_ok(SUMMARY.replace("age_days >= 14", "age_days >= 99")).summary(
        "work_issue.backlog"
    )
    assert first is not None and second is not None
    assert first.version != second.version


def test_a_projection_with_no_population_keeps_its_historic_version() -> None:
    """The `from_indexes` key is dropped from the hash when there is no
    `from` (`canonical` drops None-valued keys), so every projection and
    summary written before populations existed keeps its version -- pinned as
    literals, because the alternative is every deployed library.json moving
    for no semantic reason and nothing here noticing.

    The pins moved once, deliberately: this fixture used to read
    `thresholds.longWipDays` and now writes the number, which is a change to
    what the definition says and so a change to what it hashes. That is the
    pin doing its job rather than failing at it."""
    lib = compile_ok(SUMMARY)
    item = lib.projection("work_issue.item")
    backlog = lib.summary("work_issue.backlog")
    assert item is not None and backlog is not None
    assert item.version == "309bfe9aceb7", "the pre-population hash of PROJECTION"
    assert backlog.version == "cbf1b637abfa", "the pre-population hash of SUMMARY"


def test_a_projection_population_is_part_of_its_version() -> None:
    """Which records get a row is what the projection *means*, and the summary
    follows through its projection's version because every count is over the
    population."""
    first = compile_ok(SUMMARY)
    second = compile_ok(
        SUMMARY.replace("    field:", "    from work_issue\n    where active\n    field:", 1)
    )
    for name, fp, sp in (
        ("work_issue.item", first.projection("work_issue.item"), second.projection("work_issue.item")),
        ("work_issue.backlog", first.summary("work_issue.backlog"), second.summary("work_issue.backlog")),
    ):
        assert fp is not None and sp is not None
        assert fp.version != sp.version, f"{name} kept its version across a population change"


def test_redefining_an_index_a_population_reads_moves_the_projections_version() -> None:
    """Hashed by name alone, an index redefinition would change which records
    get a row while library.json -- the review surface -- showed untouched
    projection and summary versions, and the wire claimed nothing had moved.
    A live reading hashes its index specs for exactly this reason; the
    population does the same."""
    with_from = SUMMARY.replace("    field:", "    from work_issue\n    where active\n    field:", 1)
    first = compile_source(BASE + with_from)
    second = compile_source(
        BASE.replace(
            "filter work_issue.active where active == true",
            "filter work_issue.active where active == false",
        )
        + with_from
    )
    for name, fp, sp in (
        ("work_issue.item", first.projection("work_issue.item"), second.projection("work_issue.item")),
        ("work_issue.backlog", first.summary("work_issue.backlog"), second.summary("work_issue.backlog")),
    ):
        assert fp is not None and sp is not None
        assert fp.version != sp.version, (
            f"{name} kept its version while the population's index changed meaning"
        )


def test_a_population_indexes_label_does_not_move_a_version() -> None:
    """The control: a label is prose."""
    with_from = SUMMARY.replace("    field:", "    from work_issue\n    where active\n    field:", 1)
    first = compile_source(BASE + with_from).projection("work_issue.item")
    second = compile_source(
        BASE.replace(
            "filter work_issue.active where active == true",
            'filter work_issue.active where active == true label "underway"',
        )
        + with_from
    ).projection("work_issue.item")
    assert first is not None and second is not None
    assert first.version == second.version


# -------------------------------------------------------------- scoped by --

SCOPED_BASE = (
    """

# The five slowest-to-merge open changes, for one repo and one month.
projection code_change.oldest_by_repo_month scoped by repoId, month(createdAt):
    from code_change
    where open
    field:
        key = title as text
        opened = createdAt as date
        wait_seconds = waitSeconds as number
    order by wait_seconds descending
    limit 5
"""
)


def test_a_projection_may_be_scoped_by_a_composite_index() -> None:
    """The plan carries the index name, and it joins `from`'s indexes in
    `plan.indexes` -- the staleness gate that guards `from`'s buckets has to
    guard this one's the same way, since a request resolves a bucket through
    it exactly as `_population` resolves one through a `from` index."""
    lib = compile_ok(SCOPED_BASE)
    plan = lib.projection("code_change.oldest_by_repo_month")
    assert plan is not None
    assert plan.scoped_by == "code_change.by(repoId, month(createdAt))"
    assert "code_change.by(repoId, month(createdAt))" in plan.indexes


def test_scoped_by_refuses_a_single_bucket_filter() -> None:
    """`code_change.open` holds one bucket for everybody -- there is no
    subject dimension in it at all, so `?subject=` would resolve to a key
    nothing was ever bucketed under."""
    refuses(
        SCOPED_BASE.replace("repoId, month(createdAt):", "open:"),
        "names whose page it is and which period",
    )


def test_scoped_by_refuses_a_fan_out_index_with_no_calendar_part() -> None:
    """`code_change.by_source` fans by `connectionId` alone -- a subject with
    no period beside it, so a window argument would have nothing to resolve
    against."""
    refuses(
        SCOPED_BASE.replace("repoId, month(createdAt):", "repoId:"),
        "names whose page it is and which period",
    )


def test_scoped_by_refuses_the_parts_written_backwards() -> None:
    """The first part is what `?subject=` names; a calendar rule there would
    make the request supply a period where the engine expects a plain id."""
    refuses(
        SCOPED_BASE.replace("repoId, month(createdAt):", "month(createdAt), repoId:"),
        "starts with a time",
    )


def test_scoped_by_refuses_a_day_grain() -> None:
    """A scoped page is asked for at week, month or quarter grain -- the
    grains a dashboard actually pages through -- not day."""
    refuses(
        SCOPED_BASE.replace("repoId, month(createdAt):", "repoId, day(createdAt):"),
        "`week(...)`, a `month(...)` or a `quarter(...)`",
    )


def test_scoped_by_refuses_a_subject_read_calendar() -> None:
    """A scoped request is a bare `?subject=` id, not a stored record --
    there is nothing to read a zone off before the bucket is even resolved,
    so the period has to be cut in one calendar for everybody."""
    refuses(
        SCOPED_BASE.replace("repoId, month(createdAt):", "repoId, month(createdAt) in team_person.timezone:"),
        "cannot be cut on their own calendar",
    )


def test_scoped_by_index_is_part_of_the_projections_version() -> None:
    """Two projections that read different scoping indexes are two different
    pages, so citing them identically would let a caller compare a page over
    one bucket rule against a page over another without either side able to
    tell."""
    second = SCOPED_BASE.replace("repoId, month(createdAt):", "connectionId, month(createdAt):")
    first_plan = compile_ok(SCOPED_BASE).projection("code_change.oldest_by_repo_month")
    second_plan = compile_ok(second).projection("code_change.oldest_by_repo_month")
    assert first_plan is not None and second_plan is not None
    assert first_plan.version != second_plan.version


def test_a_summary_may_not_shadow_a_row_value() -> None:
    """One word would otherwise mean one row in one line and the whole
    population in the next, whichever way it resolved."""
    refuses(
        PROJECTION
        + """
# d
summarise work_issue.shadow over work_issue.item:
    count stuck
""",
        "already a value of",
    )


def test_a_summary_total_may_only_add_up_a_number() -> None:
    refuses(
        PROJECTION
        + """
# d
summarise work_issue.badtotal over work_issue.item:
    total keys in count = key
""",
        "Only a number may be summed",
    )


def test_a_summary_value_may_not_read_a_row_value() -> None:
    """A row value is one number per record and the summary holds hundreds, so
    a name that resolves per row has no single value here."""
    refuses(
        PROJECTION
        + """
# d
summarise work_issue.leaky over work_issue.item:
    count items
    value:
        wrong in count = age_days + 1
""",
        "which nothing binds",
    )


def test_a_summary_needs_a_projection_that_exists() -> None:
    refuses(
        """
# d
summarise work_issue.orphan over work_issue.nothing:
    count items
""",
        "there is no projection called",
    )


# ------------------------------------------------------------ namespace --


def test_two_declarations_may_not_share_a_name() -> None:
    """A citation is name@version, so two definitions under one name make it
    ambiguous -- and the Data screen addresses a definition by name alone."""
    refuses(
        """
# d
figure team_person.wip:
    display "x"
    select count(*)
    from work_issue
    group by assigneeAccountId through team_person.accounts.accountId
""",
        "already a figure",
    )


# -------------------------------------------------------------- version --


def test_prose_does_not_move_a_version() -> None:
    """Fixing a typo in an explanation must not fork a version and recompute
    three hundred values."""
    first = compile_ok().figure("team_person.wip")
    second = compile_source(BASE.replace("In progress.", "In progress, reworded.")).figure(
        "team_person.wip"
    )
    assert first is not None and second is not None
    assert first.version == second.version


def test_an_index_definition_moves_the_version_of_every_figure_that_reads_it() -> None:
    """Changing what an index *means* changes what the figure counts, even
    though the figure's own text is untouched."""
    first = compile_ok().figure("team_person.wip")
    second = compile_source(
        BASE.replace('filter work_issue.active where active == true', 'filter work_issue.active where active == false')
    ).figure("team_person.wip")
    assert first is not None and second is not None
    assert first.version != second.version


def test_an_index_label_does_not_move_a_version() -> None:
    """The control for the test above: a label is prose."""
    first = compile_ok().figure("team_person.wip")
    second = compile_source(
        BASE.replace(
            "filter work_issue.active where active == true",
            'filter work_issue.active where active == true label "underway"',
        )
    ).figure("team_person.wip")
    assert first is not None and second is not None
    assert first.version == second.version


def test_a_rollup_hashes_its_sources_version() -> None:
    """Redefine the parts and the total must rebuild too, or it reads a number
    derived from a definition that no longer exists, for ever, with the
    corrected parts printed underneath it."""
    body = """
# d
figure team_person.pairs:
    display "{team_person} in {data_connection}"
    select count(*)
    from code_change
    where KEPT
    group by authorAccountId through team_person.accounts.accountId, connectionId as data_connection

# d
figure team_person.total:
    display "x"
    select sum(team_person.pairs)
"""
    a = compile_ok(body.replace("KEPT", "open")).figure("team_person.total")
    b = compile_ok(body.replace("KEPT", "not open")).figure("team_person.total")
    assert a is not None and b is not None
    assert a.version != b.version


def test_a_readings_band_ladder_is_hashed() -> None:
    """A reading that starts banding differently is a different definition.

    This used to be a test about the band's *unit* -- the same threshold in
    minutes was a band 1,440 times tighter, under a version claiming nothing
    moved. The unit existed because a dial is a bare number that does not know
    what it measures; a ladder compares against a figure or a literal written
    in the reading's own terms, so there is no unit left to get wrong, and what
    is hashed is the comparison itself.
    """
    body = """
# d
reading team_person.to_merge(range):
    display "x"
    band:
        when value > THRESHOLD then "over"
        otherwise "ok"
    select mean
    from team_person.time_to_merge
"""
    a = compile_ok(body.replace("THRESHOLD", "7 days")).reading("team_person.to_merge")
    b = compile_ok(body.replace("THRESHOLD", "1 days")).reading("team_person.to_merge")
    assert a is not None and b is not None
    assert a.version != b.version

    # And the scale is a spelling, not a semantic: the same span written two
    # ways is the same threshold, so the hash must not fork on how it was
    # said. (It cannot -- the scale is folded to seconds before hashing --
    # and a reader has to be able to rely on that to write `168 hours`.)
    same = compile_ok(body.replace("THRESHOLD", "168 hours")).reading(
        "team_person.to_merge"
    )
    assert same is not None and same.version == a.version


def test_the_default_statistic_written_out_is_the_same_definition() -> None:
    """The control: `mean` is what an unwritten `on` means, so writing it out
    is the same definition and every reading banded before `on` existed keeps
    its version."""
    body = """
# d
reading team_person.to_merge(range):
    display "x"
    band ON:
        when value > 7 days then "over"
        otherwise "ok"
    select mean
    from team_person.time_to_merge
"""
    a = compile_ok(body.replace("ON", "")).reading("team_person.to_merge")
    b = compile_ok(body.replace("ON", "on mean")).reading("team_person.to_merge")
    assert a is not None and b is not None
    assert a.version == b.version


# ------------------------------------------------------------------ band --
#
# A band was a figure of its own for one release -- a `level`-unit figure
# combining the one below it -- and the board found the pair by scanning the
# library at serve time. So the word on screen came from a definition the page
# never named, and the page showing the formula did not contain it. Reported as
# *"where the hell is band coming from and why isn't it in the figure
# definition"*.
#
# Folding it in is only an improvement if it cannot quietly become a second
# calculation inside the first. Each refusal below compiles as something
# plausible without it.

BANDED = """
# A count with a band.
figure team_person.banded:
    display "x"
    select count(*)
    from work_issue
    where active
    group by assigneeAccountId through team_person.accounts.accountId

    band:
        when value >= 5 then "over"
        otherwise "ok"
"""


def test_a_figure_carries_its_own_band() -> None:
    lib = compile_ok(BANDED)
    plan = lib.figure("team_person.banded")
    assert plan is not None
    assert plan.band is not None
    # Still a count. The band is a second answer about the number, not a
    # change to what the number is -- a unit of `level` here would tell every
    # renderer downstream to stop formatting it as a quantity.
    assert plan.unit == "count"
    # A literal threshold reads no figure. `band_reads` is what the serving
    # side follows to notice a goal moving, so an empty tuple here is the
    # claim that this band depends on nothing but its own value.
    assert plan.band_reads == ()


def test_a_band_reads_nothing_but_the_figures_own_value() -> None:
    """`mine` is a set this figure genuinely has. Reading it here would make the
    band a second calculation over the same population, sharing the first one's
    name and version and appearing on screen as a word in a Band column."""
    refuses(
        BANDED.replace("when value >=", "when mine >="),
        "The only thing in scope here",
    )


def test_a_band_must_answer_a_word() -> None:
    """A rung answering a number is a second figure written inside the first,
    and it reaches a screen as an unexplained integer in a column of words."""
    refuses(BANDED.replace('then "over"', "then 3"), "must answer a word")


def test_a_band_may_not_name_a_dial() -> None:
    """A dial is a control outside the fact stream: the one number on a card
    that no evidence can explain. The refusal carries the rewrite, because an
    author staring at a working definition needs to be told what to write
    instead."""
    refuses(
        BANDED.replace("5", "thresholds.wip.over"),
        "tenant dial",
        "figure",
    )


def test_a_word_cannot_be_banded() -> None:
    """There is nothing to compare a word against, so every subject would fall
    through to the bottom rung -- a whole board banded comfortable, silently."""
    refuses(
        """
# d
figure team_person.worded:
    display "x"
    select
        when team_person.wip >= 5 then "over"
        otherwise "ok"

    band:
        when value == "over" then "over"
        otherwise "ok"
""",
        "cannot be banded",
    )


def test_a_list_figure_cannot_be_banded() -> None:
    """A list has no single value for a rung to compare, so `band_of` answers
    nothing for every row -- a whole board of measured values chipped
    "unknown", under `banded: true`, which reads as data trouble rather than
    an authoring mistake. The old guard checked the *unit*, and a list figure's
    unit is the unit of its members ("duration"), so it never fired."""
    refuses(
        """
# d
figure team_person.listed:
    display "x"
    select list(mergedAt - createdAt)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt)

    band:
        when value >= 3600 then "slow"
        otherwise "ok"
""",
        "cannot be banded",
    )


def test_the_band_is_in_the_version_and_costs_nothing_to_change() -> None:
    """A figure that starts banding differently is a different definition: the
    band is one of the answers it gives. It is free to move -- a band is
    evaluated on read and stored nowhere, so a new version invalidates nothing.
    """
    plain = compile_ok(BANDED.split("    band:")[0]).figure("team_person.banded")
    banded = compile_ok(BANDED).figure("team_person.banded")
    moved = compile_ok(BANDED.replace('otherwise "ok"', 'otherwise "fine"')).figure(
        "team_person.banded"
    )
    assert plain is not None and banded is not None and moved is not None
    assert plain.version != banded.version
    assert banded.version != moved.version


def test_a_figure_written_before_bands_existed_keeps_its_version() -> None:
    """The control on the rule above. Hashed absent-unless-declared, so adding
    the construct rebuilt nothing on any board -- if this ever fails, a release
    silently recomputed every value on every tenant."""
    lib = compile_ok()
    plan = lib.figure("team_person.wip")
    assert plan is not None
    assert plan.band is None
    # The hash of a figure with no band must not mention one at all.
    assert plan.version == compile_ok().figure("team_person.wip").version


def test_a_projection_may_bind_a_bands_word_beside_its_number() -> None:
    lib = compile_ok(
        BANDED
        + """
# d
projection team_person.card:
    field:
        name = display_name as text
    read:
        n = team_person.banded
        b = band of team_person.banded
    value:
        score in count =
            when b == "over" then 2
            otherwise 0
"""
    )
    plan = lib.projection("team_person.card")
    assert plan is not None
    assert ("n", "team_person.banded", "count", False) in plan.reads
    assert ("b", "team_person.banded", "level", True) in plan.reads


def test_a_projection_may_not_bind_the_band_of_a_figure_that_has_none() -> None:
    """Every row would bind nothing under that name, so every rung testing it
    would stop and every flag gated on it would never fire -- a column of dashes
    and a page that is silently short."""
    refuses(
        """
# d
projection team_person.card:
    field:
        name = display_name as text
    read:
        b = band of team_person.wip
""",
        "declares no band",
    )


def test_every_compile_refusal_is_a_definition_error() -> None:
    """The public contract for an embedding host: one except clause catches a
    definition that cannot load, whichever layer refused it. Without a shared
    base, a host guards its boot path with `except CheckError` and a missing
    colon -- which fails one layer earlier, in the parser -- crashes straight
    through the guard it thought it had."""
    # Imported from the package root deliberately: the *public* surface is
    # what a host writes its except clause against.
    from uratori import DefinitionError

    with pytest.raises(DefinitionError) as syntax:
        compile_source("this is not a definition\n")
    assert isinstance(syntax.value, SyntaxError_)
    assert "line 1" in str(syntax.value)

    with pytest.raises(DefinitionError) as meaning:
        compile_source("filter nothing.here where a == 1\n")
    assert isinstance(meaning.value, CheckError)


# ---------------------------------------------------------------- prose --

# A declaration's explanation is written as `#` comment lines directly above
# it -- one spelling for all six kinds, and the block below the header holds
# nothing but the directives a reviewer came to check. The docstring-inside
# spelling is gone: prose buried in the block hid the directives it sat among.

EXPLAINED = """
filter work_issue.active where active == true

# How much is in flight right now.
figure team_person.wip:
    display "{team_person} wip"
    select count(*)
    from work_issue
    where active
    group by assigneeAccountId through team_person.accounts.accountId
"""


def test_the_comment_above_a_figure_is_its_customer_facing_doc() -> None:
    """The explanation is served wherever the number is cited; a parser that
    dropped it with the other comments would render every citation blank."""
    figure = compile_source(EXPLAINED).figure("team_person.wip")
    assert figure is not None
    assert figure.doc == "How much is in flight right now."


def test_a_docstring_inside_the_block_is_refused_with_directions() -> None:
    """The old spelling. Refused by name rather than left to shatter into
    string tokens, so a migrating author is told where the prose now lives
    instead of being told about an unterminated string."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(
            EXPLAINED.replace(
                '    display "{team_person} wip"',
                '    \"\"\"In progress.\"\"\"\n    display "{team_person} wip"',
            )
        )
    assert "not inside the block" in caught.value.message


def test_a_figure_with_no_explanation_is_refused() -> None:
    """The explanation is the customer-facing definition; a figure nobody can
    read is the thing this language exists to prevent, and it must fail at
    compile time rather than render a bare name on screen."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(EXPLAINED.replace("# How much is in flight right now.\n", ""))
    assert "team_person.wip" in caught.value.message
    assert "#" in caught.value.message


@pytest.mark.parametrize(
    ("what", "declaration"),
    [
        (
            "reading team_person.to_merge",
            """
reading team_person.to_merge(range):
    display "x"
    select mean
    from team_person.time_to_merge
""",
        ),
        (
            "projection work_issue.item",
            """
projection work_issue.item:
    field:
        key = key as text
""",
        ),
        (
            "summarise work_issue.backlog",
            """
# One row per issue.
projection work_issue.item:
    field:
        key = key as text

summarise work_issue.backlog over work_issue.item:
    count items
""",
        ),
    ],
)
def test_every_rendered_kind_requires_an_explanation(what: str, declaration: str) -> None:
    """All four rendered kinds, not just figures: each is served to a reader,
    so each unexplained one is refused naming itself. (The summarise case
    carries an explained projection, so only the summary is at fault -- and
    the refusal must be the explanation one, not a dangling reference.)"""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(BASE + declaration)
    assert what.split()[-1] in caught.value.message
    assert "no explanation" in caught.value.message


def test_the_explanation_may_sit_one_blank_line_up_but_not_two() -> None:
    """One blank line is how people naturally space a file, and v1 measured
    what refusing it cost: a third of its declarations rendered bare with the
    explanation stranded just above. Two blanks is a detached paragraph, and
    silently adopting it would attach prose the author never aimed here."""
    one = EXPLAINED.replace(
        "# How much is in flight right now.\nfigure",
        "# How much is in flight right now.\n\nfigure",
    )
    spaced = compile_source(one).figure("team_person.wip")
    assert spaced is not None
    assert spaced.doc == "How much is in flight right now."

    two = EXPLAINED.replace(
        "# How much is in flight right now.\nfigure",
        "# How much is in flight right now.\n\n\nfigure",
    )
    with pytest.raises(SyntaxError_):
        compile_source(two)


def test_a_file_banner_is_not_an_explanation() -> None:
    """A build that concatenates .fig files draws a `# ---- name.fig ----`
    rule between them; without this, the first figure of every file would
    adopt the previous file's banner as its own explanation."""
    with pytest.raises(SyntaxError_):
        compile_source(
            EXPLAINED.replace("# How much is in flight right now.", "# ---- board.fig ----")
        )


def test_comment_lines_join_as_one_explanation() -> None:
    stacked = EXPLAINED.replace(
        "# How much is in flight right now.",
        "# How much is in flight right now.\n# Only active work counts.",
    )
    figure = compile_source(stacked).figure("team_person.wip")
    assert figure is not None
    assert figure.doc == "How much is in flight right now.\nOnly active work counts."


def test_the_served_prose_and_formula_split_holds_for_comment_explanations() -> None:
    """`declaration_prose` is what a Data screen shows as the meaning and
    `declaration_source` is the formula: the explanation must land in the
    first and stay out of the second, or the reviewer reads prose where they
    came for arithmetic."""
    from uratori.lang.source import declaration_prose, declaration_source

    lib = compile_source(EXPLAINED)
    assert declaration_prose(lib, "team_person.wip") == "How much is in flight right now."
    formula = declaration_source(lib, "team_person.wip") or ""
    assert "select count(*)" in formula
    assert "How much is in flight" not in formula
    assert "display" not in formula


def test_every_rendered_kind_carries_its_comment_as_its_doc() -> None:
    """Attachment, not just refusal, for all four kinds -- with distinct texts
    so a cross-wire (every kind served the figure's prose) fails too. Also the
    control for the refusal test above: explained, all of these compile."""
    lib = compile_source(
        BASE
        + """
# Days to land a change.
reading team_person.to_merge(range):
    display "x"

    select mean
    from team_person.time_to_merge

# One row per issue.
projection work_issue.item:
    field:
        key = key as text

# The backlog, in one row.
summarise work_issue.backlog over work_issue.item:
    count items
"""
    )
    reading = lib.reading("team_person.to_merge")
    projection = lib.projection("work_issue.item")
    summary = lib.summary("work_issue.backlog")
    assert reading is not None and projection is not None and summary is not None
    assert reading.doc == "Days to land a change."
    assert projection.doc == "One row per issue."
    assert summary.doc == "The backlog, in one row."


def test_an_index_may_not_take_a_figures_name() -> None:
    """One namespace covers all six kinds, not just the four rendered ones. An
    index shadowing a figure splits the citation: the source pane, addressed
    by name alone, would serve the index's one-liner where the figure's
    formula belongs, beside prose that came from the figure."""
    refuses(
        "\nfilter team_person.wip where active == true\n",
        "team_person.wip",
        "already",
    )


def test_a_paragraph_break_is_a_bare_hash_not_a_blank_line() -> None:
    """`#` on its own line is the paragraph spelling. A blank LINE inside the
    run ends it -- the detached upper half is silently not prose -- and both
    halves are pinned here so a future "cross blanks anywhere" relaxation has
    to declare itself."""
    joined = EXPLAINED.replace(
        "# How much is in flight right now.",
        "# How much is in flight right now.\n#\n# Only active work counts.",
    )
    two_paragraphs = compile_source(joined).figure("team_person.wip")
    assert two_paragraphs is not None
    assert two_paragraphs.doc == "How much is in flight right now.\n\nOnly active work counts."

    split = EXPLAINED.replace(
        "# How much is in flight right now.",
        "# A stranded first paragraph.\n\n# How much is in flight right now.",
    )
    one_paragraph = compile_source(split).figure("team_person.wip")
    assert one_paragraph is not None
    assert one_paragraph.doc == "How much is in flight right now."


def test_a_dashed_aside_is_prose_but_a_dash_rule_is_not() -> None:
    """`# --- see the note below` is somebody's writing; `# ----------` and
    `# ---- board.fig ----` are rules. A banner pattern that swallowed any
    three dashes refused explanations that start with a dash -- with a message
    telling the author to write exactly what they had written."""
    aside = EXPLAINED.replace(
        "# How much is in flight right now.", "# --- see the note below"
    )
    figure = compile_source(aside).figure("team_person.wip")
    assert figure is not None
    assert figure.doc == "--- see the note below"

    for rule in ("# ----------", "# ---- board.fig ----", "# ------------- reviews --"):
        with pytest.raises(SyntaxError_):
            compile_source(
                EXPLAINED.replace("# How much is in flight right now.", rule)
            )


def test_the_two_refusals_say_what_the_docs_quote() -> None:
    """docs/language.md quotes both messages verbatim, so the wording is the
    contract: rewording either must force the doc quote to move with it."""
    with pytest.raises(SyntaxError_) as no_prose:
        compile_source(EXPLAINED.replace("# How much is in flight right now.\n", ""))
    assert no_prose.value.message == (
        "figure team_person.wip has no explanation. Write `#` comment lines directly "
        "above the declaration -- they are the customer-facing definition, rendered "
        "wherever the number is cited, and a figure nobody can read is the thing "
        "this language exists to prevent. (A `# ----` rule line is a file banner, "
        "not prose.)"
    )

    with pytest.raises(SyntaxError_) as inside:
        compile_source('figure a.b:\n    """d"""\n')
    assert inside.value.message == (
        "a docstring. A declaration's explanation is written as `#` comment lines "
        "directly above it, not inside the block"
    )


def test_an_indexs_comment_serves_as_prose_without_being_required() -> None:
    """Indexes and measures are plumbing: their comment is documentation when
    present and an honest empty string when not -- never a refusal."""
    from uratori.lang.source import declaration_prose

    lib = compile_source(
        EXPLAINED.replace(
            "filter work_issue.active where active == true",
            "# Only work someone is actively doing.\n"
            "filter work_issue.active where active == true",
        )
    )
    assert (
        declaration_prose(lib, "work_issue.active") == "Only work someone is actively doing."
    )
    assert declaration_prose(lib, "work_issue.by(assigneeAccountId through team_person.accounts.accountId)") == ""


def test_a_full_width_comment_inside_a_block_does_not_truncate_the_served_formula() -> None:
    """The lexer skips a column-0 comment wherever it sits, so the block
    continues past it -- and the source pane must agree, or it serves a
    formula with its calculate silently missing. The trailing case is the
    control: the NEXT declaration's explanation is not this block's tail."""
    from uratori.lang.source import declaration_source

    lib = compile_source(
        EXPLAINED.replace("    where", "# only active work counts here\n    where")
        + "\n# About sizing.\nfilter work_issue.sized where estimateSeconds is set\n"
    )
    formula = declaration_source(lib, "team_person.wip") or ""
    assert "where active" in formula
    assert "About sizing." not in formula


# ---------------------------------------------------------- sub-day grain --

# A composite whose tail is a quarter-hour rather than a day, and a count
# figure over it. Every test below builds on these two.
QUARTER = """

# d
figure team_person.merge_rate:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, 15 minutes(mergedAt)
"""


def test_a_sub_day_truncation_is_the_figures_grain() -> None:
    """The control for everything in this section: `by 15 minutes` and
    `by minute` compile, carry the zone a day does, and mark the figure as
    keyed by that grain -- which is what decides everything a reading may do
    over it."""
    lib = compile_ok(
        QUARTER
        + """

# d
figure team_person.merge_minutes:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, minute(mergedAt)
"""
    )
    quarters = lib.figure("team_person.merge_rate")
    minutes = lib.figure("team_person.merge_minutes")
    assert quarters is not None and quarters.grain == "15 minutes"
    assert minutes is not None and minutes.grain == "minute"
    day = lib.figure("team_person.time_to_merge")
    assert day is not None and day.grain == "day"
    plain = lib.figure("team_person.wip")
    assert plain is not None and plain.grain is None


def cut_by(rule: str) -> str:
    return f"""
# d
figure team_person.cut_count:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, {rule}
"""


def test_a_grain_nobody_asked_for_is_refused_by_name() -> None:
    """A bucket rule decides how many values a figure has, so each one is a
    product decision rather than a convenience -- the calendar grains are a
    closed list, and five-minute buckets are not on it."""
    with pytest.raises(SyntaxError_) as caught:
        compile_ok(cut_by("5 minutes(mergedAt)"))
    assert "not a bucket rule" in caught.value.message

    with pytest.raises(SyntaxError_) as caught:
        compile_ok(cut_by("fortnight(mergedAt)"))
    assert '"fortnight" is not a way to cut time' in caught.value.message
    assert "`week(...)`" in caught.value.message


def test_the_calendar_grains_are_declarable_and_are_the_figures_sequence() -> None:
    """`by hour`, `by week`, `by month` and `by quarter` are stored grains
    beside `by day`: the one place calendar vocabulary belongs, because the
    rule decides what a stored value means and is hashed here. A coarser
    figure beside a finer one is two declarations with two names -- never
    one figure re-sliced at read time -- and a reading's integer window
    walks whichever sequence its figure declared."""
    lib = compile_ok(
        """

# d
figure team_person.merges_hourly:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, hour(mergedAt)

# d
figure team_person.merges_weekly:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, week(mergedAt)

# d
figure team_person.merges_monthly:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, month(mergedAt)

# d
figure team_person.merges_quarterly:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, quarter(mergedAt)
"""
    )
    for name, grain in (
        ("team_person.merges_hourly", "hour"),
        ("team_person.merges_weekly", "week"),
        ("team_person.merges_monthly", "month"),
        ("team_person.merges_quarterly", "quarter"),
    ):
        plan = lib.figure(name)
        assert plan is not None and plan.grain == grain, name


def test_an_ordinal_weekday_rule_parses_and_is_the_figures_sequence() -> None:
    """`by first monday of month` is the selective family: sparse day
    buckets, one per month at most, and the figure's grain is the rule's
    own text so a window over it walks first-Mondays."""
    lib = compile_ok(
        """

# d
figure team_person.first_monday_merges:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, first monday of month(mergedAt)
"""
    )
    plan = lib.figure("team_person.first_monday_merges")
    assert plan is not None and plan.grain == "first monday of month"


def test_an_ordinal_rule_is_spelled_exactly_or_refused_with_directions() -> None:
    """The family is spelled one way -- `<first..fifth> <weekday> of month` --
    and each way of getting it wrong must say what the right spelling is.

    The message is the assertion, not the raise. A bare `pytest.raises` here
    could not fail if every one of these degraded to a generic keyword error,
    which is what two of them did: `of year` and a missing `of` fall out of
    the keyword expectations rather than the rule's own refusal.
    """
    for wrong, expected in (
        # The rule's own refusal fires and names the whole spelling.
        ("first blursday of month(mergedAt)", "first monday of month"),
        # These three miss the word the grammar is looking for, and the
        # refusal is allowed to be the keyword's -- but it must still name
        # what it wanted, or an author sees only that something is wrong.
        ("sixth monday of month(mergedAt)", 'got "monday"'),
        ("first friday of year(mergedAt)", '"month"'),
        ("first tuesday month(mergedAt)", '"of"'),
    ):
        with pytest.raises(SyntaxError_) as caught:
            compile_ok(cut_by(wrong))
        assert expected in caught.value.message, (wrong, caught.value.message)


def test_an_ordinal_rules_zone_must_be_a_bucket_setting() -> None:
    """The selective rules sit exactly where the grains sit: `in <setting>`
    names whose calendar decides which month a day belongs to, and turning
    that dial re-buckets history -- so only a bucket setting may sit there.
    (The moment requirement is checked against a declared world in
    test_facts.)"""
    refuses(
        cut_by("first monday of month(mergedAt) in nowhere.zone"),
        "not a fact kind",
    )


def test_a_series_grouping_is_retired_toward_a_coarser_declaration() -> None:
    """`series(...) by hour` regrouped stored buckets on the way out --
    read-time truncation under the reading's name. The coarser view is now
    its own hour-grained figure, so the clause refuses with directions, and
    a bare series is one point per stored bucket, sub-day sources
    included."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(
            BASE
            + QUARTER
            + """
# d
reading team_person.throughput(range):
    display "x"
    select series by hour
    from team_person.merge_rate
"""
        )
    assert "write a figure kept that way" in caught.value.message

    # The control: the bare series compiles over the quarter-hour figure,
    # and its points are that figure's own buckets.
    lib = compile_ok(
        QUARTER
        + """
# d
reading team_person.throughput(range):
    display "x"
    select series
    from team_person.merge_rate
"""
    )
    plan = lib.reading("team_person.throughput")
    assert plan is not None
    assert [s.fn for s in plan.calculate] == ["series"]


def test_a_minute_grain_figure_refuses_a_series() -> None:
    """Over a sparse figure a minute bucket holds one record, so the point
    *is* the record -- the raw collection the payload exists to withhold.
    The scalar statistics stay legal: they pool the window's values."""
    minute_figure = """

# d
figure team_person.merges_by_minute:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, minute(mergedAt)
"""
    refuses(
        minute_figure
        + """
# d
reading team_person.minute_rate(range):
    display "x"
    select series
    from team_person.merges_by_minute
""",
        "the record",
    )

    # The control: the same reading without the series compiles.
    lib = compile_ok(
        minute_figure
        + """
# d
reading team_person.minute_rate(range):
    display "x"
    select sum
    from team_person.merges_by_minute
"""
    )
    assert lib.reading("team_person.minute_rate") is not None


def test_a_by_clause_on_any_statistic_is_refused_with_the_retirement() -> None:
    """`series(...) by <grain>` is retired, and the parser no longer looks at
    which statistic wears the clause -- so the refusal must be the retirement,
    naming where a coarser view now lives, for a scalar as much as for a
    series.

    This test used to claim the old rule ("only a series takes a grain") and
    asserted only that "series" appeared in the message. That word survives in
    the retirement text, so it passed on a coincidence about a rule that no
    longer exists. The message is what it pins now."""
    with pytest.raises(SyntaxError_) as caught:
        compile_source(
            BASE
            + QUARTER
            + """
# d
reading team_person.throughput(range):
    display "x"
    select sum by hour
    from team_person.merge_rate
"""
        )
    message = caught.value.message
    assert "write a figure kept that way" in message, (
        "the refusal must send the author to the declaration that replaces "
        "the clause, not merely report that the clause is gone"
    )

    # And the same words for the statistic the clause was once legal on, so
    # the two spellings cannot drift into two explanations.
    with pytest.raises(SyntaxError_) as on_series:
        compile_source(
            BASE
            + QUARTER
            + """
# d
reading team_person.shape(range):
    display "x"
    select series by hour
    from team_person.merge_rate
"""
        )
    assert on_series.value.message == message.replace("`sum`", "`series`")


def test_two_series_under_one_reading_are_refused() -> None:
    """A response carries one series; two declared would mean whichever the
    serve path kept, silently. Two grains are two readings."""
    refuses(
        QUARTER
        + """
# d
reading team_person.throughput(range):
    display "x"
    select series, series
    from team_person.merge_rate
""",
        "two series",
    )


def test_a_live_reading_has_no_buckets_to_be_the_points() -> None:
    """A series' points are the stored buckets of a figure's sequence, and a
    live reading has neither figure nor sequence -- so the statistic is
    refused whole, not just a grain on it. (It once compiled bare, meaning
    nothing anything could serve.)"""
    refuses(
        """
# d
reading team_person.queue():
    display "x"
    select worst(now - requestedAt), series(now - requestedAt)
    from code_review_request
    where pending
    group by reviewerAccountId through team_person.accounts.accountId
""",
        "live",
    )

    # The control: the same reading without the series compiles -- the
    # refusal is about the series, not about live readings.
    lib = compile_ok(
        """
# d
reading team_person.queue():
    display "x"
    select count(*), worst(now - requestedAt)
    from code_review_request
    where pending
    group by reviewerAccountId through team_person.accounts.accountId
"""
    )
    assert lib.reading("team_person.queue") is not None


def test_figures_kept_by_different_times_are_never_put_side_by_side() -> None:
    """A quarter-hour has no day's value of its own, and picking one would be
    whichever the lookup happened to find."""
    refuses(
        QUARTER
        + """
# d
figure team_person.merges_a_day:
    display "x"
    select count(*)
    from code_change
    group by authorAccountId through team_person.accounts.accountId, day(mergedAt)

# d
figure team_person.mixed:
    display "x"
    select team_person.merge_rate / team_person.merges_a_day
""",
        "kept by 15 minutes",
        "kept by day",
    )


def test_a_projection_may_not_read_a_time_keyed_figure() -> None:
    """A row holds one value; a time-keyed figure has one per bucket, so every
    row would be about whichever bucket the lookup happened to find."""
    refuses(
        QUARTER
        + """
# d
projection team_person.card:
    field:
        name = display_name as text
    read:
        rate = team_person.merge_rate
""",
        "one value per",
    )


def test_the_stored_grain_is_in_the_version_hash() -> None:
    """The same figure over minutes and over quarter-hours stores values that
    mean different things; reusing them across the change would file a
    quarter's count under a minute's key."""
    minute = compile_source(
        BASE + QUARTER.replace("15 minutes(", "minute(")
    ).figure("team_person.merge_rate")
    quarter = compile_source(BASE + QUARTER).figure("team_person.merge_rate")
    assert minute is not None and quarter is not None
    assert minute.version != quarter.version


def test_a_changed_bucket_rule_moves_the_figures_version() -> None:
    """The bucket rule changes what a stored number means -- a month of
    merges filed under a day's key is a 30x error citing one hash -- so
    day, month and first-monday cuts of one group are three versions."""
    versions = {}
    for rule in ("day", "month", "quarter", "first monday of month", "second monday of month"):
        plan = compile_ok(cut_by(f"{rule}(mergedAt)")).figure("team_person.cut_count")
        assert plan is not None, rule
        versions[rule] = plan.version
    assert len(set(versions.values())) == len(versions), versions


def test_a_keyed_as_kinds_projection_may_filter_through_its_own_index() -> None:
    """`keyed as` says a kind's record keys ARE another kind's ids, so an
    index over its own records holds exactly the keys its rows carry and the
    population resolves row for row. Compared by raw kind this was refused --
    with a message claiming every row would be filtered away, the opposite of
    the truth. The id-space rule itself still stands: the test above holds a
    plain kind to it."""
    lib = compile_source(
        BASE
        + """
filter code_review.approving keyed as code_change where wasApproved == true

# The approvals on record.
projection code_review.approvals:
    from code_review
    where approving

    field:
        change = changeId as text
"""
    )
    assert lib.projection("code_review.approvals") is not None
