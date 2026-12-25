from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
import importlib.util
from itertools import batched
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed read-only Git tree/index inspection.
import tempfile
import tomllib
from typing import TYPE_CHECKING, Final, NewType

from pydantic import NonNegativeInt

from sarj_standards._meta import __version__ as _standards_version, distribution_version
from sarj_standards.libs.adoption.manifest import (
    MANIFEST_NAME,
    TerraformOutputContract,
    as_table,
    terraform_internal_modules,
    terraform_output_contracts,
)
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting.result_cache import CachedResult, decode_result, encode_result
from sarj_standards.libs.staged_git import (
    has_committed_tree,
    is_git_worktree,
    isolated_environment,
    staged_environment,
)
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping


if TYPE_CHECKING:
    from repo_standards.repository import GitIdentity

    from sarj_standards.libs.diagnostics import ToolReport


_MAX_SOURCE_BYTES: Final = 64 * 1024 * 1024
_MAX_FILES: Final = 100_000
_MAX_PATH_BYTES: Final = 4096
_MAX_TOTAL_PATH_BYTES: Final = 16 * 1024 * 1024
_GIT_TIMEOUT_SECONDS: Final = 30
_BLOB_BATCH: Final = 100
_GIT_FIELD_COUNT: Final = 3
_HEX_DIGITS: Final = frozenset("0123456789abcdef")
_TERRAFORM_SUFFIXES: Final = (".tf", ".tf.json", ".tfvars", ".tfvars.json")
_TEST_SUFFIXES: Final = (".tftest.hcl", ".tftest.json")
_OTHER_CALLER_SUFFIXES: Final = (
    "terragrunt.hcl",
    "terragrunt.hcl.json",
    ".tofu",
    ".tofu.json",
    ".tfcomponent.hcl",
    ".tfcomponent.json",
    ".tfstack.hcl",
    ".tfstack.json",
)
_DISK_CACHE_SCHEMA: Final = 1
_DISK_CACHE_NAME: Final = "iac-module-outputs-v1.json"
_MAX_CACHE_ENTRIES: Final = 32
_DISK_CACHE_ENABLED = True
_DISK_CACHE_PATH: Path | None = None


_GitObjectId = NewType("_GitObjectId", str)


@dataclass(frozen=True, slots=True)
class ModuleOutputSources:
    sources: Mapping[PurePosixPath, str]
    tests: Mapping[PurePosixPath, str]
    contracts: tuple[TerraformOutputContract, ...]
    internal_modules: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ModuleOutputSnapshot:
    root: Path
    environment: Mapping[str, str]
    tracked_oids: Mapping[str, str]
    paths: tuple[PurePosixPath, ...]
    has_manifest: bool
    fingerprint: str

    def evidence_present(self, evidence_paths: Sequence[str]) -> bool:
        return all(evidence in self.tracked_oids for evidence in evidence_paths)

    def load(self) -> ModuleOutputSources:
        manifest_path = PurePosixPath(MANIFEST_NAME)
        selected = [*self.paths, *([manifest_path] if self.has_manifest else [])]
        contents = _read_selected_blobs(self.root, selected, self.tracked_oids, environment=self.environment)
        config = tomllib.loads(contents.get(manifest_path, b"").decode("utf-8"))
        contracts = terraform_output_contracts(as_table(config))
        for contract in contracts:
            if contract.evidence not in self.tracked_oids:
                message = f"External output evidence is not tracked in the selected Git tree: {contract.evidence}"
                raise ValueError(message)
        return ModuleOutputSources(
            {path: contents[path].decode("utf-8") for path in self.paths if not path.name.endswith(_TEST_SUFFIXES)},
            {
                path: contents[path].decode("utf-8", errors="replace")
                for path in self.paths
                if path.name.endswith(_TEST_SUFFIXES)
            },
            contracts,
            terraform_internal_modules(as_table(config)),
        )


@dataclass(frozen=True, slots=True)
class _TrackedRecord:
    path: str
    object_id: _GitObjectId
    encoded_size: NonNegativeInt


