from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
import re
from typing import TYPE_CHECKING, Final

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.adoption.manifest import as_table, list_field, text_field
from sarj_standards.libs.json_boundary import parse_json


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


LEDGER_JSON: Final = CONFIGS_DIR / "rule-ledger.json"

OXLINT: Final = "oxlint"
CODE: Final = "code"


class Status(StrEnum):
    REMOVED = "removed"
    RENAMED = "renamed"


@lru_cache(maxsize=512)
def _compiled_retired_pattern(identifier: str, kind: str) -> re.Pattern[str]:
    if kind == OXLINT:
        return re.compile(rf"(?<![\w/-]){re.escape(identifier)}(?![\w-])")
    if kind == CODE:
        return re.compile(rf"\b{re.escape(identifier)}\b")
    return re.compile(
        rf"(?<![\w-])(?:sarj-{re.escape(identifier)}|--rule[ =](?:{re.escape(kind)}:)?{re.escape(identifier)}|{re.escape(kind)}:{re.escape(identifier)})(?![\w-])"
    )


@dataclass(frozen=True)
class Retired:
    id: str
    kind: str
    status: Status
    replacement: str | None
    note: str

    @property
    def pattern(self) -> re.Pattern[str]:
        return _compiled_retired_pattern(self.id, self.kind)

    def mentioned(self, text: str) -> bool:
        if self.kind in {OXLINT, CODE}:
            return self.id in text
        return any(
            marker in text
            for marker in (f"sarj-{self.id}", f"--rule {self.id}", f"--rule={self.id}", f"{self.kind}:{self.id}")
        )

    def count_matches(self, text: str) -> int:
        needle = self.id
        if not needle or needle not in text:
            return 0
        if self.kind == OXLINT:
            return _count_bounded_literal(text, needle, before=_OXLINT_BEFORE_RE, after=_WORD_OR_HYPHEN_RE)
        if self.kind == CODE:
            if _WORD_CHAR_RE.match(needle[0]) is not None and _WORD_CHAR_RE.match(needle[-1]) is not None:
                return _count_bounded_literal(text, needle, before=_WORD_CHAR_RE, after=_WORD_CHAR_RE)
            return len(self.pattern.findall(text))
        return _count_named_matches(text, needle, self.kind)

    @property
    def advice(self) -> str:
        if self.status is Status.RENAMED and self.replacement is not None:
            return f"renamed to {self.replacement} -- {self.note}"
        return f"no longer exists -- {self.note}"


@dataclass(frozen=True)
class Ledger:
    rules: Mapping[str, tuple[str, ...]]
    codes: Mapping[str, tuple[str, ...]]
    retired: tuple[Retired, ...]

    def active_ids(self) -> frozenset[str]:
        live = {code for family in self.codes.values() for code in family}
        for family, names in self.rules.items():
            prefix = "@sarj/" if family == OXLINT else ""
            live.update(f"{prefix}{name}" for name in names)
        return frozenset(live)


_CODE_ID_RE: Final = re.compile(r"^SARJ\d+$")
_OXLINT_ID_RE: Final = re.compile(r"^@sarj/[A-Za-z0-9_-]+$")
_NAMED_ID_RE: Final = re.compile(r"^[A-Za-z0-9_-]+$")
_WORD_CHAR_RE: Final = re.compile(r"\w")
_WORD_OR_HYPHEN_RE: Final = re.compile(r"[\w-]")
_OXLINT_BEFORE_RE: Final = re.compile(r"[\w/-]")
_SARJ_CODE_TOKEN: Final = re.compile(r"SARJ\d+")
_SARJ_CODE_TOKEN_ICASE: Final = re.compile(r"SARJ\d+", re.IGNORECASE)
_SARJ_OXLINT_TOKEN: Final = re.compile(r"@sarj/[A-Za-z0-9_-]+")
_SARJ_PREFIX_TOKEN: Final = re.compile(r"sarj-([A-Za-z0-9_-]+)")
_RULE_FLAG_TOKEN: Final = re.compile(r"--rule[ =](?:[a-z]+:)?([A-Za-z0-9_-]+)")
_SARJ_CODE_BYTES: Final = re.compile(rb"SARJ\d+")
_SARJ_CODE_BYTES_ICASE: Final = re.compile(rb"SARJ\d+", re.IGNORECASE)
_SARJ_OXLINT_BYTES: Final = re.compile(rb"@sarj/[A-Za-z0-9_-]+")
_SARJ_PREFIX_BYTES: Final = re.compile(rb"sarj-([A-Za-z0-9_-]+)")
_RULE_FLAG_BYTES: Final = re.compile(rb"--rule[ =](?:[a-z]+:)?([A-Za-z0-9_-]+)")
_LINT_DIRECTIVE_BYTE_PATTERNS: Final = (
    (b"eslint-disable", re.compile(rb"eslint-disable(?:-next-line|-line)?[ \t\r\n]+[^\r\n]*")),
    (b"eslint-enable", re.compile(rb"eslint-enable[ \t\r\n]+[^\r\n]*")),
    (b"oxlint-disable", re.compile(rb"oxlint-disable(?:-next-line|-line)?[ \t\r\n]+[^\r\n]*")),
    (b"oxlint-enable", re.compile(rb"oxlint-enable[ \t\r\n]+[^\r\n]*")),
)
_LINT_RULE_TOKEN_BYTES: Final = re.compile(rb"@?[A-Za-z0-9][A-Za-z0-9/_-]*")


