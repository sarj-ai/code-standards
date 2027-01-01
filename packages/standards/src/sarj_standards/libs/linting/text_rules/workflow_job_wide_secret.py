from collections import defaultdict
from enum import StrEnum
from fractions import Fraction
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

import yaml
from yaml.nodes import MappingNode, Node

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._github_expression import secrets_in_value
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

_CODE = "SARJ347"
_WORKFLOW = ".github/workflows/release.yml"
_JOB_WIDE = (
    "on: push\n"
    "jobs:\n"
    "  release:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 15\n"
    "    env:\n"
    "      SENTRY_AUTH_TOKEN: ${{ secrets.SENTRY_AUTH_TOKEN }}\n"
    "    steps:\n"
    "      - uses: actions/checkout@v7\n"
    "      - run: npm ci\n"
    "      - run: npm run upload-source-maps\n"
)
_STEP_ONLY = (
    "on: push\n"
    "jobs:\n"
    "  release:\n"
    "    runs-on: ubuntu-24.04\n"
    "    timeout-minutes: 15\n"
    "    steps:\n"
    "      - uses: actions/checkout@v7\n"
    "      - run: npm ci\n"
    "      - run: npm run upload-source-maps\n"
    "        env:\n"
    "          SENTRY_AUTH_TOKEN: ${{ secrets.SENTRY_AUTH_TOKEN }}\n"
)

_WORD_RE: Final = re.compile(r"[A-Z0-9]+")
_CREDENTIAL_RE: Final = re.compile(
    r"(?:^|_)(?:WEBHOOK(?:_URL)?|(?:CERTIFICATE|CREDENTIALS|KEY|PASS|PASSPHRASE|PASSWORD|PAT|PWD|SECRET|TOKEN)"
    r"(?:_(?:BASE64|JSON|P12))*)$",
    re.IGNORECASE,
)
_PUBLIC_CLIENT_KEY_RE: Final = re.compile(
    r"^(?:GATSBY|REACT_APP|VITE)_|(?:^|_)(?:AMPLITUDE_(?:API_)?KEY|POSTHOG_KEY)$", re.IGNORECASE
)
_IDENTIFIER_WORDS: Final = frozenset({"ALIAS", "FINGERPRINT", "HASH", "ID", "NAME", "SHA256", "USER", "USERNAME"})
_PUBLIC_WORDS: Final = frozenset({"ANON", "PUBLIC", "PUBLISHABLE"})
_EVERY_STEP_WORDS: Final = frozenset(
    {"ARM", "CACHE", "CACHIX", "DEVELOCITY", "GRADLE", "NX", "OTEL", "SCCACHE", "TURBO"}
)
_REGISTRY_WORDS: Final = frozenset(
    {"BUNDLE", "CARGO", "COMPOSER", "NODE", "NPM", "PACKAGE", "PACKAGES", "PIP", "POETRY", "UV", "YARN"}
)
_UNREPORTED_WORDS: Final = _PUBLIC_WORDS | _EVERY_STEP_WORDS | _REGISTRY_WORDS
_GITHUB_TOKENS: Final = frozenset({"GH_TOKEN", "GITHUB_TOKEN"})

_SETUP_ACTION_RE: Final = re.compile(
    r"[/_-](?:auth|cache|checkout|configure|harden-runner|install|login|paths-filter|setup|toolchain)", re.IGNORECASE
)
_COMMAND_BREAK_RE: Final = re.compile(r"\n|&&|;")
_INSTALL_RE: Final = re.compile(
    r"(?:(?:npm|pnpm|yarn|bun)(?:\s+(?:-C|--prefix|--dir|--cwd|--filter)\s+\S+|\s+-\S+)*+\s+(?:ci|install|i|add)\b"
    r"|yarn(?:\s+--\S+)*$"
    r"|(?:python3?\s+-m\s+)?pip3?\s+install\b"
    r"|uv\s+(?:sync|pip\s+install)\b"
    r"|(?:poetry|pipenv|bundle|composer|gem)\s+(?:install|sync)\b"
    r"|(?:bash\s+)?[\"']?[^\s\"']*[/-]install\.sh\b)"
)
_PREPARATION_RE: Final = re.compile(r"(?:cd|corepack|echo|set)\b|#|$")
_MOST_STEPS: Final = Fraction(2, 3)


