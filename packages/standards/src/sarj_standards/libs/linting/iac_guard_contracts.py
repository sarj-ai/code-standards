from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from itertools import batched, groupby
import json
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- immutable Git provenance, never deployment operations.
import tomllib
from typing import TYPE_CHECKING

from sarj_standards.libs.adoption.manifest import as_table, load, terraform_guard_contract_option
from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.staged_git import isolated_environment, staged_environment
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from sarj_iac_lint.guard_contracts import GuardContract, GuardContracts


CONTRACT_PATH = ".sarj-terraform-guards.json"
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_LIMIT = 500_000
_PROMOTION_PARENT_COUNT = 2
_TREE_BATCH_SIZE = 64


class CoreIAC:
    def __init__(self, root: Path, *, staged: bool = False) -> None:
        self.root = root.resolve()
        self.staged = staged
        self.environment = staged_environment(self.root) if staged else isolated_environment()

    def initialize(self, paths: Sequence[str], *, original_revision: str) -> str:
        self._revision(original_revision)
        if self._introductions() or (self.root / CONTRACT_PATH).exists():
            message = "guard contracts already exist; regeneration is prohibited"
            raise ValueError(message)
        if self._git("rev-parse", "--verify", "HEAD").strip() != original_revision:
            message = "initial contracts require the exact immutable original HEAD"
            raise ValueError(message)
        entries = self._original_entries(original_revision, tuple(paths))
        self._verify_current(entries)
        return self._serialize(entries)

    def prepare(self) -> GuardContracts | None:
        active = self._configured_manifest()
        if active is None:
            return None
        from sarj_iac_lint.guard_contracts import GuardContracts  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

        introductions, current = active
        self._check_staged_manifest(current)
        paths = self._manifest_paths(current)
        sources = self._original_sources(introductions, current, paths)
        entries = tuple(
            entry
            for revision, grouped_paths in groupby(paths, key=sources.__getitem__)
            for entry in self._original_entries(revision, tuple(grouped_paths))
        )
        original = self._original_revision(introductions, current)
        inherited = frozenset(path for path in paths if sources[path] != original)
        entries = self._preserve_relocated_guards(entries, current, inherited)
        if parse_unique_json(current) != parse_unique_json(self._serialize(entries)):
            message = "guard contracts differ from immutable original source"
            raise ValueError(message)
        return GuardContracts(self.root, self._retained_contracts(entries))

    def _configured_manifest(self) -> tuple[tuple[str, ...], str] | None:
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
        return introductions, self._read_file(CONTRACT_PATH)

    def _check_staged_manifest(self, current: str) -> None:
        if not self.staged:
            return
        if self._git("show", f":{CONTRACT_PATH}") != current:
            message = "staged guard contract manifest differs from analyzed worktree"
            raise ValueError(message)
        staged_config: object = tomllib.loads(self._git("show", ":.sarj-standards.toml"))
        if terraform_guard_contract_option(as_table(staged_config)) != CONTRACT_PATH:
            message = "staged SARJ222 rule option is missing or malformed"
            raise ValueError(message)

    def _original_revision(self, introductions: tuple[str, ...], current: str) -> str:
        if len(introductions) > 1:
            message = "guard contract manifest was removed and reintroduced"
            raise ValueError(message)
        if not introductions:
            return self._git("rev-parse", "--verify", "HEAD").strip()
        introduced = introductions[0]
        if self._git("show", f"{introduced}:{CONTRACT_PATH}") != current:
            message = "immutable guard contract manifest was changed"
            raise ValueError(message)
        return self._git("rev-parse", "--verify", f"{introduced}^1").strip()

    def _original_sources(self, introductions: tuple[str, ...], current: str, paths: Sequence[str]) -> dict[str, str]:
        revision = self._original_revision(introductions, current)
        modes = self._tree_modes(revision, paths)
        sources = {path: revision for path in paths if path in modes}
        missing = tuple(path for path in paths if path not in sources)
        if not missing:
            return sources
        if not introductions:
            message = "guard original must be a regular immutable Git blob"
            raise ValueError(message)
        imported = self._imported_contract_source(introductions[0], current)
        sources.update(self._original_sources(self._introductions(imported), current, missing))
        return sources

    def _imported_contract_source(self, introduced: str, current: str) -> str:
        parents = self._git("show", "--no-patch", "--format=%P", introduced).split()
        if len(parents) != _PROMOTION_PARENT_COUNT:
            message = "missing guard originals require a two-parent contract promotion"
            raise ValueError(message)
        source = parents[1]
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

    def _original_entries(self, revision: str, paths: Sequence[str]) -> tuple[GuardContract, ...]:
        from sarj_iac_lint.guard_contracts import contracts_for_source, relative_tf_path  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

        if not paths or len(set(paths)) != len(paths):
            message = "guard contract capture needs unique existing paths"
            raise ValueError(message)
        for path in sorted(paths):
            relative_tf_path(path)
            self._contained(path)
        modes = self._tree_modes(revision, paths)
        if any(modes.get(path) != "100644" for path in paths):
            message = "guard original must be a regular immutable Git blob"
            raise ValueError(message)
        entries: list[GuardContract] = []
        ordered = sorted(paths)
        for path, source in zip(ordered, self._blobs([f"{revision}:{path}" for path in ordered]), strict=True):
            found = contracts_for_source(path, source)
            if not found:
                message = "unowned or stale guard contract path"
                raise ValueError(message)
            entries.extend(found)
        return tuple(entries)

    def _tree_modes(self, revision: str, paths: Sequence[str]) -> dict[str, str]:
        modes: dict[str, str] = {}
        for batch in batched(paths, _TREE_BATCH_SIZE, strict=False):
            for record in self._git("ls-tree", "-z", revision, "--", *batch).split("\0"):
                if record:
                    metadata, path = record.split("\t", maxsplit=1)
                    modes[path] = metadata.split(maxsplit=1)[0]
        return modes

    def _retained_contracts(self, entries: Sequence[GuardContract]) -> frozenset[GuardContract]:
        from sarj_iac_lint.guard_contracts import contracts_for_source  # ruff: ignore[import-outside-top-level] -- use the native guard parser after immutable provenance is verified.

        paths = sorted({entry.path for entry in entries})
        retained = frozenset(entry for path in paths for entry in contracts_for_source(path, self._read_file(path)))
        if not retained <= frozenset(entries):
            message = "new or changed Terraform guard contract"
            raise ValueError(message)
        if self.staged:
            indexed = frozenset(
                entry
                for path, source in zip(paths, self._index_files(paths), strict=True)
                for entry in contracts_for_source(path, source)
            )
            if indexed != retained:
                message = "staged guard contracts differ from analyzed worktree"
                raise ValueError(message)
        return retained

    def _verify_current(self, entries: Sequence[GuardContract]) -> None:
        from sarj_iac_lint.guard_contracts import verify_sources  # ruff: ignore[import-outside-top-level] -- load only for selected IaC contract analysis.

        paths = sorted({entry.path for entry in entries})
        verify_sources(frozenset(entries), {path: self._read_file(path) for path in paths})
        if self.staged:
            verify_sources(frozenset(entries), dict(zip(paths, self._index_files(paths), strict=True)))

    def _index_files(self, paths: Sequence[str]) -> tuple[str, ...]:
        modes: dict[str, str] = {}
        for record in self._git("ls-files", "--stage", "-z", "--", *paths).split("\0"):
            if record:
                metadata, path = record.split("\t", maxsplit=1)
                modes.setdefault(path, metadata.split(maxsplit=1)[0])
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

    def _introductions(self, revision: str = "HEAD") -> tuple[str, ...]:
        if not self._git("rev-parse", "--verify", "--quiet", "HEAD", absent_ok=True):
            return ()
        return tuple(
            self._git(
                "log", "--first-parent", "--diff-filter=A", "--format=%H", revision, "--", CONTRACT_PATH
            ).splitlines()
        )

    def _blobs(self, names: Sequence[str]) -> tuple[str, ...]:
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
        return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only argv, no shell or replacement objects.
            [git, "--no-replace-objects", "--no-lazy-fetch", "--literal-pathspecs", "-C", str(self.root), *arguments],
            input=stdin,
            env=self.environment,
            capture_output=True,
            check=False,
            timeout=10,
        )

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


def _module_guard_identity(entry: GuardContract) -> str:
    return json.dumps((entry.path.rpartition("/")[0], entry.owner, entry.kind, entry.shape))
