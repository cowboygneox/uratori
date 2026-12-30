"""A draft read beside the taught definitions, without teaching it.

The notebook runs text nobody has saved. That text leans on the library -- a
figure being tweaked still reads the library's groups and filters -- and may
redefine parts of it, so a run compiles one source made of both: the draft's
declarations, and every taught declaration the draft does not replace.

Two things make that more than a concatenation:

- **A figure may only read one declared earlier**, so replacing a figure in the
  draft while a taught one between them reads it needs the blocks put in
  dependency order. Groups, filters and measures go first and need no order;
  what answers by name follows, each after whatever it reads.
- **Every line has to find its way home.** A refusal or a step points at a
  line, and the reader's lines are the draft's, not the assembled source's.

Only the taught answers the draft actually reaches are compiled in. The rest
would be computed for nothing, and one of them refusing to compile beside a
half-finished draft is news for the save, not for the run.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from .ast import (
    BundleDecl,
    Decl,
    DurationMeasure,
    FieldMeasure,
    FigureDecl,
    IndexDecl,
    MomentMeasure,
    ProjectDecl,
    ReadingDecl,
    SummariseDecl,
)
from .lex import DefinitionError, _is_prose
from .parse import parse

_NAME = re.compile(r'"(?:\\.|[^"\\])*"|#.*|([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)')
"""Dotted names, with strings and comments matched first so that a name inside
either is skipped: prose that mentions a figure does not depend on it."""

_PARTS = (IndexDecl, DurationMeasure, FieldMeasure, MomentMeasure)
_ANSWERS = (FigureDecl, ReadingDecl, ProjectDecl, SummariseDecl, BundleDecl)
"""What answers under its own name. Each may read others of these, so they are
the ones put in dependency order, and only the ones a draft reaches."""


class DraftError(DefinitionError):
    """A draft the notebook cannot run, though it may be sound definitions."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.line = line


@dataclass(frozen=True)
class Origin:
    """Where one line of an assembled source came from."""

    declaration: str
    line: int
    drafted: bool


@dataclass(frozen=True)
class Assembled:
    source: str
    origins: tuple[Origin | None, ...]
    asked: tuple[str, ...]
    """What the draft is asking for, in the order written: everything in it
    that answers by name, or its groups, filters and measures when that is all
    it holds."""

    drafted: frozenset[str] = field(default_factory=frozenset)

    def origin(self, line: int | None) -> Origin | None:
        if line is None or not 1 <= line <= len(self.origins):
            return None
        return self.origins[line - 1]


@dataclass(frozen=True)
class _Block:
    decl: Decl
    start: int
    """First line, 1-based, including the comment that explains it."""

    end: int
    """Last line, inclusive, with trailing blanks and the next block's prose shed."""

    text: tuple[str, ...]
    drafted: bool
    notes: tuple[str, ...] = ()
    """Comments above that explain no declaration: banners and loose notes."""

    @property
    def names(self) -> frozenset[str]:
        found: set[str] = set()
        for line in self.text:
            found |= {m.group(1) for m in _NAME.finditer(line) if m.group(1)}
        return frozenset(found - {self.decl.name})


def _blocks(source: str, *, drafted: bool) -> list[_Block]:
    lines = source.split("\n")
    decls = sorted(parse(source).decls, key=lambda d: d.line)
    out: list[_Block] = []
    for at, decl in enumerate(decls):
        start = decl.line
        # The explanation may sit one blank line above its header, and a banner
        # is never part of it: the same two rules `lex.prose_above` reads by.
        if start > 2 and not lines[start - 2].strip() and _is_prose(lines[start - 3]):
            start -= 1
        while start > 1 and _is_prose(lines[start - 2]):
            start -= 1
        limit = decls[at + 1].line - 1 if at + 1 < len(decls) else len(lines)
        end = limit
        while end > decl.line and (
            not lines[end - 1].strip() or lines[end - 1].startswith("#")
        ):
            end -= 1
        since = out[-1].end if out else 0
        notes = tuple(line for line in lines[since : start - 1] if line.startswith("#"))
        out.append(_Block(decl, start, end, tuple(lines[start - 1 : end]), drafted, notes))
    return out


def _draft_blocks(draft: str) -> list[_Block]:
    blocks = _blocks(draft, drafted=True)
    seen: set[str] = set()
    for block in blocks:
        if block.decl.name in seen:
            raise DraftError(f"{block.decl.name} is written twice here.", block.decl.line)
        seen.add(block.decl.name)
        if not isinstance(block.decl, (*_PARTS, *_ANSWERS)):
            raise DraftError(
                f"{block.decl.name} says what a record is, and the records are already "
                "stored. The notebook runs everything built on them; a fact is changed "
                "in the Editor.",
                block.decl.line,
            )
    return blocks


