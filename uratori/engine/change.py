"""What the engine says changed.

**This is the keystone of v2.** v1's engine reported movements and deliberately
under-reported them: deletions produced nothing at all, and a caught exception
returned an empty list. That is why v1 could not push engine output over its
socket -- the stream was lossy, so the only safe thing to do was re-read the
whole population every sync, which is why a hand-written republishing step
existed, which is where duplicate arithmetic crept back in.

So the rules here are the ones everything else rests on:

  - **A deletion is a change.** A departed subject that vanishes silently leaves
    a screen counting somebody who is gone.
  - **A failed run raises.** It never reports "nothing changed", because
    "nothing changed" is itself information -- a run that moved nothing must stay
    distinguishable from a run that did not finish.
  - **An unchanged recompute reports nothing.** A sync in which nothing happened
    filling the log is how the log stops being read.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..lang.plan import Value


@dataclass(frozen=True)
class Change:
    figure: str
    subject: str
    """The storage key: a bare id, or `<subject>@<tail>` for a day-keyed or
    dimensioned figure."""

    kind: Literal["moved", "removed"]
    before: Value
    after: Value
    label: str
    """The subject's human-facing name, **rendered when the change happened and
    never re-derived**. A person renamed next week must not rewrite the history
    of what they moved."""

    display: str
    """The figure's own sentence, rendered the same way and for the same reason."""


@dataclass(frozen=True)
class Moved:
    """One stored row that is not what it was: its number, its evidence, its
    subject's name, or whether it is there at all. What a pass works in; a
    `Change` is the part of it worth telling anybody."""

    subject: str
    before: Value
    after: Value
    label: str
    stands: bool
    """Whether there is still a row. `after` cannot say: a stored absence and
    no row at all are both None."""
    members: tuple[str, ...] = ()
    """What a carried row cites, for a read that shows it before it is stored."""


@dataclass(frozen=True)
class Outcome:
    """What one engine run did.

    `covered` names the fact kinds this run actually read. A webhook covers
    almost nothing and a reconcile covers everything, and the difference decides
    what may be re-dated: a value whose inputs nobody looked at has not been
    confirmed unchanged, it has merely not been checked.
    """

    changes: tuple[Change, ...]
    covered: frozenset[str]
    rebuilt: tuple[str, ...]
    """Which figures were rebuilt from scratch, and why it is worth reporting:
    the observable difference between a narrow settings save and a full rebuild
    is *work*, and a figure recomputed to the value it already held writes
    nothing and reports nothing. Without this the two are indistinguishable from
    outside, and a test cannot tell them apart either."""

    reindexed: tuple[str, ...] = ()
    """Which groupings this run re-bucketed wholesale -- appended after
    `rebuilt` so an embedder constructing `Outcome` positionally keeps its
    meaning. The serving layer's reach computation starts here: a projection
    re-serves on a definition-only pass when a grouping it filters through is
    in this tuple (beside the moved-figure, moved-text and moved-dial
    checks)."""

    carried: tuple[str, ...] = ()
    """Carried figures this pass extended to the present bucket -- the
    trigger, recorded on the run log.

    Named rather than counted so "the pass ran and moved nothing" stays a
    different finding from "the pass never reached this figure". A read past
    the last pass stores nothing and never appears here, which is the
    distinction the field exists to keep: ran-versus-never-ran must not be
    something a reader has to infer from whether a bucket happens to hold a
    value.

    Appended after `reindexed` so an embedder constructing `Outcome`
    positionally keeps its meaning, exactly as `reindexed` was.
    """

    touched: frozenset[str] = frozenset()
    """Every figure with a row that is not what it was, whether or not a
    number moved. Wider than `changes` on purpose: a renamed courier, a new
    record behind the same count and a subject who has just arrived with
    nothing to show all alter an answer on somebody's screen, and none of
    them is a movement worth a line in the log."""
