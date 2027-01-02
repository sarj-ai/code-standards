from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
import json
import os
from pathlib import Path
import posixpath
import re
import shlex
import tomllib
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, Literal, NamedTuple, assert_never

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version
from pydantic import JsonValue
from repo_standards.core.parser import parse_baseline_bytes, parse_manifest_bytes
from repo_standards.policy_sarj import SarjPolicy
import yaml

from sarj_standards.libs.filesystem import is_link_like
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting import security_tools
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping
from sarj_standards.libs.yaml_boundary import parse_yaml

from . import (
    hooks,
    launcher,
    manifest,
    packagemanager,
    repository_baseline,
    review,
    typescript_migration,
    typescript_tooling,
    uvtool,
)
from .configs import (
    CONFIG_SKIP_DIRECTORIES as _SKIP_DIRS,
    OXLINT_CONFIG_NAMES as _OXLINT_CONFIG_NAMES,
    OXLINT_PRESET as _OXLINT_PRESET,
    configuration_roots as _all_roots,
    oxlint_wiring_reaches_strict as _oxlint_wiring_reaches_strict,
)
from .packagemanager import LOCKFILES, Overrides, OverrideValue, PackageManager, YarnVariant


_GENERATED_SOURCE_SAMPLE_FILES = 8
_GENERATED_SOURCE_HEADER_CHARS = 512
_PYTHON_MINOR_START = 8
_PYTHON_MINOR_STOP = 16


if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from .transaction import FileTransaction


type _PackageValue = JsonValue | OverrideValue | dict[str, _PackageValue]


@dataclass(frozen=True, slots=True)
class _ParsedJsonObject:
    kind: ClassVar[Literal["parsed"]] = "parsed"
    document: Mapping[str, JsonValue]


@dataclass(frozen=True, slots=True)
class _InvalidJsonObject:
    kind: ClassVar[Literal["invalid"]] = "invalid"
    error: str


type _JsonObjectResult = _ParsedJsonObject | _InvalidJsonObject


@dataclass(frozen=True, slots=True)
class _NoOfficialHook:
    kind: ClassVar[Literal["no-official-hook"]] = "no-official-hook"


@dataclass(frozen=True, slots=True)
class _RejectedHookMigration:
    kind: ClassVar[Literal["rejected"]] = "rejected"
    error: str


@dataclass(frozen=True, slots=True)
class _MigratedHook:
    kind: ClassVar[Literal["migrated"]] = "migrated"
    source: str


type _HookMigration = _NoOfficialHook | _RejectedHookMigration | _MigratedHook


@dataclass(frozen=True)
class Ecosystems:
    python: bool
    typescript: bool
    python_root: Path | None = None
    typescript_root: Path | None = None
    typescript_install_root: Path | None = None
    client: PackageManager = PackageManager.NPM
    yarn: YarnVariant = YarnVariant.CLASSIC
    swift: bool = False
    kotlin: bool = False
    swift_root: Path | None = None
    kotlin_root: Path | None = None
    mobile_swift: bool = False
    actions: bool = False
    infrastructure: bool = False

    @property
    def any(self) -> bool:
        """Whether anything at all was detected."""
        return self.python or self.typescript or self.swift or self.kotlin or self.actions or self.infrastructure

    @property
    def mobile(self) -> bool:
        """Whether the repository has explicit Apple or Android project configuration."""
        return self.mobile_swift or self.kotlin


def configured_ecosystems(ecosystems: Ecosystems, configs: Sequence[str]) -> Ecosystems:
    python = ecosystems.python and any(name in manifest.PYTHON_CONFIGS for name in configs)
    typescript = ecosystems.typescript and any(name in manifest.TYPESCRIPT_CONFIGS for name in configs)
    swift = ecosystems.swift and any(name in manifest.SWIFT_CONFIGS for name in configs)
    kotlin = ecosystems.kotlin and any(name in manifest.KOTLIN_CONFIGS for name in configs)
    return replace(
        ecosystems,
        python=python,
        typescript=typescript,
        python_root=ecosystems.python_root if python else None,
        typescript_root=ecosystems.typescript_root if typescript else None,
        typescript_install_root=ecosystems.typescript_install_root if typescript else None,
        swift=swift,
        kotlin=kotlin,
        swift_root=ecosystems.swift_root if swift else None,
        kotlin_root=ecosystems.kotlin_root if kotlin else None,
        mobile_swift=ecosystems.mobile_swift and swift,
        actions=ecosystems.actions and "zizmor" in configs,
        infrastructure=ecosystems.infrastructure and "checkov" in configs,
    )


