from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import PurePosixPath
import re
import shlex
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from pydantic import NonNegativeInt
import yaml
from yaml.nodes import MappingNode, Node, ScalarNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import (
    WorkflowTargetKind,
    find_heredoc_delimiter,
    is_github_expression,
    mapping_sequence,
    mapping_value,
    strip_inline_comment,
    target_kind,
    uses_action,
    with_input_node,
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path


class _PackageManager(StrEnum):
    NPM = "npm"
    YARN = "yarn"
    PNPM = "pnpm"


_CODE = "SARJ361"
_WORKFLOW = ".github/workflows/ci.yml"
_YAML_NULL_TAG = "tag:yaml.org,2002:null"
_SETUP_NODE_ACTIONS: Final = frozenset({"actions/setup-node"})
_CACHE_ACTIONS: Final = frozenset(
    {
        "actions/cache",
        "actions/cache/restore",
        "blacksmith/cache",
        "buildjet/cache",
        "runs-on/cache",
    }
)
_BUNDLED_CACHE_ACTIONS: Final = frozenset({"bahmutov/npm-install"})
_PM_BY_NAME: Final[Mapping[str, _PackageManager]] = MappingProxyType({pm.value: pm for pm in _PackageManager})
_FALSE_IFS: Final = frozenset({"false", "${{ false }}"})
_CLAUSE_SEPARATORS: Final = frozenset({";", "|", "&", "(", ")", "{", "}"})
_JS_CACHE_PATH_HINT: Final = re.compile(
    r"(?:npm|yarn|pnpm|node_modules|corepack|store[-_]path|cache[-_]dir"
    r"|steps\.[A-Za-z0-9_-]+\.outputs\.|inputs\.[A-Za-z0-9_-]+)",
    re.IGNORECASE,
)
_LOCAL_JS_CACHE_ACTION: Final = re.compile(r"^\./\.github/actions/.*(?:cache|node|npm|yarn|pnpm)", re.IGNORECASE)
_WRAPPER_WORDS: Final = frozenset({"env", "time", "sudo", "exec", "command", "nohup", "nice", "!"})
_SHELL_KEYWORDS: Final = frozenset({"if", "elif", "then", "else", "do"})
_SKIP_FLAGS: Final = frozenset(
    {
        "-h",
        "--help",
        "-v",
        "--version",
        "--offline",
        "--prefer-online",
        "--no-cache",
        "--dry-run",
        "--package-lock-only",
        "--lockfile-only",
    }
)
_GLOBAL_FLAGS: Final = frozenset({"-g", "--global", "--location"})
_YARN_LOCKFILE_FLAGS: Final = frozenset({"--immutable", "--frozen-lockfile"})
_VALUED_FLAGS: Final[Mapping[_PackageManager, frozenset[str]]] = MappingProxyType(
    {
        _PackageManager.NPM: frozenset(
            {
                "--prefix",
                "-C",
                "--workspace",
                "-w",
                "--cache",
                "--registry",
                "--omit",
                "--include",
                "--loglevel",
                "--userconfig",
                "--globalconfig",
                "--install-strategy",
            }
        ),
        _PackageManager.YARN: frozenset(
            {"--cwd", "--mode", "--network-timeout", "--cache-folder", "--modules-folder", "--mutex"}
        ),
        _PackageManager.PNPM: frozenset(
            {
                "--dir",
                "-C",
                "--filter",
                "-F",
                "--store-dir",
                "--reporter",
                "--loglevel",
                "--workspace-concurrency",
                "--config",
            }
        ),
    }
)
_REDIR_STANDALONE: Final = re.compile(r"^(?:[0-9]*[<>]{1,2}|&>{1,2})$")
_REDIR_ATTACHED: Final = re.compile(r"^(?:[0-9]*[<>](?:&[0-9-]+|.+)|&>.+)$")
_GITHUB_EXPR: Final = re.compile(r"\$\{\{[^}]*\}\}")

_UNCACHED_WORKFLOW = (
    "on: push\n"
    "jobs:\n"
    "  test:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 10\n"
    "    steps:\n"
    "      - uses: actions/checkout@v4\n"
    "      - uses: actions/setup-node@v4\n"
    "        with:\n"
    "          node-version: 24\n"
    "      - run: npm ci --ignore-scripts\n"
)
_CACHED_WORKFLOW = (
    "on: push\n"
    "jobs:\n"
    "  test:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 10\n"
    "    steps:\n"
    "      - uses: actions/checkout@v4\n"
    "      - uses: actions/setup-node@v4\n"
    "        with:\n"
    "          node-version: 24\n"
    "          cache: npm\n"
    "          cache-dependency-path: package-lock.json\n"
    "      - run: npm ci --ignore-scripts\n"
)


@dataclass(slots=True)
class _JobCacheState:
    active_setup: ScalarNode | None = None
    all_cached: bool = False
    cached_pms: set[str] = field(default_factory=set)
    segment_installed_pms: set[_PackageManager] = field(default_factory=set)
    segment_all_cached: bool = False


@dataclass(frozen=True, slots=True)
class _ParsedPmArgs:
    subcmd: str | None
    flags: frozenset[str]
    has_positionals: bool


@final
class WorkflowSetupNodeCache(Rule):
    id = "workflow-setup-node-cache"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Configure a package-manager cache when actions/setup-node precedes Node dependency installation.",
        rationale=(
            "Calling actions/setup-node without a package-manager cache before npm ci, npm install, yarn install, "
            "or pnpm install causes every CI run to re-download package tarballs from the registry. Setting "
            "with.cache on actions/setup-node (or restoring the package store via actions/cache) reuses downloaded "
            "archives across runs and cuts wall time and registry traffic."
        ),
        remediation=(
            "Set with.cache to npm, yarn, or pnpm on actions/setup-node (with cache-dependency-path when the "
            "lockfile lives in a subdirectory), or restore the package-manager cache directory with actions/cache "
            "before the install step. For pnpm with actions/setup-node cache: pnpm, install pnpm (for example via "
            "pnpm/action-setup) before actions/setup-node."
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
            "https://github.com/actions/setup-node#caching-global-packages-data",
            "https://docs.github.com/en/actions/use-cases-and-examples/building-and-testing/building-and-testing-nodejs#caching-dependencies",
        ),
        examples={
            "uncached-setup-node": RuleExample(
                title="actions/setup-node omits cache before npm ci",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _UNCACHED_WORKFLOW},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "cached-setup-node": RuleExample(
                title="actions/setup-node configures with.cache before npm ci",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _CACHED_WORKFLOW},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Checks actions/setup-node steps followed by inline shell npm ci, project npm install, yarn install, "
                "or pnpm install commands within the same job or composite action. Global installs (-g/--global), "
                "ad-hoc single-package installs with positional arguments, bun install, --offline, and --prefer-online "
                "commands are not flagged."
            ),
            (
                "Does not read package.json to check whether actions/setup-node v6+ implicit package-manager-cache "
                "auto-detection applies to root npm projects (set with.cache: npm or package-manager-cache: true "
                "explicitly), and does not inspect external scripts invoked from run steps."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if (kind := target_kind(path)) is None or "setup-node" not in source.lower():
            return []
        try:
            root = compose_yaml(source)
        except yaml.YAMLError:
            return []
        if not isinstance(root, MappingNode):
            return []
        findings: list[Finding] = []
        for steps in _step_containers(root, kind):
            findings.extend(_check_steps(path, steps))
        return findings


def _step_containers(root: MappingNode, kind: WorkflowTargetKind) -> Iterator[Node | None]:
    if kind is WorkflowTargetKind.ACTION:
        runs = mapping_value(root, "runs")
        if isinstance(runs, MappingNode):
            yield mapping_value(runs, "steps")
        return
    jobs = mapping_value(root, "jobs")
    if not isinstance(jobs, MappingNode):
        return
    for _, job in mapping_items(jobs):
        if isinstance(job, MappingNode):
            yield mapping_value(job, "steps")


def _check_steps(path: Path, steps_node: Node | None) -> list[Finding]:
    state = _JobCacheState()
    findings: list[Finding] = []
    for step in mapping_sequence(steps_node):
        if _step_is_disabled(step):
            continue
        if (uses_node := uses_action(step, _SETUP_NODE_ACTIONS)) is not None:
            _flush_segment(path, state, findings)
            state.active_setup = uses_node
            state.segment_installed_pms.clear()
            state.segment_all_cached = state.all_cached
            _record_setup_node_cache(step, state)
            continue
        _update_non_setup_cache_state(step, state)
        run_node = mapping_value(step, "run")
        if not isinstance(run_node, ScalarNode) or state.active_setup is None or state.segment_all_cached:
            continue
        state.segment_installed_pms.update(_detect_install_pms(scalar_text(run_node)))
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
            "actions/setup-node runs before installing Node dependencies without a package-manager cache; "
            "set with.cache (and cache-dependency-path for non-root lockfiles) or restore the package "
            "store with actions/cache.",
        )
    )