def inspect_sources(root: Path, *, staged: bool) -> ModuleOutputSnapshot | None:
    if not (root / ".git").exists():
        return None
    if not staged and not has_committed_tree(root):
        if not is_git_worktree(root):
            message = "Complete Git source evidence requires a readable selected repository"
            raise ValueError(message)
        return None
    environment = staged_environment(root) if staged else isolated_environment()
    tracked_oids = _tracked_blob_oids(root, staged=staged, environment=environment)
    paths = tuple(
        sorted(
            PurePosixPath(path)
            for path in tracked_oids
            if path.endswith((*_TERRAFORM_SUFFIXES, *_TEST_SUFFIXES)) or PurePosixPath(path).name == "envs.json"
        )
    )
    has_manifest = MANIFEST_NAME in tracked_oids
    digest = sha256()
    for path in paths:
        posix = path.as_posix()
        digest.update(posix.encode("utf-8"))
        digest.update(b"\0")
        digest.update(tracked_oids[posix].encode("ascii"))
        digest.update(b"\0")
    if has_manifest:
        digest.update(MANIFEST_NAME.encode("utf-8"))
        digest.update(b"\0")
        digest.update(tracked_oids[MANIFEST_NAME].encode("ascii"))
        digest.update(b"\0")
    return ModuleOutputSnapshot(
        root=root,
        environment=environment,
        tracked_oids=tracked_oids,
        paths=paths,
        has_manifest=has_manifest,
        fingerprint=digest.hexdigest(),
    )


def selected_sources(root: Path, *, staged: bool) -> ModuleOutputSources | None:
    snapshot = inspect_sources(root, staged=staged)
    return None if snapshot is None else snapshot.load()


def worktree_sources(root: Path) -> dict[PurePosixPath, str]:
    listing = _run_git(
        root,
        ("ls-files", "--cached", "--others", "--exclude-standard", "-z", "--full-name"),
        environment=isolated_environment(),
    )
    sources: dict[PurePosixPath, str] = {}
    for name in sorted(set(listing.decode("utf-8").split("\0"))):
        path = root / name
        if name.endswith(_OTHER_CALLER_SUFFIXES):
            message = f"Module calls in this file are not read: {name}"
            raise ValueError(message)
        if not name.endswith((*_TERRAFORM_SUFFIXES, *_TEST_SUFFIXES)):
            continue
        if path.is_symlink() or not path.is_file():
            message = f"Terraform path is not a regular file: {name}"
            raise ValueError(message)
        sources[PurePosixPath(name)] = path.read_bytes().decode("utf-8-sig")
    return sources


def load_cached_project_report(snapshot: ModuleOutputSnapshot, rule_ids: frozenset[str]) -> ToolReport | None:
    if (
        not _DISK_CACHE_ENABLED
        or (cache_path := _resolve_cache_path()) is None
        or (entries := _read_cache_entries(cache_path)) is None
    ):
        return None
    raw_entry = entries.get(_cache_key(snapshot, rule_ids))
    if not is_object_mapping(raw_entry):
        return None
    raw_evidence = raw_entry.get("evidencePaths")
    if not is_object_list(raw_evidence) or not all(isinstance(item, str) for item in raw_evidence):
        return None
    evidence_paths = tuple(item for item in raw_evidence if isinstance(item, str))
    if not snapshot.evidence_present(evidence_paths):
        return None
    try:
        decoded = decode_result(raw_entry.get("report"))  # pyright: ignore[reportArgumentType] -- validated by decode_result.
    except TypeError, ValueError:
        return None
    return decoded.reports[0] if len(decoded.reports) == 1 else None


def store_cached_project_report(
    snapshot: ModuleOutputSnapshot,
    rule_ids: frozenset[str],
    report: ToolReport,
    *,
    evidence_paths: Sequence[str],
) -> None:
    if not _DISK_CACHE_ENABLED or (cache_path := _resolve_cache_path()) is None:
        return
    entries = _read_cache_entries(cache_path) or {}
    key = _cache_key(snapshot, rule_ids)
    entries.pop(key, None)
    try:
        entries[key] = {
            "evidencePaths": list(evidence_paths),
            "report": encode_result(CachedResult(reports=(report,))),
        }
    except TypeError:
        return
    while len(entries) > _MAX_CACHE_ENTRIES:
        entries.pop(next(iter(entries)), None)
    _write_cache_entries(cache_path, entries)


def _cache_key(snapshot: ModuleOutputSnapshot, rule_ids: frozenset[str]) -> str:
    digest = sha256()
    digest.update(snapshot.fingerprint.encode("ascii"))
    digest.update(b"\0")
    digest.update(",".join(sorted(rule_ids)).encode("utf-8"))
    digest.update(b"\0")
    digest.update(_engine_fingerprint().encode("ascii"))
    return digest.hexdigest()


@cache
def _engine_fingerprint() -> str:
    digest = sha256()
    digest.update(_standards_version.encode("utf-8"))
    digest.update(b"\0")
    digest.update((distribution_version("sarj-iac-lint") or "").encode("utf-8"))
    digest.update(b"\0")
    spec = importlib.util.find_spec("sarj_iac_lint")
    if spec is not None and spec.origin is not None:
        package_dir = Path(spec.origin).parent
        if package_dir.is_dir():
            for path in sorted(package_dir.rglob("*.py")):
                try:
                    stat_result = path.stat()
                except OSError:
                    continue
                digest.update(path.relative_to(package_dir).as_posix().encode("utf-8"))
                digest.update(f":{stat_result.st_mtime_ns}:{stat_result.st_size}\0".encode("ascii"))
    return digest.hexdigest()


