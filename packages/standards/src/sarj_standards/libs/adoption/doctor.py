from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from fnmatch import fnmatch, translate as fnmatch_translate
from itertools import pairwise
import json
from operator import itemgetter
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- git enumerates authored files without executing repository code.
import tomllib
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError
from repo_standards.core.parser import load_manifest as load_repository_manifest
import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode


try:
    from yaml import CSafeLoader as _YamlSafeLoader
except ImportError:
    from yaml import SafeLoader as _YamlSafeLoader

from sarj_standards._meta import BASEDPYRIGHT_STRICT, CONFIGS_DIR, PYRIGHT_STRICT
from sarj_standards.libs.filesystem import is_link_like
from sarj_standards.libs.json_boundary import parse_json, parse_jsonc
from sarj_standards.libs.repository import hooks as repository_hooks, ledger
from sarj_standards.libs.typed_containers import is_object_mapping
from sarj_standards.libs.yaml_boundary import mapping_items, parse_yaml, sequence_items

from . import hooks, launcher, manifest, packagemanager, retired_suppressions, scaffold, tsconfigs
from .configs import (
    CONFIG_SKIP_DIRECTORIES,
    LEGACY_ESLINT_CONFIG_NAMES,
    OXFMT_ENTRYPOINT,
    OXLINT_CONFIG_NAMES,
    OXLINT_ENTRYPOINT,
    OXLINT_PRESET,
    PYTHON_COMPANION_CONFIGS,
    TYPESCRIPT_COMPANION_CONFIGS,
    oxlint_wiring_reaches_strict,
)


if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Iterator, Mapping, Sequence, Set as AbstractSet
    from typing import TypeGuard

    from pydantic import JsonValue


type _PyrightChain = dict[Path, dict[str, JsonValue]]


class _PackageScripts(BaseModel):
    scripts: dict[str, str] = Field(default_factory=dict)


class Level(StrEnum):
    OK = "ok"
    WARN = "warn"
    DRIFT = "drift"


@dataclass(frozen=True)
class Finding:
    level: Level
    where: str
    detail: str
    id: str = "doctor.unknown"
    remediation: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {
            "id": self.id,
            "level": self.level.value,
            "where": self.where,
            "detail": self.detail,
            "remediation": self.remediation,
        }


@dataclass(frozen=True)
class VersionPinUpdate:
    path: Path
    contents: str
    packages: tuple[str, ...]


class VersionPinRewrite(NamedTuple):
    contents: str
    packages: tuple[str, ...]


class AgeGateRewrite(NamedTuple):
    contents: str
    packages: frozenset[str]


class _PackagePluginPinRewrite(NamedTuple):
    contents: str
    changed: bool


_PIN = re.compile(
    r"(?<![A-Za-z0-9_.-])(?P<name>sarj-(?:python|sql|iac)-lint|sarj-standards-bootstrap|(?:code|sarj|repo)-standards)\s*"
    r"(?P<op>==|>=|~=)\s*"
    r"(?P<version>[0-9][0-9A-Za-z._+\-]*)"
)
_REPO_STANDARDS_ACTION = re.compile(
    r"(?P<action>sarj-ai/repo-standards(?:/(?:documentation|pull-request-commits|pull-request-review-policy))?)"
    r"@[A-Za-z0-9_./-]+"
)
_ACTION_VERSION_COMMENT = re.compile(r"([ \t]+)# v\d+\.\d+\.\d+([ \t]*)(?=\r?$)", re.MULTILINE)
_PREAPPROVED_PLUGIN = re.compile(
    r"(?m)^(?P<prefix>[ \t]*(?:npmPreapprovedPackages|minimumReleaseAgeExclude):[^\n]*\n"
    r'(?:[ \t]+-[^\n]*\n)*?[ \t]+-\s*["\']?@sarj/eslint-plugin@)'
    r'(?P<version>[0-9][0-9A-Za-z._+\-]*)(?P<suffix>["\']?\s*(?:#.*)?)$'
)
_AGE_GATE_YAML_HEADER = re.compile(
    r"^(?P<indent>[ \t]*)(?:npmPreapprovedPackages|minimumReleaseAgeExclude):[ \t]*(?:#.*)?$"
)
_AGE_GATE_YAML_ITEM = re.compile(
    r"^(?P<indent>[ \t]*)-[ \t]*(?P<quote>['\"]?)(?P<value>[^'\"#\s]+)(?P=quote)[ \t]*(?:#.*)?$"
)
_NPM_AGE_GATE_EXCLUDE = re.compile(
    r"(?m)^(?P<prefix>[ \t]*min-release-age-exclude[ \t]*=[ \t]*)(?P<value>[^\r\n#]*)(?P<suffix>[ \t]*(?:#.*)?)$"
)
_PACKAGE_DEPENDENCY_SECTION = re.compile(
    r'(?P<prefix>"(?:dependencies|devDependencies)"\s*:\s*\{)(?P<body>[^{}]*)(?P<suffix>\})',
    re.DOTALL,
)
_PACKAGE_PLUGIN_PIN = re.compile(
    r'(?P<prefix>"@sarj/eslint-plugin"\s*:\s*")'
    r"(?P<version>[0-9][0-9A-Za-z._+\-]*)"
    r'(?P<suffix>")'
)
_WARNINGS_FAIL = re.compile(r"(?:^|\s)(?:--max-warnings(?:=|\s+)0|--deny-warnings)(?:\s|$)")
_OXLINT_INVOCATION = re.compile(r"(?:^|[\s;&|(])(?:[^\s;&|]*/)?oxlint(?:\s|$)")
_TSC_INVOCATION = re.compile(r"(?:^|[\s;&|(])(?:[^\s;&|]*/)?tsc6?(?:\s|$)")
_TSC_TYPE_CHECK = re.compile(r"(?:^|\s)--noEmit(?:\s|$)")
_TSC_BUILD = re.compile(
    r"(?:^|\s)(?:-b|--build|--declaration|--emitDeclarationOnly|--outDir|--init|-v|--version)(?:\s|=|$)"
)
_NEXT_CONFIG_NAMES: Final = frozenset(f"next.config.{suffix}" for suffix in ("js", "mjs", "cjs", "ts", "mts"))
_PNPM_LOCKFILE_VERIFYING_MAJOR: Final = 11
_NEXT_IGNORES_TYPE_ERRORS = re.compile(r"\bignoreBuildErrors\s*:\s*true\b")

_UVX_STANDARDS = re.compile(r"\buvx(?P<args>[^\n]*?--from\s+(?:code|sarj)-standards(?:==[^\s]+)?)")
_PERSISTED_CREDENTIALS_OFF = re.compile(r"(?m)^(?P<indent>[ \t]*)persist-credentials:\s*false\s*$")

_REV = re.compile(r"""rev:\s*['"]?(?P<rev>[a-z-]+-v[0-9][0-9A-Za-z.\-]*|[0-9a-f]{7,40})['"]?""")

_COMMIT_POLICY_CONTEXT: Final = "commit-policy-v1"
_SARJ_PLUGIN: Final = "@sarj/eslint-plugin"