def _step_is_disabled(step: MappingNode) -> bool:
    condition = mapping_value(step, "if")
    if not isinstance(condition, ScalarNode):
        return False
    return scalar_text(condition).strip().lower() in _FALSE_IFS


def _update_non_setup_cache_state(step: MappingNode, state: _JobCacheState) -> None:
    if not _step_restores_js_cache(step):
        return
    state.all_cached = True
    if not state.segment_installed_pms:
        state.segment_all_cached = True


def _step_restores_js_cache(step: MappingNode) -> bool:
    if uses_action(step, _BUNDLED_CACHE_ACTIONS) is not None:
        return True
    if uses_action(step, _CACHE_ACTIONS) is not None:
        path_node = with_input_node(step, "path")
        return path_node is None or (
            isinstance(path_node, ScalarNode) and _JS_CACHE_PATH_HINT.search(scalar_text(path_node)) is not None
        )
    raw_uses = mapping_value(step, "uses")
    return isinstance(raw_uses, ScalarNode) and _LOCAL_JS_CACHE_ACTION.search(scalar_text(raw_uses).strip()) is not None


def _record_setup_node_cache(step: MappingNode, state: _JobCacheState) -> None:
    cache_node = with_input_node(step, "cache")
    if isinstance(cache_node, ScalarNode) and cache_node.tag != _YAML_NULL_TAG:
        cache_value = scalar_text(cache_node).strip()
        if cache_value:
            if is_github_expression(cache_value):
                state.all_cached = True
                state.segment_all_cached = True
            else:
                state.cached_pms.add(cache_value.lower())
    pmc_node = with_input_node(step, "package-manager-cache")
    if (
        isinstance(pmc_node, ScalarNode)
        and pmc_node.tag != _YAML_NULL_TAG
        and scalar_text(pmc_node).strip().lower() == "true"
    ):
        state.cached_pms.add(_PackageManager.NPM.value)