@dataclass
class Plan:
    ecosystems: Ecosystems
    root: Path | None = None
    profile: manifest.Profile = "standard"
    configs: tuple[str, ...] = ()
    hook_manager: manifest.HookManager = "pre-commit"
    writes: list[tuple[Path, str]] = field(default_factory=list)
    edits: list[tuple[Path, str]] = field(default_factory=list)
    deletes: list[Path] = field(default_factory=list)
    skips: list[tuple[Path, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    migration_notes: list[str] = field(default_factory=list)
    migration_paths: set[Path] = field(default_factory=set)


DEFAULT_CI_RUNNER: Final = "ubuntu-24.04"
_BLACKSMITH_X64_UBUNTU_RUNNER: Final = re.compile(r"blacksmith-\d+vcpu-ubuntu-(?P<release>\d{4})")
_BLACKSMITH_UBUNTU_RUNNER: Final = re.compile(r"blacksmith-\d+vcpu-ubuntu-\d{4}(?:-arm)?")
_ACTIONS_CHECKOUT: Final = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1"
_BLACKSMITH_CHECKOUT: Final = "useblacksmith/checkout@75c49b6ed30ce59336e9252425796cfcfac155f8 # v1.8.3"

_PYRIGHT_CONFIG: Final = "pyrightconfig.json"
_PYRIGHT_POLICY_PARENT: Final = ".basedpyright-strict.json"
_LEGACY_PYRIGHT_POLICY_PARENT: Final = ".pyright-strict.json"
_STANDALONE_RUFF_CONFIG_NAMES: Final = (".ruff.toml", "ruff.toml")
_PRECOMMIT_CONFIG_NAMES: Final = (".pre-commit-config.yaml", ".pre-commit-config.yml")
_CUSTOM_HOOK_SCOPE_KEYS: Final = frozenset({"args", "exclude", "exclude_types", "types", "types_or"})
_RUFF_REDUNDANT_SELECT_ALL: Final = re.compile(r"(?m)^[ \t]*select\s*=\s*\[\s*['\"]ALL['\"]\s*\]\s*(?:#.*)?\r?\n?")
_PYTHON_MAJOR: Final = 3
_LEGACY_WORKFLOW_VERIFY: Final = re.compile(
    r"(?P<command>(?:[^\s\"']*/)?sarj-standards(?:\s+--root\s+[^\s;&|]+)?)\s+verify\b"
)
_SCHEMA_LESS_VERSION_LINE: Final = re.compile(r'(?m)^[ \t]*version\s*=\s*"[^"]*"\s*$')
_SCHEMA_LESS_CONFIGS_START: Final = re.compile(r"^[ \t]*configs\s*=")
_FIRST_TOML_TABLE: Final = re.compile(r"(?m)^\s*\[")
_TOML_TABLE_HEADER: Final = re.compile(r"(?m)^\s*\[\[?(?P<name>[A-Za-z0-9_.-]+)\]\]?\s*(?:#.*)?$")
_RUFF_TARGET_VERSION: Final = re.compile(r"(?m)^[ \t]*target-version[ \t]*=[^\n]*$")
_OWNED_MANIFEST_TABLES: Final = frozenset(
    {
        "artifacts",
        "baseline",
        "capabilities",
        "ci",
        "dest",
        "devops",
        "doctor",
        "exclude",
        "hooks",
        "knip",
        "text",
        "verify",
    }
)
_OWNED_MANIFEST_ROOT_KEYS: Final = frozenset({"schema", "bundle", "profile", "rule_profile", *_OWNED_MANIFEST_TABLES})
_GRADLE_PROJECT_FILES: Final = ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
_ANDROID_PLUGIN: Final = re.compile(
    r"(?x)(?:"
    r"\bid\s*(?:\(\s*)?['\"]com\.android\."
    r"(?:application|library|test|dynamic-feature|asset-pack|privacy-sandbox-sdk)['\"]\s*\)?|"
    r"\bid\s*(?:\(\s*)?['\"]com\.android\.kotlin\.multiplatform\.library['\"]\s*\)?|"
    r"\bid\s*(?:\(\s*)?['\"]org\.jetbrains\.kotlin\.android['\"]\s*\)?|"
    r"\bkotlin\s*\(\s*['\"]android['\"]\s*\)|"
    r"\balias\s*\(\s*libs\.plugins\.(?:android(?:\.[\w-]+)+|kotlin\.android)\s*\)"
    r")"
)
_KMP_PLUGIN: Final = re.compile(
    r"\bid\s*(?:\(\s*)?['\"]org\.jetbrains\.kotlin\.multiplatform['\"]\s*\)?|"
    r"\bkotlin\s*\(\s*['\"]multiplatform['\"]\s*\)|"
    r"\balias\s*\(\s*libs\.plugins\.kotlin\.multiplatform\s*\)"
)
_KMP_MOBILE_TARGET: Final = re.compile(
    r"\b(?:androidTarget|androidLibrary|ios|iosArm64|iosX64|iosSimulatorArm64)\s*\(|\bandroid\s*\{"
)
_GRADLE_APPLY_FALSE: Final = re.compile(r"\bapply\s+false\b")
_SWIFT_MOBILE_PLATFORM: Final = re.compile(r"\.(?:iOS|tvOS|watchOS|visionOS)\s*\(")
_XCODE_MOBILE_PLATFORM: Final = re.compile(
    r"\b(?:IPHONEOS|TVOS|WATCHOS|XROS)_DEPLOYMENT_TARGET\s*=|"
    r"\bSDKROOT\s*=\s*(?:iphoneos|appletvos|watchos|xros)\b|"
    r"\bSUPPORTED_PLATFORMS\s*=\s*['\"][^'\"]*"
    r"(?:iphoneos|iphonesimulator|appletvos|appletvsimulator|watchos|watchsimulator|xros|xrsimulator)\b"
)
_MAX_DETECTION_SOURCE_BYTES: Final = 16 * 1024 * 1024

_RUFF_EXTEND = re.compile(r"^[ \t]*\[tool\.ruff\][ \t]*$", re.MULTILINE)
_RUFF_LINT_SECTION = re.compile(
    r"(?ms)^(?P<header>[ \t]*\[tool\.ruff\.lint\][ \t]*(?:#[^\n]*)?\n)"
    r"(?P<body>.*?)(?=^[ \t]*\[|\Z)"
)
_RUFF_REPLACEMENT_KEY = re.compile(r"(?m)^(?P<indent>[ \t]*)(?P<key>select|ignore)(?P<equals>[ \t]*=)")


def detect(
    root: Path,
    *,
    python_dest: str | None = None,
    typescript_dest: str | None = None,
    swift_dest: str | None = None,
    kotlin_dest: str | None = None,
) -> Ecosystems:
    python_root = _override(root, python_dest) or _python_root(root)
    typescript_root = _override(root, typescript_dest) or _typescript_root(root)
    swift_root = _validated_swift_override(root, swift_dest) or _swift_root(root)
    kotlin_root = _validated_mobile_override(root, kotlin_dest, language="Kotlin") or _kotlin_root(root)
    install_root = packagemanager.workspace_root(typescript_root, root) if typescript_root else None
    client = packagemanager.detect(install_root) if install_root else PackageManager.NPM
    security = _detect_security_inputs(root)
    return Ecosystems(
        python=python_root is not None,
        typescript=typescript_root is not None,
        python_root=python_root,
        typescript_root=typescript_root,
        typescript_install_root=install_root,
        client=client,
        yarn=(
            packagemanager.yarn_variant(install_root)
            if install_root is not None and client is PackageManager.YARN
            else YarnVariant.CLASSIC
        ),
        swift=swift_root is not None,
        kotlin=kotlin_root is not None,
        swift_root=swift_root,
        kotlin_root=kotlin_root,
        mobile_swift=swift_root is not None and _swift_root_is_mobile(swift_root),
        actions=bool(security.workflows),
        infrastructure=bool(security.terraform or security.kubernetes),
    )


def detect_adopted(root: Path, adopted: manifest.Manifest) -> Ecosystems:
    python = not {"ruff", "pyright"}.isdisjoint(adopted.configs)
    typescript = not set(manifest.TYPESCRIPT_CONFIGS).isdisjoint(adopted.configs)
    swift = not {"swiftformat", "swiftlint"}.isdisjoint(adopted.configs)
    kotlin = not {"ktlint", "detekt"}.isdisjoint(adopted.configs)
    python_root = _override(root, adopted.python_dest) if python else None
    typescript_root = _override(root, adopted.typescript_dest) if typescript else None
    swift_root = _validated_swift_override(root, adopted.swift_dest) if swift else None
    kotlin_root = _validated_mobile_override(root, adopted.kotlin_dest, language="Kotlin") if kotlin else None
    install_root = packagemanager.workspace_root(typescript_root, root) if typescript_root else None
    client = packagemanager.detect(install_root) if install_root else PackageManager.NPM
    return Ecosystems(
        python=python,
        typescript=typescript,
        python_root=python_root,
        typescript_root=typescript_root,
        typescript_install_root=install_root,
        client=client,
        yarn=packagemanager.yarn_variant(install_root)
        if install_root and client is PackageManager.YARN
        else YarnVariant.CLASSIC,
        swift=swift,
        kotlin=kotlin,
        swift_root=swift_root,
        kotlin_root=kotlin_root,
        mobile_swift=swift_root is not None and _swift_root_is_mobile(swift_root),
        actions="zizmor" in adopted.enabled_capabilities,
        infrastructure="checkov" in adopted.enabled_capabilities,
    )


def _detect_security_inputs(root: Path) -> security_tools.SecurityInputs:
    files: list[str] = []
    for parent, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        directories[:] = sorted(
            name for name in directories if name not in _SKIP_DIRS and not is_link_like(Path(parent) / name)
        )
        files.extend(
            str(Path(parent) / name)
            for name in filenames
            if name.endswith((".tf", ".tf.json", ".yml", ".yaml")) and not is_link_like(Path(parent) / name)
        )
    return security_tools.select_inputs(files, root=root)


def _override(root: Path, dest: str | None) -> Path | None:
    if dest is None:
        return None
    lexical = root
    for part in Path(dest).parts:
        lexical /= part
        if is_link_like(lexical):
            msg = f"destination {dest!r} traverses a symlink or junction: {lexical}"
            raise ValueError(msg)
    resolved = (root / dest).resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        msg = f"destination {dest!r} escapes repository root {root}"
        raise ValueError(msg) from exc
    if not resolved.is_dir():
        msg = f"destination {dest!r} is not a directory"
        raise ValueError(msg)
    return resolved


def _validated_mobile_override(
    root: Path,
    dest: str | None,
    *,
    language: Literal["Swift", "Kotlin"],
) -> Path | None:
    selected = _override(root, dest)
    if selected is None:
        return None
    detected = _swift_roots(selected) if language == "Swift" else _kotlin_roots(selected)
    selected_resolved = selected.resolve()
    exact = tuple(resolved for path in detected if (resolved := path.resolve()) == selected_resolved)
    if len(exact) != 1:
        msg = f"{language.lower()} destination {dest!r} must be one exact configured mobile project root"
        raise ValueError(msg)
    return selected


def _validated_swift_override(root: Path, dest: str | None) -> Path | None:
    selected = _override(root, dest)
    if selected is None:
        return None
    if not _is_exact_swift_project_root(selected):
        msg = f"swift destination {dest!r} must be one exact configured Swift project root"
        raise ValueError(msg)
    return selected


def _is_exact_swift_project_root(root: Path) -> bool:
    package = root / "Package.swift"
    if package.is_file() and not is_link_like(package):
        return True
    return any(
        child.is_dir() and child.name.endswith(".xcodeproj") and not is_link_like(child) for child in root.iterdir()
    )


def _swift_root_is_mobile(root: Path) -> bool:
    package = root / "Package.swift"
    if package.is_file() and not is_link_like(package) and _swift_package_is_mobile(package):
        return True
    return any(
        child.is_dir()
        and child.name.endswith(".xcodeproj")
        and not is_link_like(child)
        and _xcode_project_is_mobile(child)
        for child in root.iterdir()
    )


def _python_root(root: Path) -> Path | None:
    return _shallowest(root, ("pyproject.toml",))


def _typescript_root(root: Path) -> Path | None:
    lockfiles = tuple(name for name, _ in LOCKFILES)
    return _shallowest(root, lockfiles) or _shallowest(root, ("package.json",))


def _swift_root(root: Path) -> Path | None:
    projects = _swift_roots(root)
    if not projects:
        return None
    return min(projects, key=lambda path: (len(path.relative_to(root).parts), str(path)))


def _swift_roots(root: Path) -> list[Path]:
    projects = [
        project
        for project in _all_roots(root, ("Package.swift",))
        if not is_link_like(project / "Package.swift") and _swift_package_is_mobile(project / "Package.swift")
    ]
    for parent, directories, _filenames in os.walk(root, topdown=True, followlinks=False):
        directories[:] = sorted(name for name in directories if name not in _SKIP_DIRS)
        base = Path(parent)
        configured = _mobile_xcode_projects(base, directories)
        if configured:
            projects.append(base)
            directories[:] = [name for name in directories if name not in configured]
    return projects


def _mobile_xcode_projects(base: Path, directories: Sequence[str]) -> list[str]:
    return [
        name
        for name in directories
        if name.endswith(".xcodeproj") and not is_link_like(base / name) and _xcode_project_is_mobile(base / name)
    ]


def _swift_package_is_mobile(path: Path) -> bool:
    source = _read_detection_source(path)
    return source is not None and _SWIFT_MOBILE_PLATFORM.search(_strip_quoted_literals(source)) is not None


def _xcode_project_is_mobile(path: Path) -> bool:
    source = _read_detection_source(path / "project.pbxproj")
    return source is not None and _XCODE_MOBILE_PLATFORM.search(source) is not None


def _kotlin_root(root: Path) -> Path | None:
    configured = _kotlin_roots(root)
    if not configured:
        return None
    return min(configured, key=lambda path: (len(path.relative_to(root).parts), str(path)))


def _kotlin_roots(root: Path) -> list[Path]:
    configured: list[Path] = []
    for parent, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        directories[:] = sorted(name for name in directories if name not in _SKIP_DIRS)
        base = Path(parent)
        project_sources = tuple(base / name for name in _GRADLE_PROJECT_FILES if name in filenames)
        texts = tuple(_read_detection_source(path) for path in project_sources)
        combined = _active_gradle_lines(texts)
        if not combined:
            continue
        if _ANDROID_PLUGIN.search(combined) or (_KMP_PLUGIN.search(combined) and _KMP_MOBILE_TARGET.search(combined)):
            configured.append(_gradle_build_root(base, root))
    return configured


def _active_gradle_lines(texts: tuple[str | None, ...]) -> str:
    return "\n".join(
        line
        for text in texts
        if text is not None
        for line in text.splitlines()
        if _GRADLE_APPLY_FALSE.search(line) is None
    )


def _gradle_build_root(module: Path, repository: Path) -> Path:
    current = module
    while current.is_relative_to(repository):
        if any((current / name).is_file() for name in ("settings.gradle", "settings.gradle.kts")):
            return current
        if current == repository:
            break
        current = current.parent
    return module


def _read_detection_source(path: Path) -> str | None:
    try:
        if is_link_like(path) or path.stat().st_size > _MAX_DETECTION_SOURCE_BYTES:
            return None
        return _strip_detection_comments(path.read_text(encoding="utf-8"))
    except OSError, UnicodeError:
        return None


def _strip_detection_comments(source: str) -> str:
    output: list[str] = []
    index = 0
    while index < len(source):
        current = source[index]
        following = source[index + 1] if index + 1 < len(source) else ""
        if current in {'"', "'"}:
            index = _append_detection_string(source, index, output)
            continue
        if current == "/" and following == "*":
            index = _skip_detection_block_comment(source, index, output)
            continue
        if (current == "/" and following == "/") or current == "#":
            index += 2 if current == "/" else 1
            while index < len(source) and source[index] != "\n":
                index += 1
            continue
        output.append(current)
        index += 1
    return "".join(output)


def _skip_detection_block_comment(source: str, index: int, output: list[str]) -> int:
    index += 2
    while index < len(source) and source[index : index + 2] != "*/":
        if source[index] == "\n":
            output.append("\n")
        index += 1
    return min(index + 2, len(source))


def _append_detection_string(source: str, index: int, output: list[str]) -> int:
    quote = source[index]
    output.append(quote)
    index += 1
    escaped = False
    while index < len(source):
        current = source[index]
        output.append(current)
        index += 1
        if escaped:
            escaped = False
        elif current == "\\":
            escaped = True
        elif current == quote:
            break
    return index


def _strip_quoted_literals(source: str) -> str:
    output: list[str] = []
    quote: str | None = None
    escaped = False
    for current in source:
        if quote is None:
            if current in {'"', "'"}:
                quote = current
                output.append(current)
            else:
                output.append(current)
            continue
        if escaped:
            escaped = False
        elif current == "\\":
            escaped = True
        elif current == quote:
            quote = None
            output.append(current)
        elif current == "\n":
            output.append("\n")
        else:
            output.append(" ")
    return "".join(output)


def _shallowest(root: Path, names: Sequence[str]) -> Path | None:
    if any((root / name).is_file() for name in names):
        return root
    wanted = frozenset(names)
    found: list[Path] = []
    for parent, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        directories[:] = sorted(name for name in directories if name not in _SKIP_DIRS)
        if not wanted.isdisjoint(filenames):
            found.append(Path(parent))
    if not found:
        return None
    return min(found, key=lambda path: (len(path.relative_to(root).parts), str(path)))


def build_plan(
    root: Path,
    *,
    force: bool,
    update_manifest: bool = False,
    configs: Sequence[str] | None = None,
    python_dest: str | None = None,
    typescript_dest: str | None = None,
    swift_dest: str | None = None,
    kotlin_dest: str | None = None,
    profile: manifest.Profile = "standard",
    hook_manager: manifest.HookManager | None = None,
    allow_existing_nested_oxlint: bool = False,
    enable_repository_rules: Sequence[str] = (),
    resolved_ecosystems: Ecosystems | None = None,
) -> Plan:
    ecosystems = resolved_ecosystems
    if ecosystems is None:
        ecosystems = detect(
            root,
            python_dest=python_dest,
            typescript_dest=typescript_dest,
            swift_dest=swift_dest,
            kotlin_dest=kotlin_dest,
        )
    selected = (
        tuple(configs)
        if configs is not None
        else manifest.default_configs(
            has_python=ecosystems.python,
            has_typescript=ecosystems.typescript,
            has_swift=ecosystems.swift,
            has_kotlin=ecosystems.kotlin,
            has_mobile=ecosystems.mobile,
            has_actions=ecosystems.actions,
            has_infrastructure=ecosystems.infrastructure,
        )
    )
    selected_hook_manager: manifest.HookManager = hook_manager or hooks.detect_manager(root)
    plan = Plan(
        ecosystems=ecosystems,
        root=root,
        profile=profile,
        configs=selected,
        hook_manager=selected_hook_manager,
    )

    _report_mobile_roots(root, plan, swift_dest, kotlin_dest)
    if plan.errors:
        return plan

    if configs is not None:
        unsupported = _unsupported_configs(selected, ecosystems)
        if unsupported:
            names = ", ".join(unsupported)
            plan.errors.append(
                f"cannot scaffold ecosystem-specific config(s) without an owning project: {names}; "
                "add a supported project marker or select only configs owned by detected ecosystems"
            )
            return plan

    if python_dest is None and ecosystems.python_root is not None:
        _report_independent_roots(root, ecosystems.python_root, ("pyproject.toml",), "Python", plan)
    if typescript_dest is None and ecosystems.typescript_root is not None:
        lockfiles = tuple(name for name, _client in LOCKFILES)
        candidates = lockfiles if _all_roots(root, lockfiles) else ("package.json",)
        _report_independent_roots(root, ecosystems.typescript_root, candidates, "TypeScript", plan)
    if not ecosystems.any:
        if configs is None:
            plan.notes.append("no language project marker found; adopting repository-wide policy and shared configs")
        else:
            plan.notes.append(
                "no Python, TypeScript, Swift, or mobile Kotlin project found; adopting shared configs only"
            )

    _plan_manifest(root, plan, force=force, update_existing=update_manifest)
    _plan_review_attributes(root, plan)
    _plan_retired_repository_launcher(root, plan)
    _plan_language_configs(root, plan, force=force, allow_existing_nested_oxlint=allow_existing_nested_oxlint)
    _plan_repo_commit_message_policy(root, plan, enable_rules=enable_repository_rules)
    match plan.hook_manager:
        case "pre-commit":
            _plan_precommit(root, plan, force=force)
        case "lefthook":
            _plan_retire_precommit_staged_check(root, plan)
            _plan_lefthook(root, plan)
        case _:
            plan.notes.append(f"preserving {plan.hook_manager} hook management; no pre-commit config was generated")
    _plan_standards_workflow(root, plan, force=force)
    _plan_commit_policy_workflow(root, plan, force=force)
    _note_subproject_destinations(root, plan)
    return plan


def _plan_review_attributes(root: Path, plan: Plan) -> None:
    path = root / ".gitattributes"
    if is_link_like(path):
        plan.errors.append("refusing linked .gitattributes review configuration")
        return
    try:
        contents = path.read_text(encoding="utf-8", newline="") if path.is_file() else ""
        updated = review.attributes_with_review_defaults(contents)
    except (OSError, UnicodeError, ValueError) as exc:
        plan.errors.append(f"cannot configure GitHub test diffs: {exc}")
        return
    if updated != contents:
        plan.writes.append((path, updated))
    else:
        plan.skips.append((path, "GitHub test diff defaults are current"))


def _unsupported_configs(selected: Sequence[str], ecosystems: Ecosystems) -> tuple[str, ...]:
    return tuple(
        name
        for name in selected
        if (name in manifest.PYTHON_CONFIGS and not ecosystems.python)
        or (name in manifest.TYPESCRIPT_CONFIGS and not ecosystems.typescript)
        or (name in manifest.SWIFT_CONFIGS and not ecosystems.swift)
        or (name in manifest.KOTLIN_CONFIGS and not ecosystems.kotlin)
        or (name in manifest.MOBILE_CONFIGS and not ecosystems.mobile)
        or (name == "zizmor" and not ecosystems.actions)
        or (name == "checkov" and not ecosystems.infrastructure)
    )


def _report_mobile_roots(root: Path, plan: Plan, swift_dest: str | None, kotlin_dest: str | None) -> None:
    for label, explicit, roots, enabled in (
        ("Swift", swift_dest, _swift_roots(root), any(name in plan.configs for name in manifest.SWIFT_CONFIGS)),
        ("Kotlin", kotlin_dest, _kotlin_roots(root), any(name in plan.configs for name in manifest.KOTLIN_CONFIGS)),
    ):
        if not enabled:
            continue
        independent = tuple(dict.fromkeys(path.resolve() for path in roots))
        if explicit is None and len(independent) > 1:
            destinations = ", ".join(path.relative_to(root).as_posix() for path in independent)
            option = "--swift-dest" if label == "Swift" else "--kotlin-dest"
            plan.errors.append(
                f"multiple independent {label} mobile roots detected: {destinations}; "
                f"rerun with {option} for one reviewed owning root"
            )


def _plan_standards_workflow(root: Path, plan: Plan, *, force: bool) -> None:
    ecosystems = plan.ecosystems
    selected = plan.configs
    workflow = root / ".github" / "workflows" / "standards.yml"
    workflow_contents = github_ci_workflow(root, ecosystems=configured_ecosystems(ecosystems, selected))
    existing_gates = standards_check_workflows(root)
    if workflow.is_file() and _is_managed_workflow(workflow):
        if workflow.read_text(encoding="utf-8") == workflow_contents:
            plan.skips.append((workflow, "already runs the canonical manifest-driven Standards gate"))
        else:
            plan.writes.append((workflow, workflow_contents))
    elif existing_gates:
        incompatible = _incompatible_mobile_workflows(existing_gates, ecosystems, selected)
        if incompatible:
            names = ", ".join(path.relative_to(root).as_posix() for path in incompatible)
            plan.errors.append(
                "existing Standards workflow lacks required mobile runner prerequisites: "
                f"{names}; Swift requires macOS and Kotlin requires pinned Temurin 21. "
                "Update the owning workflow or generate the managed Standards workflow."
            )
        else:
            names = ", ".join(path.relative_to(root).as_posix() for path in existing_gates)
            plan.skips.append((workflow, f"existing workflow already runs the canonical Standards check: {names}"))
    elif workflow.is_file() and (migrated := _migrate_legacy_workflow_gate(workflow)) is not None:
        plan.writes.append((workflow, migrated))
        plan.notes.append("migrated the removed Standards `verify` CI command to the canonical check")
    elif workflow.is_file() and workflow.read_text(encoding="utf-8") == workflow_contents:
        plan.skips.append((workflow, "already runs the canonical manifest-driven Standards gate"))
    else:
        _record(
            plan,
            workflow,
            workflow_contents,
            force=force,
            reason=(
                "exists; preserve repository-specific CI changes or regenerate explicitly with "
                "`code-standards show ci --output .github/workflows/standards.yml`"
            ),
        )


def _incompatible_mobile_workflows(
    existing_gates: Sequence[Path], ecosystems: Ecosystems, selected: Sequence[str]
) -> tuple[Path, ...]:
    return tuple(
        path
        for path in existing_gates
        if not _workflow_supports_mobile(
            path,
            swift=configured_ecosystems(ecosystems, selected).swift,
            kotlin=configured_ecosystems(ecosystems, selected).kotlin,
        )
    )


def _plan_language_configs(root: Path, plan: Plan, *, force: bool, allow_existing_nested_oxlint: bool) -> None:
    ecosystems = plan.ecosystems
    selected = plan.configs
    if (
        ecosystems.python
        and ecosystems.python_root is not None
        and any(name in selected for name in manifest.PYTHON_CONFIGS)
    ):
        _plan_python(ecosystems.python_root, plan, force=force)
    if (
        ecosystems.typescript
        and ecosystems.typescript_root is not None
        and any(name in selected for name in manifest.TYPESCRIPT_CONFIGS)
    ):
        _plan_typescript(root, ecosystems.typescript_root, plan)
        if not allow_existing_nested_oxlint:
            _report_unwired_nested_oxlint_configs(root, ecosystems.typescript_root, plan)


def build_commit_policy_plan(
    root: Path,
    *,
    force: bool,
    hook_manager: manifest.HookManager | None = None,
) -> Plan:
    selected_hook_manager: manifest.HookManager = hook_manager or hooks.detect_manager(root)
    plan = Plan(
        ecosystems=Ecosystems(python=False, typescript=False),
        root=root,
        configs=(),
        hook_manager=selected_hook_manager,
    )
    _plan_repo_commit_message_policy(root, plan)
    match selected_hook_manager:
        case "pre-commit":
            _plan_precommit_commit_message(root, plan, force=force)
        case "lefthook":
            _plan_lefthook_commit_message(root, plan)
        case _:
            plan.notes.append("commit policy files were generated without installing a Git hook manager")
    _plan_commit_policy_workflow(root, plan, force=force)
    return plan


def _is_managed_workflow(path: Path) -> bool:
    try:
        first_line = path.read_text(encoding="utf-8").splitlines()[0]
    except OSError, IndexError:
        return False
    return (
        re.fullmatch(
            r"# Managed by (?:code-standards|sarj-standards)(?: [0-9]+\.[0-9]+\.[0-9]+)?; regenerate with "
            r"`code-standards show ci --output \.github/workflows/standards\.yml`\.",
            first_line,
        )
        is not None
    )


def _plan_repo_commit_message_policy(root: Path, plan: Plan, *, enable_rules: Sequence[str] = ()) -> None:
    path = root / ".repo-standards" / "repository.toml"
    if path.is_file():
        try:
            contents = path.read_bytes()
            migrated = _without_manifest_schema_version(contents)
            migrated = _with_reviewed_repository_rules(migrated, enable_rules)
            migrated = _plan_repository_scope(root, plan, contents, migrated)
        except (OSError, TypeError, ValueError) as exc:
            plan.errors.append(f"invalid Repo Standards manifest: {exc}")
            return
        if migrated != contents:
            plan.writes.append((path, migrated.decode("utf-8")))
        else:
            plan.skips.append((path, "repository policy is already configured"))
        return
    repository_id = re.sub(r"[^a-z0-9]+", "-", root.name.casefold()).strip("-")
    if not repository_id or not repository_id[0].isalpha():
        repository_id = f"repository-{repository_id}" if repository_id else "local-repository"
    contents = f'repository_id = "{repository_id}"\ncomponents = []\n'
    try:
        contents = _with_reviewed_repository_rules(contents.encode("utf-8"), enable_rules).decode("utf-8")
    except (TypeError, ValueError) as exc:
        plan.errors.append(f"invalid Repo Standards activation: {exc}")
        return
    plan.writes.append((path, contents))
    _plan_repository_baseline(root, plan, contents.encode("utf-8"))


def _plan_repository_scope(root: Path, plan: Plan, previous: bytes, configured: bytes) -> bytes:
    gone = {target.relative_to(root).as_posix() for target in plan.deletes if target in plan.migration_paths}
    if not gone:
        _plan_repository_baseline(root, plan, configured)
        return configured
    scoped = _without_javascript_artifacts(configured.decode("utf-8"), gone).encode("utf-8")
    if scoped != configured:
        parse_manifest_bytes(scoped)
        plan.migration_paths.add(root / ".repo-standards" / "repository.toml")
    retired = repository_baseline.retired_fingerprints(root, gone)
    rescoped = scoped != configured or bool(retired)
    _plan_repository_baseline(root, plan, scoped, previous=previous if rescoped else None, retired=retired)
    return scoped


def _plan_repository_baseline(
    root: Path,
    plan: Plan,
    configured: bytes,
    *,
    previous: bytes | None = None,
    retired: frozenset[str] = frozenset(),
) -> None:
    path = root / repository_baseline.PATH
    try:
        recorded = repository_baseline.read_optional(root)
        reviewed = repository_baseline.read_next(root)
        contents = repository_baseline.upgrade_source(
            recorded, reviewed, target_policy_version=SarjPolicy.policy_version
        )
    except (OSError, TypeError, ValueError) as exc:
        plan.errors.append(f"cannot read {repository_baseline.PATH} or {repository_baseline.NEXT_PATH}: {exc}")
        return
    if reviewed is not None and contents != reviewed:
        _note_for_every_command(
            plan,
            f"ignored {repository_baseline.NEXT_PATH}: it applies only when its policy_version is above the "
            f"recorded one and at most {SarjPolicy.policy_version}, with the same include_warnings",
        )
    if contents is None:
        return
    try:
        rescoped = (
            contents if previous is None else repository_baseline.rescope(contents, previous, configured, retired)
        )
        migrated = repository_baseline.migrate(
            rescoped, configured, target_policy_version=SarjPolicy.policy_version, root=root
        )
    except (OSError, TypeError, ValueError) as exc:
        plan.errors.append(f"invalid Repo Standards baseline migration: {exc}")
        return
    if recorded == migrated:
        return
    plan.writes.append((path, migrated.decode("utf-8")))
    if contents != recorded:
        _note_for_every_command(plan, f"took the reviewed repository findings from {repository_baseline.NEXT_PATH}")
        return
    dropped = len(set(parse_baseline_bytes(contents).fingerprints) - set(parse_baseline_bytes(migrated).fingerprints))
    plan.notes.append(
        f"dropped {dropped} accepted repository finding(s) on files the Oxlint migration deletes"
        if dropped
        else "migrated compatible repository baseline policy metadata; fingerprints are unchanged"
    )


def _note_for_every_command(plan: Plan, note: str) -> None:
    plan.notes.append(note)
    plan.migration_notes.append(note)


def _with_reviewed_repository_rules(contents: bytes, requested: Sequence[str]) -> bytes:
    configured = parse_manifest_bytes(contents)
    if not requested:
        return contents
    installed = {str(rule.rule_id): rule for rule in SarjPolicy().rules()}
    for rule_id in requested:
        if rule_id not in installed:
            msg = f"repository rule is not available as a versionless ID: {rule_id}"
            raise ValueError(msg)
        if installed[rule_id].default_severity != "error":
            msg = (
                f"repository rule requires a separately reviewed error-stage release before setup activation: {rule_id}"
            )
            raise ValueError(msg)
    missing = tuple(rule_id for rule_id in dict.fromkeys(requested) if rule_id not in configured.enabled_rules)
    if not missing:
        return contents
    source = contents.decode("utf-8")
    section = re.search(r"(?m)^[ \t]*\[", source)
    header = source if section is None else source[: section.start()]
    entry = re.search(r"""(?m)^[ \t]*(?:enabled_rules|"enabled_rules"|'enabled_rules')[ \t]*=[ \t]*\[""", header)
    values = ", ".join(json.dumps(rule_id) for rule_id in missing)
    if entry is not None:
        separator = ", " if configured.enabled_rules else ""
        if source[entry.end() :].startswith(("\n", "\r")):
            separator = separator.rstrip()
        updated = f"{source[: entry.end()]}{values}{separator}{source[entry.end() :]}"
    elif configured.enabled_rules:
        msg = "cannot safely locate the existing top-level enabled_rules assignment"
        raise ValueError(msg)
    else:
        updated = _match_newline_style(source, f"enabled_rules = [{values}]\n") + source
    result = updated.encode("utf-8")
    parse_manifest_bytes(result)
    return result


def _without_manifest_schema_version(contents: bytes) -> bytes:
    lines = contents.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if line.lstrip().startswith(b"["):
            break
        if re.fullmatch(rb"schema_version[ \t]*=[ \t]*[2-7][ \t]*(?:#.*)?(?:\r?\n)?", line):
            return b"".join((*lines[:index], *lines[index + 1 :]))
    return contents


def _plan_lefthook(root: Path, plan: Plan) -> None:
    if hooks.lefthook_config(root) is None:
        plan.errors.append("--hooks lefthook requires lefthook.yml or lefthook.yaml")
        return
    lefthook_write: hooks.LefthookWrite | None = None
    try:
        if not hooks.lefthook_runs_staged_check(root):
            lefthook_write = hooks.wire_lefthook_staged_check(root)
        if not hooks.lefthook_runs_commit_message_check(root, runner_prefix=launcher.repository_command()):
            lefthook_write = hooks.wire_lefthook_commit_message_check(
                root,
                contents=None if lefthook_write is None else lefthook_write.contents,
            )
    except ValueError as exc:
        plan.errors.append(str(exc))
        return
    if lefthook_write is not None:
        plan.writes.append(lefthook_write)
        plan.notes.append("converged the canonical staged and commit-message checks")
        return
    plan.notes.append("preserving validated Lefthook management; no pre-commit config was generated")


def _plan_lefthook_commit_message(root: Path, plan: Plan) -> None:
    runner_prefix = shlex.join(launcher.argv(version=manifest.adopted_version()))
    if hooks.lefthook_config(root) is None:
        plan.errors.append("--hooks lefthook requires lefthook.yml or lefthook.yaml")
        return
    if hooks.lefthook_runs_commit_message_check(root, runner_prefix=runner_prefix):
        plan.notes.append("Lefthook already runs the canonical commit-message check")
        return
    try:
        write = hooks.wire_lefthook_commit_message_check(root, runner_prefix=runner_prefix)
    except ValueError as exc:
        plan.errors.append(str(exc))
        return
    plan.writes.append(write)
    plan.notes.append("added the canonical commit-message check without changing other Lefthook jobs")


def _plan_commit_policy_workflow(root: Path, plan: Plan, *, force: bool) -> None:
    path = root / ".github" / "workflows" / "commit-policy.yml"
    contents = managed_commit_policy_workflow(root)
    if path.is_file() and path.read_text(encoding="utf-8").startswith("# Managed by code-standards commit policy;"):
        if path.read_text(encoding="utf-8") == contents:
            plan.skips.append((path, "already runs the canonical commit policy"))
        else:
            plan.writes.append((path, contents))
        return
    _record(
        plan,
        path,
        contents,
        force=force,
        reason="exists; preserve repository-specific commit-policy CI",
    )


def _workflow_supports_mobile(path: Path, *, swift: bool, kotlin: bool) -> bool:
    if not swift and not kotlin:
        return True
    try:
        parsed: object = parse_yaml(path.read_text(encoding="utf-8"))
    except OSError, yaml.YAMLError:
        return False
    source_checkout = (path.parents[2] / "packages" / "standards" / "src" / "sarj_standards").resolve() == Path(
        __file__
    ).parents[2]
    jobs = manifest.table_field(manifest.as_table(parsed), "jobs")
    workflow_working_directory = _defaults_working_directory(manifest.as_table(parsed))
    standards_jobs = tuple(
        job
        for raw_job in jobs.values()
        if is_object_mapping(raw_job)
        for job in (manifest.as_table(raw_job),)
        if any(
            _run_value_executes_standards_check(
                entry.command,
                source_checkout=source_checkout,
                working_directory=entry.working_directory,
            )
            for entry in _job_run_commands(job, default_working_directory=workflow_working_directory)
        )
    )
    if not standards_jobs:
        return False
    return all(_mobile_job_prerequisites(job, swift=swift, kotlin=kotlin) for job in standards_jobs)


def _mobile_job_prerequisites(
    job: Mapping[str, object],  # sarj-noqa: SARJ528 -- Inspect native YAML job extensions.
    *,
    swift: bool,
    kotlin: bool,
) -> bool:
    runner = job.get("runs-on")
    if swift and (not isinstance(runner, str) or re.fullmatch(r"macos-(?:14|15|latest)", runner) is None):
        return False
    if not kotlin:
        return True
    for raw_step in _object_list(job.get("steps")):
        step = manifest.as_table(raw_step)
        uses = step.get("uses")
        inputs = manifest.table_field(step, "with")
        if (
            isinstance(uses, str)
            and re.fullmatch(r"actions/setup-java@[0-9a-f]{40}", uses) is not None
            and inputs.get("distribution") == "temurin"
            and str(inputs.get("java-version")) == "21"
        ):
            return True
    return False


def _report_independent_roots(
    repository: Path,
    selected: Path,
    names: Sequence[str],
    label: str,
    plan: Plan,
) -> None:
    independent = [path for path in _all_roots(repository, names) if not path.is_relative_to(selected)]
    if not independent:
        return
    roots = ", ".join(path.relative_to(repository).as_posix() or "." for path in (selected, *independent))
    option = "--python-dest" if label == "Python" else "--typescript-dest"
    plan.errors.append(
        f"multiple independent {label} roots detected: {roots}; run setup in each independent project"
        f" or select one with {option}"
    )


def _report_unwired_nested_oxlint_configs(repository: Path, selected: Path, plan: Plan) -> None:
    for config_root in _all_roots(selected, _OXLINT_CONFIG_NAMES):
        if config_root == selected:
            continue
        configs = tuple(config_root / name for name in _OXLINT_CONFIG_NAMES if (config_root / name).is_file())
        if any(_oxlint_wiring_reaches_strict(path, repository, planned=True) for path in configs):
            continue
        relative = config_root.relative_to(repository).as_posix()
        plan.errors.append(
            f"nested Oxlint config in {relative} would shadow Standards; run setup with --typescript-dest "
            f"{shlex.quote(relative)} or extend createConfig() from {_OXLINT_PRESET} in that config"
        )


def dest_of(root: Path, subdirectory: Path | None) -> str:
    if subdirectory is None:
        return "."
    return subdirectory.relative_to(root).as_posix() or "."


def _note_subproject_destinations(root: Path, plan: Plan) -> None:
    for label, subdirectory in (
        ("python", plan.ecosystems.python_root),
        ("typescript", plan.ecosystems.typescript_root),
        ("swift", plan.ecosystems.swift_root),
        ("kotlin", plan.ecosystems.kotlin_root),
    ):
        dest = dest_of(root, subdirectory)
        if dest != ".":
            plan.notes.append(
                f"the {label} project is {dest}/, not the repo root, so its configs"
                f" were written there. Future setup and update runs read the same destinations from"
                f" {manifest.MANIFEST_NAME}."
            )


def _plan_manifest(root: Path, plan: Plan, *, force: bool, update_existing: bool) -> None:
    path = manifest.manifest_path(root)
    current = manifest.load_for_setup(root) if path.is_file() else None
    desired = _desired_manifest(root, plan, current)
    contents = desired.render()
    if current is not None:
        try:
            strict = manifest.load(root)
        except ValueError:
            strict = None
        if strict is None:
            _plan_legacy_manifest(path, contents, desired, plan)
            return
        if strict != desired:
            if not force and not update_existing:
                plan.skips.append((path, "exists; preserve repository-specific adoption settings"))
                return
            current_text = path.read_text(encoding="utf-8")
            try:
                updated = _render_manifest_preserving_extensions(current_text, contents)
            except ValueError as exc:
                plan.errors.append(str(exc))
                return
            plan.writes.append((path, updated))
            plan.notes.append("updated the manifest to match the requested capabilities")
            return
    _record(plan, path, contents, force=force, reason="already declares an adopted version")


def _plan_legacy_manifest(path: Path, contents: str, desired: manifest.Manifest, plan: Plan) -> None:
    legacy_text = path.read_text(encoding="utf-8")
    if re.search(r"(?m)^\s*schema\s*=", legacy_text):
        try:
            migrated = _render_manifest_preserving_extensions(legacy_text, contents)
        except ValueError as exc:
            plan.errors.append(str(exc))
            return
        plan.writes.append((path, migrated))
        plan.notes.append("migrated the manifest to the current schema and rule catalog")
        return
    plan.writes.append((path, _migrate_schema_less_manifest(legacy_text, desired)))
    plan.notes.append("migrated the legacy manifest to the current schema")
    return


def _desired_manifest(root: Path, plan: Plan, current: manifest.Manifest | None) -> manifest.Manifest:
    detected_generated = _generated_python_exclusions(root, plan.ecosystems.python_root)
    existing_exclusions = () if current is None else current.excluded_paths
    return manifest.Manifest(
        version=manifest.adopted_version(),
        configs=plan.configs,
        python_dest=dest_of(root, plan.ecosystems.python_root),
        typescript_dest=dest_of(root, plan.ecosystems.typescript_root),
        swift_dest=dest_of(root, plan.ecosystems.swift_root),
        kotlin_dest=dest_of(root, plan.ecosystems.kotlin_root),
        profile=plan.profile,
        hook_manager=plan.hook_manager,
        disabled_capabilities=tuple(
            name for name in manifest.OPTIONAL_ANALYZERS if current is None or name not in current.enabled_capabilities
        ),
        verify_paths=(".",) if current is None else current.verify_paths,
        excluded_paths=tuple(dict.fromkeys((*existing_exclusions, *detected_generated))),
        excluded_rules=() if current is None else current.excluded_rules,
        exclusion_overrides=() if current is None else current.exclusion_overrides,
        durable_artifacts=manifest.DEFAULT_DURABLE_ARTIFACTS if current is None else current.durable_artifacts,
        text_excluded_paths=() if current is None else current.text_excluded_paths,
        doctor_excluded_paths=() if current is None else current.doctor_excluded_paths,
        diagnostic_baseline=None if current is None else current.diagnostic_baseline,
        ci_bootstrap=() if current is None else current.ci_bootstrap,
        prepared_targets=() if current is None else current.prepared_targets,
        compose_version=_new_compose_version(root) if current is None else current.compose_version,
        compose_projects=() if current is None else current.compose_projects,
        ci_runner=None if current is None else current.ci_runner,
        ci_commit_policy="workflow" if current is None else current.ci_commit_policy,
        knip_application=False if current is None else current.knip_application,
    )


def _new_compose_version(root: Path) -> str | None:
    from sarj_standards.libs.linting.devops_tools import installed_compose_version  # ruff: ignore[import-outside-top-level] -- explicit setup may read the consumer's installed Compose version.

    from . import doctor  # ruff: ignore[import-outside-top-level] -- avoid adoption discovery initialization cycles.

    if not any(
        path.name in {"compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml"}
        for path in doctor.authored_files(root)
    ):
        return None
    return installed_compose_version(root)


def _plan_retired_repository_launcher(root: Path, plan: Plan) -> None:
    path = root / launcher.RETIRED_REPOSITORY_LAUNCHER
    if not path.exists():
        return
    if not path.is_file():
        plan.errors.append(f"retired launcher target must be a regular file: {path}")
        return
    if path.read_bytes() != launcher.retired_repository_script().encode():
        plan.errors.append(f"refusing to remove customized retired launcher: {path}")
        return
    plan.deletes.append(path)


def _render_manifest_preserving_extensions(  # ruff: ignore[too-many-locals] -- preservation keeps source spans explicit.
    text: str, rendered: str
) -> str:
    try:
        parsed: object = tomllib.loads(text)
    except (
        tomllib.TOMLDecodeError
    ) as exc:  # sarj-noqa: SARJ585 -- Manifest preservation must reject without rendering invalid private TOML.
        msg = "cannot preserve extensions from an invalid Standards manifest"
        raise ValueError(msg) from exc
    data = manifest.as_table(parsed)
    extensions = frozenset(data).difference(_OWNED_MANIFEST_ROOT_KEYS)
    for name in extensions:
        value = data[name]
        if not isinstance(value, (dict, list)):
            msg = f"cannot safely rewrite unowned top-level manifest key {name!r}; move it into an extension table"
            raise TypeError(msg)
    matches = tuple(_TOML_TABLE_HEADER.finditer(text))
    preserved: list[str] = []
    found: set[str] = set()
    for index, match in enumerate(matches):
        root_table = match.group("name").split(".", 1)[0]
        if root_table not in extensions:
            continue
        found.add(root_table)
        start = match.start()
        while start > 0:
            previous_end = start - 1
            previous_start = text.rfind("\n", 0, previous_end) + 1
            previous = text[previous_start:previous_end].strip()
            if previous and not previous.startswith("#"):
                break
            start = previous_start
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        preserved.append(text[start:end].strip("\n"))
    missing = extensions.difference(found)
    if missing:
        names = ", ".join(sorted(missing))
        msg = f"cannot safely locate unowned manifest extension table(s): {names}"
        raise ValueError(msg)
    if not preserved:
        return rendered
    return f"{rendered.rstrip()}\n\n{'\n\n'.join(preserved)}\n"


def _migrate_schema_less_manifest(text: str, desired: manifest.Manifest) -> str:
    version_line = _SCHEMA_LESS_VERSION_LINE.search(text)
    if version_line is None:
        return text
    prefix = f'schema = {manifest.MANIFEST_SCHEMA}\nbundle = "{desired.version}"\nrule_profile = "all"\n'
    migrated = f"{text[: version_line.start()]}{prefix}{text[version_line.end() :]}"
    migrated = _without_schema_less_configs(migrated)
    disabled = tuple(name for name in manifest.ALL_CONFIGS if name not in desired.configs)
    disabled_text = ", ".join(f'"{name}"' for name in disabled)
    policy = f"\n[capabilities]\ndisable = [{disabled_text}]\n"
    table = _FIRST_TOML_TABLE.search(migrated)
    if table is None:
        migrated = f"{migrated.rstrip()}\n{policy}"
    else:
        migrated = f"{migrated[: table.start()].rstrip()}\n{policy}\n{migrated[table.start() :]}"
    return _render_manifest_preserving_extensions(migrated, desired.render())


def _without_schema_less_configs(text: str) -> str:
    lines = text.splitlines(keepends=True)
    kept: list[str] = []
    skipping = False
    depth = 0
    for line in lines:
        if not skipping and _SCHEMA_LESS_CONFIGS_START.match(line):
            skipping = True
        if skipping:
            depth += line.count("[") - line.count("]")
            if depth <= 0:
                skipping = False
            continue
        kept.append(line)
    return "".join(kept)


def _generated_python_exclusions(repository: Path, python_root: Path | None) -> tuple[str, ...]:
    if python_root is None:
        return ()
    exclusions: list[str] = []
    for project in _all_roots(python_root, ("pyproject.toml",)):
        if project == repository:
            continue
        if _is_speakeasy_project(project):
            exclusions.append(f"{project.relative_to(repository).as_posix()}/**")
            continue
        package = _openapi_python_client_package(project)
        if package is not None:
            exclusions.append(f"{package.relative_to(repository).as_posix()}/**")
    return tuple(sorted(set(exclusions)))


def _is_speakeasy_project(project: Path) -> bool:
    if not (project / ".speakeasy" / "gen.yaml").is_file():
        return False
    source = project / "src"
    if not source.is_dir():
        return False
    marker = "Code generated by Speakeasy (https://speakeasy.com). DO NOT EDIT."
    for candidate in sorted(source.rglob("*.py"))[:_GENERATED_SOURCE_SAMPLE_FILES]:
        try:
            if marker in candidate.read_text(encoding="utf-8", errors="replace")[:_GENERATED_SOURCE_HEADER_CHARS]:
                return True
        except OSError:
            continue
    return False


def _openapi_python_client_package(project: Path) -> Path | None:
    generator = project / "generate.py"
    pyproject = project / "pyproject.toml"
    if not (project / "codegen.config.yml").is_file() or not generator.is_file():
        return None
    try:
        generator_text = generator.read_text(encoding="utf-8", errors="replace")
        parsed: object = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return None
    data = manifest.as_table(parsed)
    description = manifest.text_field(manifest.table_field(data, "project"), "description") or ""
    if not description.casefold().startswith("generated ") or "openapi-python-client" not in generator_text:
        return None
    tool = manifest.table_field(data, "tool")
    hatch = manifest.table_field(tool, "hatch")
    build = manifest.table_field(hatch, "build")
    targets = manifest.table_field(build, "targets")
    wheel = manifest.table_field(targets, "wheel")
    packages = manifest.list_field(wheel, "packages")
    if len(packages) != 1 or not isinstance(packages[0], str):
        return None
    package = (project / packages[0]).resolve()
    if package.parent != project.resolve() or not package.is_dir() or is_link_like(package):
        return None
    return package


def _plan_python(root: Path, plan: Plan, *, force: bool) -> None:
    standalone_ruff = [root / name for name in _STANDALONE_RUFF_CONFIG_NAMES if (root / name).is_file()]
    if standalone_ruff:
        names = ", ".join(path.name for path in standalone_ruff)
        plan.errors.append(
            f"cannot safely adopt Ruff while standalone config(s) are active in {root}: {names}; "
            "consolidate their settings into pyproject.toml, remove them, and rerun setup"
        )
        return
    pyproject = root / "pyproject.toml"
    python_target: str | None = None
    if pyproject.is_file():
        text = pyproject.read_text(encoding="utf-8")
        try:
            parsed: object = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            plan.errors.append(f"cannot safely wire {pyproject}: {exc}")
            return
        document = manifest.as_table(parsed)
        requires_python = manifest.table_field(document, "project").get("requires-python")
        python_target = _python_target(document)
        if not _validate_python_project(pyproject, document, requires_python, python_target, plan):
            return
        tool = manifest.as_table(document.get("tool"))
        ruff = manifest.as_table(tool.get("ruff"))
        _plan_ruff_extension(pyproject, text, ruff, plan, python_target)
    _plan_python_typechecker(root, plan, python_target, force=force)


def _validate_python_project(
    pyproject: Path,
    document: Mapping[str, object],  # sarj-noqa: SARJ528 -- Preserve native TOML extension values.
    requires_python: object,
    python_target: str | None,
    plan: Plan,
) -> bool:
    if not is_link_like(pyproject) and (not isinstance(requires_python, str) or python_target is None):
        plan.errors.append(
            f"cannot safely adopt the Python Standards profile in {pyproject}: "
            "[project].requires-python must be a valid specifier targeting Python 3.14 or 3.15"
        )
        return False
    if not is_link_like(pyproject) and python_target not in {"3.14", "3.15"}:
        plan.errors.append(
            f"cannot safely adopt the Python Standards profile in {pyproject}: "
            f"the project targets Python {python_target}; use a range targeting Python 3.14 or 3.15"
        )
        return False
    tool = manifest.as_table(document.get("tool"))
    pyright_tables = tuple(name for name in ("pyright", "basedpyright") if name in tool)
    if pyright_tables:
        tables = " and ".join(f"[tool.{name}]" for name in pyright_tables)
        plan.errors.append(
            f"cannot safely wire {pyproject}: {tables} cannot inherit the canonical JSON configuration; "
            "move those settings to pyrightconfig.json, remove the TOML table, then rerun setup"
        )
        return False
    ruff = manifest.as_table(tool.get("ruff"))
    lint = manifest.as_table(ruff.get("lint"))
    conflicts = _ruff_policy_conflicts(lint)
    if conflicts:
        rendered = ", ".join(f"{first}/{second}" for first, second in conflicts)
        plan.errors.append(
            f"cannot safely wire {pyproject}: [tool.ruff.lint] defines both {rendered}; "
            "combine each pair under the extend-* key, then rerun setup"
        )
        return False
    existing_extend = ruff.get("extend")
    if existing_extend is not None and existing_extend != ".ruff-strict.toml":
        plan.errors.append(
            f"cannot safely wire {pyproject}: [tool.ruff] already extends {existing_extend!r}; "
            "preserve that config chain manually before adding .ruff-strict.toml"
        )
        return False
    return True


def _ruff_policy_conflicts(
    lint: Mapping[str, object],  # sarj-noqa: SARJ528 -- Inspect unowned native TOML fields.
) -> tuple[tuple[str, str], ...]:
    return tuple(
        (key, f"extend-{key}")
        for key in ("select", "ignore")
        if key in lint and f"extend-{key}" in lint and not (key == "select" and lint.get("select") == ["ALL"])
    )


def _plan_ruff_extension(
    pyproject: Path,
    text: str,
    ruff: Mapping[str, object],  # sarj-noqa: SARJ528 -- Preserve native TOML policy values.
    plan: Plan,
    python_target: str | None,
) -> None:
    updated = _extend_ruff_replacement_policy(text)
    if python_target == "3.15":
        updated = _ruff_python_target(updated)
    if ruff.get("extend") == ".ruff-strict.toml" and updated != text:
        plan.writes.append((pyproject, updated))
    elif ruff.get("extend") == ".ruff-strict.toml":
        plan.skips.append((pyproject, "already extends .ruff-strict.toml"))
    elif _RUFF_EXTEND.search(updated):
        wired = _RUFF_EXTEND.sub('[tool.ruff]\nextend = ".ruff-strict.toml"', updated, count=1)
        plan.writes.append((pyproject, wired))
    elif updated != text:
        plan.writes.append((pyproject, f'{updated}\n[tool.ruff]\nextend = ".ruff-strict.toml"\n'))
    else:
        plan.edits.append((pyproject, '\n[tool.ruff]\nextend = ".ruff-strict.toml"\n'))


def _ruff_python_target(text: str) -> str:
    matches = tuple(_TOML_TABLE_HEADER.finditer(text))
    for index, match in enumerate(matches):
        if match.group("name") != "tool.ruff":
            continue
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        section = text[match.end() : end]
        if _RUFF_TARGET_VERSION.search(section):
            section = _RUFF_TARGET_VERSION.sub('target-version = "py315"', section, count=1)
        else:
            section = f'\ntarget-version = "py315"{section}'
        return text[: match.end()] + section + text[end:]
    return f'{text}\n[tool.ruff]\ntarget-version = "py315"\n'


def _plan_python_typechecker(root: Path, plan: Plan, python_target: str | None, *, force: bool) -> None:
    pyright = root / _PYRIGHT_CONFIG
    pyright_jsonc = root / "pyrightconfig.jsonc"
    if pyright_jsonc.is_file():
        competing = f" alongside {pyright}" if pyright.is_file() else ""
        plan.errors.append(
            f"cannot safely wire {pyright_jsonc}{competing}; Pyright JSONC may contain comments and only one "
            f"extends parent, so compose {_PYRIGHT_POLICY_PARENT} manually before rerunning setup"
        )
        return
    if pyright.is_file():
        _plan_existing_pyright(pyright, plan, python_target)
    else:
        generated_document: dict[str, object] = {"extends": _PYRIGHT_POLICY_PARENT}
        if python_target is not None:
            generated_document["pythonVersion"] = python_target
        _record(
            plan,
            pyright,
            json.dumps(generated_document, indent=2) + "\n",
            force=force,
            reason=f'exists; add `"extends": "{_PYRIGHT_POLICY_PARENT}"` yourself',
        )


def _plan_existing_pyright(pyright: Path, plan: Plan, python_target: str | None) -> None:
    result = _json_object(pyright)
    if isinstance(result, _InvalidJsonObject):
        plan.errors.append(f"cannot safely wire {pyright}: {result.error}")
    else:
        document = dict(result.document)
        existing_pyright_extend = document.get("extends")
        if existing_pyright_extend not in {None, _LEGACY_PYRIGHT_POLICY_PARENT, _PYRIGHT_POLICY_PARENT}:
            plan.errors.append(
                f"cannot safely wire {pyright}: it already extends {existing_pyright_extend!r}; "
                f"Pyright supports one parent, so preserve that config chain manually before adding "
                f"{_PYRIGHT_POLICY_PARENT}"
            )
            return
        changed = existing_pyright_extend != _PYRIGHT_POLICY_PARENT
        document["extends"] = _PYRIGHT_POLICY_PARENT
        if python_target is not None and (
            "pythonVersion" not in document or (python_target == "3.15" and document["pythonVersion"] == "3.14")
        ):
            document["pythonVersion"] = python_target
            changed = True
        if changed:
            plan.writes.append(
                (pyright, json.dumps(document, indent=_indent_of(pyright.read_text(encoding=None))) + "\n")
            )
        else:
            plan.skips.append((pyright, f"already extends {_PYRIGHT_POLICY_PARENT}"))


def _python_target(
    document: Mapping[str, object],  # sarj-noqa: SARJ528 -- Reject invalid native TOML field values.
) -> str | None:
    requires_python = manifest.table_field(document, "project").get("requires-python")
    if not isinstance(requires_python, str):
        return None
    try:
        specifiers = SpecifierSet(requires_python)
    except InvalidSpecifier:
        return None
    boundary_versions: list[Version] = []
    for specifier in specifiers:
        try:
            boundary_versions.append(Version(specifier.version.rstrip(".*")))
        except InvalidVersion:
            continue
    for minor in range(_PYTHON_MINOR_START, _PYTHON_MINOR_STOP):
        candidates = [Version(f"3.{minor}.0"), Version(f"3.{minor}.999"), *boundary_versions]
        if any(
            candidate.major == _PYTHON_MAJOR and candidate.minor == minor and candidate in specifiers
            for candidate in candidates
        ):
            return f"3.{minor}"
    return None


def _extend_ruff_replacement_policy(text: str) -> str:

    def rewrite_section(section: re.Match[str]) -> str:
        def rewrite_key(match: re.Match[str]) -> str:
            replacement = "extend-select" if match.group("key") == "select" else "extend-ignore"
            return f"{match.group('indent')}{replacement}{match.group('equals')}"

        body = section.group("body")
        if _RUFF_REPLACEMENT_KEY.search(body) and re.search(r"(?m)^\s*extend-select\s*=", body):
            body = _RUFF_REDUNDANT_SELECT_ALL.sub("", body)
        body = _RUFF_REPLACEMENT_KEY.sub(rewrite_key, body)
        return f"{section.group('header')}{body}"

    return _RUFF_LINT_SECTION.sub(rewrite_section, text)


def _json_object(path: Path) -> _JsonObjectResult:
    try:
        parsed = parse_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _InvalidJsonObject(str(exc))
    if not isinstance(parsed, dict):
        return _InvalidJsonObject("expected a JSON object")
    document = dict(parsed)
    return _ParsedJsonObject(document)


def _plan_typescript(repository: Path, root: Path, plan: Plan) -> None:
    from . import doctor  # ruff: ignore[import-outside-top-level] -- avoid a scaffold/doctor import cycle

    existing = [root / name for name in _OXLINT_CONFIG_NAMES if (root / name).is_file()]
    if len(existing) > 1:
        names = ", ".join(path.name for path in existing)
        plan.errors.append(f"multiple active Oxlint configs in {root}: {names}; keep one before running setup")
        return
    if existing and _oxlint_wiring_reaches_strict(existing[0], root, planned=True):
        plan.skips.append((existing[0], f"already extends {_OXLINT_PRESET}"))
    elif existing:
        plan.errors.append(
            f"cannot safely wire {existing[0]}; extend createConfig() from ./{_OXLINT_PRESET} in its `extends`"
        )
        return
    sources = doctor.authored_files(repository)
    migration = typescript_migration.plan(repository, root, sources)
    seeding = typescript_tooling.plan_oxfmt_config(root, sources)
    plan.writes.extend((*migration.writes, *seeding.writes))
    plan.deletes.extend((*migration.deletes, *seeding.deletes))
    plan.notes.extend((*migration.notes, *seeding.notes))
    plan.migration_notes.extend((*migration.notes, *seeding.notes))
    plan.migration_paths.update(
        (*(path for path, _ in (*migration.writes, *seeding.writes)), *migration.deletes, *seeding.deletes)
    )
    plan.errors.extend((*migration.errors, *seeding.errors))
    client = plan.ecosystems.client
    install_root = plan.ecosystems.typescript_install_root or root
    package = _PackageMigration(
        migration.retired_dependencies,
        partial(
            typescript_migration.migrated_scripts,
            lint="code-standards check --trust-repository-code",
            replace_eslint=not migration.keeps_eslint,
        ),
    )
    same_package = root.resolve() == install_root.resolve()
    _plan_npm_overrides(install_root, plan, client, package if same_package else _PackageMigration(package.retired))
    if not same_package and client is PackageManager.YARN:
        _plan_yarn_workspace_peers(root, plan, package)
    elif not same_package:
        _plan_package_scripts(root, plan, package)
    is_workspace = (
        client is PackageManager.PNPM or install_root != root or (install_root / "pnpm-workspace.yaml").is_file()
    )
    plan.notes.append(
        f"detected {client} -- install the tested TypeScript tool set (Oxlint, oxfmt, tsrs, React Doctor):\n"
        f"    {packagemanager.install_command(client, workspace=is_workspace, yarn=plan.ecosystems.yarn)}"
    )
    caveat = packagemanager.install_note(client, yarn=plan.ecosystems.yarn)
    if caveat is not None:
        plan.notes.append(caveat)


class _PackageMigration(NamedTuple):
    retired: frozenset[str]
    scripts: Callable[[Mapping[str, JsonValue]], dict[str, JsonValue]] | None = None


def _without_javascript_artifacts(source: str, paths: Collection[str]) -> str:
    headers = tuple(_TOML_TABLE_HEADER.finditer(source))
    ends = (*(header.start() for header in headers[1:]), len(source))[: len(headers)]
    kept = [source[: headers[0].start()] if headers else source]
    for header, end in zip(headers, ends, strict=True):
        table = source[header.start() : end]
        if header.group("name") != "javascript.artifacts" or _artifact_path(table) not in paths:
            kept.append(table)
    return "".join(kept)


def _artifact_path(table: str) -> str | None:
    match tomllib.loads(table):
        case {"javascript": {"artifacts": [{"path": str() as path}]}}:
            return path
        case _:
            return None


def _plan_package_scripts(root: Path, plan: Plan, package: _PackageMigration) -> None:
    package_json = root / "package.json"
    if not package_json.is_file():
        return
    try:
        merged = _merged_npm_overrides(
            package_json.read_text(encoding="utf-8"), None, client=plan.ecosystems.client, package=package, peers=False
        )
    except (TypeError, ValueError) as exc:
        plan.errors.append(f"cannot safely merge TypeScript scripts into {package_json}: {exc}")
        return
    if merged is not None:
        plan.writes.append((package_json, merged))


def _plan_npm_overrides(root: Path, plan: Plan, client: PackageManager, package: _PackageMigration) -> None:
    overrides = packagemanager.overrides_for(client)
    pnpm_workspace = root / "pnpm-workspace.yaml"
    package_overrides: Overrides | None = overrides
    if client is PackageManager.PNPM:
        current = pnpm_workspace.read_text(encoding="utf-8") if pnpm_workspace.is_file() else ""
        try:
            merged = _merged_pnpm_workspace(current, overrides.entries)
        except ValueError as exc:
            plan.errors.append(f"cannot safely merge pnpm overrides into {pnpm_workspace}: {exc}")
            return
        if merged == current and pnpm_workspace.is_file():
            plan.skips.append((pnpm_workspace, "already carries the pnpm peer overrides"))
        else:
            plan.writes.append((pnpm_workspace, merged))
        package_overrides = None
    package_json = root / "package.json"
    if not package_json.is_file():
        plan.errors.append(
            f"cannot adopt TypeScript in {root}: no package.json exists at the detected install root, so the "
            f"tested TypeScript peers and {client} overrides cannot be installed; select the correct workspace root"
        )
        return
    try:
        merged = _merged_npm_overrides(
            package_json.read_text(encoding="utf-8"), package_overrides, client=client, package=package
        )
    except (TypeError, ValueError) as exc:
        plan.errors.append(f"cannot safely merge tested TypeScript peers into {package_json}: {exc}")
        return
    if merged is None:
        plan.skips.append((package_json, f"already pins the tested TypeScript peers and {client} overrides"))
        return
    plan.writes.append((package_json, merged))
    plan.notes.append(f"pinned the tested TypeScript peers in {package_json}")


def _plan_yarn_workspace_peers(typescript_root: Path, plan: Plan, package: _PackageMigration) -> None:
    package_json = typescript_root / "package.json"
    if not package_json.is_file():
        plan.errors.append(f"cannot adopt TypeScript in {typescript_root}: package.json is missing")
        return
    try:
        merged = _merged_npm_overrides(
            package_json.read_text(encoding="utf-8"), None, client=PackageManager.YARN, package=package
        )
    except (TypeError, ValueError) as exc:
        plan.errors.append(f"cannot safely merge tested TypeScript peers into {package_json}: {exc}")
        return
    if merged is None:
        plan.skips.append((package_json, "Yarn workspace already pins the tested TypeScript peers"))
        return
    plan.writes.append((package_json, merged))
    plan.notes.append(
        f"pinned the tested TypeScript peers in Yarn workspace {package_json};"
        " Plug'n'Play resolves config imports from that workspace rather than its install root"
    )


def _merged_pnpm_workspace(text: str, entries: Mapping[str, OverrideValue]) -> str:
    if re.search(r"""(?m)^(?:overrides|"overrides"|'overrides'):[ \t]*[^\s#]""", text):
        msg = "flow-style `overrides` is unsupported; convert it to a YAML block mapping and rerun setup"
        raise ValueError(msg)
    current = packagemanager.pnpm_workspace_values(text)
    for key, value in entries.items():
        if key not in current or current[key] == str(value):
            continue
        pattern = re.compile(rf"(?m)^(?P<indent>\s*)(?:{re.escape(json.dumps(key))}|{re.escape(key)}):[^\n]*$")
        text = pattern.sub(rf"\g<indent>{json.dumps(key)}: {json.dumps(value)}", text, count=1)
    current = packagemanager.pnpm_workspace_values(text)
    missing = [(key, value) for key, value in entries.items() if current.get(key) != str(value)]
    if not missing:
        return text
    rendered = "".join(f"  {json.dumps(key)}: {json.dumps(value)}\n" for key, value in missing)
    heading = re.search(r"(?m)^overrides:\s*$", text)
    if heading is None:
        prefix = "" if not text or text.endswith("\n") else "\n"
        return f"{text}{prefix}overrides:\n{rendered}"
    insertion = heading.end() + (1 if text[heading.end() :].startswith("\n") else 0)
    return text[:insertion] + rendered + text[insertion:]


def _merged_npm_overrides(
    text: str,
    overrides: Overrides | None,
    *,
    client: PackageManager,
    package: _PackageMigration,
    peers: bool = True,
) -> str | None:
    parsed = parse_json(text)
    if not isinstance(parsed, dict) or not parsed:
        msg = "package.json must contain a non-empty JSON object"
        raise TypeError(msg)
    data: dict[str, _PackageValue] = {
        name: value for name, value in parsed.items() if name != "prettier" or package.scripts is None
    }
    changed = data != parsed
    runtime_dependencies = _package_table(data.get("dependencies"))
    existing_peers = _package_table(data.get("devDependencies"))
    remaining = _retained_dependencies(existing_peers, package.retired)
    remaining_runtime = _retained_dependencies(runtime_dependencies, package.retired)
    updated_runtime, updated_peers = (
        _pinned_peers(remaining_runtime, remaining) if peers else _PinnedPeers(remaining_runtime, remaining)
    )
    if peers and client is PackageManager.NPM:
        updated_peers = {**updated_peers, **_released_with_pinned_peers(remaining)}
    if (scripts := _migrated_scripts(parsed, package.scripts)) is not None:
        data["scripts"] = scripts
        changed = True
    if updated_runtime != runtime_dependencies:
        data["dependencies"] = dict(updated_runtime)
        changed = True
    if updated_peers != existing_peers:
        data["devDependencies"] = dict(updated_peers)
        changed = True
    if overrides is not None:
        changed = _merge_override_entries(data, overrides, client=client) or changed
    if not changed:
        return None
    rendered = json.dumps(data, indent=_indent_of(text), ensure_ascii=False)
    return rendered + "\n" if text.endswith("\n") else rendered


def _retained_dependencies(
    dependencies: Mapping[str, _PackageValue], retired: frozenset[str]
) -> dict[str, _PackageValue]:
    return {name: pin for name, pin in dependencies.items() if name not in retired}


_PEER_RELEASED_WITH: Final = MappingProxyType({"@oxlint/plugins": "oxlint"})


class _PinnedPeers(NamedTuple):
    runtime: Mapping[str, _PackageValue]
    development: Mapping[str, _PackageValue]


def _pinned_peers(runtime: Mapping[str, _PackageValue], development: Mapping[str, _PackageValue]) -> _PinnedPeers:
    updated_runtime = dict(runtime)
    updated_development = dict(development)
    for name, peer_version in manifest.typescript_peers().items():
        if name not in runtime:
            updated_development[name] = peer_version
            continue
        current = runtime[name]
        current_major = _semver_major(current)
        if current != peer_version and (current_major is None or current_major != _semver_major(peer_version)):
            msg = (
                f"{name} is an application runtime dependency at {current!r}, but Standards requires "
                f"{peer_version!r}; setup will not silently change its major version. Move lint tooling to "
                "devDependencies or upgrade the runtime dependency explicitly, then rerun setup"
            )
            raise ValueError(msg)
        updated_runtime[name] = peer_version
        updated_development.pop(name, None)
    return _PinnedPeers(updated_runtime, updated_development)


def _released_with_pinned_peers(dependencies: Mapping[str, _PackageValue]) -> dict[str, str]:
    peers = manifest.typescript_peers()
    return {
        companion: peers[peer]
        for companion, peer in _PEER_RELEASED_WITH.items()
        if _semver_major(dependencies.get(companion)) is not None
    }


def _migrated_scripts(
    package: Mapping[str, JsonValue], migrate: Callable[[Mapping[str, JsonValue]], dict[str, JsonValue]] | None
) -> dict[str, JsonValue] | None:
    if migrate is None:
        return None
    declared = package.get("scripts")
    scripts = dict(declared) if isinstance(declared, dict) else {}
    updated = migrate(scripts)
    return None if updated == scripts else updated


def _package_table(value: _PackageValue | None) -> dict[str, _PackageValue]:
    return dict(value) if isinstance(value, dict) else {}


def _merge_override_entries(data: dict[str, _PackageValue], overrides: Overrides, *, client: PackageManager) -> bool:
    *outer, final = overrides.key_path
    container = data
    for key in outer:
        container = _package_table(container.get(key))
    existing = _package_table(container.get(final))
    updated = dict(existing)
    for name, value in overrides.entries.items():
        current_value = updated.get(name)
        current_entry = _package_table(updated.get(name))
        new_entry = _package_table(value)
        if new_entry and current_value is not None and not isinstance(current_value, dict):
            current_entry = {".": current_value}
        updated[name] = {**current_entry, **new_entry} if new_entry else value
    if client is PackageManager.NPM:
        _align_npm_direct_dependency_overrides(updated)
    if updated != existing:
        _set_path(data, overrides.key_path, updated)
        return True
    return False


def _align_npm_direct_dependency_overrides(overrides: dict[str, _PackageValue]) -> None:
    for name, pinned in manifest.typescript_peers().items():
        current = overrides.get(name)
        if isinstance(current, str):
            if current not in {pinned, f"${name}"}:
                overrides[name] = f"${name}"
            continue
        current_table = _package_table(current)
        root_spec = current_table.get(".")
        if root_spec is not None and root_spec not in {pinned, f"${name}"}:
            overrides[name] = {**current_table, ".": f"${name}"}


def _semver_major(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.match(r"^\s*(?:[~^]|>=?|<=?|=)?\s*v?(?P<major>\d+)(?:\.|\s|$)", value)
    return int(match.group("major")) if match is not None else None


def _set_path(data: dict[str, _PackageValue], key_path: Sequence[str], value: _PackageValue) -> None:
    table = data
    for key in key_path[:-1]:
        nested = _package_table(table.get(key))
        table[key] = nested
        table = nested
    table[key_path[-1]] = value


def _indent_of(text: str) -> int | str:
    match = re.search(r"\n(?P<indent>[ \t]+)\S", text)
    return match.group("indent") if match else 2


def _plan_precommit(root: Path, plan: Plan, *, force: bool) -> None:
    existing = [root / name for name in _PRECOMMIT_CONFIG_NAMES if (root / name).is_file()]
    if len(existing) > 1:
        plan.errors.append(
            "multiple pre-commit configurations are active: "
            + ", ".join(path.name for path in existing)
            + "; keep one before running setup"
        )
        return
    path = existing[0] if existing else root / _PRECOMMIT_CONFIG_NAMES[0]
    block = precommit_block()
    if path.is_file():
        _plan_existing_precommit(root, path, block, plan)
        return
    _record(plan, path, f"repos:\n{block}", force=force, reason="exists")


def _plan_existing_precommit(root: Path, path: Path, block: str, plan: Plan) -> None:
    try:
        text = hooks.validate_precommit_configuration(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        plan.errors.append(f"cannot safely read {path}: {exc}")
        return
    runner_prefix = launcher.repository_command()
    migration = _migrate_official_remote_hook(text, runner_prefix)
    match migration:
        case _RejectedHookMigration():
            plan.errors.append(f"cannot safely migrate {path}: {migration.error}")
            return
        case _MigratedHook():
            migrated = _match_newline_style(text, migration.source)
            hooks.validate_precommit_configuration(migrated)
            plan.writes.append((path, migrated))
            return
        case _NoOfficialHook():
            pass
        case _:
            assert_never(migration)
    custom_legacy = re.search(r"(?m)^\s*-\s+id:\s+['\"]?sarj-standards['\"]?\s*$", text) is not None
    owned_hook = _has_owned_hooks(text)
    if custom_legacy:
        if owned_hook and not hooks.precommit_runs_commit_message_check(root):
            plan.errors.append(
                "cannot safely converge a customized legacy `sarj-standards` hook beside a "
                "noncanonical managed hook; keep exactly one canonical hook owner"
            )
        elif hooks.precommit_runs_commit_message_check(root):
            plan.skips.append((path, "preserving custom legacy checks and managed commit messages"))
        else:
            missing = _precommit_commit_message_block(
                runner_prefix,
                item_indent=_precommit_item_indent(text),
            )
            plan.writes.append((path, hooks.insert_precommit_repository(text, missing)))
            plan.notes.append("preserved custom legacy checks and added managed commit messages")
    elif owned_hook:
        canonical = _canonicalize_owned_hooks(text, runner_prefix)
        canonical = _match_newline_style(text, canonical)
        if canonical == text:
            plan.skips.append((path, "already runs the canonical sarj-standards hook"))
        else:
            hooks.validate_precommit_configuration(canonical)
            plan.writes.append((path, canonical))
    elif re.search(r"(?m)^repos:\s*(?:\[\s*\]\s*)?(?:#.*)?$", text):
        missing = _precommit_check_block(runner_prefix, item_indent=_precommit_item_indent(text))
        plan.writes.append((path, hooks.insert_precommit_repository(text, missing)))
    else:
        plan.errors.append(f"cannot safely merge hooks into {path}; add this block under `repos:`:\n{block}")
    return


def _plan_precommit_commit_message(root: Path, plan: Plan, *, force: bool) -> None:
    runner_prefix = shlex.join(launcher.argv(version=manifest.adopted_version()))
    existing = [root / name for name in _PRECOMMIT_CONFIG_NAMES if (root / name).is_file()]
    if len(existing) > 1:
        plan.errors.append(
            "multiple pre-commit configurations are active: "
            + ", ".join(path.name for path in existing)
            + "; keep one before running setup"
        )
        return
    path = existing[0] if existing else root / _PRECOMMIT_CONFIG_NAMES[0]
    if path.is_file():
        try:
            text = hooks.validate_precommit_configuration(path.read_bytes().decode("utf-8"))
        except (OSError, UnicodeError, ValueError) as exc:
            plan.errors.append(f"cannot safely read {path}: {exc}")
            return
        if hooks.precommit_runs_commit_message_check(root, runner_prefix=runner_prefix):
            plan.skips.append((path, "already runs the canonical commit-message hook"))
            return
        if any(hook.get("id") == "repo-standards-commit-message" for hook in _all_local_hook_mappings(text)):
            plan.errors.append(
                "cannot safely replace a noncanonical repo-standards-commit-message hook; "
                "remove or rename it before retrying"
            )
            return
        block = _precommit_commit_message_block(
            runner_prefix,
            item_indent=_precommit_item_indent(text),
        )
        try:
            updated = hooks.insert_precommit_repository(text, block)
        except ValueError as exc:
            plan.errors.append(f"cannot safely merge commit-message hooks into {path}: {exc}")
            return
        plan.writes.append((path, updated))
        return
    block = _precommit_commit_message_block(runner_prefix)
    _record(plan, path, f"repos:\n{block}", force=force, reason="exists")


def _plan_retire_precommit_staged_check(root: Path, plan: Plan) -> None:
    existing = [root / name for name in _PRECOMMIT_CONFIG_NAMES if (root / name).is_file()]
    if len(existing) > 1:
        plan.errors.append(
            "multiple pre-commit configurations are active: "
            + ", ".join(path.name for path in existing)
            + "; keep one before switching hook managers"
        )
        return
    if not existing:
        return
    path = existing[0]
    text = path.read_text(encoding="utf-8")
    if not _has_owned_hooks(text):
        return
    try:
        updated = _remove_owned_precommit_hooks(text)
    except ValueError as exc:
        plan.errors.append(f"cannot safely retire the Standards pre-commit hook in {path}: {exc}")
        return
    plan.writes.append((path, updated))
    plan.notes.append("removed the generated Standards pre-commit hook because Lefthook is authoritative")


def _migrate_official_remote_hook(text: str, runner_prefix: str) -> _HookMigration:
    official = tuple(
        block for block in hooks.precommit_repo_blocks(text) if hooks.is_official_standards_repo(block.repository)
    )
    if not official:
        return _NoOfficialHook()
    for block in official:
        if (error := _official_hook_error(block)) is not None:
            return _RejectedHookMigration(error)
    first = official[0].start
    removed = text
    for block in reversed(official):
        removed = removed[: block.start] + removed[block.end :]
    item_indents = {block.indent for block in official}
    if len(item_indents) != 1:
        return _RejectedHookMigration("official Standards repository blocks use inconsistent indentation")
    insertion = _precommit_check_block(runner_prefix, item_indent=item_indents.pop())
    migrated = removed[:first] + insertion + removed[first:]
    return _MigratedHook(_canonicalize_owned_hooks(migrated, runner_prefix))


def _official_hook_error(block: hooks.PrecommitRepoBlock) -> str | None:
    try:
        parsed: object = parse_yaml(f"repos:\n{block.text}")
    except yaml.YAMLError as exc:
        return f"official Standards hook contains invalid YAML: {exc}"
    repos = manifest.list_field(manifest.as_table(parsed), "repos")
    if len(repos) != 1:
        return "official Standards repository block is not a single YAML list item"
    repository = manifest.as_table(repos[0])
    hook_values = manifest.list_field(repository, "hooks")
    if not hook_values:
        return "official Standards repository block has no hooks"
    for hook_value in hook_values:
        hook = manifest.as_table(hook_value)
        hook_id = hook.get("id")
        custom_keys = sorted(set(hook) - {"id"})
        is_owned = isinstance(hook_id, str) and (
            hook_id in {"repo-standards-check", "sarj-standards"} or hook_id.startswith("sarj-")
        )
        if not is_owned or custom_keys:
            detail = (
                f"hook {hook_id!r} has custom keys {custom_keys}"
                if custom_keys
                else f"hook {hook_id!r} is not owned by Standards"
            )
            return f"{detail}; preserve its scope manually before replacing the remote block"
    return None


def _precommit_item_indent(text: str) -> int:
    blocks = hooks.precommit_repo_blocks(text)
    return blocks[0].indent if blocks else 2


def _canonicalize_owned_hooks(text: str, runner_prefix: str) -> str:
    local_blocks = tuple(
        block
        for block in hooks.precommit_repo_blocks(text)
        if block.repository == "local" and _has_owned_hook_in_block(block.text)
    )
    if not local_blocks:
        return text
    for block in local_blocks:
        custom_keys = _owned_hook_custom_keys(block.text)
        if custom_keys:
            names = ", ".join(sorted(custom_keys))
            msg = (
                f"cannot replace a customized local Sarj hook ({names}); remove those keys or migrate their scope "
                "to the canonical umbrella hook explicitly"
            )
            raise ValueError(msg)
    keeper = local_blocks[0]
    canonical = text
    for block in reversed(local_blocks):
        replacement = _canonicalize_local_hook_block(
            block.text,
            runner_prefix,
            item_indent=block.indent,
            insert_canonical=block.start == keeper.start,
        )
        canonical = canonical[: block.start] + replacement + canonical[block.end :]
    return canonical


def _remove_owned_precommit_hooks(text: str) -> str:
    local_blocks = tuple(
        block
        for block in hooks.precommit_repo_blocks(text)
        if block.repository == "local" and _has_owned_hook_in_block(block.text)
    )
    updated = text
    for block in reversed(local_blocks):
        custom_keys = _owned_hook_custom_keys(block.text)
        if custom_keys:
            names = ", ".join(sorted(custom_keys))
            msg = f"customized local Sarj hook has consumer-owned keys: {names}"
            raise ValueError(msg)
        replacement = _canonicalize_local_hook_block(
            block.text,
            "",
            item_indent=block.indent,
            insert_canonical=False,
        )
        try:
            parsed: object = parse_yaml(f"repos:\n{replacement}")
        except yaml.YAMLError as exc:  # sarj-noqa: SARJ585 -- Generated-hook validation must abort the setup transaction through ValueError.
            msg = "generated local hook block is not valid YAML"
            raise ValueError(msg) from exc
        repositories = manifest.list_field(manifest.as_table(parsed), "repos")
        repository = manifest.as_table(repositories[0]) if repositories else {}
        if not manifest.list_field(repository, "hooks"):
            replacement = ""
        updated = updated[: block.start] + replacement + updated[block.end :]
    return updated


def _has_owned_hooks(text: str) -> bool:
    return any(
        _has_owned_hook_in_block(block.text)
        for block in hooks.precommit_repo_blocks(text)
        if block.repository == "local"
    )


def _has_owned_hook_in_block(text: str) -> bool:
    return bool(_owned_hook_mappings(text))


def _owned_hook_custom_keys(text: str) -> frozenset[str]:
    return frozenset(key for hook in _owned_hook_mappings(text) for key in hook if key in _CUSTOM_HOOK_SCOPE_KEYS)


def _owned_hook_mappings(
    text: str,
) -> tuple[dict[str, object], ...]:  # sarj-noqa: SARJ528 -- Preserve raw YAML hooks.
    try:
        parsed: object = parse_yaml(f"repos:\n{text}")
    except (
        yaml.YAMLError
    ) as exc:  # sarj-noqa: SARJ585 -- Hook inspection uses the setup transaction's ValueError abort contract.
        msg = "cannot safely inspect local pre-commit hooks: repository block is invalid YAML"
        raise ValueError(msg) from exc
    repositories = manifest.list_field(manifest.as_table(parsed), "repos")
    repository = manifest.as_table(repositories[0]) if len(repositories) == 1 else {}
    owned = {"repo-standards-commit-message", "sarj-standards-check", "sarj-standards-drift"}
    return tuple(
        hook
        for raw_hook in manifest.list_field(repository, "hooks")
        if (hook := manifest.as_table(raw_hook)).get("id") in owned
    )


def _all_local_hook_mappings(
    text: str,
) -> tuple[dict[str, object], ...]:  # sarj-noqa: SARJ528 -- Retain native YAML fields.
    found: list[dict[str, object]] = []
    for block in hooks.precommit_repo_blocks(text):
        if block.repository != "local":
            continue
        try:
            parsed: object = parse_yaml(f"repos:\n{block.text}")
        except yaml.YAMLError:
            continue
        repositories = manifest.list_field(manifest.as_table(parsed), "repos")
        repository = manifest.as_table(repositories[0]) if len(repositories) == 1 else {}
        found.extend(
            hook for raw_hook in manifest.list_field(repository, "hooks") if (hook := manifest.as_table(raw_hook))
        )
    return tuple(found)


def _canonicalize_local_hook_block(
    text: str,
    runner_prefix: str,
    *,
    item_indent: int,
    insert_canonical: bool,
) -> str:
    lines = text.splitlines(keepends=True)
    spans = _owned_hook_spans(text)
    if not spans:
        return text
    first = spans[0][0]
    removed = {index for start, end in spans for index in range(start, end)}
    output: list[str] = []
    for index, line in enumerate(lines):
        if insert_canonical and index == first:
            output.append(_precommit_hook(runner_prefix, hook_indent=item_indent + 4))
        if index not in removed:
            output.append(line)
    return "".join(output)


def _owned_hook_spans(text: str) -> tuple[tuple[int, int], ...]:
    lines = text.splitlines(keepends=True)
    semantic_ids = tuple(str(hook["id"]) for hook in _owned_hook_mappings(text))
    semantic_id_set = frozenset(semantic_ids)
    textual: list[tuple[str, int, int]] = []
    for index, line in enumerate(lines):
        match = re.match(
            r"^(?P<indent>\s*)-\s+id:\s+['\"]?(?P<id>[^\s'\"#]+)['\"]?\s*(?:#.*)?$",
            line.rstrip("\r\n"),
        )
        if match is None or match["id"] not in semantic_id_set:
            continue
        textual.append(
            (
                match["id"],
                index,
                hooks.yaml_list_item_end(lines, index, len(match["indent"])),
            )
        )
    if tuple(item[0] for item in textual) != semantic_ids:
        msg = "cannot safely locate managed hook mappings in pre-commit YAML"
        raise ValueError(msg)
    return tuple((start, end) for _hook_id, start, end in textual)


def precommit_block() -> str:
    return _precommit_check_block(launcher.repository_command())


def _match_newline_style(source: str, generated: str) -> str:
    if "\r\n" in source and "\n" not in source.replace("\r\n", ""):
        return generated.replace("\r\n", "\n").replace("\n", "\r\n")
    return generated


def _precommit_check_block(runner_prefix: str, *, item_indent: int = 2) -> str:
    repo_indent = " " * item_indent
    return (
        f"{repo_indent}- repo: local\n"
        f"{repo_indent}  hooks:\n"
        f"{_precommit_hook(runner_prefix, hook_indent=item_indent + 4)}"
    )


def _precommit_hook(runner_prefix: str, *, hook_indent: int) -> str:
    item = " " * hook_indent
    field = " " * (hook_indent + 2)
    return (
        f"{item}- id: sarj-standards-check\n"
        f"{field}name: sarj standards -- staged checks\n"
        f"{field}entry: {runner_prefix} check --staged --fix --trust-repository-code\n"
        f"{field}language: system\n"
        f"{field}always_run: true\n"
        f"{field}pass_filenames: false\n"
        f"{field}require_serial: true\n"
        f"{field}verbose: true\n"
        f"{field}stages: [pre-commit]\n"
        f"{_precommit_commit_message_hook(runner_prefix, hook_indent=hook_indent)}"
    )


def _precommit_commit_message_block(runner_prefix: str, *, item_indent: int = 2) -> str:
    repo_indent = " " * item_indent
    return (
        f"{repo_indent}- repo: local\n"
        f"{repo_indent}  hooks:\n"
        f"{_precommit_commit_message_hook(runner_prefix, hook_indent=item_indent + 4)}"
    )


def _precommit_commit_message_hook(runner_prefix: str, *, hook_indent: int) -> str:
    item = " " * hook_indent
    field = " " * (hook_indent + 2)
    return (
        f"{item}- id: repo-standards-commit-message\n"
        f"{field}name: repo standards -- managed commit message\n"
        f"{field}entry: {runner_prefix} commit-message\n"
        f"{field}language: system\n"
        f"{field}always_run: true\n"
        f"{field}pass_filenames: true\n"
        f"{field}require_serial: true\n"
        f"{field}verbose: true\n"
        f"{field}stages: [commit-msg]\n"
    )


def _record(plan: Plan, path: Path, contents: str, *, force: bool, reason: str) -> None:
    if path.exists() and not force:
        plan.skips.append((path, reason))
        return
    plan.writes.append((path, contents))


def apply(
    plan: Plan,
    *,
    preconditions: Mapping[Path, bytes | None] | None = None,
    file_transaction: FileTransaction | None = None,
) -> None:
    from . import transaction  # ruff: ignore[import-outside-top-level] -- avoid a scaffold/transaction import cycle

    if plan.root is None:
        msg = "scaffold plan has no repository root"
        raise OSError(msg)
    transaction.validate_targets(
        plan.root,
        tuple(path for path, _contents in (*plan.writes, *plan.edits)) + tuple(plan.deletes),
    )
    for path, contents in plan.writes:
        if preconditions is not None and path in preconditions:
            transaction.assert_expected(plan.root, path, preconditions[path])
        if file_transaction is None:
            transaction.atomic_write_text(plan.root, path, contents)
        else:
            file_transaction.write_text(path, contents)
    _apply_edits(plan.root, plan.edits, preconditions=preconditions, file_transaction=file_transaction)
    for path in plan.deletes:
        if preconditions is not None and path in preconditions:
            transaction.assert_expected(plan.root, path, preconditions[path])
        if file_transaction is None:
            transaction.remove_file(plan.root, path)
        else:
            file_transaction.remove_file(path)


def _apply_edits(
    root: Path,
    edits: Sequence[tuple[Path, str]],
    *,
    preconditions: Mapping[Path, bytes | None] | None,
    file_transaction: FileTransaction | None,
) -> None:
    from . import transaction  # ruff: ignore[import-outside-top-level] -- avoid a scaffold/transaction import cycle

    for path, addition in edits:
        if preconditions is not None and path in preconditions:
            transaction.assert_expected(root, path, preconditions[path])
        current = path.read_text(encoding="utf-8")
        if file_transaction is None:
            transaction.atomic_write_text(root, path, current + addition)
        else:
            file_transaction.write_text(path, current + addition)


def ci_snippet() -> str:
    lines = [
        "      - name: sarj standards",
        f"        run: {launcher.repository_command()} check --trust-repository-code",
    ]
    return "\n".join(lines) + "\n"


def github_ci_workflow(root: Path, *, ecosystems: Ecosystems | None = None) -> str:
    root = root.resolve()
    adopted = manifest.load_for_setup(root)
    python_dest = "." if adopted is None else adopted.python_dest
    if ecosystems is None:
        ecosystems = _workflow_ecosystems(root, adopted)
    install_root = ecosystems.typescript_install_root or ecosystems.typescript_root
    runner = launcher.repository_command()
    runs_on = "macos-15" if ecosystems.swift else _configured_runner(adopted)
    lines = [
        "# Managed by code-standards; regenerate with `code-standards show ci --output .github/workflows/standards.yml`.",
        "name: Standards",
        "",
        "on:",
        "  pull_request:",
        "  merge_group:",
        "  push:",
        "    branches: [main]",
        "",
        "permissions:",
        "  contents: read",
        "",
        "concurrency:",
        "  group: standards-${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}",
        "  cancel-in-progress: true",
        "",
        "jobs:",
        "  standards:",
        f"    runs-on: {runs_on}",
        f"    timeout-minutes: {60 if ecosystems.mobile else 15}",
        "    steps:",
    ]
    if _harden_runner_supported(runs_on):
        lines.extend(
            (
                "      - name: Harden the runner",
                "        uses: step-security/harden-runner@2729a7c62761011636927c1fdd6ae297c79cf96c # v2.24.1",
                "        with:",
                "          egress-policy: audit",
            )
        )
    lines.extend(
        (
            "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1",
            "        with:",
            "          fetch-depth: 0",
            "          persist-credentials: false",
        )
    )
    if ecosystems.kotlin:
        lines.extend(
            (
                "      - uses: actions/setup-java@d1374f8ac74474200d16ef8ecee22c7ae7a51880 # v6.3.0",
                "        with:",
                "          distribution: temurin",
                "          java-version: '21'",
            )
        )
    lines.extend(
        (
            "      - uses: astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2",
            "        with:",
            _setup_uv_version(root, ecosystems.python_root),
            "          enable-cache: true",
            "          cache-dependency-glob: |",
            "            .sarj-standards.toml",
            "            **/uv.lock",
        )
    )
    if ecosystems.typescript:
        _append_javascript_ci(
            lines,
            root,
            ecosystems,
            install_root,
            configured_runner=not ecosystems.swift
            and adopted is not None
            and adopted.ci_runner not in {None, "ubuntu-latest"},
        )
    if ecosystems.python:
        python_install = python_ci_install_argv(root, python_dest)
        if python_install:
            lines.extend(("      - name: Install Python dependencies", f"        run: {shlex.join(python_install)}"))
    lines.extend(
        (
            "      - name: Install the pinned native tool bootstrap",
            "        env:",
            f"          UV_PYTHON_DOWNLOADS_JSON_URL: {launcher.PYTHON_DOWNLOADS}",
            (
                f"        run: uv run --no-config --no-project --python {launcher.TOOL_PYTHON} "
                f"--with code-standards=={manifest.adopted_version()} "
                "python -m sarj_standards.libs.adoption.native_bootstrap"
            ),
            "      - name: Install and attest applicable native tools",
            "        env:",
            "          GITHUB_TOKEN: ${{ github.server_url == 'https://github.com' && github.token || '' }}",
            f"        run: {runner} setup --tools-only",
        )
    )
    _append_security_ci(lines, ecosystems)
    for index, command in enumerate(() if adopted is None else adopted.ci_bootstrap, start=1):
        label = "Bootstrap analysis inputs" if index == 1 else f"Bootstrap analysis inputs ({index})"
        lines.extend((f"      - name: {label}", "        run: |", f"          {command}"))
    lines.extend(_RESULT_CACHE_RESTORE)
    lines.extend(
        (
            "      - name: Find the target commit of the pull request merge",
            "        id: merge",
            "        if: github.event_name == 'pull_request'",
            "        shell: bash",
            '        run: git show --no-patch --format=base=%H HEAD^1 >>"$GITHUB_OUTPUT"',
            "      - name: Run standards",
            "        shell: bash",
            "        env:",
            "          SARJ_STANDARDS_BASE: >-",
            "            ${{ !(github.event_name == 'push' && github.event.created &&",
            "            github.event.before == '0000000000000000000000000000000000000000') &&",
            "            (steps.merge.outputs.base || github.event.merge_group.base_sha ||",
            "            github.event.before) || '' }}",
            *_RESULT_CACHE_ENVIRONMENT,
            f"        run: {runner} check --trust-repository-code --format github",
        )
    )
    lines.extend(_RESULT_CACHE_SAVE)
    return "\n".join(lines) + "\n"


_RESULT_CACHE_PATH: Final = "${{ runner.temp }}/standards-results"
_RESULT_CACHE_PREFIX: Final = (
    "standards-results-v1-${{ runner.os }}-${{ runner.arch }}-${{ hashFiles('.sarj-standards.toml') }}-"
)
_DEFAULT_BRANCH_PUSH: Final = (
    "github.event_name == 'push' && github.ref == format('refs/heads/{0}', github.event.repository.default_branch)"
)
_RESULT_CACHE_RESTORE: Final = (
    "      - name: Restore Standards results",
    "        id: standards-results",
    "        if: vars.STANDARDS_RESULT_CACHE != 'off'",
    "        continue-on-error: true",
    "        uses: actions/cache/restore@55cc8345863c7cc4c66a329aec7e433d2d1c52a9 # v6.1.0",
    "        with:",
    f"          path: {_RESULT_CACHE_PATH}",
    f"          key: {_RESULT_CACHE_PREFIX}${{{{ github.sha }}}}",
    f"          restore-keys: {_RESULT_CACHE_PREFIX}",
)
_RESULT_CACHE_ENVIRONMENT: Final = (
    "          SARJ_STANDARDS_RESULT_CACHE: >-",
    "            ${{ vars.STANDARDS_RESULT_CACHE != 'off' && format('{0}/standards-results', runner.temp) || 'off' }}",
    "          SARJ_STANDARDS_RESULT_CACHE_WRITE: >-",
    f"            ${{{{ {_DEFAULT_BRANCH_PUSH} && '1' || '' }}}}",
)
_RESULT_CACHE_SAVE: Final = (
    "      - name: Save trusted Standards results",
    f"        if: vars.STANDARDS_RESULT_CACHE != 'off' && {_DEFAULT_BRANCH_PUSH}",
    "        continue-on-error: true",
    "        uses: actions/cache/save@55cc8345863c7cc4c66a329aec7e433d2d1c52a9 # v6.1.0",
    "        with:",
    f"          path: {_RESULT_CACHE_PATH}",
    "          key: ${{ steps.standards-results.outputs.cache-primary-key }}",
)


def _workflow_ecosystems(root: Path, adopted: manifest.Manifest | None) -> Ecosystems:
    python_override = (
        None
        if adopted is None or not any(name in adopted.configs for name in manifest.PYTHON_CONFIGS)
        else adopted.python_dest
    )
    typescript_override = (
        None
        if adopted is None or not any(name in adopted.configs for name in manifest.TYPESCRIPT_CONFIGS)
        else adopted.typescript_dest
    )
    swift_override = (
        None
        if adopted is None or not any(name in adopted.configs for name in manifest.SWIFT_CONFIGS)
        else adopted.swift_dest
    )
    kotlin_override = (
        None
        if adopted is None or not any(name in adopted.configs for name in manifest.KOTLIN_CONFIGS)
        else adopted.kotlin_dest
    )
    detected = detect(
        root,
        python_dest=python_override,
        typescript_dest=typescript_override,
        swift_dest=swift_override,
        kotlin_dest=kotlin_override,
    )
    return detected if adopted is None else configured_ecosystems(detected, adopted.enabled_capabilities)


def _append_security_ci(lines: list[str], ecosystems: Ecosystems) -> None:
    for name in security_tools.TOOLS:
        enabled = ecosystems.actions if name == "zizmor" else ecosystems.infrastructure
        if enabled:
            argv = (*security_tools.command(name, offline=False), "--version")
            lines.extend((f"      - name: Prepare pinned {name}", f"        run: {shlex.join(argv)}"))


_JS_CACHE_LOCKFILES: Final[Mapping[PackageManager, str | None]] = MappingProxyType(
    {
        PackageManager.NPM: "package-lock.json",
        PackageManager.YARN: "yarn.lock",
        PackageManager.PNPM: "pnpm-lock.yaml",
        PackageManager.BUN: None,
    }
)


def _append_javascript_ci(
    lines: list[str], root: Path, ecosystems: Ecosystems, install_root: Path | None, *, configured_runner: bool
) -> None:
    lockfile_rel = _ci_javascript_lockfile(root, ecosystems.client, install_root)
    if ecosystems.client is PackageManager.BUN:
        lines.append("      - uses: oven-sh/setup-bun@0c5077e51419868618aeaa5fe8019c62421857d6 # v2.2.0")
    if ecosystems.client is not PackageManager.BUN or configured_runner:
        lines.extend(
            (
                "      - uses: actions/setup-node@8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce # v7.2.0",
                "        with:",
                "          node-version: 24",
            )
        )
        if configured_runner:
            lines.append("          check-latest: true")
        if ecosystems.client is PackageManager.NPM and lockfile_rel is not None:
            lines.append("          cache: npm")
            if install_root is not None and install_root != root:
                lines.append(f"          cache-dependency-path: {json.dumps(lockfile_rel)}")
    if (
        ecosystems.client is PackageManager.NPM
        and install_root is not None
        and (npm_version := packagemanager.declared_version(install_root, PackageManager.NPM)) is not None
    ):
        lines.extend(
            (
                "      - name: Activate declared npm version",
                f"        run: npm install --global npm@{npm_version} --ignore-scripts",
            )
        )
    javascript_command = _ci_javascript_install(ecosystems.client, ecosystems.yarn)
    if ecosystems.client in {PackageManager.PNPM, PackageManager.YARN}:
        lines.extend(("      - name: Activate Corepack", "        run: corepack enable"))
        if lockfile_rel is not None:
            _append_corepack_cache(lines, root, ecosystems, install_root, lockfile_rel)
    lines.extend(("      - name: Install JavaScript dependencies", f"        run: {javascript_command}"))
    if install_root is not None and install_root != root:
        relative_install_root = install_root.relative_to(root).as_posix()
        lines.append(f"        working-directory: {json.dumps(relative_install_root)}")


def _ci_javascript_lockfile(root: Path, client: PackageManager, install_root: Path | None) -> str | None:
    if install_root is None or (lockfile := _JS_CACHE_LOCKFILES[client]) is None:
        return None
    return (install_root / lockfile).relative_to(root).as_posix()


def _append_corepack_cache(
    lines: list[str],
    root: Path,
    ecosystems: Ecosystems,
    install_root: Path | None,
    lockfile_rel: str,
) -> None:
    match ecosystems.client:
        case PackageManager.YARN:
            probe_cmd = "yarn config get cacheFolder" if ecosystems.yarn is YarnVariant.BERRY else "yarn cache dir"
            label = "Yarn cache"
        case PackageManager.PNPM:
            probe_cmd = "pnpm store path --silent"
            label = "pnpm store"
        case PackageManager.NPM | PackageManager.BUN:
            return
    lines.extend(
        (
            f"      - name: Locate {label}",
            "        id: js-cache",
            "        shell: bash",
            "        run: |",
            f'          cache_path="$({probe_cmd})"',
            "          cache_path=\"${cache_path##*$'\\n'}\"",
            "          printf 'path=%s\\n' \"${cache_path%$'\\r'}\" >>\"$GITHUB_OUTPUT\"",
        )
    )
    if install_root is not None and install_root != root:
        lines.append(f"        working-directory: {json.dumps(install_root.relative_to(root).as_posix())}")
    escaped_lockfile = lockfile_rel.replace("'", "''")
    prefix = f"standards-{ecosystems.client.value}-${{{{ runner.os }}}}-${{{{ runner.arch }}}}-"
    key = f"{prefix}${{{{ hashFiles('{escaped_lockfile}') }}}}"
    lines.extend(
        (
            f"      - name: Cache {label}",
            "        uses: actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9 # v6.1.0",
            "        with:",
            "          path: ${{ steps.js-cache.outputs.path }}",
            f"          key: {json.dumps(key)}",
            f"          restore-keys: {prefix}",
        )
    )


def _setup_uv_version(root: Path, python_root: Path | None) -> str:
    source = uvtool.version_file(python_root)
    if source is None:
        return "          version: '0.14.0'"
    return f"          version-file: {json.dumps(source.relative_to(root).as_posix())}"


def python_ci_install_argv(root: Path, python_dest: str) -> tuple[str, ...]:
    python_root = root / python_dest
    if not (python_root / "uv.lock").is_file():
        return ()
    project = () if python_dest == "." else ("--project", python_dest)
    workspace = ("--all-packages",) if _is_uv_workspace(python_root) else ()
    return ("uv", "sync", "--locked", *project, *workspace)


def _is_uv_workspace(project: Path) -> bool:
    pyproject = project / "pyproject.toml"
    try:
        parsed: object = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return False
    tool = manifest.table_field(manifest.as_table(parsed), "tool")
    uv = manifest.table_field(tool, "uv")
    return bool(manifest.table_field(uv, "workspace"))


def standards_check_workflows(root: Path) -> tuple[Path, ...]:
    directory = root / ".github" / "workflows"
    if not directory.is_dir():
        return ()
    source_checkout = (root / "packages" / "standards" / "src" / "sarj_standards").resolve() == Path(__file__).parents[
        2
    ]
    return tuple(
        path
        for path in sorted((*directory.glob("*.yml"), *directory.glob("*.yaml")))
        if _workflow_runs_standards_check(path, source_checkout=source_checkout)
    )


_YAML_FOLDED_OR_MULTILINE_RUN: Final = re.compile(
    r"""(?m)(?:^|[\s{,])['"]?run['"]?\s*:\s*(?:>[+-]?\d*(?:\s*(?:#.*)?)?$|['"]|(?:#.*)?$)"""
)
_YAML_ANCHOR: Final = re.compile(r"(?:^|[\s:,\[{])&[A-Za-z0-9_-]")
_CHECK_BOOLEAN_OPTIONS: Final = frozenset(
    {
        "--skip-eslint",
        "--skip-python-type-check",
        "--skip-typescript",
        "--trust-repository-code",
    }
)
_CHECK_VALUED_OPTIONS: Final = frozenset(
    {
        "--format",
        "--jobs",
        "--max-annotations-per-level",
        "--output",
    }
)
_CHECK_DISQUALIFYING_OPTIONS: Final = frozenset({"--fix", "--rule", "--staged", "--tools-only"})
_FALSE_CONDITION: Final = re.compile(r"(?:false|\$\{\{\s*false\s*\}\})", re.IGNORECASE)
_OPTIONAL_ROOT_SCOPE: Final = re.compile(
    r"\$\{(?P<name>[A-Za-z_][A-Za-z0-9_]*):(?:\+\$(?P=name)|\+\$\{(?P=name)\}|-\./?)\}"
)


class _WorkflowCommand(NamedTuple):
    command: str
    working_directory: str | None


@dataclass(frozen=True, slots=True)
class _SourceCheckInvocation:
    root_option: str | None
    arguments: tuple[str, ...]


def _workflow_runs_standards_check(path: Path, *, source_checkout: bool) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    if not _workflow_text_may_run_standards_check(text):
        return False
    try:
        parsed: object = parse_yaml(text)
    except yaml.YAMLError:
        return False
    return any(
        _run_value_executes_standards_check(
            entry.command,
            source_checkout=source_checkout,
            working_directory=entry.working_directory,
        )
        for entry in _workflow_run_commands(parsed)
    )


def _workflow_text_may_run_standards_check(text: str) -> bool:
    if ("code-standards" not in text and "sarj-standards" not in text) or ("check" not in text and "\\" not in text):
        return False
    if _YAML_FOLDED_OR_MULTILINE_RUN.search(text) is not None or _YAML_ANCHOR.search(text) is not None:
        return True
    lines = text.replace("\\\n", " ").splitlines()
    return any(
        _line_may_continue_standards_check(lines, index, line)
        for index, line in enumerate(lines)
        if "code-standards" in line or "sarj-standards" in line
    )


def _line_may_continue_standards_check(lines: Sequence[str], index: int, line: str) -> bool:
    if "check" in line or line.count('"') % 2 == 1 or line.count("'") % 2 == 1:
        return True
    if index + 1 >= len(lines):
        return False
    next_line = lines[index + 1]
    if not next_line.strip():
        return False
    return (len(next_line) - len(next_line.lstrip(" "))) > (len(line) - len(line.lstrip(" ")))


def _run_value_executes_standards_check(
    command: str,
    *,
    source_checkout: bool,
    working_directory: str | None,
) -> bool:
    if "code-standards" not in command and "sarj-standards" not in command:
        return False
    for line in command.replace("\\\n", " ").splitlines():
        if "code-standards" not in line and "sarj-standards" not in line:
            continue
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|")
        lexer.whitespace_split = True
        lexer.commenters = "#"
        try:
            tokens = tuple(lexer)
        except ValueError:
            continue
        if _tokens_execute_standards_check(
            tokens,
            source_checkout=source_checkout,
            working_directory=working_directory,
        ):
            return True
    return False


def _tokens_execute_standards_check(
    tokens: tuple[str, ...],
    *,
    source_checkout: bool,
    working_directory: str | None,
) -> bool:
    if not tokens or any(token in {";", "&&", "||", "|", "&"} for token in tokens):
        return False
    prefix = launcher.repository_argv()
    if tokens[: len(prefix)] == prefix:
        return _resolves_to_repository_root(working_directory, None) and _check_arguments_cover_repository(
            tokens[len(prefix) :]
        )
    if not source_checkout or (extracted := _source_checkout_check_invocation(tokens)) is None:
        return False
    return _resolves_to_repository_root(working_directory, extracted.root_option) and _check_arguments_cover_repository(
        extracted.arguments
    )


def _source_checkout_check_invocation(tokens: tuple[str, ...]) -> _SourceCheckInvocation | None:
    try:
        executable_index = next(
            index for index, token in enumerate(tokens) if Path(token).name in {"code-standards", "sarj-standards"}
        )
    except StopIteration:
        return None
    command_prefix = tokens[:executable_index]
    if command_prefix and not (
        Path(command_prefix[0]).name == "uv"
        and command_prefix[1:2] == ("run",)
        and _launcher_options_are_valid(
            command_prefix[2:],
            flags=frozenset({"--frozen", "--isolated", "--no-config", "--no-project", "--no-sync"}),
            valued=frozenset({"--directory", "--project", "--python", "--with"}),
        )
    ):
        return None
    arguments = tokens[executable_index + 1 :]
    root_option: str | None = None
    while arguments and (arguments[0] == "--root" or arguments[0].startswith("--root=")):
        if arguments[0] == "--root":
            if not arguments[1:]:
                return None
            root_option = arguments[1]
            arguments = arguments[2:]
        else:
            root_option = arguments[0].partition("=")[2]
            arguments = arguments[1:]
    return _SourceCheckInvocation(root_option=root_option, arguments=arguments)


def _resolves_to_repository_root(working_directory: str | None, root_option: str | None) -> bool:
    base = "." if working_directory is None else working_directory
    if not base or posixpath.isabs(base):
        return False
    if root_option is None:
        return posixpath.normpath(base) == "."
    if not root_option or posixpath.isabs(root_option):
        return False
    return posixpath.normpath(posixpath.join(base, root_option)) == "."


def _check_arguments_cover_repository(arguments: tuple[str, ...]) -> bool:
    if not arguments or arguments[0] != "check" or (paths := _parse_check_positional_paths(arguments[1:])) is None:
        return False
    if not paths:
        return True
    return len(paths) == 1 and (paths[0] in {".", "./"} or _OPTIONAL_ROOT_SCOPE.fullmatch(paths[0]) is not None)


def _parse_check_positional_paths(arguments: tuple[str, ...]) -> tuple[str, ...] | None:
    paths: list[str] = []
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--":
            paths.extend(arguments[index + 1 :])
            break
        option, has_value, _ = argument.partition("=")
        if option in _CHECK_DISQUALIFYING_OPTIONS:
            return None
        if argument in _CHECK_BOOLEAN_OPTIONS or (has_value and option in _CHECK_VALUED_OPTIONS):
            index += 1
            continue
        if argument in _CHECK_VALUED_OPTIONS:
            if index + 1 >= len(arguments):
                return None
            index += 2
            continue
        if argument.startswith("-"):
            return None
        paths.append(argument)
        index += 1
    return tuple(paths)


def _launcher_options_are_valid(
    tokens: tuple[str, ...],
    *,
    flags: frozenset[str],
    valued: frozenset[str],
) -> bool:
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in flags:
            index += 1
            continue
        if token in valued and index + 1 < len(tokens):
            index += 2
            continue
        if any(token.startswith(f"{option}=") for option in valued):
            index += 1
            continue
        return False
    return True


def managed_ci_runner(root: Path) -> str:
    return _configured_runner(manifest.load_for_setup(root))


@dataclass(frozen=True, slots=True)
class CommitPolicyWorkflow:
    workflow: str
    embedded: bool


def commit_policy_workflow_for_manifest(adopted: manifest.Manifest | None) -> CommitPolicyWorkflow:
    runner = _configured_runner(adopted)
    embedded = adopted is not None and adopted.ci_commit_policy == "embedded"
    workflow = commit_policy_merge_group_workflow(runner) if embedded else commit_policy_github_workflow(runner)
    return CommitPolicyWorkflow(workflow=workflow, embedded=embedded)


def commit_policy_is_embedded(root: Path) -> bool:
    adopted = manifest.load_for_setup(root)
    return adopted is not None and adopted.ci_commit_policy == "embedded"


def managed_commit_policy_workflow(root: Path) -> str:
    return commit_policy_workflow_for_manifest(manifest.load_for_setup(root)).workflow


def _configured_runner(adopted: manifest.Manifest | None) -> str:
    if adopted is None or adopted.ci_runner is None:
        return DEFAULT_CI_RUNNER
    return adopted.ci_runner


def _harden_runner_supported(runner: str) -> bool:
    return not runner.startswith("blacksmith-")


def commit_policy_github_workflow(runner: str = DEFAULT_CI_RUNNER) -> str:
    harden = (
        """\
      - name: Harden the runner
        uses: step-security/harden-runner@2729a7c62761011636927c1fdd6ae297c79cf96c # v2.24.1
        with:
          egress-policy: audit
"""
        if _harden_runner_supported(runner)
        else ""
    )
    job_runner = _commit_policy_runner(runner)
    checkout = _BLACKSMITH_CHECKOUT if _BLACKSMITH_UBUNTU_RUNNER.fullmatch(job_runner) else _ACTIONS_CHECKOUT
    return (
        """\
# Managed by code-standards commit policy; regenerate with `code-standards setup`.
name: Commit policy

on:
  pull_request:
    types: [opened, synchronize, reopened, edited]
  merge_group:
    types: [checks_requested]

permissions:
  contents: read

jobs:
  # GitHub can select the newest workflow run for a commit after a metadata edit, so every event needs
  # a real verifier result under the stable required name, even when the base and head are unchanged.
  commit-policy-v1:
    concurrency:
      group: commit-policy-${{ github.event.pull_request.number || github.ref }}
      cancel-in-progress: true
"""
        f"    runs-on: {job_runner}\n"
        """\
    timeout-minutes: 5
    steps:
"""
        f"{harden}"
        f"      - uses: {checkout}\n"
        """\
        with:
          ref: ${{ github.event.pull_request.merged && github.event.pull_request.head.sha || '' }}
          fetch-depth: 0
          persist-credentials: false
"""
        f"      - uses: sarj-ai/repo-standards/pull-request-commits@{manifest.REPO_STANDARDS_REVISION}"
        f" # v{manifest.REPO_STANDARDS_ACTION_VERSION}\n"
    )


def commit_policy_merge_group_workflow(runner: str = DEFAULT_CI_RUNNER) -> str:
    return (
        """\
# Managed by code-standards commit policy; regenerate with `code-standards setup`.
name: Commit policy

# With [ci] commit_policy = "embedded", an existing pull-request job runs
# sarj-ai/repo-standards/pull-request-commits with status-context: commit-policy-v1.
# A merge group commit has no earlier verdict and aggregates already-evaluated pull
# requests, so a skipped check satisfies the required context without a runner.
on:
  merge_group:
    types: [checks_requested]

permissions: {}

jobs:
  commit-policy-v1:
    if: false
"""
        f"    runs-on: {_commit_policy_runner(runner)}\n"
        """\
    steps:
      - run: "true"
"""
    )


def _commit_policy_runner(runner: str) -> str:
    match = _BLACKSMITH_X64_UBUNTU_RUNNER.fullmatch(runner)
    return f"blacksmith-2vcpu-ubuntu-{match['release']}-arm" if match else runner


def _migrate_legacy_workflow_gate(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    migrated, count = _LEGACY_WORKFLOW_VERIFY.subn(r"\g<command> check --trust-repository-code", text)
    return migrated if count else None


def _defaults_working_directory(container: Mapping[str, object]) -> str | None:
    return manifest.text_field(
        manifest.table_field(manifest.table_field(container, "defaults"), "run"),
        "working-directory",
    )


def _job_run_commands(
    job: Mapping[str, object],
    *,
    default_working_directory: str | None,
) -> tuple[_WorkflowCommand, ...]:
    if _is_nonblocking_continue_on_error(job.get("continue-on-error")) or _is_disabled_condition(job.get("if")):
        return ()
    job_wd = _defaults_working_directory(job)
    job_working_directory = job_wd if job_wd is not None else default_working_directory
    commands: list[_WorkflowCommand] = []
    for raw_step in _object_list(job.get("steps")):
        if not is_object_mapping(raw_step):
            continue
        step = manifest.as_table(raw_step)
        if _is_nonblocking_continue_on_error(step.get("continue-on-error")) or _is_disabled_condition(step.get("if")):
            continue
        run = step.get("run")
        if isinstance(run, str):
            step_wd = manifest.text_field(step, "working-directory")
            commands.append(_WorkflowCommand(run, step_wd if step_wd is not None else job_working_directory))
    return tuple(commands)


def _is_nonblocking_continue_on_error(value: object) -> bool:
    if value is None or value is False:
        return False
    return not (isinstance(value, str) and _FALSE_CONDITION.fullmatch(value.strip()) is not None)


def _is_disabled_condition(value: object) -> bool:
    if value is False:
        return True
    return isinstance(value, str) and _FALSE_CONDITION.fullmatch(value.strip()) is not None


def _workflow_run_commands(value: object) -> tuple[_WorkflowCommand, ...]:
    if not is_object_mapping(value):
        return ()
    workflow = manifest.as_table(value)
    jobs = workflow.get("jobs")
    if not is_object_mapping(jobs):
        return ()
    workflow_wd = _defaults_working_directory(workflow)
    return tuple(
        command
        for raw_job in manifest.as_table(jobs).values()
        if is_object_mapping(raw_job)
        for command in _job_run_commands(manifest.as_table(raw_job), default_working_directory=workflow_wd)
    )


def _object_list(value: object) -> list[object]:
    return value if is_object_list(value) else []


def _ci_javascript_install(client: PackageManager, yarn: YarnVariant) -> str:
    if client is PackageManager.YARN:
        return (
            "yarn install --immutable --mode=skip-build"
            if yarn is YarnVariant.BERRY
            else "yarn install --frozen-lockfile --ignore-scripts"
        )
    return {
        PackageManager.NPM: "npm ci --no-audit --no-fund --ignore-scripts",
        PackageManager.PNPM: "pnpm install --frozen-lockfile --ignore-scripts",
        PackageManager.BUN: "bun install --frozen-lockfile --ignore-scripts",
    }[client]