def assemble(taught: str, draft: str) -> Assembled:
    """The one source a run compiles. Raises the draft's own refusal, on the
    draft's own lines, when the draft does not parse."""
    drafts = _draft_blocks(draft)
    replaced = {b.decl.name for b in drafts}
    kept = [b for b in _blocks(taught, drafted=False) if b.decl.name not in replaced]

    answers = {b.decl.name: b for b in kept if isinstance(b.decl, _ANSWERS)}
    base = [b for b in kept if not isinstance(b.decl, _ANSWERS)]
    parts = [b for b in drafts if not isinstance(b.decl, _ANSWERS)]
    base += parts
    wanted = [b for b in drafts if isinstance(b.decl, _ANSWERS)]
    for block in wanted:
        answers[block.decl.name] = block

    ordered: list[_Block] = []
    placed: set[int] = set()
    path: list[_Block] = []

    def place(block: _Block) -> None:
        if id(block) in placed:
            return
        if block in path:
            # Only a draft can close a loop: the taught figures alone are
            # already in an order that has none.
            loop = path[path.index(block) :]
            at = next(b for b in loop if b.drafted)
            others = [b.decl.name for b in loop if b is not at]
            raise DraftError(
                f"{at.decl.name} ends up reading itself"
                + (f", through {', '.join(others)}" if others else "")
                + ". A definition may only read ones that do not read it.",
                at.decl.line,
            )
        path.append(block)
        for name in sorted(block.names):
            below = answers.get(name)
            if below is not None:
                place(below)
        path.pop()
        placed.add(id(block))
        ordered.append(block)

    for block in wanted:
        place(block)

    out: list[str] = []
    origins: list[Origin | None] = []
    for block in [*base, *ordered]:
        out += [*block.text, ""]
        origins += [
            Origin(block.decl.name, block.start + n, block.drafted)
            for n in range(len(block.text))
        ]
        origins.append(None)
    return Assembled(
        source="\n".join(out),
        origins=tuple(origins),
        asked=tuple(b.decl.name for b in wanted or parts),
        drafted=frozenset(replaced),
    )


def merged(taught: str, draft: str) -> str:
    """The taught source with the draft written into it, for the Editor.

    A redefinition lands where the original stood, so the diff a reader
    reviews is the lines that changed. A new declaration goes at the end. The
    exception to both is something a redefinition now reads and did not: a
    figure may only read one declared earlier, so that goes directly above it,
    moved up from further down if that is where it was.
    """
    assemble(taught, draft)  # refuses a loop, on the line that closes it
    blocks = _blocks(taught, drafted=False)
    drafts = {b.decl.name: b for b in _draft_blocks(draft)}
    stood = {b.decl.name: b for b in blocks}
    now = {**stood, **drafts}
    lines = taught.split("\n")
    done: set[str] = set()

    def written(name: str) -> list[str]:
        block = now[name]
        # A banner heads a section, so a taught one stays with the section when
        # its declaration moves, and one already there is not put in twice.
        there = stood[name].notes if name in stood else ()
        notes = [n for n in block.notes if n not in there] if block.drafted else []
        return [*notes, *([""] if notes else []), *block.text]

    def first(name: str, path: tuple[str, ...]) -> list[str]:
        """What `name` needs above it that is not there yet, in order."""
        out: list[str] = []
        was = stood.get(name)
        for below in sorted(now[name].names & now.keys()):
            if below in done or below in path:
                continue
            old = stood.get(below)
            if was is not None and old is not None and below in was.names:
                # It was read from up here before, so it may stay down there.
                continue
            out += first(below, (*path, below))
            done.add(below)
            out.append(below)
        return out

    edits: list[tuple[_Block, list[str]]] = []
    for block in blocks:
        name = block.decl.name
        if name in done:
            edits.append((block, []))
            continue
        if name in drafts:
            put: list[str] = []
            for above in first(name, (name,)):
                put += [*written(above), ""]
            edits.append((block, [*put, *written(name)]))
        done.add(name)
    for block, text in reversed(edits):
        end = block.end
        if not text and end < len(lines) and not lines[end].strip():
            end += 1
        lines[block.start - 1 : end] = text
    source = "\n".join(lines).rstrip("\n")
    for name in drafts:
        if name not in done:
            for one in [*first(name, (name,)), name]:
                source += ("\n\n" if source else "") + "\n".join(written(one))
            done.add(name)
    last = max((b.end for b in drafts.values()), default=0)
    tail = "\n".join(line for line in draft.split("\n")[last:] if line.startswith("#"))
    # Already there when the same draft is written in a second time.
    if tail and f"\n{tail}\n" not in f"\n{taught}\n":
        source += "\n\n" + tail
    return source + "\n"


def locate(source: str, draft: str, line: int | None) -> Origin | None:
    """Where a line of a merged source was written: in the draft or not."""
    try:
        drafts = {b.decl.name: b for b in _draft_blocks(draft)}
        block = next(
            b for b in _blocks(source, drafted=False) if line and b.start <= line <= b.end
        )
    except (DefinitionError, StopIteration):
        return None
    assert line is not None
    mine = drafts.get(block.decl.name)
    if mine is None:
        return Origin(block.decl.name, line, False)
    return Origin(block.decl.name, mine.decl.line + line - block.decl.line, True)


def extract(taught: str, names: Sequence[str]) -> str:
    """These declarations as written, explanation and all: what opening a
    figure in the notebook puts in front of the reader."""
    held = {b.decl.name: b for b in _blocks(taught, drafted=False)}
    return "\n\n".join("\n".join(held[n].text) for n in names if n in held) + "\n"
