from __future__ import annotations

from dataclasses import (
    asdict,  # ruff: ignore[banned-api] -- serialize format-only protocol dataclass payload for JSON framing.
    dataclass,
    replace,
)
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed, bounded Git reads and the bundled formatter adapter.
from typing import TYPE_CHECKING

from sarj_standards.libs.diagnostics import initial_import
from sarj_standards.libs.filesystem import is_link_like
from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.staged_git import isolated_environment, staged_environment

from . import directive_formatter, suppression_descriptions
from .format_only_state import KEPT as _KEPT, kept_proof as kept_proof


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence


_SUFFIXES = frozenset({".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"})
_MAX_FILE_BYTES = 2 * 1024 * 1024
_MAX_INPUT_BYTES = 32 * 1024 * 1024
_MAX_FILES = 512
_BLOB_HEADER = re.compile(rb"[0-9a-f]+ blob ([0-9]+)\n")
_GIT_OID_LENGTHS = frozenset({40, 64})
_HEAD_AND_INDEX_LINES = 2


@dataclass(frozen=True, slots=True)
class _Revisions:
    before: str
    after: str | Mapping[str, str]

    def current(self, path: str) -> str:
        return f"{self.after}:{path}" if isinstance(self.after, str) else self.after.get(path, "").partition(" ")[2]


@dataclass(frozen=True, slots=True)
class _RevisionsSnapshot:
    revisions: _Revisions
    index_digest: str | None = None


@dataclass(frozen=True, slots=True)
class _HeadAndIndex:
    head: str
    index_path: Path


@dataclass(frozen=True, slots=True)
class _Request:
    path: str
    before: str
    after: str
    entrypoint: str


@dataclass(frozen=True, slots=True)
class _FormatterInputs:
    owners: tuple[directive_formatter.FormatterOwner, ...]
    requests: tuple[_Request, ...]


@dataclass(frozen=True, slots=True)
class LayoutProof:
    equivalent: frozenset[str]
    revisions: _Revisions
    owners: tuple[directive_formatter.FormatterOwner, ...]
    postimages: Mapping[str, str]
    index_digest: str | None = None
    scoped_paths: tuple[str, ...] | None = None


def equivalent_paths(root: Path, paths: Iterable[str], *, staged: bool) -> frozenset[str]:
    try:
        relatives = {
            _relative_path(root, Path(path)) for path in paths if Path(path).suffix in _SUFFIXES | {".py", ".pyi"}
        }
        selected = sorted(path for path in relatives if path is not None)
        if not selected or None in relatives:
            return frozenset()
        return _equivalent_paths(root, selected, staged=staged)
    except OSError, TypeError, ValueError, UnicodeError, RecursionError, subprocess.SubprocessError:
        return frozenset()


def _relative_path(root: Path, path: Path) -> str | None:
    relative = (root / path).relative_to(root)
    return None if ".." in relative.parts else relative.as_posix()


def _equivalent_paths(root: Path, selected: Sequence[str], *, staged: bool) -> frozenset[str]:
    environment = staged_environment(root) if staged else isolated_environment()
    context = initial_import.load(root, staged=staged)
    kept = _KEPT.get() if staged else None
    if (
        kept is not None
        and kept.proof is not None
        and kept.proof.postimages.keys() >= set(selected)
        and _holds(root, kept.proof, context, environment, staged=staged)
    ):
        return kept.proof.equivalent & frozenset(selected)
    python = [path for path in selected if Path(path).suffix in {".py", ".pyi"}]
    python_set = frozenset(python)
    other = [path for path in selected if path not in python_set]
    scoped_paths = None if other else tuple(python)
    snapshot = _revisions_snapshot(root, staged=staged, environment=environment, scoped_paths=scoped_paths)
    revisions = snapshot.revisions
    owners: dict[Path, directive_formatter.FormatterOwner] = {}
    postimages: dict[str, str] = {}
    equivalent: set[str] = set()
    equivalent.update(_python_descriptions(root, python, revisions, environment, postimages))
    if other:
        tracked = (
            frozenset(revisions.after)
            if not isinstance(revisions.after, str)
            else frozenset(_git(root, environment, "ls-files", "-z").decode().split("\0"))
        )
        requests = _formatter_requests(root, other, tracked, environment, revisions, owners=owners)
        for inputs, raw in _batches(requests, postimages):
            equivalent.update(_compare(root, inputs, raw))
    proof = LayoutProof(
        frozenset(equivalent),
        revisions,
        tuple(owners.values()),
        postimages,
        index_digest=snapshot.index_digest,
        scoped_paths=scoped_paths,
    )
    if not _holds(root, proof, context, environment, staged=staged):
        return frozenset()
    if kept is not None:
        kept.proof = proof
    return proof.equivalent


