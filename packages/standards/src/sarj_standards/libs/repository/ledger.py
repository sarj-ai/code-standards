from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
import re
from typing import TYPE_CHECKING, Final

from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.libs.adoption.manifest import as_table, list_field, text_field
from sarj_standards.libs.json_boundary import parse_json


if TYPE_CHECKING:
    from collections.abc import Iterator


LEDGER_JSON: Final = CONFIGS_DIR / "rule-ledger.json"

OXLINT: Final = "oxlint"
CODE: Final = "code"


class Status(StrEnum):
    REMOVED = "removed"
    RENAMED = "renamed"


@dataclass(frozen=True)
class Retired:
    id: str
    kind: str
    status: Status
    replacement: str | None
    note: str

    @property
    def pattern(self) -> re.Pattern[str]:
        if self.kind == OXLINT:
            return re.compile(rf"(?<![\w/-]){re.escape(self.id)}(?![\w-])")
        if self.kind == CODE:
            return re.compile(rf"\b{re.escape(self.id)}\b")
        return re.compile(
            rf"(?<![\w-])(?:sarj-{re.escape(self.id)}|--rule[ =](?:{re.escape(self.kind)}:)?{re.escape(self.id)}|{re.escape(self.kind)}:{re.escape(self.id)})(?![\w-])"
        )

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


def load() -> Ledger:
    parsed: object = parse_json(LEDGER_JSON.read_text(encoding="utf-8"))
    data = as_table(parsed)
    return Ledger(
        rules=_families(data, "rules"),
        codes=_families(data, "codes"),
        retired=tuple(_retired(data)),
    )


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
