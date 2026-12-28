from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import (
    asdict,  # ruff: ignore[banned-api] -- serialize canonical guard contract dataclass entries to JSON.
    dataclass,
)
from datetime import timedelta
from functools import cache, cached_property, lru_cache, partial
from itertools import batched, groupby
import json
import posixpath
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- immutable Git provenance, never deployment operations.
import tomllib
from typing import TYPE_CHECKING

from sarj_standards.libs.adoption.manifest import MANIFEST_NAME, as_table, load, terraform_guard_contract_option
from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.staged_git import isolated_environment, staged_environment
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping

from .bounded_query import run_bounded_query
from .process import current_cancellation, initialize_process_cancellation


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from pydantic import PositiveInt
    from sarj_iac_lint.guard_contracts import GuardContract, GuardContracts


CONTRACT_PATH = ".sarj-terraform-guards.json"
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_BLOB_HEADER = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64}) blob ([0-9]+)\n")
_LIMIT = 500_000
_SHOWN_OID = 12
_MAX_RELOCATIONS = 8
_MAX_HISTORY = 500
_GIT_LIMIT = timedelta(seconds=10)
_GIT_WALL_LIMIT = timedelta(minutes=2)
_WORKTREE = "worktree"
_PENDING = "pending"
_PROMOTION_PARENT_COUNT = 2
_TREE_BATCH_SIZE = 64
_HISTORY_BATCH_SIZES = (1, 8, 16, 32, 64)
_PARSE_CACHE_SIZE = 128
_PARSE_CACHE_SLOTS_PER_PATH = 3
_PLAIN_LABEL = re.compile(r"[A-Za-z0-9_-]+")

type _Sources = Callable[[str], Mapping[str, str]]
type _ParseContracts = Callable[[str, str], tuple[GuardContract, ...]]


class UnprovenGuardsError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class _Introduction:
    commit: str
    parents: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ConfiguredManifest:
    introductions: tuple[_Introduction, ...]
    source: str


@dataclass(frozen=True, slots=True)
class _OriginalSource:
    revision: str
    mode: str


@dataclass(frozen=True, slots=True)
class _OriginalSources:
    revision: str
    by_path: Mapping[str, _OriginalSource]


@dataclass(frozen=True, slots=True)
class _StagedIndexState:
    present: tuple[str, ...]
    absent: tuple[str, ...]
    modes: Mapping[str, str]
    has_absent: bool


@dataclass(frozen=True, slots=True)
class _StagedSources:
    sources: tuple[str, ...]
    has_absent: bool


@dataclass(frozen=True, slots=True)
class _PrefetchedModes:
    revision: str
    future: Future[dict[str, str]]


@dataclass(frozen=True, slots=True)
class _PrefetchedDeleted:
    paths: frozenset[str]
    future: Future[Mapping[str, str]]


@dataclass(frozen=True, slots=True)
class _BlobKey:
    path: str
    blob: str


