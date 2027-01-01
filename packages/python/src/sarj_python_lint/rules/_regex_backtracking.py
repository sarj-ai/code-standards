from enum import StrEnum
from itertools import chain
import re
import string
from typing import TYPE_CHECKING, Final, NamedTuple, final
import warnings


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence


class Growth(StrEnum):
    QUADRATIC = "quadratic"
    EXPONENTIAL = "exponential"


class Backtracking(NamedTuple):
    growth: Growth
    parts: tuple[str, ...]
    repeated: str


class _Kind(StrEnum):
    ATOM = "atom"
    GROUP = "group"
    END = "end"
    UNKNOWN = "unknown"


class _Element(NamedTuple):
    kind: _Kind
    source: str
    test: str = ""
    branches: tuple[tuple[_Element, ...], ...] = ()
    low: int = 1
    high: int | None = 1
    gives_back: bool = True

    @property
    def unbounded(self) -> bool:
        return self.high is None


UNREAD: Final = "\ufdd0"
_UNREAD_COUNT: Final = re.compile(rf"\{{[\d,]*{UNREAD}[\d,{UNREAD}]*\}}[+?]?")
_MAY_BACKTRACK: Final = re.compile(r"(?:[*+]|\{\d*,\}).*(?:[*+]|\{\d*,\})|\)(?:[*+]|\{\d*,\})", re.DOTALL)
_QUANTIFIER: Final = re.compile(r"(?:(?P<sign>[*+?])|\{(?P<low>\d*)(?:(?P<comma>,)(?P<high>\d*))?\})(?P<mode>[+?]?)")
_ESCAPE: Final = re.compile(
    r"\\(?:x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|N\{[^}]+\}|0[0-7]{0,2}|[1-3][0-7]{2}|[1-9][0-9]?|.)",
    re.DOTALL,
)
_CLASS: Final = re.compile(r"\[\^?\]?(?:[^\]\\]|\\.)*+\]", re.DOTALL)
_GROUP_START: Final = re.compile(r"\((?:\?(?:P<\w+>|(?P<flags>[aiLmsux]*(?:-[imsx]+)?):))?")
_VERBOSE_SPACE: Final = re.compile(r"(?:\s|#[^\n]*)++")
_COMMENT: Final = re.compile(r"\(\?#[^)]*\)")
_GLOBAL_FLAGS: Final = re.compile(r"\(\?[aiLmsux]+\)")
_OPAQUE_START: Final = re.compile(r"\(\?(?:<?[=!]|>|P=\w+|\(\w+\))")
_REACH: Final = 24
_SAMPLE: Final = string.printable + "\u00a0\u00e9\u0645\u0629\u0663\u064b\u060c\u4e2d\u2014"


def find_backtracking(pattern: str, flags: int, *, whole: bool) -> Backtracking | None:
    if _MAY_BACKTRACK.search(pattern) is None:
        return None
    try:
        with warnings.catch_warnings(action="ignore"):
            return _first_backtracking(pattern, re.compile(pattern, flags & ~re.DEBUG).flags, whole=whole)
    except re.PatternError, OverflowError, RecursionError, ValueError:
        return None


def _first_backtracking(pattern: str, flags: int, *, whole: bool) -> Backtracking | None:
    parsed = _Parser(pattern, verbose=bool(flags & re.VERBOSE)).parse()
    if parsed is None:
        return None
    search = _Search(pattern, flags & ~re.VERBOSE, whole=whole)
    found = [item for branch in parsed for item in search.walk(branch, ())]
    return next((item for item in found if item.growth is Growth.EXPONENTIAL), found[0] if found else None)


