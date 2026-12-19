from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import batched
from pathlib import PurePosixPath
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed read-only Git tree/index inspection.
import tomllib
from typing import TYPE_CHECKING, Final, NewType

from pydantic import NonNegativeInt
from repo_standards.repository import GitIdentity, git_index_identity

from sarj_standards.libs.adoption.manifest import (
    MANIFEST_NAME,
    TerraformOutputContract,
    as_table,
    terraform_internal_modules,
    terraform_output_contracts,
)
from sarj_standards.libs.staged_git import (
    has_committed_tree,
    is_git_worktree,
    isolated_environment,
    staged_environment,
)


if TYPE_CHECKING:
    from pathlib import Path


_MAX_SOURCE_BYTES: Final = 64 * 1024 * 1024
_MAX_FILES: Final = 100_000
_MAX_PATH_BYTES: Final = 4096
_MAX_TOTAL_PATH_BYTES: Final = 16 * 1024 * 1024
_GIT_TIMEOUT_SECONDS: Final = 30
_BLOB_BATCH: Final = 100
_GIT_FIELD_COUNT: Final = 3
_HEX_DIGITS: Final = frozenset("0123456789abcdef")
_TERRAFORM_SUFFIXES: Final = (".tf", ".tf.json", ".tfvars", ".tfvars.json")


_GitObjectId = NewType("_GitObjectId", str)


@dataclass(frozen=True, slots=True)
class ModuleOutputSources:
    sources: Mapping[PurePosixPath, str]
    contracts: tuple[TerraformOutputContract, ...]
    internal_modules: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _TrackedRecord:
    path: str
    object_id: _GitObjectId
    encoded_size: NonNegativeInt


def selected_sources(root: Path, *, staged: bool) -> ModuleOutputSources | None:
    if not (root / ".git").exists():
        return None
    if not staged and not has_committed_tree(root):
        if not is_git_worktree(root):
            message = "Complete Git source evidence requires a readable selected repository"
            raise ValueError(message)
        return None
    environment = staged_environment(root) if staged else isolated_environment()
    tracked_oids = _tracked_blob_oids(root, staged=staged, environment=environment)
    paths = sorted(
        PurePosixPath(path)
        for path in tracked_oids
        if path.endswith(_TERRAFORM_SUFFIXES) or PurePosixPath(path).name == "envs.json"
    )
    manifest_path = PurePosixPath(MANIFEST_NAME)
    selected = [*paths, *([manifest_path] if MANIFEST_NAME in tracked_oids else [])]
    contents = _read_selected_blobs(root, selected, tracked_oids, environment=environment)
    config = tomllib.loads(contents.get(manifest_path, b"").decode("utf-8"))
    contracts = terraform_output_contracts(as_table(config))
    for contract in contracts:
        if contract.evidence not in tracked_oids:
            message = f"External output evidence is not tracked in the selected Git tree: {contract.evidence}"
            raise ValueError(message)
    return ModuleOutputSources(
        {path: contents[path].decode("utf-8") for path in paths},
        contracts,
        terraform_internal_modules(as_table(config)),
    )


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
    paths: list[PurePosixPath],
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