class _Role(StrEnum):
    COMMAND = "command"
    FOREIGN_SETUP = "foreign-setup"
    OFFICIAL_ACTION = "official-action"
    OTHER_ACTION = "other-action"


class _Step(NamedTuple):
    role: _Role
    label: str
    text: str


class _Job(NamedTuple):
    name: str
    env: MappingNode | None
    steps: tuple[_Step, ...]


class _Scope(NamedTuple):
    env: MappingNode
    jobs: tuple[_Job, ...]


class _Leak(NamedTuple):
    variable: Node
    job: str
    step: str


@final
class WorkflowJobWideSecret(Rule):
    id = "workflow-job-wide-secret"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Give a secret to the step that reads it, not to the whole job.",
        rationale="A secret in the env of a workflow or job is in the environment of every step, including the install scripts of each dependency and every third-party action. One compromised package can read it, although usually one or two steps need it.",
        remediation="Move the variable to the env of each step that reads it. The step's own condition can read it there. If the conditions of other steps need to know whether it is set, keep only a Boolean at job level, such as HAS_TOKEN: ${{ secrets.TOKEN != '' }}.",
        category=RuleCategory.SECURITY,
        languages=frozenset({Language.CONFIG}),
        file_patterns=(".github/workflows/*.yml", ".github/workflows/*.yaml"),
        references=(
            "https://docs.github.com/en/actions/reference/security/secure-use",
            "https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#jobsjob_idstepsenv",
        ),
        examples={
            "job-wide-secret": RuleExample(
                title="The install scripts of every dependency can read the token",
                outcome=ExpectedOutcome.MATCH,
                files={_WORKFLOW: _JOB_WIDE},
                focus_path=_WORKFLOW,
                expected_count=1,
                public=True,
            ),
            "step-secret": RuleExample(
                title="Only the step that uploads the source maps gets the token",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_WORKFLOW: _STEP_ONLY},
                focus_path=_WORKFLOW,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "A step keeps the secret out of the environment of other steps, which reduces exposure, but it doesn't isolate steps: they share one runner, and code from an earlier step can still act in a later one.",
            "Reports only when a job that gets the secret has a step that runs outside code and doesn't mention the variable. That is a third-party setup, login, cache, checkout or authentication action, or a step that does nothing but install packages with npm, pnpm, yarn, bun, pip, uv, poetry, pipenv, bundle, composer or gem, or run an install.sh script. Actions from actions and github, and installs with --ignore-scripts, don't count.",
            "Installs that are combined with other commands or run through sudo, cargo install, go install and downloads piped into a shell are not recognized.",
            "Reports only variables whose name ends in a credential word, such as TOKEN, KEY, SECRET or PASSWORD. Keys that clients publish are skipped, such as VITE_*, REACT_APP_*, GATSBY_*, PUBLIC names, POSTHOG_KEY and AMPLITUDE_API_KEY.",
            "Skips GITHUB_TOKEN and GH_TOKEN, package registry credentials, which the install needs, and credentials that tools read in every step: build caches, OpenTelemetry exporters and ARM_* for Terraform.",
            "Skips a job when at least half of its steps mention the variable, or when none does and at least two thirds of its steps are other commands, because most of them may need it.",
            "A secret that only decides a condition, such as secrets.TOKEN != '', is not reported. Generated *.lock.yml workflows, calls to reusable workflows and YAML merge keys (<<) are not checked.",
            "A step that mentions the variable only inside a script file it runs is not recognized as its reader.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if (
            target_kind(path) is not WorkflowTargetKind.WORKFLOW
            or path.name.endswith(".lock.yml")
            or "secrets" not in source.lower()
        ):
            return []
        try:
            root = compose_yaml(source)
        except yaml.YAMLError:
            return []
        if not isinstance(root, MappingNode):
            return []
        return [finding for scope in _scopes(root, source) for finding in _scope_findings(path, scope)]


def _scope_findings(path: Path, scope: _Scope) -> Iterator[Finding]:
    match list(_leaks(scope)):
        case [(variable, job, step), *others]:
            first = scalar_text(variable)
            names = ", ".join([first, *(scalar_text(leak.variable) for leak in others)])
            yield Finding(
                path,
                variable.start_mark.line + 1,
                _CODE,
                f"Every step that gets this env can read {names}; {step!r} in job {job!r} runs outside code and "
                f"doesn't mention {first}. Set each secret in the env of the step that reads it.",
            )
        case _:
            return