def _holds(
    root: Path,
    proof: LayoutProof,
    context: initial_import.InitialImport | None,
    environment: dict[str, str],
    *,
    staged: bool,
) -> bool:
    try:
        directive_formatter.validate_all(proof.owners)
        initial_import.validate(root, context, staged=staged)
    except OSError, ValueError:
        return False
    if not _revisions_hold(root, proof, context, environment, staged=staged):
        return False
    for path, digest in proof.postimages.items():
        if is_link_like(root / path):
            return False
        with (root / path).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                return False
    return True


def _revisions_hold(
    root: Path,
    proof: LayoutProof,
    context: initial_import.InitialImport | None,
    environment: dict[str, str],
    *,
    staged: bool,
) -> bool:
    if staged and context is None and proof.index_digest is not None:
        current = _head_and_index_path(root, environment)
        if current.head != proof.revisions.before:
            return False
        if _file_digest(current.index_path) == proof.index_digest:
            return True
    return (
        _revisions_snapshot(root, staged=staged, environment=environment, scoped_paths=proof.scoped_paths).revisions
        == proof.revisions
    )


def _python_descriptions(
    root: Path,
    selected: Sequence[str],
    revisions: _Revisions,
    environment: dict[str, str],
    postimages: dict[str, str],
) -> frozenset[str]:
    equivalent: set[str] = set()
    digests: dict[str, str] = {}
    size = 0
    for relative in selected:
        if is_link_like(root / relative):
            continue
        request = _request(root, relative, revisions, environment, Path())
        if request is None:
            continue
        size += len(request.before.encode("utf-8")) + len(request.after.encode("utf-8"))
        if size > _MAX_INPUT_BYTES:
            return frozenset()
        digests[relative] = hashlib.sha256(request.after.encode("utf-8")).hexdigest()
        if suppression_descriptions.equivalent(request.before, request.after):
            equivalent.add(relative)
    postimages.update(digests)
    return frozenset(equivalent)


def _formatter_requests(
    root: Path,
    selected: Sequence[str],
    tracked: frozenset[str],
    environment: dict[str, str],
    revisions: _Revisions,
    *,
    owners: dict[Path, directive_formatter.FormatterOwner],
) -> Iterator[tuple[directive_formatter.FormatterOwner, _Request]]:
    runtimes: dict[Path, directive_formatter.RuntimeProof] = {}
    proofs: dict[Path, directive_formatter.InputProof] = {}
    for relative in selected:
        path = root / relative
        if not path.is_absolute() or not path.is_relative_to(root) or is_link_like(path):
            continue
        owner = owners.get(path.parent)
        if owner is None:
            owner = directive_formatter.select(root, relative, tracked, runtimes=runtimes)
            owner = _shared_owner(owner, proofs)
            owners[path.parent] = owner
        request = _request(root, relative, revisions, environment, owner.invocation.entrypoint)
        if request is None:
            continue
        yield owner, request


def _batches(
    requests: Iterable[tuple[directive_formatter.FormatterOwner, _Request]], postimages: dict[str, str]
) -> Iterator[tuple[_FormatterInputs, bytes]]:
    owners: list[directive_formatter.FormatterOwner] = []
    batch_requests: list[_Request] = []
    encoded: list[bytes] = []
    size = 2
    for owner, request in requests:
        item = json.dumps(asdict(request), ensure_ascii=True, separators=(",", ":")).encode("ascii")
        if len(item) + 2 >= _MAX_INPUT_BYTES:
            continue
        if encoded and (len(encoded) == _MAX_FILES or size + 1 + len(item) >= _MAX_INPUT_BYTES):
            yield _FormatterInputs(tuple(owners), tuple(batch_requests)), b"[" + b",".join(encoded) + b"]"
            owners = []
            batch_requests = []
            encoded = []
            size = 2
        size += len(item) + bool(encoded)
        encoded.append(item)
        owners.append(owner)
        batch_requests.append(request)
        postimages[request.path] = hashlib.sha256(request.after.encode("utf-8")).hexdigest()
    if encoded:
        yield _FormatterInputs(tuple(owners), tuple(batch_requests)), b"[" + b",".join(encoded) + b"]"


def _shared_owner(
    owner: directive_formatter.FormatterOwner, proofs: dict[Path, directive_formatter.InputProof]
) -> directive_formatter.FormatterOwner:
    shared: list[directive_formatter.InputProof] = []
    for proof in owner.inputs:
        previous = proofs.setdefault(proof.path, proof)
        if previous != proof:
            msg = "formatter ownership changed between batches"
            raise ValueError(msg)
        shared.append(previous)
    return replace(owner, inputs=tuple(shared))


def _compare(root: Path, inputs: _FormatterInputs, raw: bytes) -> frozenset[str]:
    directive_formatter.validate_all(inputs.owners)
    if len({owner.invocation.node for owner in inputs.owners}) != 1:
        return frozenset()
    helper = Path(__file__).parents[2] / "configs" / "format-only.mjs"
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed owned adapter, verified local runtime and formatter; source travels as inert stdin JSON.
        (str(inputs.owners[0].invocation.node), str(helper)),
        input=raw,
        cwd=root,
        env=isolated_environment(),
        capture_output=True,
        check=True,
        timeout=120,
    )
    return _equivalent_response(result.stdout, inputs.requests)