def _detect_install_pms(script: str) -> frozenset[_PackageManager]:
    return frozenset(pm for clause in _iter_shell_clauses(script) if (pm := _clause_install_pm(clause)) is not None)


def _iter_shell_clauses(script: str) -> Iterator[str]:
    heredoc_end: str | None = None
    buffer = ""
    for raw_line in script.splitlines():
        if heredoc_end is not None:
            if raw_line.lstrip("\t").strip() == heredoc_end:
                heredoc_end = None
            continue
        combined = f"{buffer} {raw_line.lstrip()}" if buffer else raw_line
        buffer = ""
        if combined.rstrip().endswith("\\"):
            buffer = combined.rstrip()[:-1]
            continue
        stripped = strip_inline_comment(combined)
        if not stripped:
            continue
        yield from _split_clauses(stripped)
        if (delimiter := find_heredoc_delimiter(stripped)) is not None:
            heredoc_end = delimiter
    if buffer and (stripped := strip_inline_comment(buffer)):
        yield from _split_clauses(stripped)


@dataclass(slots=True)
class _ClauseScan:
    buf: list[str] = field(default_factory=list)
    quote: str | None = None
    index: NonNegativeInt = 0
    brace_depth: NonNegativeInt = 0
    paren_depth: NonNegativeInt = 0


def _split_clauses(line: str) -> Iterator[str]:
    scan = _ClauseScan()
    length = len(line)
    while scan.index < length:
        if scan.quote is not None:
            _advance_quoted(line, scan)
            continue
        if _try_advance_expansion(line, scan):
            continue
        char = line[scan.index]
        if char in {"'", '"'}:
            scan.quote = char
            scan.buf.append(char)
        elif char == "\\" and scan.index + 1 < length:
            scan.buf.extend((char, line[scan.index + 1]))
            scan.index += 1
        elif _is_clause_boundary(line, scan):
            if clause := "".join(scan.buf).strip():
                yield clause
            scan.buf.clear()
            if scan.index + 1 < length and line[scan.index + 1] == char and char in {"|", "&"}:
                scan.index += 1
        else:
            scan.buf.append(char)
        scan.index += 1
    if tail := "".join(scan.buf).strip():
        yield tail


def _try_advance_expansion(line: str, scan: _ClauseScan) -> bool:
    idx = scan.index
    char = line[idx]
    if char == "$" and idx + 1 < len(line):
        nxt = line[idx + 1]
        if nxt == "{":
            scan.brace_depth += 1
            scan.buf.extend((char, nxt))
            scan.index += 2
            return True
        if nxt == "(":
            scan.paren_depth += 1
            scan.buf.extend((char, nxt))
            scan.index += 2
            return True
    if scan.brace_depth > 0 and char in {"{", "}"}:
        scan.brace_depth += 1 if char == "{" else -1
        scan.buf.append(char)
        scan.index += 1
        return True
    if scan.paren_depth > 0 and char in {"(", ")"}:
        scan.paren_depth += 1 if char == "(" else -1
        scan.buf.append(char)
        scan.index += 1
        return True
    return False


