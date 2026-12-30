"""A draft read beside the taught definitions, without teaching it.

The notebook runs text nobody has saved. That text leans on the library -- a
figure being tweaked still reads the library's groups and filters -- and may
redefine parts of it, so a run compiles one source made of both: the draft's
declarations, and every taught declaration the draft does not replace.

Two things make that more than a concatenation:

- **A figure may only read one declared earlier**, so replacing a figure in the
  draft while a taught one between them reads it needs the blocks put in
  dependency order. Only figures are ordered; every other kind the draft may
  hold is resolved before any figure is checked.
- **Every line has to find its way home.** A refusal or a step points at a
  line, and the reader's lines are the draft's, not the assembled source's.

Only the taught figures the draft actually reaches are compiled in. The rest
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
from .lex import DefinitionError
from .parse import parse

_NAME = re.compile(r'"(?:\\.|[^"\\])*"|#.*|([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+)')
"""Dotted names, with strings and comments matched first so that a name inside
either is skipped: prose that mentions a figure does not depend on it."""

_RUNNABLE = (IndexDecl, DurationMeasure, FieldMeasure, MomentMeasure, FigureDecl)
_NOT_RUN = (ReadingDecl, ProjectDecl, SummariseDecl, BundleDecl)
"""Taught kinds a run leaves out: they are answered when asked rather than
stored, and no figure can read one."""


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
    figures: tuple[str, ...]
    """The figures the draft itself declares, in the order written."""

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
        while start > 1 and lines[start - 2].startswith("#"):
            start -= 1
        limit = decls[at + 1].line - 1 if at + 1 < len(decls) else len(lines)
        end = limit
        while end > decl.line and (
            not lines[end - 1].strip() or lines[end - 1].startswith("#")
        ):
            end -= 1
        out.append(_Block(decl, start, end, tuple(lines[start - 1 : end]), drafted))
    return out


def _draft_blocks(draft: str) -> list[_Block]:
    blocks = _blocks(draft, drafted=True)
    for block in blocks:
        if not isinstance(block.decl, _RUNNABLE):
            raise DraftError(
                f"{block.decl.name} is not something the notebook runs. It runs figures, "
                "and the groups, filters and measures they read; everything else is "
                "written in the Editor.",
                block.decl.line,
            )
    return blocks


def assemble(taught: str, draft: str) -> Assembled:
    """The one source a run compiles. Raises the draft's own refusal, on the
    draft's own lines, when the draft does not parse."""
    drafts = _draft_blocks(draft)
    replaced = {b.decl.name for b in drafts}
    kept = [b for b in _blocks(taught, drafted=False) if b.decl.name not in replaced]

    figures = {b.decl.name: b for b in kept if isinstance(b.decl, FigureDecl)}
    base = [b for b in kept if not isinstance(b.decl, (FigureDecl, *_NOT_RUN))]
    base += [b for b in drafts if not isinstance(b.decl, FigureDecl)]
    wanted = [b for b in drafts if isinstance(b.decl, FigureDecl)]
    for block in wanted:
        # Assigned rather than merged: two drafts of one name stay two blocks
        # below, so the compiler gets to refuse the duplicate.
        figures[block.decl.name] = block

    ordered: list[_Block] = []
    placed: set[int] = set()
    walking: set[int] = set()

    def place(block: _Block) -> None:
        if id(block) in placed or id(block) in walking:
            # A cycle falls through in written order, and the compiler's own
            # refusal explains it better than one invented here.
            return
        walking.add(id(block))
        for name in sorted(block.names):
            below = figures.get(name)
            if below is not None:
                place(below)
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
        figures=tuple(b.decl.name for b in wanted),
        drafted=frozenset(replaced),
    )


def merged(taught: str, draft: str) -> str:
    """The taught source with the draft written into it, for the Editor.

    A redefinition lands where the original stood, so the diff a reader
    reviews is the lines that changed. New declarations go at the end, in the
    draft's order.
    """
    drafts = {b.decl.name: b for b in _draft_blocks(draft)}
    lines = taught.split("\n")
    fresh = dict(drafts)
    for block in reversed(_blocks(taught, drafted=False)):
        if block.decl.name in drafts:
            fresh.pop(block.decl.name, None)
            lines[block.start - 1 : block.end] = drafts[block.decl.name].text
    text = "\n".join(lines).rstrip("\n")
    for block in fresh.values():
        text += ("\n\n" if text else "") + "\n".join(block.text)
    return text + "\n"


def extract(taught: str, names: Sequence[str]) -> str:
    """These declarations as written, explanation and all: what opening a
    figure in the notebook puts in front of the reader."""
    held = {b.decl.name: b for b in _blocks(taught, drafted=False)}
    return "\n\n".join("\n".join(held[n].text) for n in names if n in held) + "\n"