def _scopes(root: MappingNode, source: str) -> Iterator[_Scope]:
    jobs = tuple(_jobs(mapping_value(root, "jobs"), source))
    if isinstance(env := mapping_value(root, "env"), MappingNode):
        yield _Scope(env, jobs)
    sharing: defaultdict[MappingNode, list[_Job]] = defaultdict(list)
    for job in jobs:
        if job.env is not None:
            sharing[job.env].append(job)
    for shared, receiving in sharing.items():
        yield _Scope(shared, tuple(receiving))


def _jobs(jobs: Node | None, source: str) -> Iterator[_Job]:
    if not isinstance(jobs, MappingNode):
        return
    for name, job in mapping_items(jobs):
        if isinstance(job, MappingNode):
            env = mapping_value(job, "env")
            steps = tuple(_step(step, source) for step in mapping_sequence(mapping_value(job, "steps")))
            yield _Job(scalar_text(name), env if isinstance(env, MappingNode) else None, steps)


def _step(step: MappingNode, source: str) -> _Step:
    text = source[step.start_mark.index : step.end_mark.index]
    if action := scalar_text(mapping_value(step, "uses")).strip().partition("@")[0]:
        return _Step(_action_role(action), action, text)
    command = scalar_text(mapping_value(step, "run"))
    install = _install_command(command)
    return _Step(_Role.COMMAND if install is None else _Role.FOREIGN_SETUP, install or command, text)


def _action_role(action: str) -> _Role:
    if action.partition("/")[0].lower() in {"actions", "github"}:
        return _Role.OFFICIAL_ACTION
    if action.startswith(("./", "$/", "docker:")) or _SETUP_ACTION_RE.search(action) is None:
        return _Role.OTHER_ACTION
    return _Role.FOREIGN_SETUP


def _install_command(command: str) -> str | None:
    if "--ignore-scripts" in command:
        return None
    parts = [part.strip() for part in _COMMAND_BREAK_RE.split(command.replace("\\\n", " "))]
    if any(_INSTALL_RE.match(part) is None and _PREPARATION_RE.match(part) is None for part in parts):
        return None
    return next((part for part in parts if _INSTALL_RE.match(part)), None)


def _leaks(scope: _Scope) -> Iterator[_Leak]:
    for variable, value in mapping_items(scope.env):
        name = scalar_text(variable)
        if not _holds_credential(name, scalar_text(value)):
            continue
        for job in scope.jobs:
            replaced = job.env is not None and job.env is not scope.env and mapping_value(job.env, name) is not None
            if not replaced and (step := _bystander(job.steps, name)) is not None:
                yield _Leak(variable, job.name, step.label)
                break


def _holds_credential(name: str, value: str) -> bool:
    return (
        name not in _GITHUB_TOKENS
        and _CREDENTIAL_RE.search(name) is not None
        and _PUBLIC_CLIENT_KEY_RE.search(name) is None
        and _words(name).isdisjoint(_UNREPORTED_WORDS)
        and any(stored != "GITHUB_TOKEN" and not _names_identifier(stored) for stored in secrets_in_value(value))
    )


def _names_identifier(name: str) -> bool:
    return name.upper().rpartition("_")[2] in _IDENTIFIER_WORDS


def _words(text: str) -> frozenset[str]:
    return frozenset(_WORD_RE.findall(text.upper()))


def _bystander(steps: Sequence[_Step], name: str) -> _Step | None:
    mention = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)")
    silent = [step for step in steps if mention.search(step.text) is None]
    mentions = len(steps) - len(silent)
    if mentions >= len(silent) or (not mentions and not _has_few_readers(steps)):
        return None
    words = _words(name) - {"AUTH"}
    return next(
        (step for step in silent if step.role is _Role.FOREIGN_SETUP and words.isdisjoint(_words(step.label))), None
    )


def _has_few_readers(steps: Sequence[_Step]) -> bool:
    commands = sum(step.role is _Role.COMMAND for step in steps)
    actions = sum(step.role is _Role.OTHER_ACTION for step in steps)
    return commands < len(steps) * _MOST_STEPS and commands + actions > 0
