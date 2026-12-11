from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import tomllib
from typing import TYPE_CHECKING, Final, TypedDict, TypeGuard, final


if TYPE_CHECKING:
    from collections.abc import Mapping


MANIFEST_NAME: Final = ".sarj-standards.toml"
ENGINE_TABLE: Final = "sql"
RULE_TABLE: Final = "clickhouse-single-statement-migration"

_LABEL: Final = f"manifest [{ENGINE_TABLE}.{RULE_TABLE}]"
_ALLOWED_KEYS: Final = frozenset({"migration_roots"})
_MAX_ANCESTORS: Final = 24


class ClickHouseMigrationManifestFields(TypedDict):
    migration_roots: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ClickHouseMigrationOptions:
    migration_roots: tuple[str, ...]

    def owns(self, root: Path, path: Path) -> bool:
        try:
            relative = path.resolve().relative_to(root.resolve()).as_posix()
        except OSError, RuntimeError, ValueError:
            return False
        return any(relative.startswith(f"{prefix}/") for prefix in self.migration_roots)

    def manifest_fields(self) -> ClickHouseMigrationManifestFields:
        return {"migration_roots": self.migration_roots}


@dataclass(frozen=True, slots=True)
class ClickHouseMigrationBinding:
    root: Path
    options: ClickHouseMigrationOptions


def parse_clickhouse_migration_options(
    table: Mapping[str, object],  # sarj-noqa: SARJ528 -- TOML members stay unchecked until each key is validated.
) -> ClickHouseMigrationOptions | None:
    if not table:
        return None
    unknown = sorted(set(table) - _ALLOWED_KEYS)
    if unknown:
        message = f"{_LABEL} does not support: {', '.join(unknown)}"
        raise ValueError(message)
    roots = _normalized_roots(table.get("migration_roots"))
    if not roots:
        message = f"{_LABEL} requires nonempty: migration_roots"
        raise ValueError(message)
    return ClickHouseMigrationOptions(migration_roots=roots)


def _normalized_roots(raw: object) -> tuple[str, ...]:
    if not _is_toml_array(raw):
        message = f"{_LABEL}.migration_roots must be an array of unique relative POSIX directory paths"
        raise ValueError(message)
    normalized: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            message = f"{_LABEL}.migration_roots must contain only strings"
            raise TypeError(message)
        if (cleaned := _clean_relative_root(item)) is None:
            message = f"{_LABEL}.migration_roots entry must be a relative POSIX directory path without '..': {item!r}"
            raise ValueError(message)
        normalized.append(cleaned)
    if len(normalized) != len(set(normalized)):
        message = f"{_LABEL}.migration_roots must contain unique paths"
        raise ValueError(message)
    return tuple(normalized)


def _clean_relative_root(raw: str) -> str | None:
    stripped = raw.strip().strip("/")
    if not stripped or "\\" in stripped or raw.startswith("/"):
        return None
    parts = PurePosixPath(stripped).parts
    if not parts or any(part in {".", ".."} for part in parts):
        return None
    return "/".join(parts)


@final
class ClickHouseMigrationFacts:
    def __init__(self) -> None:
        self._directories: dict[Path, ClickHouseMigrationBinding | None] = {}

    def binding(self, path: Path) -> ClickHouseMigrationBinding | None:
        try:
            directory = path.resolve().parent
        except OSError, RuntimeError:
            return None
        if directory not in self._directories:
            self._directories[directory] = _nearest_binding(directory)
        return self._directories[directory]


def _nearest_binding(directory: Path) -> ClickHouseMigrationBinding | None:
    for ancestor in (directory, *directory.parents)[:_MAX_ANCESTORS]:
        manifest = ancestor / MANIFEST_NAME
        if manifest.is_file():
            options = _manifest_options(manifest)
            return None if options is None else ClickHouseMigrationBinding(ancestor, options)
        if (ancestor / ".git").exists():
            return None
    return None


def _manifest_options(manifest: Path) -> ClickHouseMigrationOptions | None:
    try:
        document: object = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return None
    engine = document.get(ENGINE_TABLE) if _is_toml_table(document) else None
    rule = engine.get(RULE_TABLE) if _is_toml_table(engine) else None
    if rule is None:
        return None
    if not _is_toml_table(rule):
        message = f"{_LABEL} must be a table"
        raise ValueError(message)
    return parse_clickhouse_migration_options({key: member for key, member in rule.items() if isinstance(key, str)})


def _is_toml_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_toml_table(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)
