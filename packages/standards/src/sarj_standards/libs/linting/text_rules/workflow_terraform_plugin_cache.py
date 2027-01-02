from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, Final, final, override

from pydantic import NonNegativeInt
import yaml
from yaml.nodes import MappingNode, Node, ScalarNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._workflow_steps import (
    WorkflowTargetKind,
    mapping_sequence,
    mapping_value,
    target_kind,
)
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

_CODE = "SARJ359"
_WORKFLOW = ".github/workflows/iac.yml"
_MIN_UNCACHED_CALLS = 2
_YAML_NULL_TAG = "tag:yaml.org,2002:null"
_CACHE_ENV_KEYS: Final = frozenset({"TF_PLUGIN_CACHE_DIR", "TF_CLI_CONFIG_FILE"})
_RC_FILE_REF: Final = re.compile(r"(?:terraform|tofu)\.?rc\b", re.IGNORECASE)
_GITHUB_ENV_REF: Final = re.compile(r"GITHUB_ENV\b")
_PLUGIN_CACHE_RC: Final = re.compile(r"\bplugin_cache_dir\s*=")
_EXPORT_CACHE_ENV: Final = re.compile(
    r"(?:^|[;&|]\s*|\b(?:do|then|else)\s+)export\s+(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*"
    r"(?:TF_PLUGIN_CACHE_DIR|TF_CLI_CONFIG_FILE)=([^\s;&|]+)"
)
_POWERSHELL_CACHE_ENV: Final = re.compile(
    r"\$env:(?:TF_PLUGIN_CACHE_DIR|TF_CLI_CONFIG_FILE)\s*=\s*([^\s;&|]+)",
    re.IGNORECASE,
)
_GITHUB_ENV_ASSIGN: Final = re.compile(r"(?:TF_PLUGIN_CACHE_DIR|TF_CLI_CONFIG_FILE)=([^\s]+)")
_INLINE_CACHE_ENV: Final = re.compile(r"\b(?:TF_PLUGIN_CACHE_DIR|TF_CLI_CONFIG_FILE)=([^\s;&|]+)")
_TF_INIT_CMD: Final = re.compile(
    r"(?:^|[;&|(]\s*|\b(?:do|then|else|if|elif|exec)\s+|!\s+|(?P<loop_exec>\bxargs\b(?:\s+[^\s;&|\n]+)*\s+|-exec(?:dir)?\s+))"
    r"(?P<env>(?:[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*)"
    r"(?:[^\s;&|]*[\\/])?(?:terraform|tofu)(?:\.exe)?\b"
    r"(?:\s+-chdir(?:=|\s+)\S+)*\s+init(?=\s|$|[;&|)])(?P<args>(?:\s+[^;&|\n]*)?)"
)
_HELP_FLAG: Final = re.compile(r"(?:^|\s)(?:-h|-help|--help)(?:\s|$)")
_LOOP_START: Final = re.compile(r"(?:^|[;&|]\s*|\b(?:do|then|else)\s+)(?:for|while|until)\b")
_LOOP_END: Final = re.compile(r"(?:^|[;&|]\s*)done(?:\s|$|[;&|])")
_RETRY_BREAK: Final = re.compile(r"&&\s*break\b")
_HEREDOC_TOKEN: Final = re.compile(r"(?<!<)<<-?(?!<)\s*(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z0-9_.-]+))")

_UNCACHED_WORKFLOW = (
    "on: push\n"
    "jobs:\n"
    "  validate:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 15\n"
    "    steps:\n"
    "      - name: Validate network stack\n"
    "        run: terraform -chdir=iac/network init -backend=false\n"
    "      - name: Validate app stack\n"
    "        run: terraform -chdir=iac/app init -backend=false\n"
)
_CACHED_WORKFLOW = (
    "on: push\n"
    "jobs:\n"
    "  validate:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 15\n"
    "    steps:\n"
    "      - name: Configure Terraform plugin cache\n"
    "        run: |\n"
    '          mkdir -p "$RUNNER_TEMP/terraform-plugin-cache"\n'
    '          printf \'TF_PLUGIN_CACHE_DIR=%s\\n\' "$RUNNER_TEMP/terraform-plugin-cache" >>"$GITHUB_ENV"\n'
    "      - name: Validate network stack\n"
    "        run: terraform -chdir=iac/network init -backend=false\n"
    "      - name: Validate app stack\n"
    "        run: terraform -chdir=iac/app init -backend=false\n"
)