def _resolve_cache_path() -> Path | None:
    if _DISK_CACHE_PATH is not None:
        return _DISK_CACHE_PATH
    xdg = os.environ.get("XDG_CACHE_HOME", "").strip()  # ruff: ignore[banned-api] -- honor standard user cache location for derived read-only project output results.
    if xdg:
        return Path(xdg) / "sarj-standards" / _DISK_CACHE_NAME
    try:
        return Path.home() / ".cache" / "sarj-standards" / _DISK_CACHE_NAME
    except RuntimeError:
        return None


def _read_cache_entries(cache_path: Path) -> dict[str, object] | None:
    try:
        payload = parse_json(cache_path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    if not is_object_mapping(payload) or payload.get("schemaVersion") != _DISK_CACHE_SCHEMA:
        return None
    raw_entries = payload.get("entries")
    if not is_object_mapping(raw_entries):
        return None
    return {key: value for key, value in raw_entries.items() if isinstance(key, str)}


def _write_cache_entries(cache_path: Path, entries: Mapping[str, object]) -> None:
    serialized = json.dumps({"schemaVersion": _DISK_CACHE_SCHEMA, "entries": dict(entries)}, separators=(",", ":"))
    tmp_path: Path | None = None
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            prefix=".iac-module-outputs-",
            suffix=".tmp",
            dir=cache_path.parent,
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(serialized)
        tmp_path.replace(cache_path)
    except OSError:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _tracked_blob_oids(root: Path, *, staged: bool, environment: Mapping[str, str]) -> dict[str, str]:
    if staged:
        payload = _run_git(
            root,
            ("ls-files", "--cached", "--stage", "-z", "--full-name"),
            environment=environment,
        )
    else:
        tree_oid = _validated_object_id(
            _run_git(root, ("rev-parse", "--verify", "HEAD^{tree}"), environment=environment).decode("ascii").strip()
        )
        payload = _run_git(root, ("ls-tree", "-r", "-z", tree_oid), environment=environment)
    records = [item for item in payload.decode("utf-8").split("\0") if item]
    if len(records) > _MAX_FILES:
        message = "repository exceeds the 100000 tracked-file safety limit"
        raise ValueError(message)
    tracked: dict[str, str] = {}
    folded: set[str] = set()
    total_path_bytes = 0
    for record in records:
        parsed = _parse_tracked_record(record, staged=staged)
        total_path_bytes += parsed.encoded_size
        if total_path_bytes > _MAX_TOTAL_PATH_BYTES:
            message = "tracked paths exceed the 16 MiB aggregate safety limit"
            raise ValueError(message)
        casefolded = parsed.path.casefold()
        if parsed.path in tracked or casefolded in folded:
            message = "Complete tracked source evidence is required for Terraform consumers"
            raise ValueError(message)
        tracked[parsed.path] = parsed.object_id
        folded.add(casefolded)
    return tracked


def _parse_tracked_record(record: str, *, staged: bool) -> _TrackedRecord:
    metadata, separator, path = record.partition("\t")
    fields = metadata.split()
    if separator != "\t" or len(fields) != _GIT_FIELD_COUNT:
        message = "Git tracked file listing is malformed"
        raise ValueError(message)
    if staged:
        mode, object_id, stage = fields
        if stage != "0":
            message = "Git index contains unresolved merge entries"
            raise ValueError(message)
        if mode == "120000":
            message = f"tracked path is a symlink: {path}"
            raise ValueError(message)
        if mode == "160000":
            message = f"tracked path is a Git submodule: {path}"
            raise ValueError(message)
        if mode not in {"100644", "100755"}:
            message = f"tracked path has an unsupported Git mode: {path}"
            raise ValueError(message)
    else:
        mode, object_type, object_id = fields
        if mode == "120000":
            message = f"tracked path is a symlink: {path}"
            raise ValueError(message)
        if object_type != "blob":
            message = f"tracked path is not a regular file: {path}"
            raise ValueError(message)
    validated_oid = _validated_object_id(object_id)
    encoded_size = len(path.encode("utf-8"))
    if not path or encoded_size > _MAX_PATH_BYTES:
        message = "tracked path exceeds safety limits"
        raise ValueError(message)
    return _TrackedRecord(path=path, object_id=validated_oid, encoded_size=encoded_size)


def _read_selected_blobs(
    root: Path,
    paths: Sequence[PurePosixPath],
    tracked_oids: Mapping[str, str],
    *,
    environment: Mapping[str, str],
) -> dict[PurePosixPath, bytes]:
    if not paths:
        return {}
    contents: dict[PurePosixPath, bytes] = {}
    total_size = 0
    for batch in batched(paths, _BLOB_BATCH, strict=False):
        oids = [tracked_oids[path.as_posix()] for path in batch]
        raw = _run_git(
            root,
            ("cat-file", "--batch"),
            environment=environment,
            stdin=("".join(f"{oid}\n" for oid in oids)).encode("ascii"),
        )
        total_size = _parse_cat_file_batch(raw, batch, oids, contents, total_size=total_size)
    if set(contents) != set(paths):
        message = "Complete selected Terraform source evidence is required"
        raise ValueError(message)
    return contents


def _parse_cat_file_batch(
    raw: bytes,
    batch: tuple[PurePosixPath, ...],
    oids: Sequence[str],
    contents: dict[PurePosixPath, bytes],
    *,
    total_size: int,
) -> int:
    offset = 0
    for path, expected_oid in zip(batch, oids, strict=True):
        newline = raw.find(b"\n", offset)
        if newline == -1:
            message = "Complete selected Terraform source evidence is required"
            raise ValueError(message)
        header = raw[offset:newline].decode("ascii", errors="replace").split()
        offset = newline + 1
        if len(header) != _GIT_FIELD_COUNT or header[0] != expected_oid or header[1] != "blob":
            message = "Complete selected Terraform source evidence is required"
            raise ValueError(message)
        blob_size = int(header[2])
        total_size += blob_size
        if total_size > _MAX_SOURCE_BYTES:
            message = "Complete Terraform source snapshot exceeds the 64 MiB safety limit"
            raise ValueError(message)
        end = offset + blob_size
        if end + 1 > len(raw) or raw[end : end + 1] != b"\n":
            message = "Complete selected Terraform source evidence is required"
            raise ValueError(message)
        contents[path] = raw[offset:end]
        offset = end + 1
    if offset != len(raw):
        message = "Complete selected Terraform source evidence is required"
        raise ValueError(message)
    return total_size


def _run_git(
    root: Path, arguments: tuple[str, ...], *, environment: Mapping[str, str], stdin: bytes | None = None
) -> bytes:
    command = (
        _git_executable(),
        "--no-replace-objects",
        "--no-lazy-fetch",
        "--no-optional-locks",
        "-C",
        str(root),
        *arguments,
    )
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git plumbing query.
        command,
        input=stdin,
        env=dict(environment),
        capture_output=True,
        check=False,
        timeout=_GIT_TIMEOUT_SECONDS,
    )
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip() or f"git exited {result.returncode}"
        message = f"Complete Git source evidence is unavailable: {detail}"
        raise ValueError(message)
    return result.stdout