@dataclass(frozen=True, slots=True)
class RetiredMatcher:
    code_by_id: Mapping[str, Retired]
    oxlint_by_id: Mapping[str, Retired]
    named_by_id: Mapping[str, tuple[Retired, ...]]
    named_by_kind: Mapping[str, Mapping[str, Retired]]
    all_by_id: Mapping[str, Retired]
    fallback: tuple[Retired, ...]
    kind_colon_patterns: tuple[tuple[str, re.Pattern[str], Mapping[str, Retired]], ...]
    code_bytes: frozenset[bytes]
    oxlint_bytes: frozenset[bytes]
    named_bytes: frozenset[bytes]
    kind_colon_bytes: tuple[tuple[bytes, re.Pattern[bytes], frozenset[bytes]], ...]
    all_bytes: frozenset[bytes]
    fallback_bytes: tuple[bytes, ...]
    fallback_bytes_upper: tuple[bytes, ...]
    has_replacement_char_fallback: bool

    def may_mention_bytes(
        self,
        raw: bytes,
        *,
        ignore_case: bool = False,
        check_lint_directives: bool = False,
    ) -> bool:
        if self._may_mention_code_bytes(raw, ignore_case=ignore_case):
            return True
        has_lower_sarj = b"sarj" in raw
        return (
            self._may_mention_oxlint_bytes(raw, has_lower_sarj=has_lower_sarj)
            or self._may_mention_named_bytes(raw, has_lower_sarj=has_lower_sarj)
            or (check_lint_directives and self._may_mention_lint_directive_bytes(raw))
            or self._may_mention_fallback_bytes(raw, ignore_case=ignore_case)
        )

    def _may_mention_oxlint_bytes(self, raw: bytes, *, has_lower_sarj: bool) -> bool:
        return (
            has_lower_sarj
            and bool(self.oxlint_bytes)
            and b"@sarj/" in raw
            and any(match.group(0) in self.oxlint_bytes for match in _SARJ_OXLINT_BYTES.finditer(raw))
        )

    def _may_mention_code_bytes(self, raw: bytes, *, ignore_case: bool) -> bool:
        if not self.code_bytes:
            return False
        if ignore_case:
            return any(match.group(0).upper() in self.code_bytes for match in _SARJ_CODE_BYTES_ICASE.finditer(raw))
        return b"SARJ" in raw and any(match.group(0) in self.code_bytes for match in _SARJ_CODE_BYTES.finditer(raw))

    def _may_mention_named_bytes(self, raw: bytes, *, has_lower_sarj: bool) -> bool:
        if not self.named_bytes:
            return False
        if (
            has_lower_sarj
            and b"sarj-" in raw
            and any(match.group(1) in self.named_bytes for match in _SARJ_PREFIX_BYTES.finditer(raw))
        ) or (b"--rule" in raw and any(match.group(1) in self.named_bytes for match in _RULE_FLAG_BYTES.finditer(raw))):
            return True
        if self.kind_colon_bytes and b":" in raw:
            for prefix, pattern, allowed in self.kind_colon_bytes:
                if prefix in raw and any(match.group(1) in allowed for match in pattern.finditer(raw)):
                    return True
        return False

    def _may_mention_lint_directive_bytes(self, raw: bytes) -> bool:
        if b"lint-" not in raw:
            return False
        for literal, pattern in _LINT_DIRECTIVE_BYTE_PATTERNS:
            if literal in raw and any(
                token_match.group(0) in self.all_bytes
                for tail_match in pattern.finditer(raw)
                for token_match in _LINT_RULE_TOKEN_BYTES.finditer(tail_match.group(0))
            ):
                return True
        return False

    def _may_mention_fallback_bytes(self, raw: bytes, *, ignore_case: bool) -> bool:
        if not self.fallback_bytes:
            return False
        if self.has_replacement_char_fallback:
            return True
        if ignore_case:
            upper = raw.upper()
            return any(needle in upper for needle in self.fallback_bytes_upper)
        return any(needle in raw for needle in self.fallback_bytes)

    def match_mentioned(self, text: str, *, ignore_case: bool = False) -> tuple[Retired, ...]:
        matched: dict[str, Retired] = {}
        self._match_codes(text, matched, ignore_case=ignore_case)
        self._match_oxlint(text, matched)
        self._match_named(text, matched)
        self._match_fallback(text, matched, ignore_case=ignore_case)
        return tuple(matched.values())

    def _match_codes(self, text: str, matched: dict[str, Retired], *, ignore_case: bool) -> None:
        if not self.code_by_id:
            return
        if ignore_case:
            for match in _SARJ_CODE_TOKEN_ICASE.finditer(text):
                if (entry := self.code_by_id.get(match.group(0).upper())) is not None:
                    matched[entry.id] = entry
            return
        if "SARJ" not in text:
            return
        for match in _SARJ_CODE_TOKEN.finditer(text):
            if (entry := self.code_by_id.get(match.group(0))) is not None:
                matched[entry.id] = entry

    def _match_oxlint(self, text: str, matched: dict[str, Retired]) -> None:
        if not self.oxlint_by_id or "@sarj/" not in text:
            return
        for match in _SARJ_OXLINT_TOKEN.finditer(text):
            if (entry := self.oxlint_by_id.get(match.group(0))) is not None:
                matched[entry.id] = entry

    def _match_named(self, text: str, matched: dict[str, Retired]) -> None:
        if not self.named_by_id:
            return
        if "sarj-" in text:
            self._add_named_matches(_SARJ_PREFIX_TOKEN, text, matched)
        if "--rule" in text:
            self._add_named_matches(_RULE_FLAG_TOKEN, text, matched)
        if self.kind_colon_patterns and ":" in text:
            for prefix, pattern, by_id in self.kind_colon_patterns:
                if prefix in text:
                    for match in pattern.finditer(text):
                        if (entry := by_id.get(match.group(1))) is not None:
                            matched[entry.id] = entry

    def _add_named_matches(self, pattern: re.Pattern[str], text: str, matched: dict[str, Retired]) -> None:
        for match in pattern.finditer(text):
            for entry in self.named_by_id.get(match.group(1), ()):
                matched[entry.id] = entry

    def _match_fallback(self, text: str, matched: dict[str, Retired], *, ignore_case: bool) -> None:
        if not self.fallback:
            return
        searchable = text.upper() if ignore_case else text
        for entry in self.fallback:
            if entry.mentioned(searchable) or entry.id in searchable:
                matched[entry.id] = entry