@final
class _Parser:
    def __init__(self, pattern: str, *, verbose: bool) -> None:
        self._pattern = pattern
        self._verbose = verbose
        self._at: int = 0

    def parse(self) -> tuple[tuple[_Element, ...], ...] | None:
        branches = self._branches("")
        return branches if self._at == len(self._pattern) else None

    def _branches(self, scoped: str) -> tuple[tuple[_Element, ...], ...]:
        branches: list[tuple[_Element, ...]] = []
        items: list[_Element] = []
        while self._at < len(self._pattern) and self._pattern[self._at] != ")":
            if self._pattern[self._at] == "|":
                self._at += 1
                branches.append(tuple(items))
                items = []
            elif not self._skips_space():
                start = self._at
                items.append(self._quantified(self._item(scoped), start))
        return (*branches, tuple(items))

    def _skips_space(self) -> bool:
        skipped = (
            (_VERBOSE_SPACE.match(self._pattern, self._at) if self._verbose else None)
            or _COMMENT.match(self._pattern, self._at)
            or _GLOBAL_FLAGS.match(self._pattern, self._at)
        )
        if skipped is None:
            return False
        self._at = skipped.end()
        return True

    def _item(self, scoped: str) -> _Element:
        match self._pattern[self._at]:
            case "(":
                return self._group(scoped)
            case "^":
                return self._take(1, _Kind.UNKNOWN)
            case "$":
                return self._take(1, _Kind.END)
            case "\\":
                escape = _ESCAPE.match(self._pattern, self._at)
                text = escape.group() if escape is not None else "\\"
                return self._take(len(text), _escape_kind(text), scoped)
            case "[":
                found = _CLASS.match(self._pattern, self._at)
                text = found.group() if found is not None else "["
                return self._take(len(text), _Kind.UNKNOWN if UNREAD in text else _Kind.ATOM, scoped)
            case _:
                return self._take(1, _Kind.ATOM, scoped)

    def _take(self, size: int, kind: _Kind, scoped: str = "") -> _Element:
        source = self._pattern[self._at : self._at + size]
        self._at += size
        return _Element(kind, source, f"(?{scoped}:{source})")

    def _group(self, scoped: str) -> _Element:
        start = self._at
        opaque = _OPAQUE_START.match(self._pattern, start)
        opening = opaque or _GROUP_START.match(self._pattern, start)
        self._at = opening.end() if opening is not None else start + 1
        flags = opening["flags"] if opening is not None and opaque is None else None
        branches = self._branches(flags or scoped)
        self._at += 1
        source = self._pattern[start : self._at]
        if opaque is not None:
            return _Element(_Kind.UNKNOWN, source)
        if all(map(_is_one_character, branches)):
            return _Element(_Kind.ATOM, source, f"(?{scoped}:{source})")
        return _Element(_Kind.GROUP, source, branches=branches)

    def _quantified(self, element: _Element, start: int) -> _Element:
        while self._at < len(self._pattern) and self._skips_space():
            pass
        if (unread := _UNREAD_COUNT.match(self._pattern, self._at)) is not None:
            self._at = unread.end()
            return _Element(_Kind.UNKNOWN, self._pattern[start : self._at])
        found = _QUANTIFIER.match(self._pattern, self._at)
        if found is None or (found["sign"] is None and not (found["low"] or found["comma"])):
            return element
        self._at = found.end()
        low, high = _bounds(found)
        source = self._pattern[start : self._at]
        return element._replace(source=source, low=low, high=high, gives_back=found["mode"] != "+")


def _escape_kind(text: str) -> _Kind:
    if text in {r"\Z", r"\z"}:
        return _Kind.END
    if text in {r"\A", r"\b", r"\B"} or re.fullmatch(r"\\[1-9][0-9]?", text):
        return _Kind.UNKNOWN
    return _Kind.ATOM


class _Bounds(NamedTuple):
    low: int
    high: int | None


def _bounds(found: re.Match[str]) -> _Bounds:
    match found["sign"]:
        case "*":
            return _Bounds(0, None)
        case "+":
            return _Bounds(1, None)
        case "?":
            return _Bounds(0, 1)
        case _:
            low = int(found["low"] or 0)
            if found["comma"] is None:
                return _Bounds(low, low)
            return _Bounds(low, int(found["high"]) if found["high"] else None)