_LOCAL_SPECIFIERS: Final = ("file:", "link:", "workspace:", "portal:")
_PYRIGHT_CONFIG_NAMES: Final = frozenset(
    {
        ".basedpyright-strict.json",
        ".pyright-strict.json",
        "basedpyright.strict.json",
        "pyright.strict.json",
        "pyrightconfig.json",
        "pyrightconfig.jsonc",
        "pyproject.toml",
    }
)
_PYRIGHT_REPORT_DEPRECATED = re.compile(
    r"^\s*[\"']?reportDeprecated[\"']?\s*(?::|=)\s*(?P<value>[^,#/\n]+)", re.MULTILINE
)
_PYRIGHT_DIAGNOSTIC_LEVELS: Final = MappingProxyType({"none": 0, "hint": 1, "information": 2, "warning": 3, "error": 4})
_NON_PRODUCTION_PATH: Final = re.compile(
    r"(?:^|/)(?:__tests__|__mocks__|tests?|testing|specs?|e2e|fixtures?|scripts)(?:/|$)"
    r"|(?:^|/)(?:test_[^/]*|conftest\.py)$|[._-](?:test|spec)\b"
)
_TYPING_OXLINT_RULES: Final = frozenset(
    {
        "typescript/strict-boolean-expressions",
        "typescript/no-unsafe-argument",
        "typescript/no-unsafe-assignment",
        "typescript/no-unsafe-call",
        "typescript/no-unsafe-member-access",
        "typescript/no-unsafe-return",
        "typescript/no-unsafe-type-assertion",
        "typescript/no-unsafe-enum-comparison",
        "typescript/consistent-type-assertions",
        "typescript/no-explicit-any",
        "typescript/no-non-null-assertion",
        "@sarj/prefer-nominal-id-types",
        "@sarj/no-runtime-typeof",
    }
)
_OXLINT_RULE_OFF: Final = re.compile(
    r"""(?P<quote>["'])(?P<rule>(?:@typescript-eslint|typescript|@sarj)/[\w-]+)(?P=quote)\s*:\s*"""
    r"""(?:\[\s*)?(?:(?P<off>["'])off(?P=off)|0\b)"""
)
_JS_TOKEN: Final = re.compile(
    r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`|[{}\[\]]""", re.DOTALL
)
_JS_RULES_KEY: Final = re.compile(r"""(?:\brules|"rules"|'rules')\s*:\s*\{\Z""")
_JS_FILES_KEY: Final = re.compile(r"""(?:\bfiles|"files"|'files')\s*:\s*""")
_RUFF_TYPING_RULES: Final = MappingProxyType(
    {
        "ANN001": "unannotated-parameter",
        "ANN002": "unannotated-args",
        "ANN003": "unannotated-kwargs",
        "ANN201": "missing-return-annotation-for-public-function",
        "ANN202": "missing-return-annotation-for-private-function",
        "ANN204": "missing-return-annotation-for-special-method",
        "ANN205": "missing-return-annotation-for-static-method",
        "ANN206": "missing-return-annotation-for-class-method",
        "ANN401": "any-type",
        "TID251": "banned-api",
    }
)
_RUFF_SELECTOR: Final = re.compile(r"(?P<linter>[A-Z]+)(?P<code>[0-9]*)")
_RUFF_CONFIG_NAMES: Final = frozenset({".ruff.toml", "ruff.toml", "pyproject.toml"})
_STANDALONE_RUFF_CONFIG_NAMES: Final = (".ruff.toml", "ruff.toml")
_RUFF_REPLACEMENT_KEYS: Final = frozenset({"ignore", "per-file-ignores", "select"})
_RUFF_KEYS_RESOLVED_LOCALLY: Final = frozenset({"extend", "target-version"})
_CONFIG_TARGETS: Final = MappingProxyType(
    {
        "ruff": ("ruff.strict.toml", "ruff.application.toml", ".ruff-strict.toml", "python"),
        "pyright": ("pyright.strict.json", "pyright.strict.json", ".pyright-strict.json", "python"),
        "typescript": ("oxlint.strict.mts", "oxlint.strict.mts", "oxlint.strict.mts", "typescript"),
        "markdownlint": ("markdownlint.strict.yaml", "markdownlint.strict.yaml", ".markdownlint.yaml", "root"),
        "shellcheck": ("shellcheck.strict.rc", "shellcheck.strict.rc", ".shellcheckrc", "root"),
        "taplo": ("taplo.strict.toml", "taplo.strict.toml", ".taplo.toml", "root"),
        "yamllint": ("yamllint.strict.yaml", "yamllint.strict.yaml", ".yamllint.yaml", "root"),
        "zizmor": ("zizmor.strict.yml", "zizmor.strict.yml", "zizmor.yml", "root"),
        "checkov": ("checkov.strict.yml", "checkov.strict.yml", ".checkov.yml", "root"),
    }
)

_REFERENCE_SUFFIXES: Final = (
    ".bash",
    ".cjs",
    ".cts",
    ".hcl",
    ".js",
    ".json",
    ".jsx",
    ".mjs",
    ".mts",
    ".py",
    ".pyi",
    ".sh",
    ".toml",
    ".ts",
    ".tsx",
    ".tf",
    ".tfvars",
    ".yaml",
    ".yml",
)
_RULE_MAPPING_REFERENCE = re.compile(r"^\s*(?:-\s*)?(?:id|entry)\s*:\s*.*sarj", re.IGNORECASE)
_RULE_MAPPING_REFERENCE_MULTILINE = re.compile(r"(?im)^[ \t]*(?:-\s*)?(?:id|entry)\s*:[^\r\n]*sarj")
_SARJ_RULE_KEY_REFERENCE = re.compile(r"[\"']@sarj/[^\"']+[\"']\s*:")
_STANDARD_BASELINE_NAMES: Final = frozenset({".sarj-python-baseline.json", "suppression-baseline.json"})
_IGNORE_RETIRED_RULE_REFERENCES = "sarj-doctor-ignore-retired-rules"

_SKIP_DIRS: Final = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".playwright-mcp",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".uv-cache",
        ".venv",
        ".next",
        ".open-next",
        ".turbo",
        ".wrangler",
        ".yarn",
        "build",
        "coverage",
        "dist",
        "node_modules",
        "out",
        "target",
        "vendor",
    }
)
_SKILL_ARTIFACT_ROOTS: Final = frozenset({".agents", ".claude"})
_GIT_SAFE_ENV: Final = frozenset(
    {"HOME", "LANG", "LC_ALL", "LC_CTYPE", "PATH", "SYSTEMDRIVE", "SYSTEMROOT", "TMPDIR", "XDG_CONFIG_HOME"}
)
_GIT_DISCOVERY_TIMEOUT: Final = timedelta(seconds=5)
_MAX_PYRIGHT_CONFIGS: Final = 32


@dataclass(slots=True)
class _WalkContext:
    root: Path
    walked: tuple[Path, ...]
    authored: tuple[Path, ...]
    clean_retired_sources: set[Path]


_REUSED_WALK: ContextVar[_WalkContext | None] = ContextVar("sarj_doctor_reused_walk", default=None)


@contextmanager
def reuse_walk(root: Path) -> Generator[_WalkContext]:
    resolved = root.resolve()
    walked = _walk(resolved)
    exclusions = _doctor_exclusions(resolved)
    authored = walked if not exclusions else _filter_excluded_paths(resolved, walked, exclusions)
    context = _WalkContext(resolved, walked, authored, set())
    with _REUSED_WALK.set(context):
        yield context


def _git_environment() -> dict[str, str]:
    return {
        name: value
        for name, value in os.environ.items()  # ruff: ignore[banned-api] -- Git hook variables must not redirect child commands.
        if name in _GIT_SAFE_ENV
    }


@dataclass(frozen=True, slots=True)
class _ManifestState:
    adopted: manifest.Manifest | None
    error: Exception | None = None


def _load_manifest_state(root: Path) -> _ManifestState:
    try:
        return _ManifestState(manifest.load(root))
    except (OSError, TypeError, ValueError) as exc:
        return _ManifestState(None, exc)


def _adopted_manifest(root: Path, state: _ManifestState | None) -> manifest.Manifest | None:
    if state is not None:
        return state.adopted
    return _load_manifest_state(root).adopted


_EXTERNAL_TOOL_INVOCATIONS: Final[Mapping[str, re.Pattern[str]]] = MappingProxyType(
    {
        "markdownlint": re.compile(
            r"(?<!\.)\bmarkdownlint(?:-cli2?(?:-action)?|-action|-pre-commit)?(?![-.A-Za-z0-9_])"
        ),
        "taplo": re.compile(r"(?<!\.)\btaplo(?:-cli|-action|-pre-commit)?(?![-.A-Za-z0-9_])"),
        "yamllint": re.compile(r"(?<!\.)\byamllint(?:-action|-pre-commit)?(?![-.A-Za-z0-9_])"),
    }
)
_AUTOMATION_ROOT_FILES: Final = (
    ".pre-commit-config.yaml",
    ".pre-commit-config.yml",
    "lefthook.yml",
    ".lefthook.yml",
    "lefthook.yaml",
    ".lefthook.yaml",
    "Makefile",
    "GNUmakefile",
    "Justfile",
    "justfile",
    "package.json",
)
_AUTOMATION_SCRIPT_DIRS: Final = (".github/actions", "scripts", "bin")
_MAX_AUTOMATION_SCAN_BYTES: Final = 512 * 1024
_INLINE_HASH_COMMENT: Final = re.compile(r"\s+#.*$")


def diagnose(root: Path) -> list[Finding]:
    installed = manifest.installed_versions()
    installed[_SARJ_PLUGIN] = manifest.typescript_peers()[_SARJ_PLUGIN]
    state = _load_manifest_state(root)
    reused = _REUSED_WALK.get()
    clean_retired_sources = (
        reused.clean_retired_sources if reused is not None and reused.root == root.resolve() else None
    )
    resolved_files = authored_files(root)
    findings = [*_check_manifest(root, state=state)]
    if manifest.manifest_path(root).is_file():
        findings.extend(_check_commit_policy_manifest(root))
    findings.extend(_check_repository_launcher(root, state=state))
    findings.extend(_check_hook_manager(root, state=state))
    findings.extend(_check_pin_files(root, resolved_files, installed))
    findings.extend(_check_legacy_in_project_launcher(root, state=state))
    if not _has_adopted_typescript(root, state=state):
        findings.extend(_check_plugin(root, resolved_files))
    findings.extend(check_retired_rules(root, resolved_files, state=state, clean_sources=clean_retired_sources))
    findings.extend(check_ruff_policy_authority(root, resolved_files))
    findings.extend(_check_adoption_wiring(root, resolved_files, state=state))
    findings.extend(_check_external_only_presets(root, state=state))
    findings.extend(_check_shellcheck(root, resolved_files, state=state))
    from . import devops  # ruff: ignore[import-outside-top-level] -- native analysis dependencies initialize after adoption contracts.

    with devops.reuse_manifest(root, state.adopted if state.error is None else None):
        findings.extend(devops.health_findings(root, resolved_files))
    findings.extend(_check_ci_gate(root, state=state))
    findings.extend(_check_commit_policy_ci(root, state=state))
    unique = dict.fromkeys(findings)
    return sorted(unique, key=lambda finding: (finding.where, finding.id, finding.detail))


def is_commit_policy_only(root: Path) -> bool:
    if manifest.manifest_path(root).exists():
        return False
    return any(
        (
            (root / ".repo-standards" / "repository.toml").is_file(),
            (root / ".github" / "workflows" / "commit-policy.yml").is_file(),
            hooks.precommit_runs_commit_message_check(root),
            hooks.lefthook_runs_commit_message_check(root),
        )
    )


def diagnose_commit_policy(root: Path) -> list[Finding]:
    findings = [*_check_commit_policy_manifest(root)]
    findings.extend(_check_commit_policy_hooks(root))
    findings.extend(_check_commit_policy_ci(root))
    return sorted(dict.fromkeys(findings), key=lambda finding: (finding.where, finding.id, finding.detail))


def _check_commit_policy_manifest(root: Path) -> Iterator[Finding]:
    path = root / ".repo-standards" / "repository.toml"
    try:
        configured = load_repository_manifest(path)
    except (OSError, TypeError, ValueError) as exc:
        yield Finding(
            Level.DRIFT,
            ".repo-standards/repository.toml",
            str(exc),
            "doctor.commit-policy.manifest",
            "run `code-standards doctor --repair`",
        )
        return
    if "repository/artifacts/makefile-growth" in configured.enabled_rules:
        yield Finding(
            Level.OK,
            ".repo-standards/repository.toml",
            "Makefile growth policy is explicitly enabled; shrinkage and deletion remain allowed",
            "doctor.repository.makefile-growth",
        )
    if configured.commit_message is None:
        yield Finding(
            Level.DRIFT,
            ".repo-standards/repository.toml",
            "managed commit-message policy is not enabled",
            "doctor.commit-policy.manifest",
            "run `code-standards doctor --repair`",
        )
        return
    yield Finding(
        Level.OK,
        ".repo-standards/repository.toml",
        f"commit-message enforcement is {configured.commit_message.enforcement}",
        "doctor.commit-policy.manifest",
    )


def _check_commit_policy_hooks(root: Path) -> Iterator[Finding]:
    manager = hooks.detect_manager(root)
    configured = {
        name
        for name, active in (
            ("pre-commit", hooks.precommit_runs_commit_message_check(root)),
            ("lefthook", hooks.lefthook_runs_commit_message_check(root)),
        )
        if active
    }
    if configured != {manager}:
        detail = (
            "no canonical managed commit-message hook is configured"
            if not configured
            else f"expected only {manager}, found {', '.join(sorted(configured))}"
        )
        yield Finding(
            Level.DRIFT,
            ".pre-commit-config.yaml" if manager == "pre-commit" else "lefthook.yml",
            detail,
            "doctor.hooks.commit-message",
            "run `code-standards doctor --repair`",
        )
        return
    yield Finding(
        Level.OK,
        ".pre-commit-config.yaml" if manager == "pre-commit" else "lefthook.yml",
        "runs the canonical managed commit-message check",
        "doctor.hooks.commit-message",
    )
    installed: frozenset[str] = (
        _installed_hook_managers(root, hook_type="commit-msg") if _git_worktree(root) else frozenset()
    )
    if _git_worktree(root) and manager not in installed:
        yield Finding(
            Level.WARN,
            ".git/hooks/commit-msg",
            "the configuration is healthy, but commit-msg is not installed",
            "doctor.hooks.commit-message-install",
            "run `code-standards doctor --repair`",
        )


def authored_files(root: Path) -> tuple[Path, ...]:
    reused = _REUSED_WALK.get()
    if reused is not None and reused.root == root.resolve():
        return reused.authored
    walked = _walk(root)
    exclusions = _doctor_exclusions(root)
    if not exclusions:
        return walked
    return _filter_excluded_paths(root, walked, exclusions)


def _relative_posix(root: Path, root_prefix: str, path: Path) -> str:
    raw = str(path)
    if raw.startswith(root_prefix):
        relative = raw[len(root_prefix) :]
        return relative.replace(os.sep, "/") if os.sep != "/" else relative
    return path.relative_to(root).as_posix()


def _filter_excluded_paths(root: Path, walked: tuple[Path, ...], exclusions: Sequence[str]) -> tuple[Path, ...]:
    root_str = str(root)
    root_prefix = root_str if root_str.endswith(os.sep) else f"{root_str}{os.sep}"
    compiled = re.compile("|".join(f"(?:{fnmatch_translate(os.path.normcase(pattern))})" for pattern in exclusions))
    normcase = os.path.normcase
    if normcase("A") == "A":
        return tuple(path for path in walked if compiled.match(_relative_posix(root, root_prefix, path)) is None)
    return tuple(path for path in walked if compiled.match(normcase(_relative_posix(root, root_prefix, path))) is None)


def diagnose_adoption_health(root: Path, selected: Sequence[Path] = ()) -> list[Finding]:
    from . import devops  # ruff: ignore[import-outside-top-level] -- native analysis dependencies initialize after adoption contracts.

    installed = manifest.installed_versions()
    installed[_SARJ_PLUGIN] = manifest.typescript_peers()[_SARJ_PLUGIN]
    state = _load_manifest_state(root)
    files = _adoption_health_files(root, selected, state=state)
    reused_adopted = state.adopted if state.error is None else None

    def collect_devops_health() -> tuple[Finding, ...]:
        with devops.reuse_manifest(root, reused_adopted):
            return devops.health_findings(root, files)

    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="adoption-devops") as pool:
        devops_future = pool.submit(copy_context().run, collect_devops_health)
        findings = [*_check_manifest(root, state=state)]
        if manifest.manifest_path(root).is_file():
            findings.extend(_check_commit_policy_manifest(root))
        findings.extend(_check_repository_launcher(root, state=state))
        findings.extend(_check_hook_manager(root, state=state))
        findings.extend(_check_pin_files(root, files, installed))
        findings.extend(_check_legacy_in_project_launcher(root, state=state))
        if not _has_adopted_typescript(root, state=state):
            findings.extend(_check_plugin(root, files))
        findings.extend(check_retired_rules(root, files, state=state))
        findings.extend(check_ruff_policy_authority(root, files))
        findings.extend(_check_adoption_wiring(root, files, state=state))
        findings.extend(_check_shellcheck(root, files, state=state))
        findings.extend(_check_ci_gate(root, state=state))
        findings.extend(_check_commit_policy_ci(root, state=state))
        findings.extend(devops_future.result())
    return sorted(dict.fromkeys(findings), key=lambda finding: (finding.where, finding.id, finding.detail))


def _check_repository_launcher(root: Path, *, state: _ManifestState | None) -> Iterator[Finding]:
    if _adopted_manifest(root, state) is None:
        return
    path = root / launcher.RETIRED_REPOSITORY_LAUNCHER
    if not path.exists():
        return
    yield Finding(
        Level.DRIFT,
        launcher.RETIRED_REPOSITORY_LAUNCHER.as_posix(),
        "repository-local launcher protocol 1 is retired; manifest-driven bootstrap owns repository dispatch",
        "doctor.launcher.retired",
        "run `code-standards setup`",
    )


def _check_external_only_presets(root: Path, *, state: _ManifestState | None) -> Iterator[Finding]:
    if (adopted := _adopted_manifest(root, state)) is None:
        return
    enabled = tuple(name for name in manifest.EXTERNAL_ONLY_CONFIGS if name in adopted.configs)
    if not enabled:
        return
    unrun = _find_unrun_external_presets(root, adopted, enabled)
    for name in enabled:
        if name not in unrun:
            continue
        yield Finding(
            Level.WARN,
            _CONFIG_TARGETS[name][2],
            (
                f"{name} config is enabled, but `code-standards check` does not run {name} "
                "and no workflow, hook, Makefile, package.json, or script invokes it"
            ),
            "doctor.config.unrun",
            f'wire {name} into hooks and CI, or add "{name}" to `[capabilities].disable` in `{manifest.MANIFEST_NAME}`',
        )


def _find_unrun_external_presets(
    root: Path,
    adopted: manifest.Manifest,
    enabled: Sequence[str],
) -> set[str]:
    remaining = set(enabled)
    for path in _automation_files(root, adopted):
        text = _read_automation_text(path)
        if not text:
            continue
        remaining -= {name for name in remaining if _EXTERNAL_TOOL_INVOCATIONS[name].search(text) is not None}
        if not remaining:
            break
    return remaining


def _automation_files(root: Path, adopted: manifest.Manifest) -> Iterator[Path]:
    resolved_root = root.resolve()
    seen: set[Path] = set()
    for candidate in _direct_automation_candidates(root, adopted):
        if _is_contained_regular_file(candidate, resolved_root):
            resolved = candidate.resolve()
            if resolved not in seen:
                seen.add(resolved)
                yield candidate
    yield from _workflow_automation_files(root, resolved_root)
    for directory_name in _AUTOMATION_SCRIPT_DIRS:
        yield from _walk_automation_directory(root / directory_name, resolved_root)


def _direct_automation_candidates(root: Path, adopted: manifest.Manifest) -> tuple[Path, ...]:
    candidates = [root / name for name in _AUTOMATION_ROOT_FILES]
    typescript_root = _manifest_destination(root, adopted.typescript_dest)
    if typescript_root is not None:
        candidates.append(typescript_root / "package.json")
    return tuple(candidates)


def _workflow_automation_files(root: Path, resolved_root: Path) -> Iterator[Path]:
    workflows_dir = root / ".github" / "workflows"
    if not _is_contained_directory(workflows_dir, resolved_root):
        return
    for workflow in sorted((*workflows_dir.glob("*.yml"), *workflows_dir.glob("*.yaml"))):
        if _is_contained_regular_file(workflow, resolved_root):
            yield workflow


def _walk_automation_directory(directory: Path, resolved_root: Path) -> Iterator[Path]:
    if not _is_contained_directory(directory, resolved_root):
        return
    for parent, directories, filenames in os.walk(directory, topdown=True, followlinks=False):
        parent_path = Path(parent)
        directories[:] = sorted(
            name
            for name in directories
            if name not in CONFIG_SKIP_DIRECTORIES and _is_contained_directory(parent_path / name, resolved_root)
        )
        for filename in sorted(filenames):
            candidate = parent_path / filename
            if _is_contained_regular_file(candidate, resolved_root):
                yield candidate


def _is_contained_regular_file(path: Path, resolved_root: Path) -> bool:
    if is_link_like(path) or not path.is_file():
        return False
    try:
        return path.resolve().is_relative_to(resolved_root)
    except OSError:
        return False


def _is_contained_directory(path: Path, resolved_root: Path) -> bool:
    if is_link_like(path) or not path.is_dir():
        return False
    try:
        return path.resolve().is_relative_to(resolved_root)
    except OSError:
        return False


def _read_automation_text(path: Path) -> str:
    try:
        if path.stat().st_size > _MAX_AUTOMATION_SCAN_BYTES:
            return ""
        raw = path.read_bytes()
    except OSError:
        return ""
    if b"\x00" in raw:
        return ""
    decoded = raw.decode("utf-8", errors="replace")
    if path.name == "package.json":
        return _package_scripts_text(decoded)
    return "\n".join(
        _INLINE_HASH_COMMENT.sub("", line) for line in decoded.splitlines() if not line.lstrip().startswith("#")
    )


def _package_scripts_text(decoded: str) -> str:
    try:
        scripts = _PackageScripts.model_validate_json(decoded).scripts
    except RecursionError, ValidationError:
        return ""
    return "\n".join(scripts.values())


def _check_shellcheck(root: Path, files: Sequence[Path], *, state: _ManifestState | None) -> Iterator[Finding]:
    adopted = _adopted_manifest(root, state)
    if adopted is None or "shellcheck" not in adopted.configs:
        return
    from sarj_standards.libs.linting.text_paths import shell_dialect  # ruff: ignore[import-outside-top-level] -- load lightweight path dialect check without importing full textlint rules.

    eligible = tuple(path for path in files if shell_dialect(path) not in {None, "zsh"})
    if not eligible:
        return
    from sarj_standards.libs.linting.devops_tools import NativeToolMissingError, checked_tool  # ruff: ignore[import-outside-top-level] -- native process imports initialize after adoption contracts.

    try:
        tool = checked_tool("shellcheck", root=root)
    except NativeToolMissingError:
        yield Finding(
            Level.DRIFT,
            "shellcheck",
            f"ShellCheck is required for {len(eligible)} authored shell file(s) but is not installed",
            "doctor.shellcheck.missing",
            "install the pinned shellcheck-py companion or system ShellCheck 0.12.0",
        )
        return
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        yield Finding(
            Level.DRIFT,
            "shellcheck",
            f"cannot attest ShellCheck version: {error}",
            "doctor.shellcheck.version",
            "install the pinned shellcheck-py companion or system ShellCheck 0.12.0",
        )
        return
    yield Finding(
        Level.OK,
        "shellcheck",
        f"ShellCheck {tool.version} covers {len(eligible)} authored shell file(s)",
        "doctor.shellcheck.version",
    )


def _adoption_health_files(root: Path, selected: Sequence[Path], *, state: _ManifestState | None) -> tuple[Path, ...]:
    candidates = [
        *(path if path.is_absolute() else root / path for path in selected),
        manifest.manifest_path(root),
        root / ".repo-standards" / "repository.toml",
    ]
    candidates.extend(
        root / name for name in (*hooks.PRECOMMIT_NAMES, "pyproject.toml", "package.json", "pyrightconfig.json")
    )
    candidates.extend(root.glob("requirements*.txt"))
    candidates.extend(root.glob("requirements*.in"))
    candidates.extend(_shallow_pyprojects(root))
    candidates.extend((root / ".github" / "workflows").glob("*.yml"))
    candidates.extend((root / ".github" / "workflows").glob("*.yaml"))
    adopted = _adopted_manifest(root, state)
    if adopted is not None:
        for destination in (adopted.python_dest, adopted.typescript_dest):
            base = _manifest_destination(root, destination)
            if base is not None:
                candidates.extend(base / name for name in ("pyproject.toml", "package.json", "pyrightconfig.json"))
    repository = root.resolve()
    contained: list[Path] = []
    for path in candidates:
        if not path.is_file():
            continue
        resolved = path.resolve()
        if resolved.is_relative_to(repository):
            contained.append(resolved)
    return tuple(dict.fromkeys(contained))


def _shallow_pyprojects(root: Path) -> Iterator[Path]:
    for level_one in _scannable_subdirs(root):
        direct = level_one / "pyproject.toml"
        if direct.is_file():
            yield direct
        for level_two in _scannable_subdirs(level_one):
            nested = level_two / "pyproject.toml"
            if nested.is_file():
                yield nested


def _scannable_subdirs(directory: Path) -> Iterator[Path]:
    try:
        entries = tuple(os.scandir(directory))
    except OSError:
        return
    for entry in entries:
        if entry.name in _SKIP_DIRS:
            continue
        try:
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            continue
        if is_dir:
            yield Path(entry.path)


def _check_hook_manager(root: Path, *, state: _ManifestState | None) -> Iterator[Finding]:
    adopted = _adopted_manifest(root, state)
    if adopted is None or adopted.hook_manager == "none":
        return
    hook_state = hooks.inspect_hook_configs(root)
    if hook_state.direct_repo_standards:
        yield Finding(
            Level.DRIFT,
            "Git hooks",
            "runs Repo Standards twice through the canonical gate and a direct package hook",
            "doctor.hooks.repository-duplicate",
            "remove repo-standards-check; the canonical sarj-standards-check includes repository policy",
        )
    configured = {
        manager
        for manager, active in (
            ("pre-commit", hook_state.precommit_runs_staged),
            ("lefthook", hook_state.lefthook_runs_staged),
        )
        if active
    }
    unexpected_configured = configured - {adopted.hook_manager}
    if unexpected_configured:
        names = ", ".join(sorted(unexpected_configured))
        yield Finding(
            Level.DRIFT,
            manifest.MANIFEST_NAME,
            f"declares {adopted.hook_manager}, but a canonical {names} Standards hook is also active",
            "doctor.hooks.manager-conflict",
            f"rerun `code-standards setup --hooks {adopted.hook_manager}` to keep one hook owner",
        )
    hooks_dir = _git_worktree_hooks_dir(root)
    in_worktree = hooks_dir is not None
    installed = _installed_hook_managers(root, hooks_dir=hooks_dir) if in_worktree else frozenset[str]()
    commit_message_installed = (
        _installed_hook_managers(root, hook_type="commit-msg", hooks_dir=hooks_dir) if in_worktree else frozenset[str]()
    )
    unexpected_installed = installed - {adopted.hook_manager}
    if unexpected_installed:
        names = ", ".join(sorted(unexpected_installed))
        yield Finding(
            Level.DRIFT,
            ".git/hooks/pre-commit",
            f"installed hook chain includes {names}, but the manifest selects {adopted.hook_manager}",
            "doctor.hooks.manager-conflict",
            (
                "run `code-standards maintain hooks install`"
                if adopted.hook_manager == "lefthook"
                else f"reinstall the selected manager with `code-standards setup --hooks {adopted.hook_manager}`"
            ),
        )
    if adopted.hook_manager == "pre-commit":
        yield from _check_precommit_hooks(
            root, installed, commit_message_installed, in_worktree=in_worktree, hook_state=hook_state
        )
        return
    yield from _check_lefthook_hooks(
        root, installed, commit_message_installed, in_worktree=in_worktree, hook_state=hook_state
    )


def _check_precommit_hooks(
    root: Path,
    installed: frozenset[str],
    commit_message_installed: frozenset[str],
    *,
    in_worktree: bool | None,
    hook_state: hooks.HookConfigSnapshot | None,
) -> Iterator[Finding]:
    worktree = _git_worktree(root) if in_worktree is None else in_worktree
    runs_staged = hooks.precommit_runs_staged_check(root) if hook_state is None else hook_state.precommit_runs_staged
    if runs_staged:
        yield Finding(
            Level.OK,
            ".pre-commit-config.yaml",
            "runs exactly one canonical staged check",
            "doctor.hooks.precommit",
        )
        if worktree and "pre-commit" not in installed:
            yield Finding(
                Level.WARN,
                ".git/hooks/pre-commit",
                "the configuration is healthy, but this checkout has no installed commit hook",
                "doctor.hooks.precommit-install",
                "run `code-standards doctor --repair`",
            )
    else:
        yield Finding(
            Level.DRIFT,
            ".pre-commit-config.yaml",
            "pre-commit does not run exactly one canonical `code-standards check --staged --fix` hook",
            "doctor.hooks.precommit",
            "run `code-standards update --offline`",
        )
    runs_commit_message = (
        hooks.precommit_runs_commit_message_check(root)
        if hook_state is None
        else hook_state.precommit_runs_commit_message
    )
    if runs_commit_message:
        yield Finding(
            Level.OK,
            ".pre-commit-config.yaml",
            "runs the canonical managed commit-message check",
            "doctor.hooks.commit-message",
        )
        if worktree and "pre-commit" not in commit_message_installed:
            yield Finding(
                Level.WARN,
                ".git/hooks/commit-msg",
                "the configuration is healthy, but commit-msg is not installed",
                "doctor.hooks.commit-message-install",
                "run `code-standards doctor --repair`",
            )
    else:
        yield Finding(
            Level.DRIFT,
            ".pre-commit-config.yaml",
            "pre-commit does not run the canonical managed commit-message check",
            "doctor.hooks.commit-message",
            "run `code-standards update --offline`",
        )


def _check_lefthook_hooks(
    root: Path,
    installed: frozenset[str],
    commit_message_installed: frozenset[str],
    *,
    in_worktree: bool | None,
    hook_state: hooks.HookConfigSnapshot | None,
) -> Iterator[Finding]:
    worktree = _git_worktree(root) if in_worktree is None else in_worktree
    path = hooks.lefthook_config(root) if hook_state is None else hook_state.lefthook_path
    runs_staged = hooks.lefthook_runs_staged_check(root) if hook_state is None else hook_state.lefthook_runs_staged
    if path is not None and runs_staged:
        yield Finding(Level.OK, path.name, "runs the canonical staged check", "doctor.hooks.lefthook")
        if worktree and "lefthook" not in installed:
            yield Finding(
                Level.WARN,
                ".git/hooks/pre-commit",
                "the configuration is healthy, but this checkout has no installed Lefthook commit hook",
                "doctor.hooks.lefthook-install",
                "run `code-standards maintain hooks install`",
            )
    else:
        yield Finding(
            Level.DRIFT,
            "lefthook.yml",
            "Lefthook does not run exactly one unconditional `code-standards check --staged --fix` during pre-commit",
            "doctor.hooks.lefthook",
            "run `code-standards update --offline`",
        )
    runs_commit_message = (
        hooks.lefthook_runs_commit_message_check(root)
        if hook_state is None
        else hook_state.lefthook_runs_commit_message
    )
    if path is not None and runs_commit_message:
        yield Finding(
            Level.OK,
            path.name,
            "runs the canonical managed commit-message check",
            "doctor.hooks.commit-message",
        )
        if worktree and "lefthook" not in commit_message_installed:
            yield Finding(
                Level.WARN,
                ".git/hooks/commit-msg",
                "the configuration is healthy, but commit-msg is not installed",
                "doctor.hooks.commit-message-install",
                "run `code-standards doctor --repair`",
            )
    else:
        yield Finding(
            Level.DRIFT,
            "lefthook.yml",
            "Lefthook does not run the canonical managed commit-message check",
            "doctor.hooks.commit-message",
            "run `code-standards update --offline`",
        )


def _check_commit_policy_ci(root: Path, *, state: _ManifestState | None = None) -> Iterator[Finding]:
    repository_manifest = root / ".repo-standards" / "repository.toml"
    try:
        configured = load_repository_manifest(repository_manifest)
    except OSError, TypeError, ValueError:
        return
    if configured.commit_message is None:
        return
    try:
        adopted = state.adopted if state is not None and state.error is None else manifest.load_for_setup(root)
        workflow_spec = scaffold.commit_policy_workflow_for_manifest(adopted)
        expected, embedded = workflow_spec.workflow, workflow_spec.embedded
    except OSError, TypeError, ValueError:
        return
    if embedded:
        yield _embedded_commit_policy_finding(root)
    path = root / ".github" / "workflows" / "commit-policy.yml"
    try:
        actual = path.read_text(encoding="utf-8")
    except OSError:
        actual = ""
    if actual == expected:
        yield Finding(
            Level.OK,
            ".github/workflows/commit-policy.yml",
            "runs the exact-base commit policy for pull requests and merge queues",
            "doctor.ci.commit-policy",
        )
        return
    yield Finding(
        Level.DRIFT,
        ".github/workflows/commit-policy.yml",
        "the canonical exact-base commit-policy workflow is missing or stale",
        "doctor.ci.commit-policy",
        "run `code-standards doctor --repair`",
    )


def _embedded_commit_policy_finding(root: Path) -> Finding:
    action = f"sarj-ai/repo-standards/pull-request-commits@{manifest.REPO_STANDARDS_REVISION}"
    workflows = root / ".github" / "workflows"
    for path in sorted((*workflows.glob("*.yml"), *workflows.glob("*.yaml"))):
        if path.name == "commit-policy.yml" or is_link_like(path):
            continue
        try:
            source = path.read_text(encoding="utf-8")
        except OSError, UnicodeError:
            continue
        if "repo-standards" not in source:
            continue
        if any(_reports_commit_policy_status(step, action) for step in _workflow_steps(source)):
            return Finding(
                Level.OK,
                f".github/workflows/{path.name}",
                f"embeds the commit policy and reports {_COMMIT_POLICY_CONTEXT}",
                "doctor.ci.commit-policy-embedded",
            )
    return Finding(
        Level.DRIFT,
        ".github/workflows",
        f"[ci] commit_policy is embedded, but no workflow step runs {action} with status-context: "
        f"{_COMMIT_POLICY_CONTEXT}",
        "doctor.ci.commit-policy-embedded",
        "add the step to a job that runs on every pull_request event, or remove [ci] commit_policy",
    )


def _reports_commit_policy_status(step: MappingNode, action: str) -> bool:
    uses = _yaml_field(step, "uses")
    inputs = _yaml_field(step, "with")
    context = _yaml_field(inputs, "status-context")
    return (
        isinstance(uses, ScalarNode)
        and _yaml_scalar_text(uses) == action
        and isinstance(context, ScalarNode)
        and _yaml_scalar_text(context) == _COMMIT_POLICY_CONTEXT
        and _yaml_field(step, "if") is None
    )


def _workflow_steps(source: str) -> Iterator[MappingNode]:
    try:
        document: object = yaml.compose(source, Loader=_YamlSafeLoader)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType] -- PyYAML parser boundary.
    except yaml.YAMLError:
        return
    jobs = _yaml_field(document if isinstance(document, MappingNode) else None, "jobs")
    if not isinstance(jobs, MappingNode):
        return
    for _, job in mapping_items(jobs):
        steps = _yaml_field(job, "steps")
        if isinstance(steps, SequenceNode):
            yield from (step for step in sequence_items(steps) if isinstance(step, MappingNode))


def _git_worktree_hooks_dir(root: Path) -> Path | None:
    if (git := shutil.which("git")) is None:
        return None
    try:
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed executable and argv.
            (git, "rev-parse", "--is-inside-work-tree", "--git-path", "hooks"),
            cwd=root,
            check=False,
            capture_output=True,
            env=_git_environment(),
            text=True,
            timeout=_GIT_DISCOVERY_TIMEOUT.total_seconds(),
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    if completed.returncode != 0:
        return None
    lines = completed.stdout.splitlines()
    if len(lines) < len(("worktree", "hooks")) or lines[0].strip() != "true":
        return None
    hooks_path = Path(lines[1].strip())
    return hooks_path if hooks_path.is_absolute() else root / hooks_path


def _git_worktree(root: Path) -> bool:
    if (git := shutil.which("git")) is None:
        return False
    try:
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed executable and argv.
            (git, "rev-parse", "--is-inside-work-tree"),
            cwd=root,
            check=False,
            capture_output=True,
            env=_git_environment(),
            text=True,
            timeout=_GIT_DISCOVERY_TIMEOUT.total_seconds(),
        )
    except OSError, subprocess.TimeoutExpired:
        return False
    return completed.returncode == 0 and completed.stdout.strip() == "true"


def _installed_hook_managers(
    root: Path, *, hook_type: str = "pre-commit", hooks_dir: Path | None = None
) -> frozenset[str]:
    if hooks_dir is not None:
        path = hooks_dir / hook_type
    else:
        if (resolved := _git_hooks_dir(root)) is None:
            return frozenset()
        path = resolved / hook_type
    if not path.is_file() or not os.access(path, os.X_OK):
        return frozenset()
    managers: set[str] = set()
    for candidate in (path, path.with_name(f"{path.name}.legacy")):
        if not candidate.is_file() or not os.access(candidate, os.X_OK):
            continue
        try:
            contents = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if repository_hooks.has_durable_environment(candidate):
            managers.add("lefthook")
        if (f"hook-type={hook_type}" in contents) and repository_hooks.has_managed_uvx_environment(candidate):
            managers.add("pre-commit")
    return frozenset(managers)


def _git_hooks_dir(root: Path) -> Path | None:
    if (git := shutil.which("git")) is None:
        return None
    try:
        completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed executable and argv.
            (git, "rev-parse", "--git-path", "hooks"),
            cwd=root,
            check=False,
            capture_output=True,
            env=_git_environment(),
            text=True,
            timeout=_GIT_DISCOVERY_TIMEOUT.total_seconds(),
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    if completed.returncode:
        return None
    hooks_path = Path(completed.stdout.strip())
    return hooks_path if hooks_path.is_absolute() else root / hooks_path


def _has_adopted_typescript(root: Path, *, state: _ManifestState | None) -> bool:
    adopted = _adopted_manifest(root, state)
    return adopted is not None and not set(manifest.TYPESCRIPT_CONFIGS).isdisjoint(adopted.configs)


def _doctor_exclusions(root: Path) -> tuple[str, ...]:
    path = manifest.manifest_path(root)
    if not path.is_file():
        return ()
    try:
        parsed: object = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return ()
    values = manifest.list_field(manifest.table_field(manifest.as_table(parsed), "doctor"), "exclude")
    return tuple(value for value in values if isinstance(value, str))


def check_retired_rules(
    root: Path,
    files: Sequence[Path] | None = None,
    *,
    state: _ManifestState | None = None,
    clean_sources: AbstractSet[Path] | None = None,
) -> Iterator[Finding]:
    retired = ledger.load().retired
    if not retired:
        return
    matcher = ledger.retired_matcher(retired)
    configured_references = _configured_rule_reference_files(root, state=state)
    configured_names = frozenset(path.name for path in configured_references)
    for path in _candidate_files(files if files is not None else _walk(root), _REFERENCE_SUFFIXES):
        if path.name in {"rule-ledger.json", "code_ledger.json"} or (
            clean_sources is not None and path in clean_sources
        ):
            continue
        raw = _read_bytes(path)
        if not raw or not retired_suppressions.may_have_retired_bytes(path, raw, matcher):
            continue
        configured = path.name in configured_names and path.resolve() in configured_references
        counts = retired_rule_counts(
            path, raw.decode("utf-8", errors="replace"), configured=configured, retired=retired
        )
        if not counts:
            continue
        for entry in retired:
            hits = counts.get(entry.id, 0)
            if hits:
                where = f"{path.relative_to(root)}: {entry.id} x{hits}"
                yield Finding(
                    Level.DRIFT,
                    where,
                    entry.advice,
                    "doctor.rule.retired",
                    entry.advice,
                )


def retired_rule_references(path: Path, text: str) -> frozenset[str]:
    return frozenset(retired_rule_counts(path, text))


def retired_rule_counts(
    path: Path, text: str, *, configured: bool = False, retired: tuple[ledger.Retired, ...] | None = None
) -> dict[str, int]:
    if retired_suppressions.supports(path):
        return retired_suppressions.reference_counts(path, text, retired=retired)
    references = _reference_text(text, configured=configured)
    if not references:
        return {}
    entries = ledger.load().retired if retired is None else retired
    matched = ledger.retired_matcher(entries).match_mentioned(references)
    if not matched:
        return {}
    return {
        entry.id: hits for entry in matched if entry.mentioned(references) and (hits := entry.count_matches(references))
    }


def _configured_rule_reference_files(root: Path, *, state: _ManifestState | None) -> frozenset[Path]:
    paths = {(root / name).resolve() for name in _STANDARD_BASELINE_NAMES}
    paths.add(manifest.manifest_path(root).resolve())
    adopted = _adopted_manifest(root, state)
    if adopted is not None and adopted.diagnostic_baseline is not None:
        paths.add((root / adopted.diagnostic_baseline).resolve())
    return frozenset(paths)


def _reference_text(text: str, *, configured: bool) -> str:
    if _IGNORE_RETIRED_RULE_REFERENCES in text:
        return ""
    if configured:
        return text
    lowered = text.lower()
    if "sarj" not in lowered:
        return ""
    has_marker = (
        "sarj-noqa" in lowered
        or "eslint-disable" in lowered
        or "oxlint-disable" in lowered
        or "--rule" in lowered
        or "@sarj/" in text
        or _RULE_MAPPING_REFERENCE_MULTILINE.search(text) is not None
    )
    if not has_marker:
        return ""
    if "\n" not in text and "\r" not in text:
        directive = (
            "sarj-noqa" in lowered or "eslint-disable" in lowered or "oxlint-disable" in lowered or "--rule" in lowered
        )
        mapped = bool(_RULE_MAPPING_REFERENCE.search(text) or _SARJ_RULE_KEY_REFERENCE.search(text))
        return text if directive or mapped else ""
    lines: list[str] = []
    for line, normalized in zip(text.splitlines(), lowered.splitlines(), strict=True):
        if "sarj" not in normalized:
            continue
        directive = (
            "sarj-noqa" in normalized
            or "eslint-disable" in normalized
            or "oxlint-disable" in normalized
            or "--rule" in normalized
        )
        mapped = bool(_RULE_MAPPING_REFERENCE.search(line) or _SARJ_RULE_KEY_REFERENCE.search(line))
        if directive or mapped:
            lines.append(line)
    return "\n".join(lines)


def check_pyright_deprecated(root: Path, files: Sequence[Path] | None = None) -> Iterator[Finding]:
    for path in files if files is not None else _walk(root):
        if path.name not in _PYRIGHT_CONFIG_NAMES:
            continue
        for match in _PYRIGHT_REPORT_DEPRECATED.finditer(_read(path)):
            value = match.group("value").strip()
            if value.strip("\"'") == "error":
                continue
            where = f"{path.relative_to(root)}: reportDeprecated = {value}"
            yield Finding(
                Level.DRIFT,
                where,
                'sets `reportDeprecated` away from "error"; restore it to keep deprecated APIs visible',
                "doctor.pyright.report-deprecated",
                'set `reportDeprecated` to "error"',
            )


def check_ruff_policy_authority(root: Path, files: Sequence[Path] | None = None) -> Iterator[Finding]:
    for path in files if files is not None else _walk(root):
        yield from _check_ruff_file_policy(root, path)


def _check_ruff_file_policy(root: Path, path: Path) -> Iterator[Finding]:
    if path.name not in _RUFF_CONFIG_NAMES:
        return
    ruff = _ruff_section(path)
    if not ruff:
        return
    extended = ruff.get("extend")
    if not isinstance(extended, str):
        return
    if not _ruff_extend_reaches_canonical(root, path, extended):
        yield Finding(
            Level.DRIFT,
            f"{path.relative_to(root)}: Ruff config",
            f"extends another project config ({extended}) instead of the canonical .ruff-strict.toml",
            "doctor.ruff.authority",
            "extend the project directly from `.ruff-strict.toml`",
        )
    lint = manifest.as_table(ruff.get("lint"))
    table = "tool.ruff.lint" if path.name == "pyproject.toml" else "lint"
    for key in sorted(_RUFF_REPLACEMENT_KEYS.intersection(lint)):
        yield Finding(
            Level.DRIFT,
            f"{path.relative_to(root)}: [{table}].{key}",
            f"replaces inherited Ruff policy; use `extend-{key}` so the canonical config remains authoritative",
            "doctor.ruff.replaces-policy",
            f"replace `{key}` with `extend-{key}`",
        )
    if "banned-api" in manifest.as_table(lint.get("flake8-tidy-imports")):
        yield Finding(
            Level.DRIFT,
            f"{path.relative_to(root)}: [{table}.flake8-tidy-imports.banned-api]",
            (
                "replaces the inherited banned API map and can silently re-enable canonical bans; "
                "move repository-wide bans into Standards and remove this table"
            ),
            "doctor.ruff.replaces-policy",
            "remove the local `banned-api` table after contributing any additional bans to Standards",
        )
    prefix = "tool.ruff." if path.name == "pyproject.toml" else ""
    yield from _ruff_typing_ignores(path.relative_to(root).as_posix(), ruff, prefix=prefix)
    if Path(extended).name == ".ruff-strict.toml":
        for key in _restated_settings(ruff, _ruff_section(path.parent / extended), prefix):
            yield Finding(
                Level.WARN,
                f"{path.relative_to(root)}: {key}",
                "restates the value inherited from .ruff-strict.toml and goes stale when the preset changes",
                "doctor.ruff.restated-setting",
                f"remove `{key}`",
            )


def _ruff_typing_ignores(
    config: str,
    ruff: Mapping[str, object],  # sarj-noqa: SARJ528 -- parsed TOML stays opaque until a caller reads a field.
    *,
    prefix: str,
) -> Iterator[Finding]:
    if _NON_PRODUCTION_PATH.search(config):
        return
    for table, section in ((prefix, ruff), (f"{prefix}lint.", manifest.table_field(ruff, "lint"))):
        for setting, selector in _ruff_ignored_selectors(table, section):
            rules = [code for code, name in _RUFF_TYPING_RULES.items() if _ruff_selects(selector, code, name)]
            if rules:
                yield Finding(
                    Level.WARN,
                    f"{config}: [{setting}] {selector}",
                    f"ignores {', '.join(rules)} in production files; the managed preset enforces these typing rules",
                    "doctor.ruff.typing-rule-ignored",
                    f"remove `{selector}` and fix the reported sites, or suppress single sites with a stated reason",
                )


def _ruff_ignored_selectors(
    table: str,
    section: Mapping[str, object],  # sarj-noqa: SARJ528 -- parsed TOML stays opaque until a caller reads a field.
) -> Iterator[tuple[str, str]]:
    owners: list[tuple[str, list[object]]] = [
        (f"{table}{key}", manifest.list_field(section, key)) for key in ("ignore", "extend-ignore")
    ]
    for key in ("per-file-ignores", "extend-per-file-ignores"):
        ignores = manifest.table_field(section, key)
        owners.extend(
            (f'{table}{key}."{glob}"', manifest.list_field(ignores, glob))
            for glob in ignores
            if not _NON_PRODUCTION_PATH.search(glob)
        )
    for setting, selectors in owners:
        yield from ((setting, selector) for selector in selectors if isinstance(selector, str))


def _ruff_selects(selector: str, code: str, name: str) -> bool:
    wanted = _RUFF_SELECTOR.fullmatch(selector)
    actual = _RUFF_SELECTOR.fullmatch(code)
    return selector == name or (
        wanted is not None
        and actual is not None
        and wanted["linter"] == actual["linter"]
        and actual["code"].startswith(wanted["code"])
    )


def _ruff_section(
    path: Path,
) -> dict[str, object]:  # sarj-noqa: SARJ528 -- parsed TOML stays opaque until a caller reads a field.
    try:
        document = manifest.as_table(tomllib.loads(_read(path)))
    except tomllib.TOMLDecodeError:
        return {}
    ruff = manifest.as_table(manifest.as_table(document.get("tool")).get("ruff"))
    return document if not ruff and path.name != "pyproject.toml" else ruff


def _restated_settings(
    local: Mapping[str, object],  # sarj-noqa: SARJ528 -- parsed TOML values are compared, never interpreted.
    managed: Mapping[str, object],  # sarj-noqa: SARJ528 -- parsed TOML values are compared, never interpreted.
    prefix: str,
) -> Iterator[str]:
    for key, value in local.items():
        inherited = managed.get(key)
        if _is_object_table(value) and _is_object_table(inherited):
            yield from _restated_settings(value, inherited, f"{prefix}{key}.")
        elif value == inherited and key not in _RUFF_KEYS_RESOLVED_LOCALLY:
            yield prefix + key


def _ruff_extend_reaches_canonical(root: Path, source: Path, extended: str) -> bool:
    current = source
    value = extended
    seen: set[Path] = set()
    canonical = (root / ".ruff-strict.toml").resolve()
    while True:
        requested = current.parent / value
        target = requested.resolve()
        if requested.name == ".ruff-strict.toml" or target == canonical:
            try:
                target.relative_to(root.resolve())
            except ValueError:
                return False
            return True
        try:
            target.relative_to(root.resolve())
        except ValueError:
            return False
        if target in seen or not target.is_file():
            return False
        seen.add(target)
        next_value = _ruff_section(target).get("extend")
        if not isinstance(next_value, str):
            return False
        current = target
        value = next_value


def _check_manifest(root: Path, *, state: _ManifestState | None) -> Iterator[Finding]:
    loaded = _load_manifest_state(root) if state is None else state
    if loaded.error is not None:
        yield Finding(
            Level.DRIFT,
            manifest.MANIFEST_NAME,
            str(loaded.error),
            "doctor.manifest.invalid",
            "repair the named manifest field, then run `code-standards doctor` again",
        )
        return
    found = loaded.adopted

    if found is None:
        yield Finding(
            Level.WARN,
            manifest.MANIFEST_NAME,
            "absent -- run `code-standards setup` so the adopted version has one home",
            "doctor.manifest.absent",
            "run `code-standards setup`",
        )
        return

    current = manifest.adopted_version()
    if found.version == current:
        yield Finding(Level.OK, manifest.MANIFEST_NAME, f"version {found.version}", "doctor.manifest.version")
        return
    yield Finding(
        Level.DRIFT,
        manifest.MANIFEST_NAME,
        f"declares {found.version} but the installed wheel is {current}"
        " -- run `code-standards update` so every owned site moves together",
        "doctor.manifest.version",
        "run `code-standards update`",
    )


def _check_pin_files(root: Path, files: Sequence[Path], installed: Mapping[str, str]) -> Iterator[Finding]:
    candidates = (path for path in files if _is_pin_site(path))
    for path in candidates:
        yield from _check_pin_file(root, path, installed)


def _check_pin_file(root: Path, path: Path, installed: Mapping[str, str]) -> Iterator[Finding]:
    original = _read(path)
    if (
        _is_github_workflow(path)
        and "sarj-ai/repo-standards" in original
        and _rewrite_repo_standards_actions(original).contents != original
    ):
        yield Finding(
            Level.DRIFT,
            path.relative_to(root).as_posix(),
            "Repo Standards Actions differ from the bundled immutable release",
            "doctor.version.pin",
            "run `code-standards update`",
        )
    migrated_legacy = launcher.rewrite_legacy_repository_invocations(original).contents != original
    if migrated_legacy:
        yield Finding(
            Level.DRIFT,
            path.relative_to(root).as_posix(),
            "legacy Standards launcher; the shared bootstrap selects the bundle from TOML",
            "doctor.launcher.legacy",
            "run `code-standards doctor --repair`",
        )
    if "sarj-" in original or "-standards" in original:
        yield from _check_pin_entries(root, path, original, installed, skip_bootstrap=migrated_legacy)
    if "npmPreapprovedPackages" in original or "minimumReleaseAgeExclude" in original:
        yield from _check_preapproved_plugin_pins(root, path, original, installed)


def _check_pin_entries(
    root: Path,
    path: Path,
    original: str,
    installed: Mapping[str, str],
    *,
    skip_bootstrap: bool,
) -> Iterator[Finding]:
    for match in _PIN.finditer(original):
        name = match.group("name")
        if name == launcher.BOOTSTRAP_PACKAGE and skip_bootstrap:
            continue
        pinned = match.group("version")
        canonical = "code-standards" if name == "sarj-standards" else name
        current = installed.get(canonical)
        where = f"{path.relative_to(root)}: {name}{match.group('op')}{pinned}"
        if current is None:
            yield Finding(
                Level.WARN,
                where,
                f"{name} is not installed here, so the pin is unverified",
                "doctor.version.unverified",
            )
        elif name == canonical and pinned == current and match.group("op") == "==":
            yield Finding(Level.OK, where, "matches the installed wheel", "doctor.version.pin")
        else:
            yield Finding(
                Level.DRIFT,
                where,
                f"installed {canonical} is {current}; Sarj toolchain dependencies must use the canonical name "
                "and exact `==` pins",
                "doctor.version.pin",
                "run `code-standards update`",
            )


def _check_preapproved_plugin_pins(
    root: Path,
    path: Path,
    original: str,
    installed: Mapping[str, str],
) -> Iterator[Finding]:
    for match in _PREAPPROVED_PLUGIN.finditer(original):
        pinned = match.group("version")
        current = installed.get(_SARJ_PLUGIN)
        where = f"{path.relative_to(root)}: {_SARJ_PLUGIN}@{pinned}"
        if current is None:
            yield Finding(
                Level.WARN,
                where,
                "the preapproved internal package version is unverified",
                "doctor.version.unverified",
            )
        elif pinned == current:
            yield Finding(Level.OK, where, "matches the tested peer set", "doctor.version.pin")
        else:
            yield Finding(
                Level.DRIFT,
                where,
                f"the tested internal plugin is {_SARJ_PLUGIN}@{current}",
                "doctor.version.pin",
                "run `code-standards update`",
            )


def _check_legacy_in_project_launcher(root: Path, *, state: _ManifestState | None) -> Iterator[Finding]:
    if (adopted := _adopted_manifest(root, state)) is None:
        return
    python_root = _manifest_destination(root, adopted.python_dest)
    if python_root is None:
        return
    pyproject = python_root / "pyproject.toml"
    text = _read(pyproject) if pyproject.is_file() else ""
    installed_names = {
        name for match in _PIN.finditer(text) if (name := match.group("name")) in {"code-standards", "sarj-standards"}
    }
    if not installed_names:
        return
    removal = " ".join(sorted(installed_names))
    where = str(pyproject.relative_to(root))
    yield Finding(
        Level.DRIFT,
        where,
        "code-standards is installed inside the consumer project; the isolated launcher owns the tool runtime",
        "doctor.python.legacy-in-project-tool",
        f"run `uv remove --dev {removal}` in {python_root.relative_to(root).as_posix() or '.'}",
    )


def _is_pin_site(path: Path) -> bool:
    name = path.name.lower()
    if (
        name
        in {
            "pyproject.toml",
            ".pre-commit-config.yaml",
            ".pre-commit-config.yml",
            "package.json",
            "makefile",
            "gnumakefile",
            "lefthook.yml",
            "lefthook.yaml",
            *packagemanager.AGE_GATE_POLICY_NAMES,
        }
        or (name.startswith("requirements") and path.suffix.lower() in {"", ".in", ".txt"})
        or ("scripts" in path.parts and path.suffix.lower() in {".py", ".sh"})
    ):
        return True
    return (
        ".github" in path.parts
        and path.suffix.lower() in {".yml", ".yaml"}
        and ("workflows" in path.parts or ("actions" in path.parts and path.name in {"action.yml", "action.yaml"}))
    )


def rewrite_version_pins(
    text: str, installed: Mapping[str, str], *, retained_approvals: Collection[str] = ()
) -> VersionPinRewrite:
    changed: set[str] = set()
    text, migrated_launchers = launcher.rewrite_legacy_repository_invocations(text)
    if migrated_launchers:
        changed.add("code-standards")

    def isolate_launcher(match: re.Match[str]) -> str:
        if "--no-config" in match.group("args").split():
            return match.group(0)
        changed.add("code-standards")
        return f"uvx --no-config{match.group('args')}"

    def replacement(match: re.Match[str]) -> str:
        name = match.group("name")
        canonical = "code-standards" if name == "sarj-standards" else name
        current = installed.get(canonical) or installed.get(name)
        if current is None or (name == canonical and match.group("version") == current and match.group("op") == "=="):
            return match.group(0)
        changed.add(canonical)
        relative_end = match.end("version") - match.start()
        return f"{canonical}=={current}{match.group(0)[relative_end:]}"

    def preapproved_plugin(match: re.Match[str]) -> str:
        current = installed.get(_SARJ_PLUGIN)
        if (
            current is None
            or match.group("version") == current
            or f"{_SARJ_PLUGIN}@{match.group('version')}" in retained_approvals
        ):
            return match.group(0)
        changed.add(_SARJ_PLUGIN)
        return f"{match.group('prefix')}{current}{match.group('suffix')}"

    isolated = _UVX_STANDARDS.sub(isolate_launcher, text) if "uvx" in text else text
    if (
        any(name in isolated for name in ("code-standards", "sarj-standards"))
        and "actions/checkout@" in isolated
        and "fetch-depth:" not in isolated
    ):
        migrated = _PERSISTED_CREDENTIALS_OFF.sub(
            r"\g<0>\n\g<indent>fetch-depth: 0",
            isolated,
            count=1,
        )
        if migrated != isolated:
            changed.add("code-standards")
            isolated = migrated
    pinned = _PIN.sub(replacement, isolated) if ("sarj-" in isolated or "-standards" in isolated) else isolated
    has_yaml_age_gate = "npmPreapprovedPackages" in pinned or "minimumReleaseAgeExclude" in pinned
    if has_yaml_age_gate or "min-release-age-exclude" in pinned:
        preapprovals = manifest.typescript_age_gate_preapprovals()
        if current_plugin := installed.get(_SARJ_PLUGIN):
            preapprovals[_SARJ_PLUGIN] = current_plugin
        pinned, age_gate_changed = _rewrite_age_gate_preapprovals(
            pinned, preapprovals, retained_approvals=retained_approvals
        )
        changed.update(age_gate_changed)
    if has_yaml_age_gate:
        pinned = _PREAPPROVED_PLUGIN.sub(preapproved_plugin, pinned)
    return VersionPinRewrite(pinned, tuple(sorted(changed)))


def _rewrite_age_gate_preapprovals(
    text: str, approvals: Mapping[str, str], *, retained_approvals: Collection[str]
) -> AgeGateRewrite:
    managed = frozenset(approvals)
    current_approvals = frozenset(f"{name}@{version}" for name, version in approvals.items())
    retained_aliases = frozenset(retained_approvals) - current_approvals
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        header = _AGE_GATE_YAML_HEADER.fullmatch(line.rstrip("\r\n"))
        if header is None:
            continue
        retained: list[str] = []
        trailing: list[str] = []
        present: set[str] = set()

        def retain_existing_items(
            index: int, header: re.Match[str], retained: list[str], trailing: list[str], present: set[str]
        ) -> int:
            end = index + 1
            saw_item = False
            while end < len(lines):
                candidate = lines[end]
                stripped = candidate.strip()
                indentation = len(candidate) - len(candidate.lstrip(" \t"))
                if (
                    stripped
                    and indentation <= len(header.group("indent"))
                    and (not stripped.startswith("#") or saw_item)
                ):
                    while retained and not retained[-1].strip():
                        trailing.insert(0, retained.pop())
                    break
                item = _AGE_GATE_YAML_ITEM.fullmatch(candidate.rstrip("\r\n"))
                if item is None:
                    retained.append(candidate)
                else:
                    saw_item = True
                    value = item.group("value")
                    if value in retained_aliases or _managed_preapproval(value, managed) is None:
                        retained.append(candidate)
                    elif value in current_approvals and value not in present:
                        retained.append(candidate)
                        present.add(value)
                end += 1
            return end

        end = retain_existing_items(index, header, retained, trailing, present)
        item_indent = f"{header.group('indent')}  "
        rendered = [
            f'{item_indent}- "{name}@{approvals[name]}"\n'
            for name in sorted(approvals)
            if f"{name}@{approvals[name]}" not in present
        ]
        replacement = [line, *retained, *rendered, *trailing]
        original = lines[index:end]
        if replacement != original:
            lines[index:end] = replacement
            return AgeGateRewrite("".join(lines), frozenset(approvals))
        return AgeGateRewrite(text, frozenset())

    def npm_replacement(match: re.Match[str]) -> str:
        existing = [trimmed for item in match.group("value").split(",") if (trimmed := item.strip())]
        retained = [item for item in existing if item not in approvals]
        values = ",".join((*retained, *sorted(approvals)))
        prefix, suffix = match.group("prefix", "suffix")
        return f"{prefix}{values}{suffix}"

    rewritten = _NPM_AGE_GATE_EXCLUDE.sub(npm_replacement, text, count=1)
    return AgeGateRewrite(rewritten, frozenset(approvals) if rewritten != text else frozenset())


def _managed_preapproval(value: str, managed: frozenset[str]) -> str | None:
    return next(
        (name for name in managed if value == name or value.startswith(f"{name}@")),
        None,
    )


def plan_version_pin_updates(
    root: Path,
    installed: Mapping[str, str] | None = None,
    *,
    files: Sequence[Path] | None = None,
) -> tuple[VersionPinUpdate, ...]:
    versions = dict(manifest.installed_versions() if installed is None else installed)
    versions.setdefault(_SARJ_PLUGIN, manifest.typescript_peers()[_SARJ_PLUGIN])
    candidates = authored_files(root) if files is None else files
    updates: list[VersionPinUpdate] = []
    for path in candidates:
        if not _is_pin_site(path):
            continue
        contents, packages = rewrite_file_version_pins(root, path, _read(path), versions)
        if packages:
            updates.append(VersionPinUpdate(path, contents, packages))
    return tuple(updates)


def rewrite_file_version_pins(
    root: Path,
    path: Path,
    contents: str,
    installed: Mapping[str, str],
    *,
    exclusions: Sequence[str] = (),
) -> VersionPinRewrite:
    if exclusions and _path_is_excluded(root, path, exclusions):
        return VersionPinRewrite(contents, ())
    aliases = (
        _local_alias_preapprovals(path) if path.name in {"pnpm-workspace.yaml", ".yarnrc.yml"} else frozenset[str]()
    )
    if aliases is None:
        return VersionPinRewrite(contents, ())
    contents, packages = rewrite_version_pins(contents, installed, retained_approvals=aliases)
    if _is_github_workflow(path) and "sarj-ai/repo-standards" in contents:
        action_update = _rewrite_repo_standards_actions(contents)
        contents = action_update.contents
        packages = tuple(sorted({*packages, *action_update.packages}))
    if path.name == "package.json" and _SARJ_PLUGIN in contents:
        plugin_version = installed.get(_SARJ_PLUGIN) or manifest.typescript_peers()[_SARJ_PLUGIN]
        contents, plugin_changed = _rewrite_package_plugin_pins(contents, plugin_version)
        if plugin_changed:
            packages = tuple(sorted({*packages, _SARJ_PLUGIN}))
    return VersionPinRewrite(contents, packages)


def _path_is_excluded(root: Path, path: Path, exclusions: Sequence[str]) -> bool:
    root_str = str(root)
    root_prefix = root_str if root_str.endswith(os.sep) else f"{root_str}{os.sep}"
    relative = _relative_posix(root, root_prefix, path)
    return any(fnmatch(relative, pattern) for pattern in exclusions)


def _is_github_workflow(path: Path) -> bool:
    return path.parent.name == "workflows" and path.parent.parent.name == ".github" and path.suffix in {".yml", ".yaml"}


def _local_alias_preapprovals(policy_path: Path) -> frozenset[str] | None:
    package = policy_path.parent / "package.json"
    if is_link_like(package):
        return None
    try:
        document = parse_json(package.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return frozenset()
    except OSError, ValueError, RecursionError:
        return None
    if not is_object_mapping(document):
        return None
    owned = manifest.typescript_age_gate_preapprovals()
    aliases: set[str] = set()
    for field in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        values = document.get(field)
        if values is None:
            continue
        if not is_object_mapping(values):
            return None
        for alias, specifier in values.items():
            try:
                approval = _exact_managed_alias(alias, specifier, owned)
            except TypeError, ValueError:
                return None
            if approval:
                aliases.add(approval)
    return frozenset(aliases)


def _exact_managed_alias(alias: object, specifier: object, owned: Collection[str]) -> str | None:
    if not isinstance(alias, str) or not isinstance(specifier, str):
        msg = "Dependency name and specifier must be strings"
        raise TypeError(msg)
    if not specifier.startswith("npm:"):
        return None
    target = specifier.removeprefix("npm:")
    if target in owned:
        msg = "Managed npm alias requires an exact version"
        raise ValueError(msg)
    name, _, version = target.rpartition("@")
    if name not in owned or alias == name:
        return None
    if re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?", version) is None:
        msg = "Managed npm alias requires an exact version"
        raise ValueError(msg)
    return f"{name}@{version}"


def _rewrite_repo_standards_actions(source: str) -> VersionPinRewrite:
    if "sarj-ai/repo-standards" not in source:
        return VersionPinRewrite(source, ())
    replacements: dict[int, tuple[int, str]] = {}
    for node in _workflow_action_nodes(source):
        value = _yaml_scalar_text(node)
        match = _REPO_STANDARDS_ACTION.fullmatch(value)
        if match is None or node.style in {"|", ">"}:
            continue
        start, end = node.start_mark.index, node.end_mark.index
        quote = node.style or ""
        if source[start:end] != f"{quote}{value}{quote}":
            continue
        replacement = f"{quote}{match['action']}@{manifest.REPO_STANDARDS_REVISION}{quote}"
        if comment := _ACTION_VERSION_COMMENT.match(source, end):
            end = comment.end()
            replacement += f"{comment[1]}# v{manifest.REPO_STANDARDS_ACTION_VERSION}{comment[2]}"
        if source[start:end] != replacement:
            replacements[start] = (end, replacement)
    fragments: list[str] = []
    position = 0
    for start, (end, replacement) in sorted(replacements.items()):
        fragments.extend((source[position:start], replacement))
        position = end
    fragments.append(source[position:])
    return VersionPinRewrite("".join(fragments), ("repo-standards",) if replacements else ())


def _workflow_action_nodes(source: str) -> Iterator[ScalarNode]:
    try:
        document: object = yaml.compose(source, Loader=_YamlSafeLoader)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType] -- PyYAML parser boundary.
    except yaml.YAMLError:
        return
    jobs = _yaml_field(document if isinstance(document, MappingNode) else None, "jobs")
    if not isinstance(jobs, MappingNode):
        return
    for name, job in mapping_items(jobs):
        if not name.end_mark.index <= job.start_mark.index < jobs.end_mark.index:
            continue
        steps = _yaml_field(job, "steps")
        if not isinstance(steps, SequenceNode):
            continue
        for step in sequence_items(steps):
            uses = _yaml_field(step, "uses")
            if (
                isinstance(uses, ScalarNode)
                and isinstance(step, MappingNode)
                and steps.start_mark.index <= step.start_mark.index < steps.end_mark.index
                and step.start_mark.index <= uses.start_mark.index < step.end_mark.index
            ):
                yield uses


def _yaml_field(node: Node | None, key: str) -> Node | None:
    if not isinstance(node, MappingNode):
        return None
    fields = [
        (name, value)
        for name, value in mapping_items(node)
        if isinstance(name, ScalarNode) and _yaml_scalar_text(name) == key
    ]
    if len(fields) != 1:
        return None
    name, value = fields[0]
    return value if name.end_mark.index <= value.start_mark.index < node.end_mark.index else None


def _yaml_scalar_text(node: ScalarNode) -> str:
    return node.value  # pyright: ignore[reportAny] -- PyYAML scalar value boundary.


def _rewrite_package_plugin_pins(text: str, version: str) -> _PackagePluginPinRewrite:
    def dependency_section(match: re.Match[str]) -> str:
        def plugin_pin(pin: re.Match[str]) -> str:
            if pin.group("version") == version:
                return pin.group(0)
            return f"{pin.group('prefix')}{version}{pin.group('suffix')}"

        body = _PACKAGE_PLUGIN_PIN.sub(plugin_pin, match.group("body"))
        return f"{match.group('prefix')}{body}{match.group('suffix')}"

    rewritten = _PACKAGE_DEPENDENCY_SECTION.sub(dependency_section, text)
    return _PackagePluginPinRewrite(rewritten, rewritten != text)


def _check_plugin(root: Path, files: Sequence[Path]) -> Iterator[Finding]:
    floor = manifest.typescript_peers()[_SARJ_PLUGIN]
    for path in _candidate_files(files, (".json",)):
        yield from _check_plugin_package(root, path, floor)


def _check_plugin_package(root: Path, path: Path, floor: str) -> Iterator[Finding]:
    if path.name != "package.json":
        return
    text = _read(path)
    try:
        pinned = _package_json_pin_text(text)
    except json.JSONDecodeError as exc:
        if path != root / "package.json" and _SARJ_PLUGIN not in text:
            return
        yield Finding(
            Level.DRIFT,
            str(path.relative_to(root)),
            f"invalid package.json at line {exc.lineno}, column {exc.colno}: {exc.msg}",
            "doctor.package-json.invalid",
            "repair package.json, then rerun doctor",
        )
        return
    except RecursionError:
        yield Finding(
            Level.DRIFT,
            str(path.relative_to(root)),
            "invalid package.json: document nesting is too deep",
            "doctor.package-json.invalid",
            "repair package.json, then rerun doctor",
        )
        return
    if pinned is None:
        return
    where = f"{path.relative_to(root)}: {_SARJ_PLUGIN}@{pinned}"
    if pinned.startswith("file:") and _local_plugin_matches(root, path, pinned, floor):
        yield Finding(
            Level.OK,
            where,
            "local plugin package matches the tested peer version",
            "doctor.typescript.plugin",
        )
        return
    if pinned.startswith(_LOCAL_SPECIFIERS):
        yield Finding(
            Level.WARN,
            f"{path.relative_to(root)}: {_SARJ_PLUGIN}@{pinned}",
            "local/workspace plugin source cannot prove the published tested version",
            "doctor.typescript.plugin-unverified",
            "use the exact published peer outside local plugin development",
        )
        return
    if _is_exact_pin(pinned, floor):
        yield Finding(Level.OK, where, "matches the tested peer set", "doctor.typescript.plugin")
    else:
        yield Finding(
            Level.DRIFT,
            where,
            f"the bundled {OXLINT_PRESET} is tested against {floor};"
            " see `code-standards show peers` for the whole resolvable set",
            "doctor.typescript.plugin",
            "run `code-standards update`",
        )


def _local_plugin_matches(root: Path, manifest_path: Path, pinned: str, floor: str) -> bool:
    candidate = (manifest_path.parent / pinned.removeprefix("file:")).resolve()
    repository = root.resolve()
    if not candidate.is_relative_to(repository):
        return False
    try:
        raw: object = parse_json((candidate / "package.json").read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return False
    return _is_object_table(raw) and raw.get("name") == _SARJ_PLUGIN and raw.get("version") == floor


def _is_object_table(value: object) -> TypeGuard[dict[str, object]]:
    return is_object_mapping(value) and all(isinstance(key, str) for key in value)


def _check_adoption_wiring(root: Path, files: Sequence[Path], *, state: _ManifestState | None) -> Iterator[Finding]:
    if (adopted := _adopted_manifest(root, state)) is None:
        yield from check_pyright_deprecated(root, files)
        return

    destinations: dict[str, Path | None] = {"root": root}
    for kind, value in (("python", adopted.python_dest), ("typescript", adopted.typescript_dest)):
        destinations[kind] = _manifest_destination(root, value)
        if destinations[kind] is None:
            yield Finding(
                Level.DRIFT,
                f"{manifest.MANIFEST_NAME}: dest.{kind}",
                f"destination {value!r} is missing, not a directory, or escapes the repository root",
                "doctor.manifest.destination",
                f"set `dest.{kind}` to an existing directory inside the repository",
            )
    for name in adopted.configs:
        yield from _check_adopted_config(root, name, destinations)

    yield from _check_python_wiring(root, destinations["python"], adopted)
    python_root = destinations["python"]
    if python_root is not None and "pyright" in adopted.configs:
        yield from _check_pyright_wiring(root, python_root, files)
    else:
        yield from check_pyright_deprecated(root, files)
    yield from _check_typescript_wiring(root, destinations["typescript"], adopted)


def _check_typescript_wiring(root: Path, typescript_root: Path | None, adopted: manifest.Manifest) -> Iterator[Finding]:
    if typescript_root is None or set(manifest.TYPESCRIPT_CONFIGS).isdisjoint(adopted.configs):
        return
    files = _walk(typescript_root, name_filter=_typescript_config_name)
    entrypoints = [typescript_root / name for name in OXLINT_CONFIG_NAMES if (typescript_root / name).is_file()]
    if len(entrypoints) > 1:
        yield Finding(
            Level.DRIFT,
            str(typescript_root.relative_to(root)),
            f"multiple Oxlint configs are active: {', '.join(path.name for path in entrypoints)}",
            "doctor.typescript.ambiguous-config",
            "keep one Oxlint config and remove the shadowed duplicates",
        )
    active_entrypoint = entrypoints[0] if entrypoints else typescript_root / OXLINT_ENTRYPOINT
    if oxlint_wiring_reaches_strict(active_entrypoint, typescript_root):
        yield Finding(
            Level.OK,
            str(active_entrypoint.relative_to(root)),
            f"extends the managed {OXLINT_PRESET}",
            "doctor.typescript.wiring",
        )
    else:
        yield Finding(
            Level.DRIFT,
            str(active_entrypoint.relative_to(root)),
            f"does not reach the managed {OXLINT_PRESET} directly or through a local config",
            "doctor.typescript.wiring",
            f"extend createConfig() from ./{OXLINT_PRESET} in the active Oxlint config",
        )
    shadowing = _nested_oxlint_configs(typescript_root, active_entrypoint, files)
    if shadowing:
        rendered = ", ".join(path.relative_to(root).as_posix() for path in shadowing)
        yield Finding(
            Level.DRIFT,
            str(typescript_root.relative_to(root)),
            f"package-local Oxlint configs can bypass the adopted config: {rendered}",
            "doctor.typescript.shadowed-config",
            f"make each package config extend createConfig() from {OXLINT_PRESET}, or remove the shadowing config",
        )
    yield from _check_legacy_eslint_configs(root, typescript_root, files)
    for path in _named(files, OXLINT_CONFIG_NAMES):
        yield from _check_oxlint_typing_offs(root, path)
    yield from _check_oxfmt_config(root, typescript_root)
    yield from _check_typescript_peer_set(root, typescript_root)
    yield from _check_node_linker(root, typescript_root)
    yield from _check_pnpm_trust_lockfile(root, typescript_root)
    package_roots = (packagemanager.workspace_root(typescript_root, root), typescript_root)
    packages = tuple(
        dict.fromkeys((*(path / "package.json" for path in package_roots), *_named(files, ("package.json",))))
    )
    yield from _check_typescript_scripts(root, packages)
    yield from _check_next_type_checks(root, _named(files, _NEXT_CONFIG_NAMES))
    yield from _check_tsconfigs(root, files)


def _typescript_config_name(name: str) -> bool:
    return (
        name in OXLINT_CONFIG_NAMES
        or name in LEGACY_ESLINT_CONFIG_NAMES
        or name in _NEXT_CONFIG_NAMES
        or name == "package.json"
        or tsconfigs.is_tsconfig_name(name)
    )


def _named(files: Sequence[Path], names: Collection[str]) -> tuple[Path, ...]:
    return tuple(path for path in files if path.name in names)


@dataclass(frozen=True)
class _JsSpan:
    start: int
    end: int


@dataclass(frozen=True)
class _JsSource:
    text: str
    brackets: tuple[_JsSpan, ...]
    strings: tuple[_JsSpan, ...]

    def enclosing(self, position: int) -> list[_JsSpan]:
        inside = (span for span in self.brackets if span.start < position < span.end)
        return sorted(inside, key=lambda span: span.start, reverse=True)


def _check_oxlint_typing_offs(root: Path, path: Path) -> Iterator[Finding]:
    source = _js_source(_read(path))
    keys = frozenset(span.start for span in source.strings)
    for match in _OXLINT_RULE_OFF.finditer(source.text):
        rule = match.group("rule").replace("@typescript-eslint/", "typescript/")
        if rule not in _TYPING_OXLINT_RULES or match.start() not in keys:
            continue
        globs = _oxlint_rule_scope(source, match.start())
        if globs is None or (globs and all(_NON_PRODUCTION_PATH.search(glob) for glob in globs)):
            continue
        line = source.text.count("\n", 0, match.start()) + 1
        yield Finding(
            Level.WARN,
            f"{path.relative_to(root)}:{line}: {rule}",
            f"turns off the typing rule `{rule}` for production files; the managed preset enforces it",
            "doctor.typescript.typing-rule-off",
            "remove the override and fix the reported sites, or suppress single sites with a stated reason",
        )


def _js_source(text: str) -> _JsSource:
    brackets: list[_JsSpan] = []
    strings: list[_JsSpan] = []
    opened: list[int] = []
    for token in _JS_TOKEN.finditer(text):
        match token.group()[0]:
            case "{" | "[":
                opened.append(token.start())
            case "}" | "]" if opened:
                brackets.append(_JsSpan(opened.pop(), token.end()))
            case "'" | '"' | "`":
                strings.append(_JsSpan(token.start(), token.end()))
            case _:
                pass
    return _JsSource(text, tuple(brackets), tuple(strings))


def _oxlint_rule_scope(source: _JsSource, position: int) -> tuple[str, ...] | None:
    match source.enclosing(position):
        case [rules, owner, *_] if _JS_RULES_KEY.search(source.text, max(0, rules.start - 64), rules.start + 1):
            keys = [
                key.end()
                for key in _JS_FILES_KEY.finditer(source.text, owner.start, owner.end)
                if source.enclosing(key.start())[0] == owner
            ]
            return _js_string_array(source, keys[0]) if keys else ()
        case _:
            return None


def _js_string_array(source: _JsSource, start: int) -> tuple[str, ...] | None:
    value = next((span for span in source.brackets if span.start == start), None)
    if value is None or source.text[start] != "[":
        return None
    inner = source.text[start + 1 : value.end - 1]
    if _JS_TOKEN.sub(lambda token: "" if token.group()[0] in "\"'`/" else token.group(), inner).strip(" \t\r\n,"):
        return None
    return tuple(
        source.text[span.start + 1 : span.end - 1] for span in source.strings if start < span.start < value.end
    )


def _check_legacy_eslint_configs(root: Path, typescript_root: Path, files: Sequence[Path]) -> Iterator[Finding]:
    for path in _named(files, LEGACY_ESLINT_CONFIG_NAMES):
        yield Finding(
            Level.DRIFT,
            str(path.relative_to(root)),
            "ESLint config kept because `code-standards update` could not translate it; Standards lints with Oxlint",
            "doctor.typescript.legacy-eslint-config",
            f"port its repository overrides into {(typescript_root / OXLINT_ENTRYPOINT).relative_to(root)}, delete it "
            "with eslint.strict.* and eslint-suppressions.json, then rerun `code-standards update`",
        )


def _check_oxfmt_config(root: Path, typescript_root: Path) -> Iterator[Finding]:
    path = typescript_root / OXFMT_ENTRYPOINT
    if not path.is_file():
        yield Finding(
            Level.DRIFT,
            str(path.relative_to(root)),
            "the repository oxfmt config is missing",
            "doctor.typescript.oxfmt-config",
            "install the TypeScript peers and run `code-standards update`; it seeds the config from the current formatter",
        )
        return
    yield from _check_text_wiring(
        root,
        path,
        "oxfmt.strict.mts",
        "doctor.typescript.oxfmt-config",
        "spread createConfig() from ./oxfmt.strict.mts in the default export",
    )


def _check_node_linker(root: Path, typescript_root: Path) -> Iterator[Finding]:
    package_root = packagemanager.workspace_root(typescript_root, root)
    if (
        packagemanager.detect(package_root) is not packagemanager.PackageManager.YARN
        or packagemanager.yarn_variant(package_root) is not packagemanager.YarnVariant.BERRY
    ):
        return
    yarnrc = package_root / ".yarnrc.yml"
    settings = manifest.as_table(parse_yaml(_read(yarnrc))) if yarnrc.is_file() else {}
    if settings.get("nodeLinker", "pnp") != "pnp":
        return
    yield Finding(
        Level.DRIFT,
        str(yarnrc.relative_to(root)),
        "Yarn Plug'n'Play is not supported: Oxlint, oxfmt and tsgolint run from node_modules/.bin",
        "doctor.typescript.node-linker",
        "set `nodeLinker: node-modules` in .yarnrc.yml and run `yarn install`",
    )


class _PnpmPolicy(BaseModel):
    minimum_release_age: int = Field(default=0, alias="minimumReleaseAge")
    trust_policy: str = Field(default="off", alias="trustPolicy")
    trust_lockfile: bool = Field(default=False, alias="trustLockfile")


def _check_pnpm_trust_lockfile(root: Path, typescript_root: Path) -> Iterator[Finding]:
    package_root = packagemanager.workspace_root(typescript_root, root)
    workspace = package_root / "pnpm-workspace.yaml"
    if packagemanager.detect(package_root) is not packagemanager.PackageManager.PNPM or not workspace.is_file():
        return
    try:
        version = packagemanager.declared_version(package_root, packagemanager.PackageManager.PNPM)
        policy = _PnpmPolicy.model_validate(manifest.as_table(parse_yaml(_read(workspace))))
    except ValueError, yaml.YAMLError:
        return
    if (
        version is None
        or int(version.partition(".")[0]) < _PNPM_LOCKFILE_VERIFYING_MAJOR
        or policy.trust_lockfile
        or (policy.minimum_release_age <= 0 and policy.trust_policy == "off")
    ):
        return
    yield Finding(
        Level.WARN,
        str(workspace.relative_to(root)),
        "pnpm re-checks minimumReleaseAge and trustPolicy on frozen installs, so `pnpm install --frozen-lockfile` "
        "fails on the young managed Oxlint, oxfmt and tsrs versions until they age, and on the tsrs beta's trust "
        "downgrade for good",
        "doctor.typescript.pnpm-trust-lockfile",
        "set `trustLockfile: true` in pnpm-workspace.yaml so installs trust the lockfile `code-standards update` "
        "verified, or list the managed versions under minimumReleaseAgeExclude and trustPolicyExclude",
    )


def _check_python_wiring(root: Path, python_root: Path | None, adopted: manifest.Manifest) -> Iterator[Finding]:
    if python_root is None:
        return
    if "ruff" in adopted.configs:
        competing = [path for name in _STANDALONE_RUFF_CONFIG_NAMES if (path := python_root / name).is_file()]
        if competing:
            rendered = ", ".join(path.name for path in competing)
            yield Finding(
                Level.DRIFT,
                str(python_root.relative_to(root) or "."),
                f"standalone Ruff config(s) bypass pyproject.toml and the adopted chain: {rendered}",
                "doctor.ruff.ambiguous-config",
                "consolidate the standalone Ruff settings into pyproject.toml, remove them, then rerun doctor",
            )
        yield from _check_text_wiring(
            root,
            python_root / "pyproject.toml",
            ".ruff-strict.toml",
            "doctor.ruff.wiring",
            'add `extend = ".ruff-strict.toml"` under `[tool.ruff]`',
        )


def _check_pyright_wiring(root: Path, python_root: Path, files: Sequence[Path]) -> Iterator[Finding]:
    active = python_root / "pyrightconfig.json"
    entrypoint = active if active.is_file() else python_root / "pyproject.toml"
    managed = python_root / ".basedpyright-strict.json"
    chain = _pyright_managed_chain(root, entrypoint, managed)
    wired = entrypoint == active and chain is not None
    yield Finding(
        Level.OK if wired else Level.DRIFT,
        str(active.relative_to(root)),
        "inherits the managed .basedpyright-strict.json"
        if wired
        else "cannot establish managed inheritance from the automatically discovered pyrightconfig.json",
        "doctor.pyright.wiring",
        None if wired else "restore pyrightconfig.json with a local `extends` chain to `.basedpyright-strict.json`",
    )
    if chain is None:
        yield from check_pyright_deprecated(root, files)
        return
    yield from _check_pyright_policy(root, chain)
    yield from check_pyright_deprecated(root, tuple(path for path in files if path not in chain))


def _pyright_managed_chain(root: Path, active: Path, managed: Path) -> _PyrightChain | None:
    try:
        return _pyright_chain(root.resolve(), active, managed.resolve())
    except OSError, UnicodeError, ValueError, RecursionError:
        return None


def _pyright_chain(boundary: Path, current: Path, target: Path) -> _PyrightChain | None:
    chain: _PyrightChain = {}
    for _ in range(_MAX_PYRIGHT_CONFIGS):
        identity = current.resolve()
        if identity == target:
            return chain if current.is_file() else None
        if current in chain or not identity.is_relative_to(boundary):
            return None
        document = _pyright_document(current)
        parent = manifest.text_field(document, "extends")
        if parent is None:
            return None
        chain[current] = document
        current = Path(os.path.normpath(current.parent / parent.replace("\\", "/")))
    return None


def _pyright_document(path: Path) -> dict[str, JsonValue]:
    source = path.read_text(encoding="utf-8")
    if path.suffix == ".toml":
        tool = manifest.table_field(tomllib.loads(source), "tool")
        if "basedpyright" in tool and "pyright" in tool:
            return {}
        document = parse_json(json.dumps(tool.get("basedpyright", tool.get("pyright")), default=str))
    else:
        document = parse_jsonc(source)
    return document if isinstance(document, dict) else {}


def _check_pyright_policy(root: Path, chain: _PyrightChain) -> Iterator[Finding]:
    policy = _pyright_document(PYRIGHT_STRICT) | _pyright_document(BASEDPYRIGHT_STRICT)
    for path, document in chain.items():
        location = str(path.relative_to(root))
        yield from _pyright_policy_findings(location, document, policy)
        environments = document.get("executionEnvironments")
        if isinstance(environments, list):
            for index, environment in enumerate(environments):
                if isinstance(environment, dict):
                    yield from _pyright_policy_findings(
                        location, environment, policy, prefix=f"executionEnvironments[{index}]."
                    )


def _pyright_policy_findings(
    location: str, document: Mapping[str, JsonValue], policy: Mapping[str, JsonValue], *, prefix: str = ""
) -> Iterator[Finding]:
    for key, value in document.items():
        if _pyright_weakens_setting(key, value, policy.get(key)):
            setting = f"{prefix}{key}"
            yield Finding(
                Level.DRIFT,
                f"{location}: {setting}",
                f"sets `{setting}` to {value!r}, which weakens the managed Pyright policy",
                "doctor.pyright.weakens-policy",
                f"remove the local `{key}` setting to inherit the managed policy",
            )


def _pyright_weakens_setting(key: str, value: JsonValue, managed: JsonValue) -> bool:
    if key == "ignore":
        return isinstance(value, list) and bool(value)
    if key == "typeCheckingMode":
        return isinstance(value, str) and value != managed
    if key == "enableTypeIgnoreComments":
        return value is True and managed is False
    if key.startswith("strict"):
        return value is False and managed is True
    if not key.startswith("report"):
        return False
    actual = _pyright_diagnostic_level(value)
    floor = _pyright_diagnostic_level(managed)
    return actual is not None and floor is not None and actual < floor


def _pyright_diagnostic_level(value: JsonValue) -> int | None:
    match value:
        case bool():
            return _PYRIGHT_DIAGNOSTIC_LEVELS["error" if value else "none"]
        case str():
            return _PYRIGHT_DIAGNOSTIC_LEVELS.get(value)
        case _:
            return None


def _check_adopted_config(root: Path, name: str, destinations: Mapping[str, Path | None]) -> Iterator[Finding]:
    spec = _CONFIG_TARGETS.get(name)
    if spec is None:
        yield Finding(
            Level.DRIFT,
            manifest.MANIFEST_NAME,
            f"declares unknown config {name!r}",
            "doctor.config.unknown",
            "remove or correct the unknown config name in the adoption manifest",
        )
        return
    standard_source, _application_source, target_name, kind = spec
    destination = destinations[kind]
    if destination is None:
        return
    target = destination / target_name
    expected = CONFIGS_DIR / standard_source
    if not target.is_file():
        yield Finding(
            Level.DRIFT,
            str(target.relative_to(root)),
            f"declared {name} config is missing",
            "doctor.config.missing",
            "run `code-standards update`",
        )
    elif target.read_bytes() != expected.read_bytes():
        if is_link_like(target):
            linked = target.resolve(strict=False)
            yield Finding(
                Level.DRIFT,
                str(target.relative_to(root)),
                f"declared {name} config is a source-controlled link to {linked.relative_to(root) if linked.is_relative_to(root) else linked} and differs from the executing bundle",
                "doctor.config.source-drift",
                "update or rebase the Standards source checkout; automatic repair will not replace a source-controlled link",
            )
            return
        yield Finding(
            Level.DRIFT,
            str(target.relative_to(root)),
            f"declared {name} config differs from the installed bundle",
            "doctor.config.drift",
            "run `code-standards update`",
        )
    else:
        yield Finding(Level.OK, str(target.relative_to(root)), f"{name} config is current", "doctor.config.current")
    if name == "pyright":
        yield from _check_companion_configs(root, destination, PYTHON_COMPANION_CONFIGS)
    if name in manifest.TYPESCRIPT_CONFIGS:
        yield from _check_companion_configs(root, destination, TYPESCRIPT_COMPANION_CONFIGS)


def _check_companion_configs(
    root: Path, destination: Path, configs: Mapping[str, tuple[str, str]]
) -> Iterator[Finding]:
    for companion_name, (companion_source, companion_target) in configs.items():
        companion = destination / companion_target
        companion_expected = CONFIGS_DIR / companion_source
        if not companion.is_file():
            yield Finding(
                Level.DRIFT,
                str(companion.relative_to(root)),
                f"{companion_name} companion config is missing",
                "doctor.config.missing",
                "run `code-standards update`",
            )
        elif companion.read_bytes() != companion_expected.read_bytes():
            yield Finding(
                Level.DRIFT,
                str(companion.relative_to(root)),
                f"{companion_name} companion config differs from the installed bundle",
                "doctor.config.drift",
                "run `code-standards update`",
            )
        else:
            yield Finding(
                Level.OK,
                str(companion.relative_to(root)),
                f"{companion_name} companion config is current",
                "doctor.config.current",
            )


def _check_ci_gate(root: Path, *, state: _ManifestState | None) -> Iterator[Finding]:
    if _adopted_manifest(root, state) is None:
        return
    workflows = scaffold.standards_check_workflows(root)
    if workflows:
        rendered = ", ".join(path.relative_to(root).as_posix() for path in workflows)
        yield Finding(Level.OK, rendered, "runs the canonical Standards check", "doctor.ci.gate")
        return
    yield Finding(
        Level.DRIFT,
        ".github/workflows",
        "no blocking repository-wide workflow step runs `code-standards ... check`",
        "doctor.ci.gate",
        "run `code-standards show ci --output .github/workflows/standards.yml`",
    )


def _check_typescript_scripts(root: Path, packages: Sequence[Path]) -> Iterator[Finding]:
    for path in packages:
        if not path.is_file():
            continue
        try:
            scripts = _PackageScripts.model_validate_json(_read(path)).scripts
        except RecursionError, ValidationError:
            continue
        for name, command in sorted(scripts.items()):
            where = f"{path.relative_to(root)}: scripts.{name}"
            if _OXLINT_INVOCATION.search(command) and _WARNINGS_FAIL.search(command):
                yield Finding(
                    Level.DRIFT,
                    where,
                    "failing on warnings makes warning-stage Standards rules block the canonical lint command",
                    "doctor.typescript.warning-exit",
                    "remove --deny-warnings/--max-warnings 0; Standards owns warning-to-error promotion after corpus "
                    "evidence is clean",
                )
            if _is_tsc_type_check(name, command):
                yield Finding(
                    Level.WARN,
                    where,
                    "type-checks with tsc again; `code-standards check` already type-checks every project through tsrs",
                    "doctor.typescript.tsc",
                    "remove the script or run `tsrs --noEmit` with the same arguments",
                )


def _is_tsc_type_check(name: str, command: str) -> bool:
    if not _TSC_INVOCATION.search(command) or _TSC_BUILD.search(command):
        return False
    return bool(_TSC_TYPE_CHECK.search(command)) or any(word in name.lower() for word in ("type", "check", "tsc"))


def _check_next_type_checks(root: Path, configs: Sequence[Path]) -> Iterator[Finding]:
    for path in configs:
        if _NEXT_IGNORES_TYPE_ERRORS.search(_read(path)):
            continue
        yield Finding(
            Level.WARN,
            str(path.relative_to(root)),
            "`next build` re-runs the TypeScript check with tsc; `code-standards check` already type-checks with tsrs",
            "doctor.typescript.tsc",
            "set `typescript: { ignoreBuildErrors: true }` in the Next.js config",
        )


def _check_tsconfigs(root: Path, files: Sequence[Path]) -> Iterator[Finding]:
    projects = tsconfigs.read(files)
    documents = tsconfigs.with_local_parents(projects, root.resolve())
    extended = {parent for path, document in documents.items() for parent in tsconfigs.parents(path, document)}
    unreferenced = frozenset(tsconfigs.unreferenced_projects(projects))
    options = {
        path: compiler for path, document in documents.items() if (compiler := _compiler_options(document)) is not None
    }
    for path, document in sorted(projects.items()):
        if path not in options:
            continue
        where = str(path.relative_to(root))
        if options[path].base_url is not None:
            yield Finding(
                Level.DRIFT,
                where,
                "TypeScript 7 removed `baseUrl`; tsrs rejects this tsconfig and type-checks none of its files",
                "doctor.typescript.tsconfig",
                'remove `baseUrl` and write each `paths` target relative to the tsconfig, such as "./src/*"',
            )
        if path.name != tsconfigs.TSCONFIG_JSON and (path in extended or not tsconfigs.is_project(document)):
            continue
        resolved = _merged_compiler_options(path, documents, options)
        if document.get("files") != [] or "include" in document:
            yield from _check_tsconfig_strictness(where, resolved, production=_compiles_production(where, document))
        if path not in extended:
            yield from _check_tsconfig_project_wiring(
                path.name, where, resolved.options, unreferenced=path in unreferenced
            )


class _CompilerOptions(BaseModel):
    base_url: str | None = Field(default=None, alias="baseUrl")
    allow_importing_ts_extensions: bool | None = Field(default=None, alias="allowImportingTsExtensions")
    no_emit: bool | None = Field(default=None, alias="noEmit")
    emit_declaration_only: bool | None = Field(default=None, alias="emitDeclarationOnly")
    strict: StrictBool | None = None
    forbid_implicit_any: StrictBool | None = Field(default=None, alias="noImplicitAny")
    null_checks: StrictBool | None = Field(default=None, alias="strictNullChecks")
    function_types: StrictBool | None = Field(default=None, alias="strictFunctionTypes")
    bind_call_apply: StrictBool | None = Field(default=None, alias="strictBindCallApply")
    property_initialization: StrictBool | None = Field(default=None, alias="strictPropertyInitialization")
    unknown_catch_variables: StrictBool | None = Field(default=None, alias="useUnknownInCatchVariables")
    check_indexed_access: StrictBool | None = Field(default=None, alias="noUncheckedIndexedAccess")
    exact_optional_property_types: StrictBool | None = Field(default=None, alias="exactOptionalPropertyTypes")
    require_override: StrictBool | None = Field(default=None, alias="noImplicitOverride")
    enforce_index_signature_brackets: StrictBool | None = Field(
        default=None, alias="noPropertyAccessFromIndexSignature"
    )
    erasable_syntax_only: StrictBool | None = Field(default=None, alias="erasableSyntaxOnly")


_TS_STRICT_FLAGS: Final = (
    "strict",
    "noImplicitAny",
    "strictNullChecks",
    "strictFunctionTypes",
    "strictBindCallApply",
    "strictPropertyInitialization",
    "useUnknownInCatchVariables",
    "noUncheckedIndexedAccess",
    "exactOptionalPropertyTypes",
    "noImplicitOverride",
    "noPropertyAccessFromIndexSignature",
)
_TS_PRESET_FLAGS: Final = (*_TS_STRICT_FLAGS, "erasableSyntaxOnly")
_TS_BELOW_PRESET_FLAGS: Final = (
    "noUncheckedIndexedAccess",
    "exactOptionalPropertyTypes",
    "noPropertyAccessFromIndexSignature",
    "erasableSyntaxOnly",
)
_MANAGED_TSCONFIGS: Final = frozenset(
    {
        "@sarj/tsconfig/base.json",
        "@sarj/tsconfig/strict.json",
        "@sarj/tsconfig/react.json",
        "@sarj/tsconfig/next.json",
    }
)


class _TsConfig(BaseModel):
    model_config = ConfigDict(frozen=True)
    compiler_options: _CompilerOptions = Field(default_factory=_CompilerOptions, alias="compilerOptions")


@dataclass(frozen=True)
class _ResolvedCompilerOptions:
    options: _CompilerOptions
    strictness_resolved: bool


def _compiler_options(document: Mapping[str, JsonValue]) -> _CompilerOptions | None:
    try:
        return _TsConfig.model_validate(document).compiler_options
    except ValidationError:
        return None


def _merged_compiler_options(
    path: Path, documents: Mapping[Path, Mapping[str, JsonValue]], options: Mapping[Path, _CompilerOptions]
) -> _ResolvedCompilerOptions:
    merged: dict[str, JsonValue] = {}
    strictness_resolved = True
    for current in _tsconfig_chain(path, documents, frozenset()):
        match current:
            case Path() if current in options:
                merged.update(options[current].model_dump(exclude_unset=True, by_alias=True))
            case str() if current in _MANAGED_TSCONFIGS:
                merged.update(dict.fromkeys(_TS_PRESET_FLAGS, True))
            case _:
                strictness_resolved = False
                for flag in _TS_PRESET_FLAGS:
                    merged.pop(flag, None)
    return _ResolvedCompilerOptions(_CompilerOptions.model_validate(merged), strictness_resolved)


def _compiles_production(where: str, document: Mapping[str, JsonValue]) -> bool:
    inputs = [item for key in ("include", "files") for item in manifest.list_field(document, key)]
    return not _NON_PRODUCTION_PATH.search(where) and not (
        inputs and all(isinstance(item, str) and _NON_PRODUCTION_PATH.search(item) for item in inputs)
    )


def _check_tsconfig_strictness(
    where: str, resolved: _ResolvedCompilerOptions, *, production: bool
) -> Iterator[Finding]:
    settings: Mapping[str, JsonValue] = resolved.options.model_dump(by_alias=True)
    disabled = [f"`{flag}`" for flag in _TS_STRICT_FLAGS if settings[flag] is False]
    if disabled:
        yield Finding(
            Level.DRIFT,
            where,
            f"tsconfig disables strict type checking via {', '.join(disabled)}",
            "doctor.typescript.tsconfig",
            "remove the false overrides or set the listed compiler options to true",
        )
    elif resolved.strictness_resolved and resolved.options.strict is not True:
        yield Finding(
            Level.DRIFT,
            where,
            "tsconfig does not explicitly enable strict type checking",
            "doctor.typescript.tsconfig",
            "set `strict: true` in compilerOptions or extend `@sarj/tsconfig/strict.json`",
        )
    below = [
        f"`{flag}`" for flag in _TS_BELOW_PRESET_FLAGS if settings[flag] is not True and f"`{flag}`" not in disabled
    ]
    if resolved.strictness_resolved and below and production:
        yield Finding(
            Level.WARN,
            where,
            f"tsconfig leaves {', '.join(below)} off although `@sarj/tsconfig/base.json` enables them",
            "doctor.typescript.tsconfig-below-preset",
            "extend `@sarj/tsconfig/base.json`, or set the listed compiler options to true",
        )


def _check_tsconfig_project_wiring(
    filename: str, where: str, options: _CompilerOptions, *, unreferenced: bool
) -> Iterator[Finding]:
    if (
        options.allow_importing_ts_extensions is True
        and options.no_emit is not True
        and options.emit_declaration_only is not True
    ):
        yield Finding(
            Level.DRIFT,
            where,
            "`allowImportingTsExtensions` requires `noEmit` or `emitDeclarationOnly`; tsrs rejects this tsconfig",
            "doctor.typescript.tsconfig",
            "set `noEmit: true` (or `emitDeclarationOnly: true`) in compilerOptions",
        )
    if unreferenced:
        yield Finding(
            Level.WARN,
            where,
            "Oxlint type-checks tsconfig.json projects and their references only; this project's files are "
            "checked with an inferred program instead",
            "doctor.typescript.tsconfig",
            f'add {{"path": "./{filename}"}} to the `references` of the nearest tsconfig.json '
            f"({tsconfigs.REFERENCE_RULE}), or delete it",
        )


def _tsconfig_chain(
    path: Path, documents: Mapping[Path, Mapping[str, JsonValue]], seen: frozenset[Path]
) -> Iterator[Path | str | None]:
    document = documents.get(path)
    if document is None or path in seen:
        yield None
        return
    for parent in tsconfigs.inheritance(path, document):
        match parent:
            case Path():
                yield from _tsconfig_chain(parent, documents, seen | {path})
            case str():
                yield parent
    yield path


def _nested_oxlint_configs(typescript_root: Path, active_entrypoint: Path, files: Sequence[Path]) -> tuple[Path, ...]:
    return tuple(
        sorted(
            path
            for path in _named(files, OXLINT_CONFIG_NAMES)
            if path != active_entrypoint and not oxlint_wiring_reaches_strict(path, typescript_root)
        )
    )


def _manifest_destination(root: Path, value: str) -> Path | None:
    try:
        destination = (root / value).resolve()
        destination.relative_to(root.resolve())
    except OSError, ValueError:
        destination = None
    if destination is None or not destination.is_dir():
        return None
    return destination


def _check_text_wiring(
    root: Path,
    path: Path,
    needle: str,
    finding_id: str,
    remediation: str,
) -> Iterator[Finding]:
    if not path.is_file():
        yield Finding(Level.DRIFT, str(path.relative_to(root)), "wiring file is missing", finding_id, remediation)
        return
    text = _read(path)
    if needle not in text:
        yield Finding(Level.DRIFT, str(path.relative_to(root)), f"does not reference {needle}", finding_id, remediation)
    else:
        yield Finding(Level.OK, str(path.relative_to(root)), f"references {needle}", finding_id)


def _check_typescript_peer_set(root: Path, typescript_root: Path) -> Iterator[Finding]:
    package_root = packagemanager.workspace_root(typescript_root, root)
    package_json = package_root / "package.json"
    if not package_json.is_file():
        yield Finding(
            Level.DRIFT,
            str(package_json.relative_to(root)),
            "package.json is missing for the declared TypeScript project",
            "doctor.typescript.package",
            "restore package.json or correct dest.typescript",
        )
        return
    try:
        parsed: object = parse_json(_read(package_json))
    except json.JSONDecodeError as exc:
        yield Finding(
            Level.DRIFT,
            str(package_json.relative_to(root)),
            f"invalid package.json at line {exc.lineno}, column {exc.colno}: {exc.msg}",
            "doctor.package-json.invalid",
            "repair package.json, then rerun doctor",
        )
        return
    except RecursionError:
        yield Finding(
            Level.DRIFT,
            str(package_json.relative_to(root)),
            "invalid package.json: document nesting is too deep",
            "doctor.package-json.invalid",
            "repair package.json, then rerun doctor",
        )
        return
    document = manifest.as_table(parsed)
    if not isinstance(parsed, dict):
        yield Finding(
            Level.DRIFT,
            str(package_json.relative_to(root)),
            f"package.json must contain a JSON object, found {type(parsed).__name__}",
            "doctor.package-json.invalid",
            "repair package.json, then rerun doctor",
        )
        return
    declared: dict[str, object] = {}
    for key in ("dependencies", "devDependencies"):
        declared.update(manifest.table_field(document, key))
    for name, expected in sorted(manifest.typescript_peers().items()):
        actual = declared.get(name)
        if isinstance(actual, str) and _is_exact_pin(actual, expected):
            continue
        yield Finding(
            Level.DRIFT,
            f"{package_json.relative_to(root)}: {name}",
            f"expected exact tested peer {expected}, found {actual!r}",
            "doctor.typescript.peer",
            "run `code-standards update`",
        )

    client = packagemanager.detect(package_root)
    overrides = packagemanager.overrides_for(client)
    pnpm_workspace = package_root / "pnpm-workspace.yaml"
    if client is packagemanager.PackageManager.PNPM:
        if not pnpm_workspace.is_file():
            yield Finding(
                Level.DRIFT,
                str(pnpm_workspace.relative_to(root)),
                "required pnpm 11 workspace policy is missing",
                "doctor.typescript.override",
                "run `code-standards update`",
            )
            return
        workspace_text = _read(pnpm_workspace)
        values = packagemanager.pnpm_workspace_values(workspace_text)
        if all(values.get(key) == str(value) for key, value in overrides.entries.items()):
            return
        yield Finding(
            Level.DRIFT,
            str(pnpm_workspace.relative_to(root)),
            "required pnpm peer override is missing",
            "doctor.typescript.override",
            "run `code-standards update`",
        )
        return
    table: Mapping[str, object] = document
    for key in overrides.key_path:
        table = manifest.table_field(table, key)
    if not _contains_expected_mapping(table, overrides.entries):
        yield Finding(
            Level.DRIFT,
            str(package_json.relative_to(root)),
            f"required {client} peer override is missing",
            "doctor.typescript.override",
            "run `code-standards update`",
        )


def _contains_expected_mapping(
    actual: Mapping[str, object],  # sarj-noqa: SARJ528 -- Native policy values remain opaque.
    expected: Mapping[str, packagemanager.OverrideValue],
) -> bool:
    for key, expected_value in expected.items():
        actual_value = actual.get(key)
        if isinstance(expected_value, dict) and expected_value:
            actual_table = manifest.as_table(actual_value)
            if not actual_table or not _contains_expected_mapping(actual_table, expected_value):
                return False
        elif actual_value != expected_value:
            return False
    return True


def _is_exact_pin(pinned: str, expected: str) -> bool:
    normalized = pinned.strip()
    if normalized.startswith("=="):
        normalized = normalized[2:].strip()
    elif normalized.startswith("="):
        normalized = normalized[1:].strip()
    return normalized == expected


def _package_json_pin_text(text: str) -> str | None:
    parsed: object = parse_json(text)
    package_json = manifest.as_table(parsed)
    for field in ("dependencies", "devDependencies"):
        pinned = manifest.as_table(package_json.get(field)).get(_SARJ_PLUGIN)
        if isinstance(pinned, str):
            return pinned
    return None


def _candidate_files(files: Sequence[Path], suffixes: Sequence[str]) -> Iterator[Path]:
    wanted = frozenset(suffixes)
    for path in files:
        if path.suffix.lower() in wanted:
            yield path


def _walk(root: Path, *, name_filter: Callable[[str], bool] | None = None) -> tuple[Path, ...]:
    reused = _REUSED_WALK.get()
    if reused is not None and reused.root == root.resolve():
        return reused.walked if name_filter is None else tuple(path for path in reused.walked if name_filter(path.name))
    git = shutil.which("git")
    try:
        completed = (
            subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed Git executable and argv.
                (git, "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard", "-z"),
                check=False,
                capture_output=True,
                env=_git_environment(),
                shell=False,
                timeout=_GIT_DISCOVERY_TIMEOUT.total_seconds(),
            )
            if git is not None
            else None
        )
    except OSError, subprocess.TimeoutExpired:
        completed = None
    if completed is not None and completed.returncode == 0:
        return _git_discovered_files(root, completed.stdout, name_filter=name_filter)
    return _filesystem_walk(root, name_filter=name_filter)


