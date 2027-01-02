from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from importlib import import_module
from itertools import pairwise
import os
from pathlib import Path
import stat
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal, NamedTuple, Protocol, runtime_checkable

from sarj_standards.libs.filesystem import is_link_like

from . import text_paths


_KIB_FACTOR = 1024
_GENERATED_HEADER_LINES = 12


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from .policy import Policy


class _Rule(Protocol):
    pass


@runtime_checkable
class _CheckerModule(Protocol):
    def main(self, argv: list[str]) -> int: ...


@runtime_checkable
class _RegistryModule(Protocol):
    REGISTRY: Mapping[str, type[_Rule]]


class _LoadedTool(NamedTuple):
    checker: Callable[[list[str]], int]
    registry: Mapping[str, type[_Rule]]


class _Tool(StrEnum):
    CSS = "css"
    PYTHON = "python"
    SQL = "sql"
    IAC = "iac"
    KOTLIN = "kotlin"
    SWIFT = "swift"
    TEXT = "text"
    TYPESCRIPT = "typescript"


_SUFFIX_TO_TOOL = MappingProxyType(
    {
        ".css": _Tool.CSS,
        ".astro": _Tool.TEXT,
        ".hcl": _Tool.IAC,
        ".py": _Tool.PYTHON,
        ".pyi": _Tool.PYTHON,
        ".sql": _Tool.SQL,
        ".tf": _Tool.IAC,
        ".tfvars": _Tool.IAC,
        ".cjs": _Tool.TYPESCRIPT,
        ".cts": _Tool.TYPESCRIPT,
        ".js": _Tool.TYPESCRIPT,
        ".jsx": _Tool.TYPESCRIPT,
        ".kt": _Tool.KOTLIN,
        ".kts": _Tool.KOTLIN,
        ".mjs": _Tool.TYPESCRIPT,
        ".mts": _Tool.TYPESCRIPT,
        ".ts": _Tool.TYPESCRIPT,
        ".tsx": _Tool.TYPESCRIPT,
        ".swift": _Tool.SWIFT,
        ".yaml": _Tool.IAC,
        ".yml": _Tool.IAC,
    }
)
_LOCKFILE_NAMES = frozenset(
    {"bun.lock", "bun.lockb", "npm-shrinkwrap.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}
)
_TERRAFORM_TEST_SUFFIXES = (".tftest.hcl", ".tftest.json")
_TERRAFORM_SOURCE_SUFFIXES = (*_TERRAFORM_TEST_SUFFIXES, ".tf.json", ".tfvars.json")
_IGNORED_DIRS = frozenset(
    {
        ".build",
        ".astro",
        ".cache",
        ".coverage",
        ".gradle",
        ".hypothesis",
        ".git",
        ".mypy_cache",
        ".next",
        ".open-next",
        ".nox",
        ".nuxt",
        ".output",
        ".parcel-cache",
        ".playwright-mcp",
        ".pnpm-store",
        ".pytest_cache",
        ".pytype",
        ".ruff_cache",
        ".svelte-kit",
        ".terraform",
        ".turbo",
        ".uv-cache",
        ".venv",
        ".vite",
        ".wrangler",
        ".yarn",
        ".tox",
        "__pycache__",
        "__generated__",
        "_backups",
        "dist",
        "build",
        "carthage",
        "cache",
        "caches",
        "coverage",
        "deriveddata",
        "deriveddataapi",
        "deriveddatadist",
        "fastlane",
        "htmlcov",
        "generated",
        "node_modules",
        "out",
        "pods",
        "sourcepackages",
        "storybook-static",
        "target",
        "vendor",
        "venv",
    }
)
_MAX_SOURCE_FILE_BYTES = 2 * 1024 * 1024
_MAX_DOCUMENT_FILE_BYTES = 16 * 1024 * 1024
_IGNORED_DISCOVERED_FILES = frozenset({".env", ".env.mcp"})
_SKILL_ARTIFACT_ROOTS = frozenset({".agents", ".claude"})
_VENDORED_SKILL_MARKERS = ("LICENSE", "source.json")
SKILL_TEXT_RULES = frozenset({"agent-instruction-budget"})
KOTLIN_TEXT_RULES = frozenset({"kotlin-swallowed-cancellation"})
_PYTHON_NOISE_RULES = frozenset(
    {
        "docstring-args-restate-signature",
        "docstring-returns-restate-signature",
        "duplicated-override-docstring",
        "no-comment-cruft",
        "no-restated-comment",
        "no-docstring-type-restatement",
        "no-unnecessary-docstring",
        "no-vague-suppression-description",
        "prefer-self-documenting-constant",
        "redundant-class-docstring",
        "redundant-docstring",
        "redundant-module-docstring",
        "restated-test-docstring",
        "test-phase-label-comment",
        "trailing-value-narration",
    }
)
_SQL_NOISE_RULES = frozenset({"no-comment-cruft"})
_IAC_NOISE_RULES = frozenset({"no-comment-cruft", "no-restated-comment"})


@dataclass
class GroupedPaths:
    python: list[str] = field(default_factory=list)
    sql: list[str] = field(default_factory=list)
    iac: list[str] = field(default_factory=list)
    kotlin: list[str] = field(default_factory=list)
    shellcheck: list[str] = field(default_factory=list)
    unsupported_shell: list[str] = field(default_factory=list)
    text: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    swift: list[str] = field(default_factory=list)
    typescript: list[str] = field(default_factory=list)
    css: list[str] = field(default_factory=list)


def run(
    files: Sequence[str],
    *,
    noise_only: bool = False,
    python_baseline: str | None = None,
    policy: Policy | None = None,
    grouped: GroupedPaths | None = None,
) -> int:
    grouped = group_paths(files, policy=policy) if grouped is None else grouped
    statuses = [
        _run_tool(
            "sarj_python_lint",
            grouped.python,
            selected=_PYTHON_NOISE_RULES if noise_only else None,
            extra_args=("--baseline", python_baseline) if python_baseline is not None else (),
        ),
        _run_tool(
            "sarj_sql_lint",
            grouped.sql,
            selected=_SQL_NOISE_RULES if noise_only else None,
        ),
        _run_tool(
            "sarj_iac_lint",
            grouped.iac,
            selected=_IAC_NOISE_RULES if noise_only else None,
        ),
    ]
    if grouped.text or grouped.skills or grouped.kotlin:
        from . import textlint  # ruff: ignore[import-outside-top-level] -- load textlint and text rules only when text, skill or Kotlin files are selected.

        if grouped.text:
            statuses.append(textlint.run(grouped.text))
        if grouped.skills:
            statuses.append(textlint.run(grouped.skills, rule_ids=SKILL_TEXT_RULES))
        if grouped.kotlin:
            statuses.append(textlint.run(grouped.kotlin, rule_ids=KOTLIN_TEXT_RULES))
    return max(statuses)


def create_python_baseline(files: Sequence[str], output: str, *, policy: Policy | None = None) -> int:
    grouped = group_paths(files, policy=policy)
    return _run_tool(
        "sarj_python_lint",
        grouped.python,
        selected=None,
        extra_args=("--update-baseline", output),
    )


type NativePackage = Literal["sarj_iac_lint", "sarj_python_lint", "sarj_sql_lint"]


def _run_tool(
    package: NativePackage,
    files: Sequence[str],
    *,
    selected: frozenset[str] | None,
    extra_args: Sequence[str] = (),
) -> int:
    if not files or selected == frozenset():
        return 0
    checker, registry = _load_tool(package)
    if selected is None and package == "sarj_python_lint":
        from sarj_python_lint.rule_base import Rule  # ruff: ignore[import-outside-top-level] -- load sarj_python_lint.rule_base only when this selected operation executes.

        registry = {
            name: rule for name, rule in registry.items() if not issubclass(rule, Rule) or rule.enabled_by_default
        }
    if selected is not None:
        registry = _select_rules(registry, selected)
    return _run(checker, registry, files, extra_args=extra_args)


def _select_rules(registry: Mapping[str, type[_Rule]], selected: frozenset[str]) -> dict[str, type[_Rule]]:
    return {rule_id: registry[rule_id] for rule_id in registry if rule_id in selected}


def _load_tool(
    package: NativePackage,
) -> _LoadedTool:
    checker_module = import_module(f"{package}.__main__")
    registry_module = import_module(f"{package}.rules")
    if not isinstance(checker_module, _CheckerModule) or not isinstance(registry_module, _RegistryModule):
        msg = f"{package} does not expose the expected lint API"
        raise TypeError(msg)
    return _LoadedTool(checker_module.main, registry_module.REGISTRY)


def group_paths(files: Sequence[str], *, policy: Policy | None = None, python_only: bool = False) -> GroupedPaths:
    return _group_paths(files, policy=policy, python_only=python_only, validate_sources=True)


def group_format_paths(
    files: Sequence[str], *, policy: Policy | None = None, python_roots: tuple[Path, ...] | None = None
) -> GroupedPaths:
    return _group_paths(files, policy=policy, python_only=False, validate_sources=False, python_roots=python_roots)


def _group_paths(
    files: Sequence[str],
    *,
    policy: Policy | None,
    python_only: bool,
    validate_sources: bool,
    python_roots: tuple[Path, ...] | None = None,
) -> GroupedPaths:
    grouped = GroupedPaths()
    selected = _python_input_paths(files) if python_only else files
    inputs = _validated_inputs(selected, policy=policy, validate_sources=validate_sources, python_roots=python_roots)

    roots = _minimal_roots(path for _raw, path, is_directory in inputs if is_directory)
    walked: set[Path] = set()
    seen: set[Path] = set()
    for raw_path, path, is_directory in inputs:
        if is_directory:
            key = _path_key(path)
            if key in roots and key not in walked:
                _route_directory(
                    grouped,
                    path,
                    seen,
                    policy=policy,
                    python_only=python_only,
                    validate_sources=validate_sources,
                    python_roots=python_roots,
                )
                walked.add(key)
            continue
        _route_unique_path(grouped, path, raw_path, seen)
    return grouped


def _python_owned(path: Path, roots: tuple[Path, ...] | None) -> bool:
    return (
        _SUFFIX_TO_TOOL.get(path.suffix.lower()) is not _Tool.PYTHON
        or roots is None
        or path.is_dir()
        or any(path.resolve().is_relative_to(root.resolve()) for root in roots)
    )


def _python_input_paths(files: Sequence[str]) -> list[str]:
    return [
        name
        for name in files
        if (path := Path(name)).is_dir() or _SUFFIX_TO_TOOL.get(path.suffix.lower()) is _Tool.PYTHON
    ]


def _validated_inputs(
    files: Sequence[str],
    *,
    policy: Policy | None,
    validate_sources: bool = True,
    python_roots: tuple[Path, ...] | None = None,
) -> list[tuple[str, Path, bool]]:
    inputs: list[tuple[str, Path, bool]] = []
    for raw_path in files:
        path = Path(raw_path)
        if not _python_owned(path, python_roots):
            continue
        if is_link_like(path):
            msg = f"refusing symlink input: {raw_path}"
            raise ValueError(msg)
        if not path.exists():
            msg = f"input does not exist: {raw_path}"
            raise ValueError(msg)
        if _is_skill_payload(path) or not _routable_input(
            path, raw_path, policy=policy, validate_sources=validate_sources
        ):
            continue
        inputs.append((raw_path, path, path.is_dir()))

    return inputs


def _routable_input(path: Path, display: str, *, policy: Policy | None, validate_sources: bool) -> bool:
    if not path.is_file() or not _owns_path(path):
        return True
    if _is_conventionally_generated(path) or _has_generated_header(path):
        return False
    if validate_sources:
        _validate_source_file(path, display)
    return policy is None or policy.allows_path(path)


def accepts_hook_path(path: Path, *, root: Path | None = None) -> bool:
    return (
        (_owns_path(path) or (root is not None and _library_policy_accepts_path(path, root)))
        and not _is_skill_payload(path)
        and not _is_ignored_path(path, root=root)
        and not _is_conventionally_generated(path)
        and not _has_generated_header(path)
    )


def _library_policy_accepts_path(path: Path, root: Path) -> bool:
    from . import library_policy  # ruff: ignore[import-outside-top-level] -- defer manifest/packaging imports until hook path discovery needs library policy.

    return library_policy.accepts_path(path, root)


def _minimal_roots(paths: Iterable[Path]) -> frozenset[Path]:
    resolved = sorted({_path_key(path) for path in paths}, key=lambda path: (len(path.parts), str(path)))
    roots: list[Path] = []
    for path in resolved:
        if any(path.is_relative_to(root) for root in roots):
            continue
        roots.append(path)
    return frozenset(roots)


def _route_directory(
    grouped: GroupedPaths,
    path: Path,
    seen: set[Path],
    *,
    policy: Policy | None = None,
    python_only: bool = False,
    validate_sources: bool = True,
    python_roots: tuple[Path, ...] | None = None,
) -> None:
    for child in _directory_files(path, policy=policy):
        if not _routable_child(
            child,
            policy=policy,
            validate_sources=validate_sources,
            python_only=python_only,
            python_roots=python_roots,
        ):
            continue
        _route_unique_path(grouped, child, str(child), seen)


def _directory_files(path: Path, *, policy: Policy | None) -> Iterator[Path]:
    pending = [path]
    while pending:
        base = pending.pop()
        try:
            with os.scandir(base) as entries:
                ordered = sorted(entries, key=lambda entry: entry.name)
        except OSError as error:
            _discovery_error(error, path=base, policy=policy)
            continue
        directories: list[Path] = []
        for entry in ordered:
            if entry.name.casefold() in _IGNORED_DIRS:
                continue
            child = base / entry.name
            try:
                if entry.is_symlink():
                    continue
                directory = entry.is_dir(follow_symlinks=False)
            except OSError as error:
                _discovery_error(error, path=child, policy=policy)
                continue
            if directory and base.name in _SKILL_ARTIFACT_ROOTS and entry.name == "skills":
                yield from _authored_skill_instructions(child)
            elif directory:
                directories.append(child)
            elif entry.name not in _IGNORED_DISCOVERED_FILES:
                yield child
        pending.extend(reversed(directories))


def _authored_skill_instructions(skills: Path) -> Iterator[Path]:
    return (path for path in sorted(skills.glob("*/SKILL.md")) if not _is_skill_payload(path))


def _discovery_error(error: OSError, *, path: Path, policy: Policy | None) -> None:
    if policy is not None and policy.excludes_tree(path):
        return
    msg = f"cannot discover source input: {path}: {error}"
    raise ValueError(msg) from error


def _routable_child(
    child: Path,
    *,
    policy: Policy | None,
    validate_sources: bool = True,
    python_only: bool = False,
    python_roots: tuple[Path, ...] | None = None,
) -> bool:
    wrong_python_only = python_only and _SUFFIX_TO_TOOL.get(child.suffix.lower()) is not _Tool.PYTHON
    disallowed = policy is not None and not policy.allows_path(child)
    if (
        not _python_owned(child, python_roots)
        or wrong_python_only
        or not _owns_path(child)
        or _is_conventionally_generated(child)
        or disallowed
    ):
        return False
    return _is_routable_discovered_file(child, validate_sources=validate_sources)


def _is_routable_discovered_file(path: Path, *, validate_sources: bool = True) -> bool:
    try:
        metadata = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(metadata.st_mode):
            return False
        if validate_sources:
            _validate_source_size(path, metadata.st_size)
    except ValueError:
        if _has_generated_header(path):
            return False
        raise
    except OSError as exc:
        msg = f"cannot inspect source input: {path}"
        raise ValueError(msg) from exc
    return not _has_generated_header(path)


def _validate_source_file(path: Path, display: str) -> None:
    try:
        metadata = path.stat(follow_symlinks=False)
    except OSError as exc:
        msg = f"cannot inspect source input: {display}"
        raise ValueError(msg) from exc
    if not stat.S_ISREG(metadata.st_mode):
        msg = f"source input is not a regular file: {display}"
        raise ValueError(msg)
    _validate_source_size(path, metadata.st_size)


def _validate_source_size(path: Path, size: int) -> None:
    is_document = path.suffix.lower() in {".md", ".mdx"} or text_paths.is_openapi_json_name(path.name)
    limit = _MAX_DOCUMENT_FILE_BYTES if is_document else _MAX_SOURCE_FILE_BYTES
    if size > limit:
        msg = f"source input exceeds the {limit // (_KIB_FACTOR * _KIB_FACTOR)} MiB analysis limit: {path}"
        raise ValueError(msg)


def _is_ignored_path(path: Path, *, root: Path | None) -> bool:
    if root is None:
        return path.is_dir() and path.name.casefold() in _IGNORED_DIRS
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return any(part.casefold() in _IGNORED_DIRS for part in relative.parts)


def _is_conventionally_generated(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith(
        (
            ".gen.kt",
            ".gen.kts",
            ".gen.swift",
            ".gen.ts",
            ".gen.tsx",
            ".generated.kt",
            ".generated.kts",
            ".generated.swift",
            ".generated.ts",
            ".generated.tsx",
        )
    ) or name in {
        "next-env.d.ts",
        "worker-configuration.d.ts",
    }


def _is_skill_artifact(path: Path) -> bool:
    parts = path.parts
    return any(root in _SKILL_ARTIFACT_ROOTS and child == "skills" for root, child in pairwise(parts))


def _is_skill_payload(path: Path) -> bool:
    return _is_skill_artifact(path) and (
        path.name != "SKILL.md"
        or path.parent.is_symlink()
        or any((path.parent / marker).exists() for marker in _VENDORED_SKILL_MARKERS)
    )


def _has_generated_header(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            lines = stream.read(4096).lower().splitlines()
    except OSError:
        return False
    comments: list[bytes] = []
    in_block = False
    for raw_line in lines[:_GENERATED_HEADER_LINES]:
        line = raw_line.strip()
        if not line:
            continue
        if in_block:
            comments.append(line)
            in_block = b"*/" not in line and b"-->" not in line
            continue
        if line.startswith((b"#", b"//", b"/*", b"<!--")):
            comments.append(line)
            in_block = (line.startswith(b"/*") and b"*/" not in line) or (
                line.startswith(b"<!--") and b"-->" not in line
            )
            continue
        break
    header = b"\n".join(comments)
    generated = b"auto-generated" in header or b"autogenerated" in header or b"@generated" in header
    hands_off = b"do not edit" in header or b"do not hand-edit" in header or b"do not hand edit" in header
    return generated and hands_off


def _owns_path(path: Path) -> bool:
    return (
        path.name.casefold().endswith(_TERRAFORM_SOURCE_SUFFIXES)
        or path.suffix.lower() in _SUFFIX_TO_TOOL
        or text_paths.is_text_path(path)
    )


def _route_unique_path(grouped: GroupedPaths, path: Path, raw_path: str, seen: set[Path]) -> None:
    key = _path_key(path)
    if key in seen:
        return
    seen.add(key)
    _route_path(grouped, path, raw_path)


def _path_key(path: Path) -> Path:
    return Path(os.path.abspath(path))  # ruff: ignore[os-path-abspath] -- normalize dot segments without resolving symlinks before routing source paths.


def _route_path(grouped: GroupedPaths, path: Path, raw_path: str) -> None:
    if _is_skill_artifact(path):
        grouped.skills.append(raw_path)
        return
    tool = (
        _Tool.IAC
        if path.name.casefold().endswith(_TERRAFORM_SOURCE_SUFFIXES)
        else _SUFFIX_TO_TOOL.get(path.suffix.lower())
    )
    if path.name in _LOCKFILE_NAMES and (".github", "workflows") not in pairwise(_path_key(path).parts):
        tool = None
    _append_path(grouped, tool, raw_path)
    shell = text_paths.shell_dialect(path)
    if shell == "zsh":
        grouped.unsupported_shell.append(raw_path)
    elif shell is not None:
        grouped.shellcheck.append(raw_path)
    if text_paths.is_text_path_with_dialect(path, known_dialect=shell):
        grouped.text.append(raw_path)


def _append_path(grouped: GroupedPaths, tool: _Tool | None, path: str) -> None:
    match tool:
        case _Tool.CSS:
            grouped.css.append(path)
        case _Tool.PYTHON:
            grouped.python.append(path)
        case _Tool.SQL:
            grouped.sql.append(path)
        case _Tool.IAC:
            grouped.iac.append(path)
        case _Tool.KOTLIN:
            grouped.kotlin.append(path)
        case _Tool.SWIFT:
            grouped.swift.append(path)
        case _Tool.TEXT:
            grouped.text.append(path)
        case _Tool.TYPESCRIPT:
            grouped.typescript.append(path)
        case None:
            return


def _run(
    checker: Callable[[list[str]], int],
    registry: Mapping[str, type[_Rule]],
    files: Sequence[str],
    *,
    extra_args: Sequence[str] = (),
) -> int:
    if not files or not registry:
        return 0
    return checker(["check", *_rule_args(registry), *extra_args, "--", *files])


def _rule_args(registry: Mapping[str, type[_Rule]]) -> list[str]:
    return [part for rule_id in sorted(registry) for part in ("--rule", rule_id)]
