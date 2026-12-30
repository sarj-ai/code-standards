from __future__ import annotations

import ast
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache, partial
from hashlib import sha256
import json
from operator import itemgetter
import os
from pathlib import Path
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed read-only git argv.
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, PositiveInt

from sarj_standards.libs.filesystem import is_link_like
from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.linting.bounded_query import run_bounded_query
from sarj_standards.libs.staged_git import isolated_environment, staged_environment
from sarj_standards.libs.typed_containers import is_object_mapping

from . import initial_import
from .models import Severity


_DIFF_HEADER_PREFIX_CHARS = 4
_GIT_SHA1_HEX_CHARS = 40


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from .models import Diagnostic, Region


SCHEMA_VERSION = 2
COMPLEXITY_RULE = "no-excessive-cognitive-complexity"
LEGACY_SCHEMA_VERSION = 1
_MAX_BYTES = 64 * 1024 * 1024
_FINGERPRINT = re.compile(r"[0-9a-f]{64}")
_GIT_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_BATCH_HEADER = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64}) (\w+) (\d+)")
_HUNK = re.compile(r"^@@ -(?:\d+)(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_TERRAFORM_TEST_SUFFIXES = (".tftest.hcl", ".tftest.json")
_MAX_DIFF_PATH_BYTES = 64 * 1024
_GIT_LIMIT: Final = timedelta(seconds=30)
_GIT_WALL_LIMIT: Final = timedelta(minutes=5)
_REASON_LIMIT: Final = 200
_DOCUMENTATION_CONFIGS = frozenset(
    {"cli-reference.v1.json", "rule-calibration-campaign.v1.json", "rule-inventory.v1.json"}
)
_RULE_LEDGER = "rule-ledger.json"
_LIVE_RULE_LISTS = frozenset({"rules", "codes"})


@dataclass(frozen=True, slots=True)
class KnownChangedLines:
    failed: ClassVar[Literal[False]] = False
    paths: frozenset[str]
    lines: Mapping[str, frozenset[int]]
    identical_renames: frozenset[str] = frozenset()
    cuts: Mapping[str, frozenset[int]] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class UnavailableChangedLines:
    failed: ClassVar[Literal[True]] = True
    reason: str


type ChangedLineScope = KnownChangedLines | UnavailableChangedLines


@dataclass(frozen=True, slots=True)
class PrecomputedStagedScope:
    scope: ChangedLineScope | None
    all_changed_paths: frozenset[str]
    renamed: bool


@dataclass(frozen=True, slots=True)
class _ChangedPaths:
    paths: frozenset[str]
    renamed: bool
    identical_renames: frozenset[str]


@dataclass(frozen=True, slots=True)
class RuleRemoval:
    contents: str
    removed: int


@dataclass(frozen=True, slots=True)
class Provenance:
    consumer_base_sha: str
    catalog_digest: str


_OWN_SOURCE: Final = "packages/standards/src/sarj_standards"
STALE_DIGEST: Final = (
    "diagnostic baseline policy digest does not match the executing Standards bundle. The rules still ran and accepted "
    "counts still apply. After fixing any finding, run `code-standards baseline update --budget {name} --output {name}`"
)


@dataclass(frozen=True, slots=True)
class Budget:
    counts: Mapping[str, int]
    provenance: Provenance | None
    paths: frozenset[str] = frozenset()


class Row(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    source: str
    rule_id: str = Field(alias="ruleId")
    path: str
    fingerprint: str
    count: PositiveInt

    @property
    def rule(self) -> str:
        return f"{self.source}:{self.rule_id}"


@dataclass(frozen=True, slots=True)
class _LoadedBaseline:
    text: str
    entries: Sequence[JsonValue]
    fingerprints: Mapping[str, int]
    provenance: Provenance | None
    paths: frozenset[str] = frozenset()


def changed_line_scope(root: Path, *, staged: bool, paths: Iterable[str] | None = None) -> ChangedLineScope | None:
    base = os.environ.get("SARJ_STANDARDS_BASE", "").strip()  # ruff: ignore[banned-api] -- the Standards launcher reads its baseline-selection environment before consumer settings exist.
    if not staged and not base:
        return None
    if not staged and _GIT_SHA.fullmatch(base) is None:
        return UnavailableChangedLines("SARJ_STANDARDS_BASE is not a full commit ID")
    try:
        environment = staged_environment(root) if staged else isolated_environment()
    except (OSError, ValueError) as error:
        return UnavailableChangedLines(_reason(error))
    git = shutil.which("git")
    if git is None:
        return UnavailableChangedLines("Git is not installed")
    try:
        context = initial_import.load(root, staged=staged)
    except ValueError as error:
        return UnavailableChangedLines(_reason(error))
    comparison = ("--cached",) if staged else (f"{base}...HEAD",)
    if context is not None:
        comparison = (context.parent, context.source)
        alternate_objects = initial_import.git_environment().get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
        if alternate_objects is not None:
            environment["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = alternate_objects
    common = (
        git,
        *(("--no-replace-objects", "--no-lazy-fetch") if context is not None else ()),
        "--literal-pathspecs",
        "-c",
        "core.quotePath=true",
        "diff",
        *comparison,
        "--diff-filter=ACMR",
        "--relative",
        "--no-ext-diff",
        "--no-textconv",
    )
    selected = tuple(sorted(set(paths))) if paths is not None else ()
    if paths is not None and not selected:
        return None
    if sum(len(os.fsencode(path)) + 1 for path in selected) > _MAX_DIFF_PATH_BYTES:
        selected = ()
    return _read_changed_scope(root, common, selected, environment, staged=staged, context=context)


def precompute_staged_changed_scope(root: Path, paths: Iterable[str]) -> PrecomputedStagedScope:
    try:
        environment = staged_environment(root)
    except (OSError, ValueError) as error:
        return PrecomputedStagedScope(UnavailableChangedLines(_reason(error)), frozenset(), renamed=False)
    if (git := shutil.which("git")) is None:
        return PrecomputedStagedScope(UnavailableChangedLines("Git is not installed"), frozenset(), renamed=False)
    try:
        context = initial_import.load(root, staged=True)
    except ValueError as error:
        return PrecomputedStagedScope(UnavailableChangedLines(_reason(error)), frozenset(), renamed=False)
    comparison = ("--cached",)
    if context is not None:
        comparison = (context.parent, context.source)
        alternate_objects = initial_import.git_environment().get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
        if alternate_objects is not None:
            environment["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = alternate_objects
    common = (
        git,
        *(("--no-replace-objects", "--no-lazy-fetch") if context is not None else ()),
        "--literal-pathspecs",
        "-c",
        "core.quotePath=true",
        "diff",
        *comparison,
        "--diff-filter=ACMR",
        "--relative",
        "--no-ext-diff",
        "--no-textconv",
    )
    selected = tuple(sorted(set(paths)))
    if sum(len(os.fsencode(path)) + 1 for path in selected) > _MAX_DIFF_PATH_BYTES:
        return PrecomputedStagedScope(None, frozenset(), renamed=False)
    return _read_changed_scope_with_meta(
        root, common, selected, environment, staged=True, context=context, scoped_empty=True
    )


def _read_changed_scope(
    root: Path,
    common: tuple[str, ...],
    selected: tuple[str, ...],
    environment: Mapping[str, str],
    *,
    staged: bool,
    context: initial_import.InitialImport | None,
) -> ChangedLineScope:
    scope = _read_changed_scope_with_meta(
        root, common, selected, environment, staged=staged, context=context, scoped_empty=False
    ).scope
    return UnavailableChangedLines("changed-line comparison unavailable") if scope is None else scope


def _read_changed_scope_with_meta(
    root: Path,
    common: tuple[str, ...],
    selected: tuple[str, ...],
    environment: Mapping[str, str],
    *,
    staged: bool,
    context: initial_import.InitialImport | None,
    scoped_empty: bool,
) -> PrecomputedStagedScope:
    def read(*arguments: str) -> bytes:
        completed = run_bounded_query(
            (*common, *arguments),
            cwd=root,
            environment=environment,
            stdin=None,
            limit=_GIT_LIMIT,
            wall_limit=_GIT_WALL_LIMIT,
        )
        completed.check_returncode()
        return completed.stdout

    try:
        patch = _read_patch(root, read, selected, overlap=context is None, scoped_empty=scoped_empty)
        initial_import.validate(root, context, staged=staged)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        return PrecomputedStagedScope(UnavailableChangedLines(_reason(error)), frozenset(), renamed=False)
    return PrecomputedStagedScope(
        _changed_lines_from_patch(
            patch.content.decode("utf-8", errors="surrogateescape"), patch.paths, patch.identical_renames
        ),
        patch.all_changed_paths,
        renamed=patch.renamed,
    )


def _reason(error: Exception) -> str:
    match error:
        case subprocess.TimeoutExpired():
            return f"git diff timed out after {error.timeout} seconds"
        case subprocess.CalledProcessError(stderr=bytes() as stderr):
            said = " ".join(stderr.decode("utf-8", errors="replace").split())
            return f"git diff failed with exit {error.returncode}: {said[:_REASON_LIMIT]}"
        case _:
            return str(error)


@dataclass(frozen=True, slots=True)
class _ChangedPatch:
    paths: frozenset[str]
    identical_renames: frozenset[str]
    content: bytes
    all_changed_paths: frozenset[str]
    renamed: bool


def _read_patch(
    root: Path,
    read: Callable[..., bytes],
    selected: tuple[str, ...],
    *,
    overlap: bool,
    scoped_empty: bool,
) -> _ChangedPatch:
    patch = partial(read, "--unified=0", "--no-color", "--src-prefix=a/", "--dst-prefix=b/")
    expected = [path for path in selected if (root / path).is_file()] if overlap else []
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="changed-lines") as worker:
        early = worker.submit(patch, "--no-renames", "--", *expected) if expected else None
        changes = _changed_paths(read("--raw", "--no-abbrev", "-z", "--"))
        scoped = (bool(selected) or scoped_empty) and not changes.renamed
        paths = changes.paths & frozenset(selected) if scoped else changes.paths
        if not paths:
            content = b""
        elif early is not None and scoped and paths.issubset(expected) and early.exception() is None:
            content = early.result()
        else:
            content = patch("--", *(sorted(paths) if scoped else ()))
    return _ChangedPatch(paths, changes.identical_renames, content, changes.paths, changes.renamed)


def _changed_paths(payload: bytes) -> _ChangedPaths:
    records = iter(payload.split(b"\0"))
    paths: set[str] = set()
    renamed = False
    identical_renames: set[str] = set()
    while header := next(records, b""):
        old_mode, new_mode, old_blob, new_blob, status = header.removeprefix(b":").split()
        path = next(records, b"")
        if status.startswith((b"R", b"C")):
            path = next(records, b"")
            renamed = True
        if not path:
            msg = "Git changed-path output is incomplete"
            raise ValueError(msg)
        destination = path.decode("utf-8", errors="surrogateescape")
        paths.add(destination)
        if status == b"R100" and old_mode == new_mode and old_blob == new_blob:
            identical_renames.add(destination)
    return _ChangedPaths(frozenset(paths), renamed, frozenset(identical_renames))


def _changed_lines_from_patch(
    patch: str, paths: frozenset[str], identical_renames: frozenset[str]
) -> KnownChangedLines:
    parsed: dict[str, set[int]] = {}
    cuts: dict[str, set[int]] = {}
    bodies: defaultdict[str, list[str]] = defaultdict(list)
    current = ""
    expect_header = False
    for line in patch.split("\n"):
        if line.startswith("diff --git "):
            current = ""
            expect_header = True
            continue
        if expect_header and line.startswith("+++ "):
            current = _patch_path(line[_DIFF_HEADER_PREFIX_CHARS:])
            expect_header = False
            if current:
                parsed.setdefault(current, set())
            continue
        bodies[current].append(line)
        match = _HUNK.match(line)
        if not current or match is None:
            continue
        start = int(match.group(1))
        count = 1 if match.group(2) is None else int(match.group(2))
        if count:
            parsed[current].update(range(start, start + count))
        else:
            cuts.setdefault(current, set()).add(start)
    return KnownChangedLines(
        paths,
        {path: _unmoved(lines, bodies[path], cut=path in cuts) for path, lines in parsed.items()},
        identical_renames,
        {path: frozenset(lines) for path, lines in cuts.items()},
    )


def _unmoved(changed: set[int], body: Sequence[str], *, cut: bool) -> frozenset[int]:
    remaining = changed - _moved_comments(body)
    return frozenset(remaining if remaining or cut else changed)


def _moved_comments(body: Sequence[str]) -> set[int]:
    removed = Counter(text for line in body if line.startswith("-") and (text := _comment_text(line[1:])))
    moved: set[int] = set()
    number = 0
    for line in body:
        if (match := _HUNK.match(line)) is not None:
            number = int(match.group(1))
        elif line.startswith("+"):
            text = _comment_text(line[1:])
            if text and removed[text] > 0:
                removed[text] -= 1
                moved.add(number)
            number += 1
    return moved


def _comment_text(line: str) -> str:
    return " ".join(line.split()) if line.lstrip().startswith("#") else ""


def _patch_path(value: str) -> str:
    if value.startswith('"'):
        try:
            decoded: object = ast.literal_eval("b" + value)  # pyright: ignore[reportAny] -- stdlib parser boundary; only byte literals are accepted below.
        except SyntaxError, ValueError:
            return ""
        if not isinstance(decoded, bytes):
            return ""
        value = decoded.decode("utf-8", errors="surrogateescape")
    else:
        value = value.removesuffix("\t")
    return value[2:] if value.startswith("b/") else ""


def touches_changed_lines(diagnostic: Diagnostic, scope: ChangedLineScope | None) -> bool:
    if scope is None:
        return False
    if isinstance(scope, UnavailableChangedLines):
        return True
    path = diagnostic.location.path
    if path not in scope.paths:
        return False
    if diagnostic.source == "shfmt" and diagnostic.rule_id == "format" and diagnostic.location.region is None:
        return True
    changed = scope.lines.get(path, frozenset())
    cuts = scope.cuts.get(path, frozenset())
    if path in scope.identical_renames and not changed:
        return diagnostic.location.region is None and diagnostic.location.position is None
    if not changed and not cuts:
        return True
    location = diagnostic.location
    if location.region is not None:
        return _region_touches(location.region, changed, cuts)
    if location.position is not None:
        return location.position.line + 1 in changed
    return True


def _region_touches(region: Region, changed: frozenset[int], cuts: frozenset[int]) -> bool:
    start = region.start.line + 1
    end = region.end.line + 1
    if region.end.character == 0 and end > start:
        end -= 1
    if any(start <= cut < end for cut in cuts):
        return True
    if end - start + 1 <= len(changed):
        return not changed.isdisjoint(range(start, end + 1))
    return any(start <= line <= end for line in changed)


def base_sources(root: Path, paths: Iterable[str], *, staged: bool) -> dict[str, bytes]:
    git = shutil.which("git")
    selected = tuple(path for path in paths if "\n" not in path)
    if git is None or not selected:
        return {}
    try:
        revision = base_revision(root, git, staged=staged)
        if revision is None:
            return {}
        batch = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv; object names arrive on stdin.
            (git, "--no-replace-objects", "cat-file", "--batch"),
            cwd=root,
            env=staged_environment(root) if staged else isolated_environment(),
            input="".join(f"{revision}:./{path}\n" for path in selected).encode("utf-8", errors="surrogateescape"),
            check=True,
            capture_output=True,
            timeout=30,
        ).stdout
    except OSError, ValueError, subprocess.SubprocessError:
        return {}
    blobs: dict[str, bytes] = {}
    offset = 0
    for path in selected:
        end = batch.find(b"\n", offset)
        header = _BATCH_HEADER.fullmatch(batch[offset:end])
        offset = end + 1
        if header is None:
            continue
        size = int(header.group(2))
        if header.group(1) == b"blob":
            blobs[path] = batch[offset : offset + size]
        offset += size + 1
    return blobs


def base_revision(root: Path, git: str, *, staged: bool) -> str | None:
    if initial_import.load(root, staged=staged) is not None:
        return None
    if staged:
        return "HEAD"
    base = os.environ.get("SARJ_STANDARDS_BASE", "").strip()  # ruff: ignore[banned-api] -- the same comparison base the changed-line scope reads.
    if _GIT_SHA.fullmatch(base) is None:
        return None
    merge_base = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv.
        (git, "merge-base", base, "HEAD"),
        cwd=root,
        env=isolated_environment(),
        check=True,
        capture_output=True,
        timeout=30,
    )
    return merge_base.stdout.decode("ascii").strip()


def is_baselineable(diagnostic: Diagnostic) -> bool:
    if "non-baselineable" in diagnostic.tags:
        return False
    if (
        diagnostic.source in {"shfmt", "oxfmt"}
        and diagnostic.rule_id == "format"
        and diagnostic.severity is Severity.ERROR
    ):
        return False
    if diagnostic.rule_id == "tsc/tsconfig-error":
        return False
    return not (
        diagnostic.source == "repo-standards"
        and (diagnostic.rule_id or diagnostic.code) == "repository/artifacts/makefile-growth"
    )


def load(
    path: Path,
    *,
    require_v2: bool = False,
    expected_bundle_version: str | None = None,
    expected_catalog_digest: str | None = None,
) -> Mapping[str, int]:
    return _load_document(
        path,
        require_v2=require_v2,
        expected_bundle_version=expected_bundle_version,
        expected_catalog_digest=expected_catalog_digest,
    ).fingerprints


def historical_paths(path: Path, *, selectors: frozenset[str] | None = None) -> frozenset[str]:
    document = _load_document(path)
    entries = (_string_object_dict(value, label="diagnostic baseline entry") for value in document.entries)
    return frozenset(
        _required_text(entry, "path", index)
        for index, entry in enumerate(entries)
        if selectors is None or _entry_selected(entry, selectors)
    )


def matching_rows(path: Path, *, selectors: frozenset[str], paths: frozenset[str]) -> tuple[Row, ...]:
    document = _load_document(path)
    entries = (_string_object_dict(value, label="diagnostic baseline entry") for value in document.entries)
    return tuple(Row.model_validate(entry) for entry in entries if _entry_replaced(entry, selectors, paths))


def load_budget(
    path: Path,
    *,
    require_v2: bool = False,
    expected_bundle_version: str | None = None,
    expected_catalog_digest: str | None = None,
) -> Budget:
    document = _load_document(
        path,
        require_v2=require_v2,
        expected_bundle_version=expected_bundle_version,
        expected_catalog_digest=expected_catalog_digest,
    )
    return Budget(document.fingerprints, document.provenance, document.paths)


@dataclass(frozen=True, slots=True)
class _BaselineIndex:
    fingerprints: Mapping[str, int]
    paths: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ParsedBaseline:
    text: str
    schema_version: int
    provenance: Mapping[str, str] | None
    entries: tuple[JsonValue, ...]


def _load_document(
    path: Path,
    *,
    require_v2: bool = False,
    expected_bundle_version: str | None = None,
    expected_catalog_digest: str | None = None,
) -> _LoadedBaseline:
    if not path.is_file() or is_link_like(path):
        msg = f"diagnostic baseline must be a regular file: {path}"
        raise ValueError(msg)
    if path.stat().st_size > _MAX_BYTES:
        msg = f"diagnostic baseline exceeds {_MAX_BYTES} bytes: {path}"
        raise ValueError(msg)
    try:
        raw = _read_baseline_bytes(path)
    except OSError as exc:
        msg = f"cannot read diagnostic baseline {path}: {exc}"
        raise ValueError(msg) from exc
    path_label = str(path)
    parsed = _parse_baseline_cached(raw, path_label)
    if require_v2 and parsed.schema_version != SCHEMA_VERSION:
        msg = "diagnostic baseline must use schemaVersion 2; run `code-standards baseline update`"
        raise ValueError(msg)
    origin = None
    if parsed.provenance is not None:
        origin = Provenance(parsed.provenance["consumerBaseSha"], parsed.provenance["catalogDigest"])
        if expected_bundle_version is not None and parsed.provenance["bundleVersion"] != expected_bundle_version:
            msg = "diagnostic baseline bundle version does not match the executing Standards bundle"
            raise ValueError(msg)
        if expected_catalog_digest is not None and parsed.provenance["catalogDigest"] != expected_catalog_digest:
            msg = "diagnostic baseline policy digest does not match the executing Standards bundle"
            raise ValueError(msg)
    indexed = _baseline_index_cached(raw, path_label)
    return _LoadedBaseline(parsed.text, list(parsed.entries), indexed.fingerprints, origin, indexed.paths)


@lru_cache(maxsize=8)
def _parse_baseline_cached(raw: bytes, path_label: str) -> _ParsedBaseline:
    try:
        text = raw.decode("utf-8")
        parsed = parse_unique_json(text)
    except (UnicodeError, ValueError, RecursionError) as exc:
        msg = f"cannot read diagnostic baseline {path_label}: {exc}"
        raise ValueError(msg) from exc
    if not isinstance(parsed, dict):
        msg = "diagnostic baseline must be an object"
        raise TypeError(msg)
    schema_version = parsed.get("schemaVersion")
    if type(schema_version) is not int or schema_version not in {LEGACY_SCHEMA_VERSION, SCHEMA_VERSION}:
        msg = f"diagnostic baseline schemaVersion must equal {LEGACY_SCHEMA_VERSION} or {SCHEMA_VERSION}"
        raise ValueError(msg)
    provenance = _validate_provenance(parsed.get("provenance")) if schema_version == SCHEMA_VERSION else None
    entries = parsed.get("diagnostics")
    if not isinstance(entries, list):
        msg = "diagnostic baseline diagnostics must be a list"
        raise TypeError(msg)
    return _ParsedBaseline(
        text=text,
        schema_version=schema_version,
        provenance=None if provenance is None else MappingProxyType(dict(provenance)),
        entries=tuple(entries),
    )


@lru_cache(maxsize=8)
def _baseline_index_cached(raw: bytes, path_label: str) -> _BaselineIndex:
    return _baseline_fingerprints(_parse_baseline_cached(raw, path_label).entries)


def _read_baseline_bytes(path: Path) -> bytes:
    with path.open("rb") as stream:
        content = stream.read(_MAX_BYTES + 1)
    if len(content) > _MAX_BYTES:
        msg = f"diagnostic baseline exceeds {_MAX_BYTES} bytes: {path}"
        raise ValueError(msg)
    return content


def _baseline_fingerprints(
    entries: Sequence[  # sarj-noqa: SARJ528 -- Validate each untrusted baseline entry before fingerprinting.
        object
    ],
) -> _BaselineIndex:
    fingerprints: dict[str, int] = {}
    paths: set[str] = set()
    for index, value in enumerate(entries):
        entry = _string_object_dict(value, label=f"diagnostic baseline entry {index}")
        fingerprint = entry.get("fingerprint")
        if not isinstance(fingerprint, str) or _FINGERPRINT.fullmatch(fingerprint) is None:
            msg = f"diagnostic baseline entry {index} has an invalid fingerprint"
            raise ValueError(msg)
        _required_text(entry, "source", index)
        _required_text(entry, "ruleId", index)
        relative = _required_text(entry, "path", index)
        count = entry.get("count")
        if type(count) is not int or count < 1:
            msg = f"diagnostic baseline entry {index} count must be a positive integer"
            raise ValueError(msg)
        candidate = Path(relative)
        if candidate.is_absolute() or ".." in candidate.parts:
            msg = f"diagnostic baseline entry {index} path must be repository-relative"
            raise ValueError(msg)
        if fingerprint in fingerprints:
            msg = f"diagnostic baseline repeats fingerprint: {fingerprint}"
            raise ValueError(msg)
        fingerprints[fingerprint] = count
        paths.add(relative)
    return _BaselineIndex(MappingProxyType(fingerprints), frozenset(paths))


def _required_text(entry: dict[str, object], key: str, index: int) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value:
        msg = f"diagnostic baseline entry {index} requires a non-empty {key}"
        raise TypeError(msg)
    return value


def accepted_positions(
    findings: Sequence[Diagnostic],
    counts: Mapping[str, int],
    *,
    earlier: frozenset[int] = frozenset(),
    own_rows: Callable[[Diagnostic], Iterable[str]],
    alternates: Callable[[Diagnostic], Iterable[str]],
) -> frozenset[int]:
    remaining = Counter(counts)
    accepted: set[int] = set()

    def take(positions: Iterable[int], rows: Callable[[Diagnostic], Iterable[str]]) -> None:
        for position in positions:
            row = next((value for value in rows(findings[position]) if remaining[value] > 0), None)
            if row is not None:
                remaining[row] -= 1
                accepted.add(position)

    everything = frozenset(range(len(findings)))
    take(sorted(everything), own_rows)
    take(sorted(earlier - accepted), alternates)
    take(sorted(everything - earlier - accepted), alternates)
    return frozenset(accepted)


def _own_row(finding: Diagnostic) -> tuple[str, ...]:
    return () if finding.fingerprint is None else (finding.fingerprint,)


def within_budget(
    diagnostics: Iterable[Diagnostic],
    budget: Budget,
    *,
    alternates: Callable[[Diagnostic], Iterable[str]] | None = None,
) -> tuple[Diagnostic, ...]:
    findings = tuple(diagnostics)
    accepted = accepted_positions(findings, budget.counts, own_rows=_own_row, alternates=alternates or _own_row)
    return tuple(item for position, item in enumerate(findings) if position in accepted)


def render(
    diagnostics: Iterable[Diagnostic],
    *,
    bundle_version: str | None = None,
    consumer_base_sha: str | None = None,
    catalog_digest: str | None = None,
) -> str:
    entries = _diagnostic_entries(diagnostics)
    payload: dict[str, object] = {"schemaVersion": LEGACY_SCHEMA_VERSION, "diagnostics": entries}
    provenance = (bundle_version, consumer_base_sha, catalog_digest)
    if any(value is not None for value in provenance):
        if not all(isinstance(value, str) and value for value in provenance):
            msg = "diagnostic baseline provenance requires bundle version, consumer base SHA, and catalog digest"
            raise ValueError(msg)
        payload = {
            "schemaVersion": SCHEMA_VERSION,
            "provenance": {
                "bundleVersion": bundle_version,
                "consumerBaseSha": consumer_base_sha,
                "catalogDigest": catalog_digest,
            },
            "diagnostics": entries,
        }
        _validate_provenance(payload["provenance"])
    _baseline_fingerprints(entries)
    return json.dumps(payload, indent=2) + "\n"


def merge_scoped(
    path: Path,
    diagnostics: Iterable[Diagnostic],
    *,
    selectors: Iterable[str] = (),
    paths: Iterable[str] = (),
    bundle_version: str,
    consumer_base_sha: str,
    catalog_digest: str,
) -> str:
    selected = frozenset(selectors)
    scope = frozenset(paths)
    if not selected and not scope:
        msg = "a scoped baseline merge requires at least one promoted selector or analyzed path"
        raise ValueError(msg)
    document = _load_document(path)
    preserved = [
        entry
        for value in document.entries
        if not _entry_replaced(entry := _string_object_dict(value, label="diagnostic baseline entry"), selected, scope)
    ]
    replacement = [entry for entry in _diagnostic_entries(diagnostics) if _entry_replaced(entry, selected, scope)]
    combined = sorted((*preserved, *replacement), key=itemgetter("source", "ruleId", "path", "fingerprint"))
    if document.provenance is not None and not _any_row_is_matched_at_its_base(combined):
        consumer_base_sha = document.provenance.consumer_base_sha
    payload: dict[str, object] = {
        "schemaVersion": SCHEMA_VERSION,
        "provenance": {
            "bundleVersion": bundle_version,
            "consumerBaseSha": consumer_base_sha,
            "catalogDigest": catalog_digest,
        },
        "diagnostics": combined,
    }
    _validate_provenance(payload["provenance"])
    _baseline_fingerprints(combined)
    return json.dumps(payload, indent=_existing_json_indent(document.text)) + "\n"


def _any_row_is_matched_at_its_base(entries: Iterable[Mapping[str, object]]) -> bool:
    return any(entry["ruleId"] == COMPLEXITY_RULE for entry in entries)


def remove_rules(
    path: Path,
    *,
    selectors: Iterable[str],
    bundle_version: str,
    consumer_base_sha: str,
    catalog_digest: str,
) -> RuleRemoval:
    selected = frozenset(selectors)
    if not selected:
        msg = "a baseline rule removal requires at least one selector"
        raise ValueError(msg)
    document = _load_document(path)
    entries = [_string_object_dict(value, label="diagnostic baseline entry") for value in document.entries]
    preserved = [entry for entry in entries if not _entry_selected(entry, selected)]
    payload: dict[str, object] = {
        "schemaVersion": SCHEMA_VERSION,
        "provenance": {
            "bundleVersion": bundle_version,
            "consumerBaseSha": (
                consumer_base_sha if document.provenance is None else document.provenance.consumer_base_sha
            ),
            "catalogDigest": catalog_digest,
        },
        "diagnostics": preserved,
    }
    _validate_provenance(payload["provenance"])
    return RuleRemoval(
        json.dumps(payload, indent=_existing_json_indent(document.text)) + "\n", len(entries) - len(preserved)
    )


def prune_resolved(path: Path, remaining: Mapping[str, int]) -> RuleRemoval:
    document = _load_document(path)
    entries: list[dict[str, object]] = []
    removed = 0
    for index, value in enumerate(document.entries):
        entry = _string_object_dict(value, label="diagnostic baseline entry")
        fingerprint = _required_text(entry, "fingerprint", index)
        original = document.fingerprints[fingerprint]
        count = min(original, remaining.get(fingerprint, original))
        removed += original - count
        if count:
            entries.append({**entry, "count": count})
    if not removed:
        return RuleRemoval(document.text, 0)
    payload = _string_object_dict(parse_unique_json(document.text), label="diagnostic baseline")
    payload["diagnostics"] = entries
    return RuleRemoval(json.dumps(payload, indent=_existing_json_indent(document.text)) + "\n", removed)


def _existing_json_indent(text: str) -> int | str:
    for line in text.splitlines():
        stripped = line.lstrip(" \t")
        if stripped and stripped != line:
            indentation = line[: len(line) - len(stripped)]
            return "\t" if indentation.startswith("\t") else len(indentation)
    return 2


def _diagnostic_entries(diagnostics: Iterable[Diagnostic]) -> list[dict[str, str | int]]:
    entries: dict[str, dict[str, str | int]] = {}
    for item in diagnostics:
        if item.fingerprint is None or not is_baselineable(item):
            continue
        entry = entries.setdefault(
            item.fingerprint,
            {
                "fingerprint": item.fingerprint,
                "source": item.source,
                "ruleId": item.rule_id or item.code,
                "path": item.location.path,
                "count": 0,
            },
        )
        count = entry["count"]
        if not isinstance(count, int):
            msg = "diagnostic baseline count has an invalid internal type"
            raise TypeError(msg)
        entry["count"] = count + 1
    return sorted(
        entries.values(),
        key=itemgetter("source", "ruleId", "path", "fingerprint"),
    )


def _entry_selected(entry: Mapping[str, object], selectors: frozenset[str]) -> bool:
    source = entry.get("source")
    rule_id = entry.get("ruleId")
    return (
        isinstance(source, str)
        and isinstance(rule_id, str)
        and (rule_id in selectors or f"{source}:*" in selectors or f"{source}:{rule_id}" in selectors)
    )


def _entry_replaced(entry: Mapping[str, object], selectors: frozenset[str], scope: frozenset[str]) -> bool:
    path = entry.get("path")
    in_scope = not scope or (
        isinstance(path, str)
        and any(prefix in {"", "."} or path == prefix or path.startswith(f"{prefix}/") for prefix in scope)
    )
    return in_scope and (not selectors or _entry_selected(entry, selectors))


def provenance_only_change(before: bytes, after: bytes) -> bool:
    try:
        old = parse_unique_json(before.decode("utf-8"))
        new = parse_unique_json(after.decode("utf-8"))
    except UnicodeDecodeError, ValueError, RecursionError:
        return False
    if not isinstance(old, dict) or not isinstance(new, dict):
        return False
    if old.get("schemaVersion") != SCHEMA_VERSION or new.get("schemaVersion") != SCHEMA_VERSION:
        return False
    try:
        _validate_provenance(old.get("provenance"))
        _validate_provenance(new.get("provenance"))
    except TypeError, ValueError:
        return False
    return _without_provenance(old) == _without_provenance(new)


def _without_provenance(document: Mapping[str, JsonValue]) -> str:
    return json.dumps({key: value for key, value in document.items() if key != "provenance"}, sort_keys=True)


def _validate_provenance(value: object) -> dict[str, str]:
    provenance = _string_object_dict(value, label="diagnostic baseline provenance")
    if set(provenance) != {"bundleVersion", "consumerBaseSha", "catalogDigest"}:
        msg = "diagnostic baseline provenance has invalid fields"
        raise ValueError(msg)
    _required_text(provenance, "bundleVersion", 0)
    base = _required_text(provenance, "consumerBaseSha", 0)
    digest = _required_text(provenance, "catalogDigest", 0)
    if _GIT_SHA.fullmatch(base) is None or _FINGERPRINT.fullmatch(digest) is None:
        msg = "diagnostic baseline provenance requires SHA-256-shaped base and catalog digests"
        raise ValueError(msg)
    bundle = provenance["bundleVersion"]
    if not isinstance(bundle, str):
        msg = "diagnostic baseline bundle version must be text"
        raise TypeError(msg)
    return {"bundleVersion": bundle, "consumerBaseSha": base, "catalogDigest": digest}


def repository_base_sha(root: Path) -> str:
    explicit = os.environ.get("SARJ_STANDARDS_BASE", "").strip()  # ruff: ignore[banned-api] -- the Standards launcher reads its baseline-selection environment before consumer settings exist.
    if _GIT_SHA.fullmatch(explicit) is not None:
        return explicit
    git = shutil.which("git")
    if git is None:
        return "0" * _GIT_SHA1_HEX_CHARS
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv.
        (git, "rev-parse", "HEAD"), cwd=root, check=False, text=True, capture_output=True, shell=False
    )
    candidate = result.stdout.strip()
    if _GIT_SHA.fullmatch(candidate) is None:
        return "0" * _GIT_SHA1_HEX_CHARS
    return candidate


def tracked_terraform_test_paths(root: Path) -> tuple[str, ...]:
    if (git := shutil.which("git")) is None:
        return ()
    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed read-only Git argv.
        (git, "-C", str(root), "ls-files", "-z"),
        check=False,
        capture_output=True,
    )
    if completed.returncode != 0:
        return ()
    return tuple(
        str(root / item)
        for item in completed.stdout.decode("utf-8", errors="replace").split("\0")
        if item.casefold().endswith(_TERRAFORM_TEST_SUFFIXES)
    )


def bundled_catalog_digest() -> str:
    return catalog_digest(Path(__file__).parents[2] / "configs")


def has_stale_catalog_digest(budget: Budget, root: Path) -> bool:
    if budget.provenance is None or _release_stamp_writes_the_digest(root):
        return False
    return budget.provenance.catalog_digest != bundled_catalog_digest()


def _release_stamp_writes_the_digest(root: Path) -> bool:
    return (root / _OWN_SOURCE).resolve() == Path(__file__).resolve().parents[2]


def catalog_digest(configs: Path) -> str:
    digest = sha256()
    for path in sorted(
        item
        for item in configs.rglob("*")
        if item.is_file()
        and "node_modules" not in item.relative_to(configs).parts
        and item.relative_to(configs).as_posix() not in _DOCUMENTATION_CONFIGS
    ):
        digest.update(path.relative_to(configs).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(_policy_content(path))
        digest.update(b"\0")
    return digest.hexdigest()


def _policy_content(path: Path) -> bytes:
    content = path.read_bytes()
    if path.name != _RULE_LEDGER:
        return content
    ledger = _string_object_dict(parse_unique_json(content.decode("utf-8")), label=_RULE_LEDGER)
    policy = {key: value for key, value in ledger.items() if key not in _LIVE_RULE_LISTS}
    return json.dumps(policy, sort_keys=True).encode("utf-8")


def _string_object_dict(value: object, *, label: str) -> dict[str, object]:
    if not is_object_mapping(value):
        msg = f"{label} must be an object"
        raise TypeError(msg)
    result: dict[str, object] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            msg = f"{label} contains a non-string key"
            raise TypeError(msg)
        result[key] = item
    return result
