from dataclasses import dataclass, field
from enum import StrEnum
import re
import shlex
from typing import TYPE_CHECKING, Final, final, override

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import (
    CACHE_ACTIONS,
    COMMAND_PREFIX_WORDS,
    GITHUB_EXPR,
    YAML_NULL_TAG,
    WorkflowTargetKind,
    is_env_assignment,
    is_github_expression,
    iter_shell_clauses,
    mapping_sequence,
    mapping_value,
    normalize_executable,
    normalize_flag,
    redirection_step,
    step_is_disabled,
    strip_command_prefixes,
    target_kind,
    uses_action,
    with_input_node,
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


class _PythonPackageManager(StrEnum):
    PIP = "pip"
    POETRY = "poetry"
    PIPENV = "pipenv"


_CODE = "SARJ367"
_WORKFLOW = ".github/workflows/ci.yml"
_SETUP_PYTHON_ACTIONS: Final = frozenset({"actions/setup-python"})
_PYTHON_CACHE_PATH_HINT: Final = re.compile(
    r"(?:pip|poetry|pypoetry|pipenv|virtualenv|venv|site-packages|cache[-_]dir"
    r"|steps\.[A-Za-z0-9_-]+\.outputs\.|inputs\.[A-Za-z0-9_-]+)",
    re.IGNORECASE,
)
_LOCAL_PYTHON_CACHE_ACTION: Final = re.compile(
    r"^\./\.github/actions/.*(?:cache|python|pip|poetry|pipenv)", re.IGNORECASE
)
_PIP_EXECUTABLES: Final = re.compile(r"^pip(?:3(?:\.\d+)?)?$")
_PYTHON_EXECUTABLES: Final = re.compile(r"^(?:python(?:3(?:\.\d+)?)?|py)$")
_PYTHON_VALUED_FLAGS: Final = frozenset({"-W", "-X", "--check-hash-based-pycs"})
_PYTHON_TERMINATOR_FLAGS: Final = frozenset({"-c", "-", "--"})
_PIP_SKIP_FLAGS: Final = frozenset(
    {
        "-h",
        "--help",
        "-V",
        "--version",
        "--no-cache-dir",
        "--no-index",
        "--dry-run",
        "--report",
    }
)
_PIP_FILE_FLAGS: Final = frozenset({"-r", "--requirement", "-c", "--constraint", "-e", "--editable", "--group"})
_PIP_SHORT_FILE_CHARS: Final = frozenset({"r", "c", "e"})
_PIP_VALUED_FLAGS: Final = frozenset(
    {
        "-r",
        "--requirement",
        "-c",
        "--constraint",
        "-e",
        "--editable",
        "--group",
        "-t",
        "--target",
        "--platform",
        "--python-version",
        "--implementation",
        "--abi",
        "-i",
        "--index-url",
        "--extra-index-url",
        "-f",
        "--find-links",
        "--root",
        "--prefix",
        "--src",
        "--upgrade-strategy",
        "--global-option",
        "--config-settings",
        "-C",
        "--no-binary",
        "--only-binary",
        "--cache-dir",
        "--log",
        "--log-file",
        "--proxy",
        "--retries",
        "--timeout",
        "--trusted-host",
        "--cert",
        "--client-cert",
        "--keyring-provider",
        "--python",
        "--root-user-action",
        "--progress-bar",
        "--exists-action",
        "--use-feature",
        "--use-deprecated",
    }
)
_POETRY_SKIP_FLAGS: Final = frozenset({"-h", "--help", "-V", "--version", "--dry-run", "--only-root", "--no-cache"})
_POETRY_VALUED_FLAGS: Final = frozenset({"-C", "--directory", "-P", "--project"})
_PIPENV_SKIP_FLAGS: Final = frozenset({"-h", "--help", "--version"})
_PIPENV_VALUED_FLAGS: Final = frozenset(
    {"--python", "--pypi-mirror", "--categories", "--extra-pip-args", "-r", "--requirements"}
)
_ARCHIVE_SUFFIXES: Final = (".whl", ".tar.gz", ".tgz", ".zip", ".tar.bz2", ".tar.xz")
_SHORT_FLAG_LEN: Final = 2
_TRUTHY_ENV_VALUES: Final = frozenset({"1", "true", "yes", "on"})
_VALID_CACHE_PMS: Final = frozenset({pm.value for pm in _PythonPackageManager})

_UNCACHED_WORKFLOW = (
    "on: push\n"
    "jobs:\n"
    "  test:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 10\n"
    "    steps:\n"
    "      - uses: actions/checkout@v4\n"
    "      - uses: actions/setup-python@v5\n"
    "        with:\n"
    "          python-version: '3.14'\n"
    "      - run: python -m pip install -r requirements.txt\n"
)
_CACHED_WORKFLOW = (
    "on: push\n"
    "jobs:\n"
    "  test:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 10\n"
    "    steps:\n"
    "      - uses: actions/checkout@v4\n"
    "      - uses: actions/setup-python@v5\n"
    "        with:\n"
    "          python-version: '3.14'\n"
    "          cache: pip\n"
    "          cache-dependency-path: requirements.txt\n"
    "      - run: python -m pip install -r requirements.txt\n"
)


@dataclass(frozen=True, slots=True)
class _StepOwner:
    env_node: Node | None
    steps_node: Node | None


@dataclass(slots=True)
class _JobCacheState:
    active_setup: ScalarNode | None = None
    all_cached: bool = False
    cached_pms: set[str] = field(default_factory=set)
    segment_installed_pms: set[_PythonPackageManager] = field(default_factory=set)
    segment_all_cached: bool = False


@dataclass(frozen=True, slots=True)
class _PipFlagOutcome:
    skip_command: bool = False
    marks_file_source: bool = False
    advance: int = 1


@final
class WorkflowSetupPythonCache(Rule):
    id = "workflow-setup-python-cache"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Configure a package-manager cache when actions/setup-python precedes Python dependency installation.",
        rationale=(
            "Calling actions/setup-python without a cache before pip install (from requirements, constraints, "
            "editable, or project files), poetry install, or pipenv install re-downloads and rebuilds wheels from "
            "PyPI on every CI run. Setting with.cache on actions/setup-python (or restoring the package cache with "
            "actions/cache) reuses downloaded wheels across runs and cuts wall time and registry traffic."
        ),
        remediation=(
            "Set with.cache to pip, poetry, or pipenv on actions/setup-python (after actions/checkout, with "
            "cache-dependency-path when the requirements or lock file lives outside the default root paths), "
            "or restore the package cache directory with actions/cache before the install step. When using "
            "with.cache: poetry or pipenv on actions/setup-python, install poetry or pipenv before "
            "actions/setup-python."
        ),
        category=RuleCategory.PERFORMANCE,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(
            ".github/workflows/*.yml",
            ".github/workflows/*.yaml",
            ".github/actions/**/action.yml",
            ".github/actions/**/action.yaml",
        ),
        references=(
            "https://github.com/actions/setup-python#caching-packages-dependencies",
            "https://docs.github.com/en/actions/use-cases-and-examples/building-and-testing/building-and-testing-python#caching-dependencies",
        ),
        examples={
            "uncached-setup-python": RuleExample(
                title="actions/setup-python omits cache before pip install -r",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _UNCACHED_WORKFLOW},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "cached-setup-python": RuleExample(
                title="actions/setup-python configures with.cache before pip install -r",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _CACHED_WORKFLOW},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Checks actions/setup-python steps followed by inline shell pip install (with -r/--requirement, "
                "-c/--constraint, -e/--editable, --group, or a local project path), poetry install, or pipenv "
                "install/sync commands within the same job or composite action. Ad-hoc single-tool pip installs "
                "(such as pip install --upgrade pip or pip install ruff), local wheel-only installs, uv pip install, "
                "--no-cache-dir, PIP_NO_CACHE_DIR=1, and --no-index commands are not flagged."
            ),
            (
                "Does not inspect external scripts invoked from run steps, and relies on path hints when matching "
                "explicit actions/cache steps."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if (kind := target_kind(path)) is None or "setup-python" not in source.lower():
            return []
        try:
            root = compose_yaml(source)
        except yaml.YAMLError:
            return []
        if not isinstance(root, MappingNode):
            return []
        workflow_no_cache = bool(_env_disables_pip_cache(mapping_value(root, "env")))
        findings: list[Finding] = []
        for owner in _step_owners(root, kind):
            job_override = _env_disables_pip_cache(owner.env_node)
            job_no_cache = workflow_no_cache if job_override is None else job_override
            findings.extend(_check_steps(path, owner.steps_node, pip_no_cache_default=job_no_cache))
        return findings


def _step_owners(root: MappingNode, kind: WorkflowTargetKind) -> list[_StepOwner]:
    if kind is WorkflowTargetKind.ACTION:
        runs = mapping_value(root, "runs")
        if not isinstance(runs, MappingNode):
            return []
        return [_StepOwner(env_node=None, steps_node=mapping_value(runs, "steps"))]
    jobs = mapping_value(root, "jobs")
    if not isinstance(jobs, MappingNode):
        return []
    return [
        _StepOwner(env_node=mapping_value(job, "env"), steps_node=mapping_value(job, "steps"))
        for _, job in mapping_items(jobs)
        if isinstance(job, MappingNode)
    ]


def _check_steps(path: Path, steps_node: Node | None, *, pip_no_cache_default: bool) -> list[Finding]:
    state = _JobCacheState()
    findings: list[Finding] = []
    for step in mapping_sequence(steps_node):
        if step_is_disabled(step):
            continue
        if (uses_node := uses_action(step, _SETUP_PYTHON_ACTIONS)) is not None:
            _flush_segment(path, state, findings)
            state.active_setup = uses_node
            state.segment_installed_pms.clear()
            state.segment_all_cached = state.all_cached
            _record_setup_python_cache(step, state)
            continue
        _update_non_setup_cache_state(step, state)
        run_node = mapping_value(step, "run")
        if not isinstance(run_node, ScalarNode) or state.active_setup is None or state.segment_all_cached:
            continue
        step_override = _env_disables_pip_cache(mapping_value(step, "env"))
        step_no_cache = pip_no_cache_default if step_override is None else step_override
        state.segment_installed_pms.update(_detect_install_pms(scalar_text(run_node), pip_no_cache=step_no_cache))
    _flush_segment(path, state, findings)
    return findings


def _flush_segment(path: Path, state: _JobCacheState, findings: list[Finding]) -> None:
    if (
        state.active_setup is None
        or state.segment_all_cached
        or not state.segment_installed_pms
        or any(pm.value in state.cached_pms for pm in state.segment_installed_pms)
    ):
        return
    findings.append(
        Finding(
            path,
            state.active_setup.start_mark.line + 1,
            _CODE,
            "actions/setup-python runs before installing Python dependencies without a package cache; "
            "set with.cache (and cache-dependency-path for non-root dependency files) or restore the "
            "package cache with actions/cache.",
        )
    )


def _env_disables_pip_cache(env_node: Node | None) -> bool | None:
    if not isinstance(env_node, MappingNode):
        return None
    for key, value in reversed(mapping_items(env_node)):
        if scalar_text(key).upper() == "PIP_NO_CACHE_DIR" and isinstance(value, ScalarNode):
            if value.tag == YAML_NULL_TAG:
                return False
            return scalar_text(value).strip().lower() in _TRUTHY_ENV_VALUES
    return None


def _update_non_setup_cache_state(step: MappingNode, state: _JobCacheState) -> None:
    if not _step_restores_python_cache(step):
        return
    state.all_cached = True
    if not state.segment_installed_pms:
        state.segment_all_cached = True


def _step_restores_python_cache(step: MappingNode) -> bool:
    if uses_action(step, CACHE_ACTIONS) is not None:
        path_node = with_input_node(step, "path")
        return path_node is None or (
            isinstance(path_node, ScalarNode) and _PYTHON_CACHE_PATH_HINT.search(scalar_text(path_node)) is not None
        )
    raw_uses = mapping_value(step, "uses")
    return (
        isinstance(raw_uses, ScalarNode)
        and _LOCAL_PYTHON_CACHE_ACTION.search(scalar_text(raw_uses).strip()) is not None
    )


def _record_setup_python_cache(step: MappingNode, state: _JobCacheState) -> None:
    cache_node = with_input_node(step, "cache")
    if isinstance(cache_node, ScalarNode) and cache_node.tag != YAML_NULL_TAG:
        cache_value = scalar_text(cache_node).strip()
        if not cache_value:
            return
        if is_github_expression(cache_value):
            state.all_cached = True
            state.segment_all_cached = True
        elif (lowered := cache_value.lower()) in _VALID_CACHE_PMS:
            state.cached_pms.add(lowered)


def _detect_install_pms(script: str, *, pip_no_cache: bool) -> frozenset[_PythonPackageManager]:
    return frozenset(
        pm
        for clause in iter_shell_clauses(script)
        if (pm := _clause_install_pm(clause, pip_no_cache=pip_no_cache)) is not None
    )


def _clause_install_pm(clause: str, *, pip_no_cache: bool) -> _PythonPackageManager | None:
    normalized = GITHUB_EXPR.sub("__EXPR__", clause)
    try:
        raw_words = shlex.split(normalized)
    except ValueError:
        raw_words = normalized.split()
    inline_override = _inline_disables_pip_cache(raw_words)
    effective_no_cache = pip_no_cache if inline_override is None else inline_override
    words = strip_command_prefixes(raw_words)
    if not words:
        return None
    exe = normalize_executable(words[0])
    if exe == "poetry":
        return _PythonPackageManager.POETRY if _is_poetry_install(words[1:]) else None
    if exe == "pipenv":
        return _PythonPackageManager.PIPENV if _is_pipenv_install(words[1:]) else None
    if _PIP_EXECUTABLES.match(exe) is not None:
        return None if effective_no_cache else _classify_pip_args(words[1:])
    if _PYTHON_EXECUTABLES.match(exe) is not None and (pip_args := _extract_python_m_pip_args(words[1:])) is not None:
        return None if effective_no_cache else _classify_pip_args(pip_args)
    return None


def _inline_disables_pip_cache(words: Sequence[str]) -> bool | None:
    result: bool | None = None
    for word in words:
        if is_env_assignment(word):
            name, _, val = word.partition("=")
            if name.upper() == "PIP_NO_CACHE_DIR":
                result = val.strip().lower() in _TRUTHY_ENV_VALUES
            continue
        if word in COMMAND_PREFIX_WORDS:
            continue
        break
    return result


def _extract_python_m_pip_args(args: Sequence[str]) -> list[str] | None:
    index = 0
    while index < len(args):
        word = args[index]
        if word in _PYTHON_TERMINATOR_FLAGS or not word.startswith("-"):
            return None
        if word == "-m":
            return _pip_args_after_module(args[index + 1 :])
        if not word.startswith("--") and "m" in word[1:]:
            return _pip_args_from_bundled_m(word, args[index + 1 :])
        flag = normalize_flag(word)
        index += 2 if "=" not in word and flag in _PYTHON_VALUED_FLAGS and index + 1 < len(args) else 1
    return None


def _pip_args_after_module(rest: Sequence[str]) -> list[str] | None:
    if rest and _PIP_EXECUTABLES.match(rest[0].lower()) is not None:
        return list(rest[1:])
    return None


def _pip_args_from_bundled_m(word: str, rest: Sequence[str]) -> list[str] | None:
    _, _, after_m = word[1:].partition("m")
    if after_m:
        return list(rest) if _PIP_EXECUTABLES.match(after_m.lower()) is not None else None
    return _pip_args_after_module(rest)


def _classify_pip_args(args: Sequence[str]) -> _PythonPackageManager | None:
    subcmd: str | None = None
    has_file_source = False
    index = 0
    while index < len(args):
        word = args[index]
        if word == "--":
            has_file_source = has_file_source or (subcmd == "install" and _any_local_project_target(args[index + 1 :]))
            break
        if (redir := redirection_step(word, has_next=index + 1 < len(args))) > 0:
            index += redir
            continue
        if word.startswith("-"):
            outcome = _consume_pip_flag(word, has_next=index + 1 < len(args))
            if outcome.skip_command:
                return None
            has_file_source = has_file_source or outcome.marks_file_source
            index += outcome.advance
            continue
        if subcmd is not None:
            has_file_source = has_file_source or _is_local_project_target(word)
        elif (subcmd := word.lower()) != "install":
            return None
        index += 1
    return _PythonPackageManager.PIP if subcmd == "install" and has_file_source else None


def _any_local_project_target(items: Sequence[str]) -> bool:
    return any(_is_local_project_target(item) for item in items)


def _consume_pip_flag(word: str, *, has_next: bool) -> _PipFlagOutcome:
    flag = normalize_flag(word)
    if flag in _PIP_SKIP_FLAGS:
        return _PipFlagOutcome(skip_command=True)
    if flag in _PIP_FILE_FLAGS:
        advance = 2 if "=" not in word and has_next else 1
        return _PipFlagOutcome(marks_file_source=True, advance=advance)
    if not word.startswith("--") and len(word) > _SHORT_FLAG_LEN:
        return _consume_pip_short_bundle(word, has_next=has_next)
    advance = 2 if "=" not in word and flag in _PIP_VALUED_FLAGS and has_next else 1
    return _PipFlagOutcome(advance=advance)


def _consume_pip_short_bundle(word: str, *, has_next: bool) -> _PipFlagOutcome:
    chars = word[1:]
    for idx, ch in enumerate(chars):
        if ch in _PIP_SHORT_FILE_CHARS:
            consumes_next_word = idx == len(chars) - 1 and has_next
            return _PipFlagOutcome(marks_file_source=True, advance=2 if consumes_next_word else 1)
    return _PipFlagOutcome(advance=1)


def _is_local_project_target(word: str) -> bool:
    if word.lower().endswith(_ARCHIVE_SUFFIXES):
        return False
    return word == "." or word.startswith((".[", "./", "../", ".\\", "..\\"))


def _is_poetry_install(args: Sequence[str]) -> bool:
    subcmd: str | None = None
    index = 0
    while index < len(args):
        word = args[index]
        if (redir := redirection_step(word, has_next=index + 1 < len(args))) > 0:
            index += redir
            continue
        if word.startswith("-"):
            flag = normalize_flag(word)
            if flag in _POETRY_SKIP_FLAGS:
                return False
            index += 2 if "=" not in word and flag in _POETRY_VALUED_FLAGS and index + 1 < len(args) else 1
            continue
        if subcmd is None:
            subcmd = word.lower()
            if subcmd != "install":
                return False
        index += 1
    return subcmd == "install"


def _is_pipenv_install(args: Sequence[str]) -> bool:
    subcmd: str | None = None
    index = 0
    while index < len(args):
        word = args[index]
        if (redir := redirection_step(word, has_next=index + 1 < len(args))) > 0:
            index += redir
            continue
        if word.startswith("-"):
            flag = normalize_flag(word)
            if flag in _PIPENV_SKIP_FLAGS:
                return False
            index += 2 if "=" not in word and flag in _PIPENV_VALUED_FLAGS and index + 1 < len(args) else 1
            continue
        if subcmd is None:
            subcmd = word.lower()
            if subcmd not in {"install", "sync"}:
                return False
        index += 1
    return subcmd in {"install", "sync"}