def _filesystem_walk(root: Path, *, name_filter: Callable[[str], bool] | None) -> tuple[Path, ...]:
    found: list[Path] = []
    for parent, directories, names in os.walk(root):
        here = Path(parent)
        directories[:] = sorted(
            name
            for name in directories
            if name not in _SKIP_DIRS and not (here.name in _SKILL_ARTIFACT_ROOTS and name == "skills")
        )
        found.extend(
            path
            for name in sorted(names)
            if (name_filter is None or name_filter(name)) and not (path := here / name).is_symlink() and path.is_file()
        )
    return tuple(found)


def _git_discovered_files(root: Path, output: bytes, *, name_filter: Callable[[str], bool] | None) -> tuple[Path, ...]:
    root_str = str(root)
    root_prefix = root_str if root_str.endswith(os.sep) else f"{root_str}{os.sep}"
    posix_sort = os.sep == "/" and os.path.normcase("A") == "A"
    entries: list[_DiscoveredFile] = []
    for raw in output.split(b"\0"):
        if name_filter is not None and not name_filter(
            raw.rsplit(b"/", 1)[-1].decode("utf-8", errors="surrogateescape")
        ):
            continue
        discovered = _git_discovered_entry(raw, root_prefix=root_prefix, posix_sort=posix_sort)
        if discovered is not None:
            entries.append(discovered)
    if posix_sort:
        entries.sort(key=itemgetter(0))
        return tuple(Path(item.full_path) for item in entries)
    return tuple(sorted(Path(item.full_path) for item in entries))