def _equivalent_response(payload: bytes, requests: Sequence[_Request]) -> frozenset[str]:
    values = parse_unique_json(payload.decode("utf-8"))
    allowed = {request.path for request in requests}
    if not isinstance(values, list) or any(not isinstance(value, str) or value not in allowed for value in values):
        return frozenset()
    return frozenset(value for value in values if isinstance(value, str))


def _revisions_snapshot(
    root: Path,
    *,
    staged: bool,
    environment: dict[str, str],
    scoped_paths: tuple[str, ...] | None,
) -> _RevisionsSnapshot:
    context = initial_import.load(root, staged=staged)
    if context is not None:
        return _RevisionsSnapshot(_Revisions(context.parent, context.source))
    if staged:
        current = _head_and_index_path(root, environment)
        before_digest = _file_digest(current.index_path)
        blobs = _staged_blobs(root, environment, paths=scoped_paths)
        after_digest = None if before_digest is None else _file_digest(current.index_path)
        index_digest = before_digest if before_digest is not None and before_digest == after_digest else None
        return _RevisionsSnapshot(_Revisions(current.head, blobs), index_digest=index_digest)
    base = os.environ.get("SARJ_STANDARDS_BASE", "")  # ruff: ignore[banned-api] -- use the same explicit PR comparison selected by the baseline guard.
    if len(base) not in _GIT_OID_LENGTHS or any(character not in "0123456789abcdef" for character in base):
        msg = "format-only comparison requires an exact Git base"
        raise ValueError(msg)
    head = _git(root, environment, "rev-parse", "HEAD").decode().strip()
    return _RevisionsSnapshot(_Revisions(_git(root, environment, "merge-base", base, head).decode().strip(), head))


def _head_and_index_path(root: Path, environment: dict[str, str]) -> _HeadAndIndex:
    lines = (
        _git(root, environment, "rev-parse", "--path-format=absolute", "HEAD", "--git-path", "index")
        .decode()
        .splitlines()
    )
    if len(lines) != _HEAD_AND_INDEX_LINES:
        msg = "format-only comparison requires HEAD and active Git index path"
        raise ValueError(msg)
    return _HeadAndIndex(lines[0].strip(), Path(lines[1].strip()))


def _file_digest(path: Path) -> str | None:
    if is_link_like(path) or not path.is_file():
        return None
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _staged_blobs(
    root: Path,
    environment: dict[str, str],
    *,
    paths: tuple[str, ...] | None,
) -> Mapping[str, str]:
    if paths is not None:
        if _git(root, environment, "ls-files", "--unmerged", "-z"):
            msg = "format-only comparison requires a merged index"
            raise ValueError(msg)
        raw = _git(root, environment, "--literal-pathspecs", "ls-files", "--stage", "--full-name", "-z", "--", *paths)
    else:
        raw = _git(root, environment, "ls-files", "--stage", "--full-name", "-z")
    entries: dict[str, str] = {}
    for record in raw.decode().split("\0")[:-1]:
        entry, _, path = record.partition("\t")
        blob, _, stage = entry.rpartition(" ")
        if stage != "0":
            msg = "format-only comparison requires a merged index"
            raise ValueError(msg)
        entries[path] = blob
    return entries


def _request(
    root: Path, path: str, revisions: _Revisions, environment: dict[str, str], entrypoint: Path
) -> _Request | None:
    original, current = _blobs(root, environment, f"{revisions.before}:{path}", revisions.current(path))
    if original is None or current is None:
        return None
    with (root / path).open("rb") as stream:
        postimage = stream.read(_MAX_FILE_BYTES + 1)
    if postimage != current:
        return None
    return _Request(path, original.decode("utf-8"), current.decode("utf-8"), str(entrypoint))


def _blobs(root: Path, environment: dict[str, str], *identities: str) -> list[bytes | None]:
    if any("\n" in identity for identity in identities):
        return [None] * len(identities)
    stream = BytesIO(_git(root, environment, "cat-file", "--batch", source=os.fsencode("\n".join(identities))))
    blobs: list[bytes | None] = []
    for _ in identities:
        header = _BLOB_HEADER.fullmatch(stream.readline())
        if header is None:
            blobs.append(None)
            continue
        blob = stream.read(int(header.group(1)))
        stream.readline()
        blobs.append(blob if len(blob) <= _MAX_FILE_BYTES else None)
    return blobs


def _git(root: Path, environment: dict[str, str], *arguments: str, source: bytes = b"") -> bytes:
    git = shutil.which("git")
    if git is None:
        msg = "Git is unavailable for immutable formatter input reads"
        raise ValueError(msg)
    return subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv; no shell or replacement objects.
        (git, "--no-replace-objects", "--no-lazy-fetch", *arguments),
        input=source,
        cwd=root,
        env=environment,
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout
