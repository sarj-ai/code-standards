from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, final

from sarj_rule_contracts import SourceSnapshot

from sarj_python_lint._source import decode_python_source, read_python_source


if TYPE_CHECKING:
    from collections.abc import Callable

    from sarj_rule_contracts import SourceCatalog


LOCAL_MODULE_MAX_BYTES = 256_000
type ResolutionKey = tuple[Path, str | None, int]


class NeedsSerialSourceError(Exception):  # sarj-noqa: SARJ542 -- Request serial source capture from the parent.
    pass


def canonical_path(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def read_scanned_source(path: Path, source_inputs: PreparedSourceInputs | None) -> str:
    captured = None if source_inputs is None else source_inputs.selected_capture(path)
    if captured is not None and captured.snapshot is not None:
        return decode_python_source(captured.snapshot)
    return read_python_source(path)


@dataclass(frozen=True, slots=True)
class CapturedSource:
    path: Path
    raw_size: int
    snapshot: SourceSnapshot | None = field(default=None, repr=False)

    @classmethod
    def from_snapshot(cls, snapshot: SourceSnapshot) -> CapturedSource:
        size = len(snapshot.raw)
        return cls(snapshot.path, size, snapshot if size <= LOCAL_MODULE_MAX_BYTES else None)


@dataclass(frozen=True, slots=True)
class PreparedSourceSnapshot:
    entries: tuple[tuple[Path, CapturedSource], ...]
    selected: tuple[tuple[Path, CapturedSource], ...]
    canonical: tuple[tuple[Path, CapturedSource | None], ...]
    conflicts: frozenset[Path]
    resolutions: tuple[tuple[ResolutionKey, Path | None], ...]
    failed_modules: frozenset[Path]

    @property
    def eligible_raw_count(self) -> int:
        return len({id(entry.snapshot) for _, entry in (*self.entries, *self.selected) if entry.snapshot is not None})

    @property
    def raw_bytes(self) -> int:
        snapshots = {
            id(entry.snapshot): entry.snapshot
            for _, entry in (*self.entries, *self.selected)
            if entry.snapshot is not None
        }
        return sum(len(snapshot.raw) for snapshot in snapshots.values())


@final
class PreparedSourceInputs:
    def __init__(self, catalog: SourceCatalog | None = None, *, sealed: bool = False) -> None:
        self._catalog = catalog
        self.sealed = sealed
        self.resolves_unrecorded = False
        self._entries: dict[Path, CapturedSource] = {}
        self._selected: dict[Path, CapturedSource] = {}
        self._canonical: dict[Path, CapturedSource | None] = {}
        self._conflicts: set[Path] = set()
        self._resolutions: dict[ResolutionKey, Path | None] = {}
        self._failed_modules: set[Path] = set()

    def remember_selected(self, path: Path, snapshot: SourceSnapshot) -> None:
        captured = CapturedSource.from_snapshot(snapshot)
        self._selected[path] = captured
        key = canonical_path(path)
        previous = self._canonical.get(key, captured)
        same = previous is captured or (previous is not None and self._same_bytes(previous, captured))
        self._canonical[key] = captured if same else None
        self.remember(path, captured)

    def selected_capture(self, path: Path) -> CapturedSource | None:
        exact = self._selected.get(path)
        return exact if exact is not None else self._canonical.get(canonical_path(path))

    def selected_text(self, path: Path) -> str:
        captured = self.selected_capture(path)
        if captured is None or captured.snapshot is None:
            raise NeedsSerialSourceError
        try:
            return decode_python_source(captured.snapshot)
        except UnicodeError, SyntaxError:
            raise NeedsSerialSourceError from None

    def remember(self, path: Path, captured: CapturedSource) -> None:
        if self.sealed:
            raise NeedsSerialSourceError
        previous = self._entries.get(path)
        if previous is None:
            self._entries[path] = captured
        elif previous is not captured and not self._same_bytes(previous, captured):
            self._conflicts.add(path)

    def _same_bytes(self, first: CapturedSource, second: CapturedSource) -> bool:
        left = self._body(first)
        right = self._body(second)
        return left is not None and right is not None and left.raw == right.raw

    def _body(self, captured: CapturedSource) -> SourceSnapshot | None:
        if captured.snapshot is not None:
            return captured.snapshot
        return None if self._catalog is None else self._catalog.get(captured.path)

    def associate_selected(self, original: Path, prepared: Path) -> CapturedSource | None:
        captured = self._selected.get(original)
        if captured is not None:
            self.remember(prepared, captured)
        return captured

    def project_snapshot(self, path: Path) -> SourceSnapshot | None:
        if path in self._conflicts:
            return None
        captured = self._entries.get(path)
        return None if captured is None else self._body(captured)

    def module_snapshot(self, path: Path) -> SourceSnapshot | None:
        if path not in self._conflicts:
            captured = self._entries.get(path) or self.selected_capture(path)
            if captured is not None:
                if captured.raw_size > LOCAL_MODULE_MAX_BYTES:
                    return None
                if captured.snapshot is not None:
                    return captured.snapshot
            if path in self._failed_modules:
                return None
        if self.sealed:
            raise NeedsSerialSourceError
        with path.open("rb") as stream:
            raw = stream.read(LOCAL_MODULE_MAX_BYTES + 1)
        if len(raw) > LOCAL_MODULE_MAX_BYTES:
            return None
        return SourceSnapshot(path, raw)

    def remember_module(self, path: Path, snapshot: SourceSnapshot) -> None:
        if not self.sealed and path not in self._conflicts:
            self.remember(path, CapturedSource.from_snapshot(snapshot))

    def record_failure(self, path: Path) -> None:
        if not self.sealed and path not in self._entries and path not in self._conflicts:
            self._failed_modules.add(path)

    def resolution(self, key: ResolutionKey, resolve: Callable[[], Path | None]) -> Path | None:
        if key in self._resolutions:
            return self._resolutions[key]
        if not self.resolves_unrecorded:
            raise NeedsSerialSourceError
        return resolve()

    def record_resolution(self, key: ResolutionKey, result: Path | None) -> None:
        if self.sealed:
            raise NeedsSerialSourceError
        self._resolutions[key] = result

    def source_snapshot(self) -> PreparedSourceSnapshot:
        return PreparedSourceSnapshot(
            tuple(self._entries.items()),
            tuple(self._selected.items()),
            tuple(self._canonical.items()),
            frozenset(self._conflicts),
            tuple(self._resolutions.items()),
            frozenset(self._failed_modules),
        )

    @classmethod
    def from_source_snapshot(
        cls, snapshot: PreparedSourceSnapshot, *, resolves_unrecorded: bool = False
    ) -> PreparedSourceInputs:
        inputs = cls(sealed=True)
        inputs.resolves_unrecorded = resolves_unrecorded
        inputs.adopt(snapshot)
        return inputs

    def adopt(self, snapshot: PreparedSourceSnapshot) -> None:
        self._entries = dict(snapshot.entries)
        self._selected = dict(snapshot.selected)
        self._canonical = dict(snapshot.canonical)
        self._conflicts = set(snapshot.conflicts)
        self._resolutions = dict(snapshot.resolutions)
        self._failed_modules = set(snapshot.failed_modules)