@final
class _Search:
    def __init__(self, pattern: str, flags: int, *, whole: bool) -> None:
        self._flags = flags
        self._whole = whole
        self._alphabet = "".join(sorted({*_SAMPLE, *pattern} - {UNREAD}))
        self._known: dict[str, frozenset[str]] = {}

    def walk(self, branch: Sequence[_Element], after: tuple[_Element, ...]) -> Iterator[Backtracking]:
        items = tuple(_inlined(branch))
        for index, element in enumerate(items):
            if _may_limit_length(element):
                return
            if element.gives_back:
                yield from self._starting_at(element, _nearest((*items[index + 1 :], *after)))

    def _starting_at(self, element: _Element, rest: tuple[_Element, ...]) -> Iterator[Backtracking]:
        if element.kind is _Kind.ATOM and element.unbounded:
            if (found := self._overlap(element, rest)) is not None:
                yield found
        elif element.kind is _Kind.GROUP:
            if element.unbounded:
                yield from self._ambiguous(element, rest)
            for inner in element.branches:
                yield from self.walk(inner, rest)

    def _overlap(self, first: _Element, rest: tuple[_Element, ...]) -> Backtracking | None:
        shared = self._characters(first)
        passed = shared
        for index, element in enumerate(rest):
            if element.kind in {_Kind.END, _Kind.UNKNOWN} or (element.kind is _Kind.GROUP and element.low > 0):
                return None
            own = self._characters(element)
            if (
                element.kind is _Kind.ATOM
                and element.unbounded
                and (repeated := self._failing(shared & own, passed | own, rest[index + 1 :])) is not None
            ):
                return Backtracking(Growth.QUADRATIC, (first.source, element.source), repeated)
            passed |= own
            if element.low > 0:
                shared &= own
            if not shared:
                return None
        return None

    def _ambiguous(self, group: _Element, rest: tuple[_Element, ...]) -> Iterator[Backtracking]:
        seen: frozenset[str] = frozenset()
        twice: frozenset[str] = frozenset()
        for branch in group.branches:
            items = tuple(_inlined(branch))
            required = [item for item in items if item.low > 0]
            if any(item.kind is not _Kind.ATOM for item in required):
                continue
            fits = frozenset(self._alphabet).intersection(*map(self._characters, required))
            if required:
                twice |= seen & fits
                seen |= fits
            for item in items:
                if item.kind is _Kind.ATOM and item.unbounded and item.gives_back:
                    twice |= fits & self._characters(item)
        if (repeated := self._failing(twice, self._characters(group), rest)) is not None:
            yield Backtracking(Growth.EXPONENTIAL, (group.source,), repeated)

    def _failing(self, shared: frozenset[str], passed: frozenset[str], rest: tuple[_Element, ...]) -> str | None:
        for element in rest:
            if element.kind is _Kind.END:
                return self._stopped(shared - {"\n"}, passed | {"\n"})
            if element.kind is _Kind.UNKNOWN:
                return None
            own = self._characters(element)
            if element.low > 0:
                if element.kind is _Kind.GROUP and (not shared - own or any(map(_can_be_empty, element.branches))):
                    return None
                if shared - own:
                    return _plainest(shared - own)
            passed |= own
        return self._stopped(shared, passed) if self._whole else None

    def _stopped(self, shared: frozenset[str], passed: frozenset[str]) -> str | None:
        return _plainest(shared) if shared and not passed.issuperset(self._alphabet) else None

    def _characters(self, element: _Element) -> frozenset[str]:
        if element.kind is _Kind.GROUP:
            return frozenset(
                chain.from_iterable(self._characters(item) for branch in element.branches for item in branch)
            )
        if element.kind is not _Kind.ATOM:
            return frozenset(self._alphabet) if element.kind is _Kind.UNKNOWN else frozenset()
        known = self._known.get(element.test)
        if known is None:
            known = frozenset(found.group() for found in re.finditer(element.test, self._alphabet, self._flags))
            self._known[element.test] = known
        return known


def _inlined(branch: Iterable[_Element]) -> Iterator[_Element]:
    for element in branch:
        if element.kind is _Kind.GROUP and element.low == element.high == 1 and len(element.branches) == 1:
            yield from _inlined(element.branches[0])
        else:
            yield element


def _is_one_character(branch: Sequence[_Element]) -> bool:
    if len(branch) != 1 or branch[0].kind is not _Kind.ATOM:
        return False
    re_keeps_it_as_a_branch = branch[0].source.startswith((".", "[^"))
    return branch[0].low == branch[0].high == 1 and not re_keeps_it_as_a_branch


def _can_be_empty(branch: Sequence[_Element]) -> bool:
    return all(
        item.low == 0
        or item.kind in {_Kind.END, _Kind.UNKNOWN}
        or (item.kind is _Kind.GROUP and any(map(_can_be_empty, item.branches)))
        for item in branch
    )


def _may_limit_length(element: _Element) -> bool:
    return element.source.startswith("(?=") or (element.source.startswith("(?!") and "{" in element.source)


def _nearest(rest: tuple[_Element, ...]) -> tuple[_Element, ...]:
    return rest if len(rest) <= _REACH else (*rest[:_REACH], _Element(_Kind.UNKNOWN, ""))


def _plainest(characters: frozenset[str]) -> str:
    return min(characters, key=lambda item: (not item.isalnum(), item != " ", item), default="")