def _count_bounded_literal(text: str, needle: str, *, before: re.Pattern[str], after: re.Pattern[str]) -> int:
    length = len(needle)
    total = len(text)
    count = 0
    pos = 0
    while (idx := text.find(needle, pos)) != -1:
        end = idx + length
        if (idx == 0 or before.match(text[idx - 1]) is None) and (end == total or after.match(text[end]) is None):
            count += 1
            pos = end
        else:
            pos = idx + 1
    return count


def _count_named_matches(text: str, needle: str, kind: str) -> int:
    length = len(needle)
    total = len(text)
    prefixes = (f"--rule {kind}:", f"--rule={kind}:", "--rule ", "--rule=", "sarj-", f"{kind}:")
    count = 0
    cursor = 0
    pos = 0
    while (idx := text.find(needle, pos)) != -1:
        end = idx + length
        if end < total and _WORD_OR_HYPHEN_RE.match(text[end]) is not None:
            pos = idx + 1
            continue
        matched_prefix = False
        for prefix in prefixes:
            start = idx - len(prefix)
            if (
                start >= cursor
                and text.startswith(prefix, start)
                and (start == 0 or _WORD_OR_HYPHEN_RE.match(text[start - 1]) is None)
            ):
                matched_prefix = True
                break
        if matched_prefix:
            count += 1
            cursor = end
            pos = end
        else:
            pos = idx + 1
    return count