def _is_clause_boundary(line: str, scan: _ClauseScan) -> bool:
    if scan.brace_depth > 0 or scan.paren_depth > 0:
        return False
    idx = scan.index
    char = line[idx]
    if char not in _CLAUSE_SEPARATORS:
        return False
    if char == "&":
        prev_char = line[idx - 1] if idx > 0 else ""
        next_char = line[idx + 1] if idx + 1 < len(line) else ""
        if prev_char in {">", "<"} or next_char == ">":
            return False
    return True


def _advance_quoted(line: str, scan: _ClauseScan) -> None:
    char = line[scan.index]
    if char == "\\" and scan.quote == '"' and scan.index + 1 < len(line):
        scan.buf.extend((char, line[scan.index + 1]))
        scan.index += 2
        return
    scan.buf.append(char)
    if char == scan.quote:
        scan.quote = None
    scan.index += 1


def _clause_install_pm(clause: str) -> _PackageManager | None:
    normalized = _GITHUB_EXPR.sub("__EXPR__", clause)
    try:
        words = shlex.split(normalized)
    except ValueError:
        words = normalized.split()
    words = _strip_command_prefixes(words)
    if not words:
        return None
    if words[0] == "corepack" and len(words) > 1:
        words = words[1:]
    if (pm := _PM_BY_NAME.get(_normalize_executable(words[0]))) is None:
        return None
    parsed = _parse_pm_args(words[1:], _VALUED_FLAGS[pm])
    if not parsed.flags.isdisjoint(_SKIP_FLAGS):
        return None
    return pm if _is_project_install(pm, parsed) else None


def _is_project_install(pm: _PackageManager, parsed: _ParsedPmArgs) -> bool:
    match pm:
        case _PackageManager.NPM:
            return parsed.subcmd == "ci" or (
                parsed.subcmd in {"install", "i"}
                and not parsed.has_positionals
                and parsed.flags.isdisjoint(_GLOBAL_FLAGS)
            )
        case _PackageManager.YARN:
            return (parsed.subcmd == "install" and not parsed.has_positionals) or (
                parsed.subcmd is None and not parsed.flags.isdisjoint(_YARN_LOCKFILE_FLAGS)
            )
        case _PackageManager.PNPM:
            return (
                parsed.subcmd in {"install", "i"}
                and not parsed.has_positionals
                and parsed.flags.isdisjoint(_GLOBAL_FLAGS)
            )


def _strip_command_prefixes(words: Sequence[str]) -> list[str]:
    index = 0
    while index < len(words):
        word = words[index]
        if word in _SHELL_KEYWORDS or word in _WRAPPER_WORDS or _is_env_assignment(word):
            index += 1
            continue
        break
    return list(words[index:])


def _is_env_assignment(word: str) -> bool:
    name, separator, _ = word.partition("=")
    return bool(separator) and name.isidentifier()


def _normalize_executable(word: str) -> str:
    base = PurePosixPath(word.replace("\\", "/")).name.lower()
    base = base.removesuffix(".cmd").removesuffix(".exe")
    return base.split("@", 1)[0]


def _parse_pm_args(args: Sequence[str], valued_flags: frozenset[str]) -> _ParsedPmArgs:
    subcmd: str | None = None
    flags: set[str] = set()
    has_positionals = False
    index = 0
    while index < len(args):
        word = args[index]
        if word == "--":
            has_positionals = has_positionals or index + 1 < len(args)
            break
        if (redir_step := _redirection_step(word, has_next=index + 1 < len(args))) > 0:
            index += redir_step
            continue
        if word.startswith("-"):
            flag_name = _normalize_flag(word)
            flags.add(flag_name)
            index += 2 if "=" not in word and flag_name in valued_flags and index + 1 < len(args) else 1
            continue
        if subcmd is None:
            subcmd = word.lower()
        else:
            has_positionals = True
        index += 1
    return _ParsedPmArgs(subcmd=subcmd, flags=frozenset(flags), has_positionals=has_positionals)


def _redirection_step(word: str, *, has_next: bool) -> NonNegativeInt:
    if _REDIR_STANDALONE.match(word) is not None:
        return 2 if has_next else 1
    if _REDIR_ATTACHED.match(word) is not None:
        return 1
    return 0


def _normalize_flag(word: str) -> str:
    raw_flag = word.split("=", 1)[0]
    return raw_flag.lower() if raw_flag.startswith("--") else raw_flag