@dataclass(frozen=True, slots=True)
class _JobStepTarget:
    steps: Node | None
    job_env: Node | None


@dataclass(slots=True)
class _RunState:
    local_cache_set: bool
    persists_cache: bool = False
    uncached_calls: NonNegativeInt = 0
    loop_depth: NonNegativeInt = 0
    heredoc_end: str | None = None
    heredoc_writes_github_env: bool = False
    heredoc_writes_rc: bool = False


@final
class WorkflowTerraformPluginCache(Rule):
    id = "workflow-terraform-plugin-cache"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Set TF_PLUGIN_CACHE_DIR when a workflow job runs terraform or tofu init more than once.",
        rationale=(
            "Without a plugin cache directory, each terraform init or tofu init downloads and unpacks provider "
            "binaries again from the registry. When one workflow job initializes several roots or loops over "
            "modules, repeating those downloads adds tens of seconds of network and unpacking overhead to every run."
        ),
        remediation=(
            "Create a cache directory such as $RUNNER_TEMP/terraform-plugin-cache and export TF_PLUGIN_CACHE_DIR "
            "via GITHUB_ENV (or job env) before the first init call. Pair it with actions/cache keyed on "
            "**/.terraform.lock.hcl so warm runs skip registry downloads altogether."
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
            "https://developer.hashicorp.com/terraform/cli/config/config-file#provider-plugin-cache",
            "https://opentofu.org/docs/cli/config/config-file/#provider-plugin-cache",
        ),
        examples={
            "uncached-repeated-init": RuleExample(
                title="A job runs terraform init twice without TF_PLUGIN_CACHE_DIR",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _UNCACHED_WORKFLOW},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "cached-repeated-init": RuleExample(
                title="TF_PLUGIN_CACHE_DIR is exported to GITHUB_ENV before the init steps",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _CACHED_WORKFLOW},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            (
                "Reports a job or composite action when it runs terraform init or tofu init at least twice (or inside "
                "a shell loop) without TF_PLUGIN_CACHE_DIR, TF_CLI_CONFIG_FILE, or plugin_cache_dir configured "
                "beforehand. Single-init jobs and single retry loops are not flagged."
            ),
            (
                "Does not inspect external scripts or referenced actions that invoke terraform init or write "
                "TF_PLUGIN_CACHE_DIR into GITHUB_ENV, and does not evaluate mutually exclusive step-level if "
                "conditions."
            ),
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if (kind := target_kind(path)) is None:
            return []
        lowered = source.lower()
        if "init" not in lowered or ("terraform" not in lowered and "tofu" not in lowered):
            return []
        try:
            root = compose_yaml(source)
        except yaml.YAMLError:
            return []
        if not isinstance(root, MappingNode) or (
            kind is WorkflowTargetKind.WORKFLOW and _has_plugin_cache_env(mapping_value(root, "env"))
        ):
            return []
        findings: list[Finding] = []
        for target in _step_containers(root, kind):
            if _has_plugin_cache_env(target.job_env):
                continue
            if (finding := _check_steps(path, target.steps)) is not None:
                findings.append(finding)
        return findings


def _step_containers(root: MappingNode, kind: WorkflowTargetKind) -> Iterator[_JobStepTarget]:
    if kind is WorkflowTargetKind.ACTION:
        runs = mapping_value(root, "runs")
        if isinstance(runs, MappingNode):
            yield _JobStepTarget(steps=mapping_value(runs, "steps"), job_env=None)
        return
    jobs = mapping_value(root, "jobs")
    if not isinstance(jobs, MappingNode):
        return
    for _, job in mapping_items(jobs):
        if isinstance(job, MappingNode):
            yield _JobStepTarget(steps=mapping_value(job, "steps"), job_env=mapping_value(job, "env"))


def _check_steps(path: Path, steps_node: Node | None) -> Finding | None:
    env_configured = False
    uncached_calls = 0
    first_uncached_line: int | None = None
    for step in mapping_sequence(steps_node):
        if env_configured:
            break
        run_node = mapping_value(step, "run")
        if not isinstance(run_node, ScalarNode):
            continue
        state = _analyze_run(scalar_text(run_node), step_env_set=_has_plugin_cache_env(mapping_value(step, "env")))
        if state.uncached_calls > 0:
            if first_uncached_line is None:
                first_uncached_line = run_node.start_mark.line + 1
            uncached_calls += state.uncached_calls
        if state.persists_cache:
            env_configured = True
    if uncached_calls < _MIN_UNCACHED_CALLS or first_uncached_line is None:
        return None
    return Finding(
        path,
        first_uncached_line,
        _CODE,
        "Job runs terraform/tofu init multiple times without TF_PLUGIN_CACHE_DIR; configure a shared plugin "
        "cache directory (for example via GITHUB_ENV) before initializing providers.",
    )


def _has_plugin_cache_env(env_node: Node | None) -> bool:
    if not isinstance(env_node, MappingNode):
        return False
    for key, value in mapping_items(env_node):
        if scalar_text(key).strip() not in _CACHE_ENV_KEYS:
            continue
        if isinstance(value, ScalarNode) and value.tag != _YAML_NULL_TAG and _is_nonempty_env_value(scalar_text(value)):
            return True
    return False


def _is_nonempty_env_value(raw: str) -> bool:
    return bool(raw.strip().strip("'\""))


def _analyze_run(script: str, *, step_env_set: bool) -> _RunState:
    state = _RunState(local_cache_set=step_env_set)
    for raw_line in _logical_lines(script):
        if state.heredoc_end is not None:
            _consume_heredoc_line(raw_line, state)
            continue
        line = _strip_inline_comment(raw_line)
        if not line:
            continue
        masked = _mask_quoted_strings(line)
        _start_heredoc_if_present(line, state)
        _update_env_state(line, masked, state)
        _count_line_inits(masked, state)
    return state


def _logical_lines(script: str) -> Iterator[str]:
    buffer = ""
    for raw_line in script.splitlines():
        combined = f"{buffer} {raw_line.lstrip()}" if buffer else raw_line
        buffer = ""
        if combined.rstrip().endswith("\\"):
            buffer = combined.rstrip()[:-1]
            continue
        yield combined
    if buffer:
        yield buffer


def _consume_heredoc_line(raw_line: str, state: _RunState) -> None:
    if raw_line.strip() == state.heredoc_end:
        state.heredoc_end = None
        state.heredoc_writes_github_env = False
        state.heredoc_writes_rc = False
        return
    if state.heredoc_writes_github_env and _assigns_nonempty_cache_env(raw_line, _GITHUB_ENV_ASSIGN):
        state.persists_cache = True
    if state.heredoc_writes_rc and _PLUGIN_CACHE_RC.search(raw_line) is not None:
        state.local_cache_set = True
        state.persists_cache = True


def _start_heredoc_if_present(line: str, state: _RunState) -> None:
    if (delimiter := _find_heredoc_delimiter(line)) is None:
        return
    state.heredoc_end = delimiter
    state.heredoc_writes_github_env = _GITHUB_ENV_REF.search(line) is not None
    state.heredoc_writes_rc = _RC_FILE_REF.search(line) is not None


def _find_heredoc_delimiter(line: str) -> str | None:
    unquoted = _strip_arithmetic_and_quotes(line)
    if (match := _HEREDOC_TOKEN.search(unquoted)) is None:
        return None
    return match.group(1) or match.group(2) or match.group(3)


def _strip_arithmetic_and_quotes(line: str) -> str:
    cleaned = re.sub(r"\$\(\([^)]*\)\)", "", line)
    out: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(cleaned):
        char = cleaned[index]
        if quote is None and char in {"'", '"'}:
            if _follows_heredoc_operator(out):
                end = cleaned.find(char, index + 1)
                if end != -1:
                    out.append(cleaned[index : end + 1])
                    index = end + 1
                    continue
            quote = char
            out.append(" ")
        elif quote is not None:
            if char == "\\" and quote == '"' and index + 1 < len(cleaned):
                index += 1
            elif char == quote:
                quote = None
            out.append(" ")
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _follows_heredoc_operator(chars: Sequence[str]) -> bool:
    return "".join(chars).rstrip().endswith(("<<", "<<-"))


def _update_env_state(line: str, masked: str, state: _RunState) -> None:
    if _GITHUB_ENV_REF.search(line) is not None and _assigns_nonempty_cache_env(line, _GITHUB_ENV_ASSIGN):
        state.persists_cache = True
    if _PLUGIN_CACHE_RC.search(line) is not None and ">" in masked and _RC_FILE_REF.search(line) is not None:
        state.local_cache_set = True
        state.persists_cache = True
    if _assigns_nonempty_cache_env(line, _POWERSHELL_CACHE_ENV):
        state.local_cache_set = True
    if _assigns_nonempty_cache_env(masked, _EXPORT_CACHE_ENV):
        state.local_cache_set = True


def _count_line_inits(masked: str, state: _RunState) -> None:
    state.loop_depth += len(_LOOP_START.findall(masked))
    if not state.local_cache_set:
        state.uncached_calls += _count_uncached_inits(masked, loop_depth=state.loop_depth)
    state.loop_depth = max(0, state.loop_depth - len(_LOOP_END.findall(masked)))


def _strip_inline_comment(raw_line: str) -> str:
    quote: str | None = None
    index = 0
    while index < len(raw_line):
        char = raw_line[index]
        if quote is None:
            if char in {"'", '"'}:
                quote = char
            elif char == "\\" and index + 1 < len(raw_line):
                index += 1
            elif char == "#" and (index == 0 or raw_line[index - 1].isspace()):
                return raw_line[:index].strip()
        elif char == "\\" and quote == '"' and index + 1 < len(raw_line):
            index += 1
        elif char == quote:
            quote = None
        index += 1
    return raw_line.strip()


def _mask_quoted_strings(line: str) -> str:
    out: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(line):
        char = line[index]
        if quote is None:
            if char in {"'", '"'}:
                quote = char
                out.append(char)
            elif char == "\\" and index + 1 < len(line):
                out.extend((char, line[index + 1]))
                index += 1
            else:
                out.append(char)
        elif char == "\\" and quote == '"' and index + 1 < len(line):
            index += 1
        elif char == quote:
            quote = None
            out.append(char)
        else:
            out.append("_")
        index += 1
    return "".join(out)


def _assigns_nonempty_cache_env(line: str, pattern: re.Pattern[str]) -> bool:
    return any(_is_nonempty_env_value(match.group(1)) for match in pattern.finditer(line))


def _count_uncached_inits(masked: str, *, loop_depth: NonNegativeInt) -> NonNegativeInt:
    count: NonNegativeInt = 0
    is_single_retry = loop_depth == 1 and _RETRY_BREAK.search(masked) is not None
    loop_repeated = loop_depth > 0 and not is_single_retry
    for match in _TF_INIT_CMD.finditer(masked):
        args = match.group("args") or ""
        if _HELP_FLAG.search(args) is not None:
            continue
        env_prefix = match.group("env") or ""
        if _assigns_nonempty_cache_env(env_prefix, _INLINE_CACHE_ENV):
            continue
        repeated = loop_repeated or match.group("loop_exec") is not None
        count += _MIN_UNCACHED_CALLS if repeated else 1
    return count
