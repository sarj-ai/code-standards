from __future__ import annotations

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
_SARJ_CODE_TOKEN: Final = re.compile(r"SARJ\d+")
_SARJ_CODE_TOKEN_ICASE: Final = re.compile(r"SARJ\d+", re.IGNORECASE)
_SARJ_OXLINT_TOKEN: Final = re.compile(r"@sarj/[A-Za-z0-9_-]+")
_SARJ_PREFIX_TOKEN: Final = re.compile(r"sarj-([A-Za-z0-9_-]+)")
_RULE_FLAG_TOKEN: Final = re.compile(r"--rule[ =](?:[a-z]+:)?([A-Za-z0-9_-]+)")


@dataclass(frozen=True, slots=True)
class RetiredMatcher:
    code_by_id: Mapping[str, Retired]
    oxlint_by_id: Mapping[str, Retired]
    named_by_id: Mapping[str, tuple[Retired, ...]]
    named_by_kind: Mapping[str, Mapping[str, Retired]]
    all_by_id: Mapping[str, Retired]
    fallback: tuple[Retired, ...]
    kind_prefixes: tuple[str, ...]
    kind_colon_token: re.Pattern[str] | None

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
            if "sarj" not in text.lower():
                return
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
        if self.kind_colon_token is not None and ":" in text and any(prefix in text for prefix in self.kind_prefixes):
            self._add_kind_colon_matches(self.kind_colon_token, text, matched)

    def _add_named_matches(self, pattern: re.Pattern[str], text: str, matched: dict[str, Retired]) -> None:
        for match in pattern.finditer(text):
            for entry in self.named_by_id.get(match.group(1), ()):
                matched[entry.id] = entry

    def _add_kind_colon_matches(self, pattern: re.Pattern[str], text: str, matched: dict[str, Retired]) -> None:
        for match in pattern.finditer(text):
            if (by_id := self.named_by_kind.get(match.group(1))) is not None and (
                entry := by_id.get(match.group(2))
            ) is not None:
                matched[entry.id] = entry

    def _match_fallback(self, text: str, matched: dict[str, Retired], *, ignore_case: bool) -> None:
        if not self.fallback:
            return
        searchable = text.upper() if ignore_case else text
        for entry in self.fallback:
            if entry.mentioned(searchable) or entry.id in searchable:
                matched[entry.id] = entry


@lru_cache(maxsize=8)
def retired_matcher(entries: tuple[Retired, ...]) -> RetiredMatcher:
    code_by_id: dict[str, Retired] = {}
    oxlint_by_id: dict[str, Retired] = {}
    named_by_id: dict[str, list[Retired]] = {}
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
            named_by_id.setdefault(entry.id, []).append(entry)
            named_by_kind.setdefault(entry.kind, {})[entry.id] = entry
        else:
            fallback.append(entry)
    sorted_kinds = sorted(named_by_kind)
    kind_colon_token = (
        re.compile(rf"\b({'|'.join(re.escape(kind) for kind in sorted_kinds)}):([A-Za-z0-9_-]+)")
        if sorted_kinds
        else None
    )
    return RetiredMatcher(
        code_by_id=code_by_id,
        oxlint_by_id=oxlint_by_id,
        named_by_id={k: tuple(v) for k, v in named_by_id.items()},
        named_by_kind=named_by_kind,
        all_by_id=all_by_id,
        fallback=tuple(fallback),
        kind_prefixes=tuple(f"{kind}:" for kind in sorted_kinds),
        kind_colon_token=kind_colon_token,
    )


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