def _git_executable() -> str:
    if (executable := shutil.which("git")) is None:
        message = "Git executable is unavailable"
        raise ValueError(message)
    return executable


def _validated_object_id(object_id: str) -> _GitObjectId:
    if len(object_id) not in {40, 64} or any(char not in _HEX_DIGITS for char in object_id):
        message = "Git object ID is malformed"
        raise ValueError(message)
    return _GitObjectId(object_id)


def staged_module_index(root: Path, inputs: Mapping[Path, bytes]) -> GitIdentity:
    from repo_standards.repository import git_index_identity  # ruff: ignore[import-outside-top-level] -- defer repo_standards off read-only snapshot checks.
    from sarj_iac_lint.terraform import is_terraform  # ruff: ignore[import-outside-top-level] -- Terraform owns supported source representations.

    index = git_index_identity(root)
    snapshot = selected_sources(root, staged=True)
    if snapshot is None or git_index_identity(root) != index:
        message = "Cannot establish a stable staged Terraform module"
        raise ValueError(message)
    directories = {path.parent for path in inputs}
    current = {
        path for directory in directories for path in directory.iterdir() if path.is_file() and is_terraform(path)
    }
    if current != set(inputs):
        message = "Terraform module membership changed during analysis; rerun the command"
        raise ValueError(message)
    staged_sources = {
        root / path: source.removeprefix("\ufeff")
        for path, source in snapshot.sources.items()
        if is_terraform(path) and (root / path).parent in directories
    }
    if set(staged_sources) != set(inputs) or any(
        raw.decode("utf-8-sig") != staged_sources[path] for path, raw in inputs.items()
    ):
        message = "Terraform module context differs from the staged index; stage the intended module sources before checking or fixing"
        raise ValueError(message)
    return index