@lru_cache(maxsize=8)
def retired_matcher(entries: tuple[Retired, ...]) -> RetiredMatcher:
    code_by_id: dict[str, Retired] = {}
    oxlint_by_id: dict[str, Retired] = {}
    named_by_id: dict[str, list[Retired]] = defaultdict(list)
    named_by_kind: dict[str, dict[str, Retired]] = {}
    all_by_id: dict[str, Retired] = {}
    fallback: list[Retired] = []
    for entry in entries:
        all_by_id[entry.id] = entry
        if entry.kind == CODE and _CODE_ID_RE.fullmatch(entry.id):
            code_by_id[entry.id] = entry
        elif entry.kind == OXLINT and _OXLINT_ID_RE.fullmatch(entry.id):
            oxlint_by_id[entry.id] = entry
        elif entry.kind not in {CODE, OXLINT} and _NAMED_ID_RE.fullmatch(entry.id):
            named_by_id[entry.id].append(entry)
            named_by_kind.setdefault(entry.kind, {})[entry.id] = entry
        else:
            fallback.append(entry)
    tables = _kind_colon_tables(named_by_kind)
    return RetiredMatcher(
        code_by_id=code_by_id,
        oxlint_by_id=oxlint_by_id,
        named_by_id={k: tuple(v) for k, v in named_by_id.items()},
        named_by_kind=named_by_kind,
        all_by_id=all_by_id,
        fallback=tuple(fallback),
        kind_colon_patterns=tables.patterns,
        code_bytes=frozenset(rule_id.encode() for rule_id in code_by_id),
        oxlint_bytes=frozenset(rule_id.encode() for rule_id in oxlint_by_id),
        named_bytes=frozenset(rule_id.encode() for rule_id in named_by_id),
        kind_colon_bytes=tables.byte_patterns,
        all_bytes=frozenset(rule_id.encode("utf-8") for rule_id in all_by_id),
        fallback_bytes=tuple(entry.id.encode("utf-8") for entry in fallback),
        fallback_bytes_upper=tuple(entry.id.upper().encode("utf-8") for entry in fallback),
        has_replacement_char_fallback=any("\ufffd" in entry.id for entry in fallback),
    )


@dataclass(frozen=True, slots=True)
class _KindColonTables:
    patterns: tuple[tuple[str, re.Pattern[str], Mapping[str, Retired]], ...]
    byte_patterns: tuple[tuple[bytes, re.Pattern[bytes], frozenset[bytes]], ...]


def _kind_colon_tables(named_by_kind: Mapping[str, Mapping[str, Retired]]) -> _KindColonTables:
    sorted_kinds = sorted(named_by_kind)
    patterns = tuple(
        (f"{kind}:", re.compile(rf"{re.escape(kind)}:([A-Za-z0-9_-]+)"), named_by_kind[kind]) for kind in sorted_kinds
    )
    byte_patterns = tuple(
        (
            f"{kind}:".encode(),
            re.compile(re.escape(f"{kind}:".encode()) + rb"([A-Za-z0-9_-]+)"),
            frozenset(rule_id.encode() for rule_id in named_by_kind[kind]),
        )
        for kind in sorted_kinds
    )
    return _KindColonTables(patterns=patterns, byte_patterns=byte_patterns)


@lru_cache(maxsize=4)
def _load_cached(path: Path, _mtime_ns: int, _size: int) -> Ledger:
    parsed: object = parse_json(path.read_text(encoding="utf-8"))
    data = as_table(parsed)
    return Ledger(
        rules=_families(data, "rules"),
        codes=_families(data, "codes"),
        retired=tuple(_retired(data)),
    )


def load() -> Ledger:
    try:
        stat = LEDGER_JSON.stat()
    except OSError:
        parsed: object = parse_json(LEDGER_JSON.read_text(encoding="utf-8"))
        data = as_table(parsed)
        return Ledger(
            rules=_families(data, "rules"),
            codes=_families(data, "codes"),
            retired=tuple(_retired(data)),
        )
    return _load_cached(LEDGER_JSON, stat.st_mtime_ns, stat.st_size)


def _families(data: Mapping[str, object], key: str) -> dict[str, tuple[str, ...]]:
    table = as_table(data.get(key))
    return {family: tuple(name for name in list_field(table, family) if isinstance(name, str)) for family in table}


def _retired(data: Mapping[str, object]) -> Iterator[Retired]:
    for entry in list_field(data, "retired"):
        row = as_table(entry)
        identifier = text_field(row, "id")
        kind = text_field(row, "kind")
        status = text_field(row, "status")
        if identifier is None or kind is None or status not in tuple(Status):
            continue
        yield Retired(
            id=identifier,
            kind=kind,
            status=Status(status),
            replacement=text_field(row, "replacement"),
            note=text_field(row, "note") or "",
        )
