from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re
import tomllib
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, TypeGuard, final


if TYPE_CHECKING:
    from collections.abc import Mapping


MANIFEST_NAME: Final = ".sarj-standards.toml"
ENGINE_TABLE: Final = "python"
RULE_TABLE: Final = "no-vendor-sdk-import-outside-adapter"

_LABEL: Final = f"manifest [{ENGINE_TABLE}.{RULE_TABLE}]"
_DOTTED: Final = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_MAX_ANCESTORS: Final = 24


@dataclass(frozen=True, slots=True)
class VendorBoundaryOptions:
    vendors: Mapping[str, tuple[str, ...]]

    def allowed_paths_for(self, vendor: str) -> tuple[str, ...]:
        return self.vendors.get(vendor, ())

    def path_allowed(self, vendor: str, relative_posix_path: str) -> bool:
        allowed = self.vendors.get(vendor)
        if allowed is None:
            return True
        normalized = _normalize_posix_path(relative_posix_path)
        return any(_matches_allowed_path(normalized, entry) for entry in allowed)


@dataclass(frozen=True, slots=True)
class ResolvedVendorBoundaries:
    root: Path
    options: VendorBoundaryOptions


def parse_vendor_boundary_options(table: Mapping[str, object]) -> VendorBoundaryOptions | None:
    if not table:
        return None
    unknown = sorted(set(table) - {"vendors"})
    if unknown:
        message = f"{_LABEL} does not support: {', '.join(unknown)}"
        raise ValueError(message)
    if "vendors" not in table:
        message = f"{_LABEL}.vendors must be a nonempty table mapping vendor module names to allowed path lists"
        raise ValueError(message)
    raw_vendors = table["vendors"]
    if not _is_toml_table(raw_vendors) or not raw_vendors:
        message = f"{_LABEL}.vendors must be a nonempty table mapping vendor module names to allowed path lists"
        raise ValueError(message)
    parsed: dict[str, tuple[str, ...]] = {}
    for vendor, raw_paths in raw_vendors.items():
        if not isinstance(vendor, str) or not _DOTTED.fullmatch(vendor):
            message = f"{_LABEL}.vendors key {vendor!r} must be a dotted Python module name"
            raise ValueError(message)
        parsed[vendor] = _validate_allowed_paths(vendor, raw_paths)
    return VendorBoundaryOptions(vendors=MappingProxyType(parsed))


def _validate_allowed_paths(vendor: str, raw_paths: object) -> tuple[str, ...]:
    if not _is_toml_array(raw_paths):
        message = f"{_LABEL}.vendors.{vendor} must be an array of repository-relative paths"
        raise ValueError(message)
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw_paths:
        if not isinstance(item, str) or not _is_valid_relative_path(item):
            message = f"{_LABEL}.vendors.{vendor} entries must be non-empty relative POSIX paths without '..'"
            raise ValueError(message)
        canonical = _normalize_posix_path(item)
        if canonical in seen:
            message = f"{_LABEL}.vendors.{vendor} must not contain duplicate paths"
            raise ValueError(message)
        seen.add(canonical)
        cleaned.append(f"{canonical}/" if item.endswith("/") else canonical)
    return tuple(cleaned)


def _normalize_posix_path(value: str) -> str:
    normalized = PurePosixPath(value).as_posix()
    return "" if normalized == "." else normalized


def _is_valid_relative_path(value: str) -> bool:
    if not value or value != value.strip() or "\\" in value or value.startswith("/"):
        return False
    parts = PurePosixPath(value).parts
    if not parts or ".." in parts or any(not part.strip() for part in parts):
        return False
    return bool(_normalize_posix_path(value))


def _matches_allowed_path(relative_path: str, allowed: str) -> bool:
    clean_allowed = _normalize_posix_path(allowed)
    if not clean_allowed:
        return False
    if allowed.endswith("/"):
        return relative_path.startswith(f"{clean_allowed}/")
    return relative_path == clean_allowed or relative_path.startswith(f"{clean_allowed}/")


def _is_toml_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_toml_table(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


@final
class VendorBoundaryFacts:
    def __init__(self) -> None:
        self._directories: dict[Path, ResolvedVendorBoundaries | None] = {}

    def resolve(self, path: Path) -> ResolvedVendorBoundaries | None:
        try:
            directory = path.resolve().parent
        except OSError, RuntimeError:
            return None
        if directory not in self._directories:
            self._directories[directory] = _nearest_boundaries(directory)
        return self._directories[directory]


def _nearest_boundaries(directory: Path) -> ResolvedVendorBoundaries | None:
    for ancestor in (directory, *directory.parents)[:_MAX_ANCESTORS]:
        manifest = ancestor / MANIFEST_NAME
        if manifest.is_file():
            options = _manifest_options(manifest)
            return ResolvedVendorBoundaries(root=ancestor, options=options) if options is not None else None
        if (ancestor / ".git").exists():
            return None
    return None


def _manifest_options(manifest: Path) -> VendorBoundaryOptions | None:
    document = _load_toml(manifest)
    engine = document.get(ENGINE_TABLE) if _is_toml_table(document) else None
    rule = engine.get(RULE_TABLE) if _is_toml_table(engine) else None
    if rule is None:
        return None
    if not _is_toml_table(rule):
        message = f"{_LABEL} must be a table"
        raise ValueError(message)
    return parse_vendor_boundary_options({key: member for key, member in rule.items() if isinstance(key, str)})


def _load_toml(manifest: Path) -> object | None:
    try:
        return tomllib.loads(manifest.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, tomllib.TOMLDecodeError:
        return None