class CoreIAC:
    def __init__(self, root: Path, *, staged: bool = False) -> None:
        self.root = root.resolve()
        self.staged = staged
        self.environment = staged_environment(self.root) if staged else isolated_environment()
        self._readers: dict[str, _Sources] = {}
        self._fetched: dict[str, str] = {}
        self._history_cache: dict[str, tuple[_PathVersion, ...]] = {}
        self._history_blobs: dict[str, str] = {}
        self._blob_contracts: dict[_BlobKey, frozenset[GuardContract] | None] = {}
        self._next_relocation: dict[GuardContract, GuardContract | None] = {}

    def initialize(self, paths: Sequence[str], *, original_revision: str) -> str:
        self._revision(original_revision)
        if self._introductions() or (self.root / CONTRACT_PATH).exists():
            message = "guard contracts already exist; regeneration is prohibited"
            raise ValueError(message)
        if self._git("rev-parse", "--verify", "HEAD").strip() != original_revision:
            message = "initial contracts require the exact immutable original HEAD"
            raise ValueError(message)
        from sarj_iac_lint.guard_contracts import contracts_for_source  # ruff: ignore[import-outside-top-level] -- load only for guard contract initialization.

        entries = self._original_entries(original_revision, tuple(paths), contracts_for_source)
        self._verify_current(entries)
        return self._serialize(entries)

    def prepare(self) -> GuardContracts | None:
        active = self._configured_manifest()
        if active is None:
            return None
        introductions, current = active.introductions, active.source
        paths = self._manifest_paths(current)
        if len(introductions) == 1 and introductions[0].parents:
            return self._prepare_parallel(introductions, current, paths, original_rev=introductions[0].parents[0])
        self._fetched = self._fetch_proof_blobs(introductions, paths)
        return self._prepare_with_proof(introductions, current, paths)

    def _prepare_parallel(
        self,
        introductions: tuple[_Introduction, ...],
        current: str,
        paths: tuple[str, ...],
        *,
        original_rev: str,
    ) -> GuardContracts:
        present = tuple(path for path in paths if self._exists(path))
        absent = tuple(path for path in paths if not self._exists(path))
        with ThreadPoolExecutor(
            max_workers=3,
            thread_name_prefix="iac-guards",
            initializer=initialize_process_cancellation,
            initargs=(current_cancellation(),),
        ) as pool:
            modes_future = pool.submit(self._tree_modes, original_rev, paths)
            deleted_future = pool.submit(self._sources_before_deletion, absent) if absent else None
            staged_future = pool.submit(self._staged_index_state, present, absent) if self.staged else None
            self._fetched = self._fetch_proof_blobs(introductions, paths, present=present)
            return self._prepare_with_proof(
                introductions,
                current,
                paths,
                prefetched_modes=_PrefetchedModes(original_rev, modes_future),
                prefetched_deleted=_PrefetchedDeleted(frozenset(absent), deleted_future)
                if deleted_future is not None
                else None,
                prefetched_staged=staged_future,
            )

    def _prepare_with_proof(
        self,
        introductions: tuple[_Introduction, ...],
        current: str,
        paths: tuple[str, ...],
        *,
        prefetched_modes: _PrefetchedModes | None = None,
        prefetched_deleted: _PrefetchedDeleted | None = None,
        prefetched_staged: Future[_StagedIndexState] | None = None,
    ) -> GuardContracts:
        self._check_staged_manifest(current)
        originals = self._original_sources(introductions, current, paths, prefetched_modes=prefetched_modes)
        sources = originals.by_path
        from sarj_iac_lint.guard_contracts import contracts_for_source  # ruff: ignore[import-outside-top-level] -- load only for configured guard contract analysis.

        parse = lru_cache(maxsize=max(_PARSE_CACHE_SIZE, len(paths) * _PARSE_CACHE_SLOTS_PER_PATH))(
            contracts_for_source
        )
        modes = {path: source.mode for path, source in sources.items()}
        entries = tuple(
            entry
            for revision, grouped_paths in groupby(paths, key=lambda path: sources[path].revision)
            for entry in self._original_entries(revision, tuple(grouped_paths), parse, modes=modes)
        )
        original = originals.revision if introductions else self._original_revision(introductions, current)
        inherited = frozenset(path for path in paths if sources[path].revision != original)
        entries = self._preserve_relocated_guards(entries, current, inherited)
        if parse_unique_json(current) != parse_unique_json(self._serialize(entries)):
            message = "guard contracts differ from immutable original source"
            raise ValueError(message)
        return self._policy(
            entries,
            parse,
            prefetched_deleted=prefetched_deleted,
            prefetched_staged=prefetched_staged,
        )

    def _policy(
        self,
        entries: tuple[GuardContract, ...],
        parse: _ParseContracts,
        *,
        prefetched_deleted: _PrefetchedDeleted | None = None,
        prefetched_staged: Future[_StagedIndexState] | None = None,
    ) -> GuardContracts:
        from sarj_iac_lint.guard_contracts import GuardContracts  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

        recorded = frozenset(entries)
        found = self._current_contracts(entries, parse, prefetched_staged=prefetched_staged)
        gone, added = recorded - found, found - recorded
        follow = cache(self._follow_relocations)

        @cache
        def relocated(contract: GuardContract) -> bool:
            same_text_origins = [
                entry for entry in gone if (entry.kind, entry.shape) == (contract.kind, contract.shape)
            ]
            return [follow(entry) for entry in same_text_origins].count(contract) == 1

        if not all(relocated(contract) for contract in added):
            message = "new or changed Terraform guard contract"
            raise ValueError(message)
        deleted = frozenset(entry.path for entry in gone if not self._exists(entry.path))
        final = self._deleted_sources(deleted, prefetched_deleted)
        for entry in gone:
            if entry.path not in deleted or (entry.path in final and entry not in parse(entry.path, final[entry.path])):
                continue
            target = follow(entry)
            if not (self._retired_after_move(entry, parse) if target is None else relocated(target)):
                message = f"guarded file is missing: {entry.path}; merge the removal of its guards before deleting it"
                raise ValueError(message)
        return GuardContracts(self.root, found & recorded, relocated)

    def _deleted_sources(
        self,
        deleted: frozenset[str],
        prefetched_deleted: _PrefetchedDeleted | None,
    ) -> Mapping[str, str]:
        if not deleted:
            return {}
        if prefetched_deleted is not None and deleted.issubset(prefetched_deleted.paths):
            return {path: source for path, source in prefetched_deleted.future.result().items() if path in deleted}
        return self._sources_before_deletion(sorted(deleted))

    def _fetch_proof_blobs(
        self,
        introductions: Sequence[_Introduction],
        paths: Sequence[str],
        *,
        present: Sequence[str] | None = None,
    ) -> dict[str, str]:
        staged_paths = (path for path in paths if self._exists(path)) if present is None else present
        staged = (CONTRACT_PATH, MANIFEST_NAME, *staged_paths) if self.staged else ()
        return self._fetch(
            (
                *(f"{introduced.commit}:{CONTRACT_PATH}" for introduced in introductions),
                *(f":{path}" for path in staged),
                *(
                    f"{introduced.parents[0]}:{path}"
                    for introduced in introductions
                    if introduced.parents
                    for path in paths
                ),
            )
        )

    def _configured_manifest(self) -> _ConfiguredManifest | None:
        manifest = load(self.root)
        option = None if manifest is None else manifest.terraform_guard_contracts
        exists = (self.root / CONTRACT_PATH).exists()
        if option is None and not exists and not (self.root / ".git").exists():
            return None
        introductions = self._introductions()
        if option is None and not exists and not introductions:
            return None
        if option != CONTRACT_PATH:
            message = "existing guard contracts require their SARJ222 rule option"
            raise ValueError(message)
        return _ConfiguredManifest(introductions, self._read_file(CONTRACT_PATH))

    def _check_staged_manifest(self, current: str) -> None:
        if not self.staged:
            return
        manifest, configuration = self._blobs([f":{CONTRACT_PATH}", f":{MANIFEST_NAME}"])
        if manifest != current:
            message = "staged guard contract manifest differs from analyzed worktree"
            raise ValueError(message)
        staged_config: object = tomllib.loads(configuration)
        if terraform_guard_contract_option(as_table(staged_config)) != CONTRACT_PATH:
            message = "staged SARJ222 rule option is missing or malformed"
            raise ValueError(message)

    def _original_revision(
        self, introductions: tuple[_Introduction, ...], current: str, *, promoted: bool = False
    ) -> str:
        if len(introductions) > 1:
            message = "guard contract manifest was removed and reintroduced"
            raise ValueError(message)
        if not introductions:
            return self._git("rev-parse", "--verify", "HEAD").strip()
        introduced = introductions[0]
        if self._blobs([f"{introduced.commit}:{CONTRACT_PATH}"]) != (current,):
            if promoted:
                message = "immutable guard contract manifest was changed on the merged branch after it was added there"
                raise ValueError(message)
            message = (
                f"immutable guard contract manifest was changed: {CONTRACT_PATH} is a fixed record and stays as it was "
                "added, also when you remove a guard it lists. Restore it, then run the same command again: "
                f"git restore --source={introduced.commit[:_SHOWN_OID]} --staged --worktree -- ':(top){CONTRACT_PATH}'"
            )
            raise ValueError(message)
        if not introduced.parents:
            message = "guard contract manifest has no immutable original revision"
            raise ValueError(message)
        return introduced.parents[0]

    def _original_sources(
        self,
        introductions: tuple[_Introduction, ...],
        current: str,
        paths: Sequence[str],
        *,
        promoted: bool = False,
        prefetched_modes: _PrefetchedModes | None = None,
    ) -> _OriginalSources:
        revision = self._original_revision(introductions, current, promoted=promoted)
        modes = (
            prefetched_modes.future.result()
            if prefetched_modes is not None and prefetched_modes.revision == revision
            else self._tree_modes(revision, paths)
        )
        sources = {path: _OriginalSource(revision, modes[path]) for path in paths if path in modes}
        missing = tuple(path for path in paths if path not in sources)
        if not missing:
            return _OriginalSources(revision, sources)
        if not introductions:
            message = "guard original must be a regular immutable Git blob"
            raise ValueError(message)
        imported = self._imported_contract_source(introductions[0], current)
        sources.update(self._original_sources(self._introductions(imported), current, missing, promoted=True).by_path)
        return _OriginalSources(revision, sources)

    def _imported_contract_source(self, introduced: _Introduction, current: str) -> str:
        if len(introduced.parents) != _PROMOTION_PARENT_COUNT:
            message = "missing guard originals require a two-parent contract promotion"
            raise ValueError(message)
        source = introduced.parents[1]
        mode = self._git("ls-tree", source, "--", CONTRACT_PATH).split(maxsplit=1)
        if not mode or mode[0] != "100644" or self._git("show", f"{source}:{CONTRACT_PATH}") != current:
            message = "promoted guard contract differs from its immutable source"
            raise ValueError(message)
        return source

    def _preserve_relocated_guards(
        self, entries: tuple[GuardContract, ...], current: str, inherited: frozenset[str]
    ) -> tuple[GuardContract, ...]:
        if not inherited:
            return entries
        guards = as_table(parse_unique_json(current))["guards"]
        if not is_object_list(guards):
            message = "guard contracts must contain existing guards"
            raise ValueError(message)
        expected = Counter(json.dumps(guard, sort_keys=True) for guard in guards)
        moved = Counter(_module_guard_identity(entry) for entry in entries if entry.path in inherited)
        preserved: list[GuardContract] = []
        for entry in entries:
            identity = json.dumps(asdict(entry), sort_keys=True)
            if expected[identity]:
                expected[identity] -= 1
                preserved.append(entry)
                continue
            key = _module_guard_identity(entry)
            if entry.path in inherited or not moved[key]:
                message = "guard contracts differ from immutable original source"
                raise ValueError(message)
            moved[key] -= 1
        if any(moved.values()):
            message = "promoted guard files must preserve existing same-module guards"
            raise ValueError(message)
        return tuple(preserved)

    def _manifest_paths(self, source: str) -> tuple[str, ...]:
        value = as_table(parse_unique_json(source))
        if set(value) != {"schema", "guards"}:
            message = "malformed Terraform guard contract manifest"
            raise ValueError(message)
        if type(value["schema"]) is not int or value["schema"] != 1:
            message = "unsupported Terraform guard contract schema"
            raise ValueError(message)
        guards = value["guards"]
        if not is_object_list(guards) or not guards:
            message = "guard contracts must contain existing guards"
            raise ValueError(message)
        return tuple(sorted({_entry_path(guard) for guard in guards}))

    def _original_entries(
        self,
        revision: str,
        paths: Sequence[str],
        parse: _ParseContracts,
        *,
        modes: Mapping[str, str] | None = None,
    ) -> tuple[GuardContract, ...]:
        from sarj_iac_lint.guard_contracts import relative_tf_path  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

        if not paths or len(set(paths)) != len(paths):
            message = "guard contract capture needs unique existing paths"
            raise ValueError(message)
        for path in sorted(paths):
            relative_tf_path(path)
            self._contained(path)
        if modes is None:
            modes = self._tree_modes(revision, paths)
        if any(modes.get(path) != "100644" for path in paths):
            message = "guard original must be a regular immutable Git blob"
            raise ValueError(message)
        entries: list[GuardContract] = []
        ordered = sorted(paths)
        for path, source in zip(ordered, self._blobs([f"{revision}:{path}" for path in ordered]), strict=True):
            found = parse(path, source)
            if not found:
                message = "unowned or stale guard contract path"
                raise ValueError(message)
            entries.extend(found)
        return tuple(entries)

    def _tree_modes(self, revision: str, paths: Sequence[str]) -> dict[str, str]:
        modes: dict[str, str] = {}
        for batch in batched(paths, _TREE_BATCH_SIZE, strict=False):
            modes.update(
                (record.path, record.mode) for record in _records(self._git("ls-tree", "-z", revision, "--", *batch))
            )
        return modes

    def _current_contracts(
        self,
        entries: Sequence[GuardContract],
        parse: _ParseContracts,
        *,
        prefetched_staged: Future[_StagedIndexState] | None,
    ) -> frozenset[GuardContract]:
        paths = sorted({entry.path for entry in entries})
        present = [path for path in paths if self._exists(path)]
        present_set = frozenset(present)
        current = frozenset(entry for path in present for entry in parse(path, self._read_file(path)))
        if self.staged:
            self._check_staged_contracts(
                current,
                present,
                [path for path in paths if path not in present_set],
                parse,
                prefetched_staged=prefetched_staged,
            )
        return current

    def _staged_index_state(self, present: tuple[str, ...], absent: tuple[str, ...]) -> _StagedIndexState:
        modes: dict[str, str] = {}
        if present:
            for record in _records(self._git("ls-files", "--stage", "-z", "--", *present)):
                modes.setdefault(record.path, record.mode)
        return _StagedIndexState(present, absent, modes, bool(absent and self._git("ls-files", "-z", "--", *absent)))

    def _check_staged_contracts(
        self,
        current: frozenset[GuardContract],
        present: Sequence[str],
        absent: Sequence[str],
        parse: _ParseContracts,
        *,
        prefetched_staged: Future[_StagedIndexState] | None,
    ) -> None:
        staged = self._staged_sources_and_absent(present, absent, prefetched_staged)
        indexed = frozenset(
            entry for path, source in zip(present, staged.sources, strict=True) for entry in parse(path, source)
        )
        if indexed != current or staged.has_absent:
            message = "staged guard contracts differ from analyzed worktree"
            raise ValueError(message)

    def _staged_sources_and_absent(
        self,
        present: Sequence[str],
        absent: Sequence[str],
        prefetched_staged: Future[_StagedIndexState] | None,
    ) -> _StagedSources:
        state = prefetched_staged.result() if prefetched_staged is not None else None
        if state is not None and state.present == tuple(present) and state.absent == tuple(absent):
            if any(state.modes.get(path) != "100644" for path in present):
                message = "contracted guard missing or not a regular file in active index"
                raise ValueError(message)
            return _StagedSources(self._blobs([f":{path}" for path in present]) if present else (), state.has_absent)
        return _StagedSources(
            self._index_files(present) if present else (),
            bool(absent and self._git("ls-files", "-z", "--", *absent)),
        )

    def _sources_before_deletion(self, paths: Sequence[str]) -> Mapping[str, str]:
        if not paths:
            return {}
        in_head = self._tree_modes("HEAD", paths)
        names = {path: f"HEAD:{path}" for path, mode in in_head.items() if mode == "100644"}
        if earlier := [path for path in paths if path not in in_head]:
            names |= self._blobs_before_deletion(earlier)
        return dict(zip(names, self._blobs(tuple(names.values())) if names else (), strict=True))

    def _blobs_before_deletion(self, paths: Sequence[str]) -> Mapping[str, str]:
        history = self._git(
            "log",
            "--first-parent",
            "--raw",
            "-z",
            "--no-abbrev",
            "--no-renames",
            "--diff-filter=D",
            "--format=",
            "HEAD",
            "--",
            *paths,
        )
        last: dict[str, str | None] = {}
        for metadata, path in batched(history.split("\0")[:-1], 2, strict=True):
            mode, _, blob, *_ = metadata.removeprefix(":").split()
            last.setdefault(path, blob if mode == "100644" else None)
        return {path: blob for path, blob in last.items() if blob is not None}

    def _exists(self, path: str) -> bool:
        candidate = self.root / path
        return candidate.exists() or candidate.is_symlink()

    def _follow_relocations(self, entry: GuardContract) -> GuardContract | None:
        for candidates in (self._other_file_of_module, self._relocations):
            try:
                if (found := next((target for target in candidates(entry) if self._present(target)), None)) is not None:
                    return found
            except ValueError, TypeError, OSError, subprocess.SubprocessError, UnicodeDecodeError:
                continue
        return None

    def _other_file_of_module(self, entry: GuardContract) -> Iterator[GuardContract]:
        from sarj_iac_lint.guard_contracts import contract_in_other_file  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

        target = contract_in_other_file(entry, self._reader(_WORKTREE)(posixpath.dirname(entry.path)))
        if target is not None:
            yield target

    def _retired_after_move(self, entry: GuardContract, parse: _ParseContracts) -> bool:
        moves = tuple(self._relocations(entry))
        if not moves or len(moves) == _MAX_RELOCATIONS:
            return False
        last = moves[-1]
        if self._exists(last.path):
            return last not in parse(last.path, self._read_file(last.path))
        final = self._sources_before_deletion([last.path])
        return last.path in final and last not in parse(last.path, final[last.path])

    def _relocations(self, entry: GuardContract) -> Iterator[GuardContract]:
        seen = {entry}
        current = entry
        for _ in range(_MAX_RELOCATIONS):
            target = self._single_relocation(current)
            if target is None or target in seen:
                return
            yield target
            seen.add(target)
            current = target

    def _single_relocation(self, current: GuardContract) -> GuardContract | None:
        if current in self._next_relocation:
            return self._next_relocation[current]
        from sarj_iac_lint.guard_contracts import relocated_contract  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

        evidence = self._removal_evidence(current)
        target = (
            None
            if evidence is None
            else relocated_contract(current, evidence.before, evidence.after, evidence.directories)
        )
        self._next_relocation[current] = target
        return target

    @cached_property
    def _has_head(self) -> bool:
        return bool(self._git("rev-parse", "--verify", "--quiet", "HEAD", absent_ok=True))

    def _removal_evidence(self, entry: GuardContract) -> _Evidence | None:
        if not self._has_head or not (versions := self._path_history(entry.path)):
            return None
        checked: dict[str, bool] = {}
        batch_step = 0
        newer: str | None = None
        for index, version in enumerate(versions):
            blob = version.blob
            if blob is not None:
                if blob not in checked:
                    batch_step = self._ensure_history_blob(entry.path, blob, versions[index:], batch_step)
                    checked[blob] = self._blob_contains(entry, blob)
                if checked[blob]:
                    return self._evidence_at(entry, index=index, newer=newer)
            newer = version.commit
        return None

    def _path_history(self, path: str) -> tuple[_PathVersion, ...]:
        if path not in self._history_cache:
            history = self._git(
                "log",
                "--first-parent",
                "--raw",
                "--no-abbrev",
                "--no-renames",
                f"-n{_MAX_HISTORY}",
                "--format=%H",
                "HEAD",
                "--",
                path,
            )
            self._history_cache[path] = tuple(_path_versions(history))
        return self._history_cache[path]

    def _ensure_history_blob(self, path: str, blob: str, remaining: Sequence[_PathVersion], batch_step: int) -> int:
        if blob in self._history_blobs or _BlobKey(path, blob) in self._blob_contracts:
            return batch_step
        limit = _HISTORY_BATCH_SIZES[min(batch_step, len(_HISTORY_BATCH_SIZES) - 1)]
        self._prefetch_history_blobs(path, remaining, limit=limit)
        return batch_step + 1

    def _evidence_at(self, entry: GuardContract, *, index: int, newer: str | None) -> _Evidence | None:
        if index == 0:
            return self._pending_evidence(entry)
        return None if newer is None else self._commit_evidence(newer, entry)

    def _prefetch_history_blobs(self, path: str, versions: Sequence[_PathVersion], *, limit: PositiveInt) -> None:
        pending: list[str] = []
        seen: set[str] = set()
        for version in versions:
            blob = version.blob
            if (
                blob is None
                or blob in seen
                or blob in self._history_blobs
                or _BlobKey(path, blob) in self._blob_contracts
            ):
                continue
            seen.add(blob)
            pending.append(blob)
            if len(pending) == limit:
                break
        if pending:
            for blob, source in zip(pending, self._blobs(pending), strict=True):
                self._history_blobs[blob] = source

    def _blob_contains(self, entry: GuardContract, blob: str) -> bool:
        key = _BlobKey(entry.path, blob)
        if key in self._blob_contracts:
            cached = self._blob_contracts[key]
            return cached is not None and entry in cached
        source = self._history_blobs[blob]
        if not _may_contain_entry(entry, source):
            return False
        from sarj_iac_lint.guard_contracts import contracts_for_source  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

        try:
            contracts: frozenset[GuardContract] | None = frozenset(contracts_for_source(entry.path, source))
        except ValueError, TypeError:
            contracts = None
        self._blob_contracts[key] = contracts
        return contracts is not None and entry in contracts

    def _commit_evidence(self, commit: str, entry: GuardContract) -> _Evidence:
        changed = self._git("diff-tree", "-r", "-z", "--name-only", "--no-renames", f"{commit}^1", commit)
        return _Evidence(self._reader(f"{commit}^1"), self._reader(commit), _evidence_directories(entry, changed))

    def _pending_evidence(self, entry: GuardContract) -> _Evidence:
        return _Evidence(
            self._reader("HEAD"), self._reader(_PENDING), _evidence_directories(entry, self._pending_changes)
        )

    @cached_property
    def _pending_changes(self) -> str:
        if self.staged:
            return self._git("diff", "--cached", "-z", "--name-only", "--no-renames", "HEAD")
        return self._git("diff", "-z", "--name-only", "--no-renames", "HEAD") + self._uncapped_git(
            "ls-files", "-z", "--others", "--exclude-standard"
        )

    def _present(self, contract: GuardContract) -> bool:
        from sarj_iac_lint.guard_contracts import holds_only_declaration  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

        directory = posixpath.dirname(contract.path)
        trees = (_WORKTREE, _PENDING) if self.staged else (_WORKTREE,)
        return all(holds_only_declaration(contract, self._reader(tree)(directory)) for tree in trees)

    def _reader(self, tree: str) -> _Sources:
        if tree == _PENDING and not self.staged:
            tree = _WORKTREE
        if tree not in self._readers:
            self._readers[tree] = cache(partial(self._directory_sources, tree))
        return self._readers[tree]

    def _directory_sources(self, tree: str, directory: str) -> Mapping[str, str]:
        if tree == _WORKTREE:
            return self._worktree_directory(directory)
        if tree == _PENDING:
            listing = self._uncapped_git("ls-files", "--stage", "-z", "--", directory or ".")
            records = [record for record in _records(listing) if posixpath.dirname(record.path) == directory]
            return self._regular_tf_blobs(":", records)
        result = self._run(("ls-tree", "-z", f"{tree}:{directory}"))
        if result.returncode:
            return {}
        records = [
            _Record(posixpath.join(directory, record.path), record.mode)
            for record in _records(result.stdout.decode("utf-8"))
        ]
        return self._regular_tf_blobs(f"{tree}:", records)

    def _worktree_directory(self, directory: str) -> Mapping[str, str]:
        folder = self.root / directory
        if folder.is_symlink() or not folder.is_dir():
            return {}
        names = sorted(child.name for child in folder.iterdir() if child.is_file() and not child.is_symlink())
        return {
            path: self._read_file(path)
            for path in (posixpath.join(directory, name) for name in names)
            if path.endswith(".tf")
        }

    def _regular_tf_blobs(self, prefix: str, records: Sequence[_Record]) -> Mapping[str, str]:
        paths = [record.path for record in records if record.mode == "100644" and record.path.endswith(".tf")]
        return dict(zip(paths, self._blobs([f"{prefix}{path}" for path in paths]) if paths else (), strict=True))

    def _verify_current(self, entries: Sequence[GuardContract]) -> None:
        from sarj_iac_lint.guard_contracts import verify_sources  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

        paths = sorted({entry.path for entry in entries})
        verify_sources(frozenset(entries), {path: self._read_file(path) for path in paths})
        if self.staged:
            verify_sources(frozenset(entries), dict(zip(paths, self._index_files(paths), strict=True)))

    def _index_files(self, paths: Sequence[str]) -> tuple[str, ...]:
        modes: dict[str, str] = {}
        for record in _records(self._git("ls-files", "--stage", "-z", "--", *paths)):
            modes.setdefault(record.path, record.mode)
        if any(modes.get(path) != "100644" for path in paths):
            message = "contracted guard missing or not a regular file in active index"
            raise ValueError(message)
        return self._blobs([f":{path}" for path in paths])

    def _contained(self, path: str) -> Path:
        candidate = self.root / path
        if candidate.resolve() != candidate or candidate.is_symlink():
            message = "guard contract paths cannot traverse symlinks"
            raise ValueError(message)
        candidate.resolve().relative_to(self.root)
        return candidate

    def _read_file(self, path: str) -> str:
        candidate = self._contained(path)
        if not candidate.is_file() or candidate.stat().st_size > _LIMIT:
            message = "guard contract input is missing, non-regular or oversized"
            raise ValueError(message)
        return candidate.read_text(encoding="utf-8")

    def _introductions(self, revision: str = "HEAD") -> tuple[_Introduction, ...]:
        if not self._git("rev-parse", "--verify", "--quiet", "HEAD", absent_ok=True):
            return ()
        history = self._git("log", "--first-parent", "--diff-filter=A", "--format=%H %P", revision, "--", CONTRACT_PATH)
        return tuple(_Introduction(commit, tuple(parents)) for commit, *parents in map(str.split, history.splitlines()))

    def _fetch(self, names: Sequence[str]) -> dict[str, str]:
        output = self._run(("cat-file", "--batch", "-z"), "".join(f"{name}\0" for name in names).encode()).stdout
        fetched: dict[str, str] = {}
        offset = 0
        for name in names:
            header = _BLOB_HEADER.match(output, offset)
            if header is None:
                break
            end = header.end() + int(header.group(1))
            if end - header.end() > _LIMIT or end >= len(output):
                break
            fetched[name] = output[header.end() : end].decode("utf-8")
            offset = end + 1
        return fetched

    def _blobs(self, names: Sequence[str]) -> tuple[str, ...]:
        fetched = self._fetched
        if all(name in fetched for name in names):
            return tuple(fetched[name] for name in names)
        output = self._run(("cat-file", "--batch", "-z"), "".join(f"{name}\0" for name in names).encode())
        output.check_returncode()
        blobs: list[str] = []
        offset = 0
        for _ in names:
            header_end = output.stdout.index(b"\n", offset)
            size = int(output.stdout[offset:header_end].rsplit(b" ", maxsplit=1)[1])
            if size > _LIMIT:
                message = "immutable guard contract Git input exceeds analysis limit"
                raise ValueError(message)
            blobs.append(output.stdout[header_end + 1 : header_end + 1 + size].decode("utf-8"))
            offset = header_end + 2 + size
        return tuple(blobs)

    def _uncapped_git(self, *arguments: str) -> str:
        result = self._run(arguments)
        result.check_returncode()
        return result.stdout.decode("utf-8")

    def _git(self, *arguments: str, absent_ok: bool = False) -> str:
        result = self._run(arguments)
        if absent_ok and result.returncode == 1:
            return ""
        result.check_returncode()
        if len(result.stdout) > _LIMIT:
            message = "immutable guard contract Git input exceeds analysis limit"
            raise ValueError(message)
        return result.stdout.decode("utf-8")

    def _run(self, arguments: Sequence[str], stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        git = shutil.which("git")
        if git is None:
            message = "guard contract provenance requires Git"
            raise ValueError(message)
        read = partial(
            run_bounded_query,
            [git, "--no-replace-objects", "--no-lazy-fetch", "--literal-pathspecs", "-C", str(self.root), *arguments],
            environment=self.environment,
            stdin=stdin,
            limit=_GIT_LIMIT,
            wall_limit=_GIT_WALL_LIMIT,
        )
        try:
            return read()
        except subprocess.TimeoutExpired as stopped:
            if stopped.timeout >= 2 * _GIT_LIMIT.total_seconds():
                raise
            return read()

    @staticmethod
    def _revision(value: str) -> None:
        if _OID.fullmatch(value) is None:
            message = "guard contract original revision must be a full commit ID"
            raise ValueError(message)

    @staticmethod
    def _serialize(entries: Sequence[GuardContract]) -> str:
        return json.dumps({"schema": 1, "guards": [asdict(entry) for entry in entries]}, indent=2) + "\n"


def _entry_path(value: object) -> str:
    from sarj_iac_lint.guard_contracts import relative_tf_path  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

    if not is_object_mapping(value) or set(value) != {"path", "owner", "kind", "shape"}:
        message = "malformed guard contract entry"
        raise ValueError(message)
    path = value["path"]
    if not isinstance(path, str):
        message = "guard contract path must be a string"
        raise TypeError(message)
    return relative_tf_path(path)


@dataclass(frozen=True, slots=True)
class _Record:
    path: str
    mode: str


@dataclass(frozen=True, slots=True)
class _PathVersion:
    commit: str
    blob: str | None


@dataclass(frozen=True, slots=True)
class _Evidence:
    before: _Sources
    after: _Sources
    directories: frozenset[str]


def _records(listing: str) -> Iterator[_Record]:
    for record in listing.split("\0"):
        if record:
            metadata, path = record.split("\t", maxsplit=1)
            yield _Record(path, metadata.split(maxsplit=1)[0])


def _path_versions(history: str) -> list[_PathVersion]:
    versions: list[_PathVersion] = []
    for line in history.splitlines():
        if _OID.fullmatch(line):
            versions.append(_PathVersion(line, None))
        elif line.startswith(":") and versions:
            _, mode, _, blob, _ = line[1:].split("\t", maxsplit=1)[0].split(maxsplit=4)
            versions[-1] = _PathVersion(versions[-1].commit, blob if mode == "100644" else None)
    return versions


def _evidence_directories(entry: GuardContract, changed: str) -> frozenset[str]:
    directories = {posixpath.dirname(path) for path in changed.split("\0") if path.endswith(".tf")}
    return frozenset({posixpath.dirname(entry.path), *directories})


def _may_contain_entry(entry: GuardContract, source: str) -> bool:
    owner_type, *labels = entry.owner
    if owner_type not in source:
        return False
    if "\\u" in source or "\\U" in source:
        return True
    return all(label in source for label in labels if _PLAIN_LABEL.fullmatch(label) is not None)


def _module_guard_identity(entry: GuardContract) -> str:
    return json.dumps((entry.path.rpartition("/")[0], entry.owner, entry.kind, entry.shape))