class _DiscoveredFile(NamedTuple):
    parts: tuple[str, ...]
    full_path: str


def _git_discovered_entry(raw: bytes, *, root_prefix: str, posix_sort: bool) -> _DiscoveredFile | None:
    if not raw:
        return None
    rel_text = raw.decode("utf-8", errors="surrogateescape")
    parts = rel_text.split("/")
    if not _SKIP_DIRS.isdisjoint(parts) or (
        (".agents" in parts or ".claude" in parts) and "skills" in parts and _parts_are_skill_artifact(parts)
    ):
        return None
    full_str = root_prefix + (rel_text if posix_sort else rel_text.replace("/", os.sep))
    try:
        mode = os.lstat(full_str).st_mode
    except OSError:
        return None
    return _DiscoveredFile(tuple(parts), full_str) if stat.S_ISREG(mode) else None


def _parts_are_skill_artifact(parts: Sequence[str]) -> bool:
    return any(parent in _SKILL_ARTIFACT_ROOTS and child == "skills" for parent, child in pairwise(parts))


def _read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _read(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return ""


def parse_pins(text: str) -> dict[str, str]:
    return {match.group("name"): match.group("version") for match in _PIN.finditer(text)}


def parse_revs(text: str) -> list[str]:
    return [match.group("rev") for match in _REV.finditer(text)]
