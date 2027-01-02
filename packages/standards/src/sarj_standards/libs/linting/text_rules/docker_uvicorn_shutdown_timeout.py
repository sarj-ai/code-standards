from dataclasses import dataclass
from pathlib import PurePosixPath
import re
import shlex
from typing import TYPE_CHECKING, Final, final, override

from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from pydantic import NonNegativeInt

_CODE: Final = "SARJ358"
_DOCKERFILE: Final = "Dockerfile"
_BASE: Final = "FROM python:3.14-slim@sha256:" + "a" * 64 + "\n"
_ESCAPE_DIRECTIVE: Final = re.compile(r"^\s*#\s*escape\s*=\s*(\S)\s*$", re.IGNORECASE)
_HEREDOC_START: Final = re.compile(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?")
_PYTHON_BIN: Final = re.compile(r"^python(?:\d+(?:\.\d+)*)?$", re.IGNORECASE)
_ENV_ASSIGN: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SHELL_VAR: Final = re.compile(r"\$(?:[@*]|[A-Za-z_][A-Za-z0-9_]*|\{[^}]+\})")
_SHUTDOWN_ENV: Final = "UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN"
_SHUTDOWN_FLAG: Final = "--timeout-graceful-shutdown"
_LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "::1", "localhost"})
_SHELLS: Final = frozenset({"ash", "bash", "dash", "sh"})
_SIMPLE_WRAPPERS: Final = frozenset({"dumb-init", "exec", "gosu", "su-exec", "tini"})
_ENV_FLAGS_WITH_VALUE: Final = frozenset({"-C", "-u", "--chdir", "--unset"})
_RUNNER_BINS: Final = frozenset({"pdm", "poetry", "uv"})
_UV_RUN_FLAGS_WITH_VALUE: Final = frozenset(
    {
        "--directory",
        "--env-file",
        "--extra",
        "--group",
        "--package",
        "--project",
        "--python",
        "--with",
        "--with-editable",
        "--with-requirements",
        "-p",
    }
)
_PYTHON_FLAGS_WITH_VALUE: Final = frozenset({"-W", "-X"})
_UVICORN_BOOLEAN_FLAGS: Final = frozenset(
    {
        "--access-log",
        "--date-header",
        "--factory",
        "--no-access-log",
        "--no-date-header",
        "--no-proxy-headers",
        "--no-server-header",
        "--no-use-colors",
        "--proxy-headers",
        "--reload",
        "--server-header",
        "--use-colors",
    }
)
_SEPARATORS: Final = frozenset({"&&", ";", "|", "||"})
_FROM_ALIAS_MIN_PARTS: Final = 3
_ENV_PAIR_MIN_PARTS: Final = 2
_SHORT_FLAG_LENGTH: Final = 2
_MESSAGE: Final = (
    "Uvicorn waits forever for open requests on SIGTERM, so lifespan cleanup may never run before SIGKILL; "
    "pass --timeout-graceful-shutdown."
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Instruction:
    keyword: str
    arg: str
    line: int


@dataclass(frozen=True, slots=True, kw_only=True)
class _JoinedLine:
    text: str
    end_index: NonNegativeInt


@dataclass(frozen=True, slots=True, kw_only=True)
class _FromClause:
    base_ref: str
    alias: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class _CommandInvocation:
    argv: tuple[str, ...]
    line: int
    shell_expanded: bool


@final
class DockerUvicornShutdownTimeout(Rule):
    id = "docker-uvicorn-shutdown-timeout"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="A containerized Uvicorn server without --timeout-graceful-shutdown waits forever for open requests.",
        rationale=(
            "On SIGTERM, Uvicorn waits for open requests before running lifespan cleanup. Without "
            "--timeout-graceful-shutdown (or UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN), the wait is unbounded, so a "
            "streaming response or slow request keeps the container alive until the orchestrator sends SIGKILL "
            "and skips lifespan teardown."
        ),
        remediation=(
            "Pass --timeout-graceful-shutdown <seconds> (or set ENV UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN) in the "
            "final stage. Choose a limit shorter than the platform's SIGTERM-to-SIGKILL grace period with room "
            "for lifespan cleanup, and longer than the requests the service needs to finish — Uvicorn does not "
            "wait for a cancelled request to unwind before running lifespan shutdown."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/Dockerfile*", "**/*.Dockerfile", "**/*.dockerfile"),
        references=(
            "https://www.uvicorn.org/settings/#timeouts",
            "https://docs.docker.com/reference/dockerfile/#cmd",
        ),
        examples={
            "unbounded-container-shutdown": RuleExample(
                title="A container CMD without --timeout-graceful-shutdown waits until SIGKILL",
                outcome=ExpectedOutcome.MATCH,
                files={
                    _DOCKERFILE: (_BASE + 'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]\n')
                },
                focus_path=_DOCKERFILE,
                expected_count=1,
                public=True,
            ),
            "bounded-container-shutdown": RuleExample(
                title="A bounded graceful shutdown leaves room for lifespan cleanup",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _DOCKERFILE: (
                        _BASE + 'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", '
                        '"--timeout-graceful-shutdown", "8"]\n'
                    )
                },
                focus_path=_DOCKERFILE,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "Checks the final stage's effective ENTRYPOINT and CMD in Dockerfiles when launching uvicorn or python -m uvicorn.",
            "Skips commands with --timeout-graceful-shutdown, ENV UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN (including inherited build stages), --reload, explicit loopback --host values, or unflagged shell argument variables.",
            "Does not inspect entrypoint shell scripts, Kubernetes/Cloud Run overrides, or Dockerfiles using a custom # escape directive.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not _is_candidate_dockerfile(path, source):
            return []
        normalized = source.replace("\r\n", "\n")
        if "\r" in normalized:
            return []
        lines = normalized.split("\n")
        if _has_custom_escape(lines):
            return []
        instructions = _parse_instructions(lines)
        stage_indices = [index for index, instruction in enumerate(instructions) if instruction.keyword == "FROM"]
        if not stage_indices:
            return []
        final_start = stage_indices[-1]
        if _collect_stage_env_flags(instructions, stage_indices).get(final_start, False):
            return []
        final_instructions = instructions[final_start:]
        invocations = _extract_invocations(
            _last_instruction(final_instructions, "ENTRYPOINT"),
            _last_instruction(final_instructions, "CMD"),
        )
        return _findings_for_invocations(path, invocations)


def _is_candidate_dockerfile(path: Path, source: str) -> bool:
    name = path.name.casefold()
    return (
        not name.endswith(".dockerignore")
        and (name == "dockerfile" or name.startswith("dockerfile.") or name.endswith(".dockerfile"))
        and "uvicorn" in source.casefold()
    )


def _has_custom_escape(lines: Sequence[str]) -> bool:
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith("#"):
            return False
        if (matched := _ESCAPE_DIRECTIVE.match(stripped)) is not None:
            return matched.group(1) != "\\"
    return False


def _parse_instructions(lines: Sequence[str]) -> list[_Instruction]:
    instructions: list[_Instruction] = []
    index = 0
    total = len(lines)
    while index < total:
        stripped = lines[index].strip()
        if not stripped or stripped.startswith("#"):
            index += 1
            continue
        start_line = index + 1
        joined = _join_continued_line(lines, index, stripped)
        keyword, _, rest = joined.text.partition(" ")
        instructions.append(_Instruction(keyword=keyword.upper(), arg=rest.strip(), line=start_line))
        index = _skip_heredocs(lines, joined.end_index + 1, _HEREDOC_START.findall(joined.text))
    return instructions


def _join_continued_line(lines: Sequence[str], index: int, first: str) -> _JoinedLine:
    total = len(lines)
    parts = [first]
    while parts[-1].endswith("\\") and not parts[-1].endswith("\\\\"):
        parts[-1] = parts[-1][:-1].rstrip()
        index += 1
        while index < total and lines[index].strip().startswith("#"):
            index += 1
        if index < total:
            parts.append(lines[index].strip())
    return _JoinedLine(text=" ".join(part for part in parts if part), end_index=index)


def _skip_heredocs(lines: Sequence[str], index: int, delimiters: Sequence[str]) -> int:
    total = len(lines)
    for delimiter in delimiters:
        while index < total and lines[index].strip() != delimiter:
            index += 1
        if index < total:
            index += 1
    return index


def _collect_stage_env_flags(
    instructions: Sequence[_Instruction],
    stage_indices: Sequence[int],
) -> dict[int, bool]:
    named_stages: dict[str, bool] = {}
    stage_flags: dict[int, bool] = {}
    for pos, start in enumerate(stage_indices):
        end = stage_indices[pos + 1] if pos + 1 < len(stage_indices) else len(instructions)
        clause = _parse_from(instructions[start].arg)
        has_env = named_stages.get(clause.base_ref, False) or any(
            instruction.keyword == "ENV" and _env_sets_shutdown_timeout(instruction.arg)
            for instruction in instructions[start + 1 : end]
        )
        stage_flags[start] = has_env
        if clause.alias is not None:
            named_stages[clause.alias] = has_env
    return stage_flags


def _parse_from(arg: str) -> _FromClause:
    non_flags = [word for word in arg.split() if not word.startswith("--")]
    if not non_flags:
        return _FromClause(base_ref="", alias=None)
    base_ref = non_flags[0].casefold()
    if len(non_flags) >= _FROM_ALIAS_MIN_PARTS and non_flags[1].upper() == "AS":
        return _FromClause(base_ref=base_ref, alias=non_flags[2].casefold())
    return _FromClause(base_ref=base_ref, alias=None)


def _env_sets_shutdown_timeout(arg: str) -> bool:
    try:
        words = shlex.split(arg)
    except ValueError:
        return False
    if not words:
        return False
    if "=" not in words[0]:
        return words[0] == _SHUTDOWN_ENV and len(words) >= _ENV_PAIR_MIN_PARTS and bool(words[1].strip())
    return any(
        sep and key == _SHUTDOWN_ENV and bool(value.strip())
        for key, sep, value in (word.partition("=") for word in words)
    )


def _last_instruction(instructions: Sequence[_Instruction], keyword: str) -> _Instruction | None:
    found: _Instruction | None = None
    for instruction in instructions:
        if instruction.keyword == keyword:
            found = instruction
    return found


def _extract_invocations(
    entrypoint: _Instruction | None,
    cmd: _Instruction | None,
) -> list[_CommandInvocation]:
    ep_exec = _parse_json_exec_form(entrypoint.arg) if entrypoint is not None else None
    cmd_exec = _parse_json_exec_form(cmd.arg) if cmd is not None else None

    if entrypoint is not None and ep_exec is None:
        return _split_shell_command(entrypoint.arg, entrypoint.line)
    if entrypoint is not None and ep_exec is not None and cmd is not None and cmd_exec is not None:
        line = cmd.line if any("uvicorn" in word.casefold() for word in cmd_exec) else entrypoint.line
        return _expand_exec_words(ep_exec + cmd_exec, line)
    if entrypoint is not None and ep_exec is not None and cmd is None:
        return _expand_exec_words(ep_exec, entrypoint.line)
    if cmd is not None:
        return (
            _expand_exec_words(cmd_exec, cmd.line) if cmd_exec is not None else _split_shell_command(cmd.arg, cmd.line)
        )
    return []


def _parse_json_exec_form(arg: str) -> tuple[str, ...] | None:
    if not arg.startswith("["):
        return None
    try:
        loaded = parse_json(arg)
    except ValueError:
        return None
    if not isinstance(loaded, list):
        return None
    items: list[str] = []
    for item in loaded:
        if not isinstance(item, str):
            return None
        items.append(item)
    return tuple(items)


def _expand_exec_words(words: tuple[str, ...], line: int) -> list[_CommandInvocation]:
    if (unwrapped := _unwrap_shell_exec(words)) is not None:
        return _split_shell_command(unwrapped, line)
    return [_CommandInvocation(argv=words, line=line, shell_expanded=False)]


def _unwrap_shell_exec(words: tuple[str, ...]) -> str | None:
    stripped = _strip_wrappers(words)
    if not stripped or PurePosixPath(stripped[0]).name.casefold() not in _SHELLS:
        return None
    index = 1
    while index < len(stripped):
        word = stripped[index]
        if word.startswith("-") and not word.startswith("--") and "c" in word[1:]:
            return stripped[index + 1] if index + 1 < len(stripped) else None
        if word == "-o" and index + 1 < len(stripped):
            index += 2
            continue
        if word.startswith("-"):
            index += 1
            continue
        return None
    return None


def _split_shell_command(command: str, line: int) -> list[_CommandInvocation]:
    try:
        words = shlex.split(command)
    except ValueError:
        return []
    segments: list[list[str]] = []
    current: list[str] = []
    for word in words:
        if word in _SEPARATORS:
            if current:
                segments.append(current)
                current = []
        else:
            current.append(word)
    if current:
        segments.append(current)
    return [_CommandInvocation(argv=tuple(segment), line=line, shell_expanded=True) for segment in segments]


def _findings_for_invocations(path: Path, invocations: Sequence[_CommandInvocation]) -> list[Finding]:
    findings: list[Finding] = []
    reported_lines: set[int] = set()
    for invocation in invocations:
        if invocation.line in reported_lines or not _is_unbounded_uvicorn(invocation):
            continue
        reported_lines.add(invocation.line)
        findings.append(Finding(path, invocation.line, _CODE, _MESSAGE))
    return findings


def _is_unbounded_uvicorn(invocation: _CommandInvocation) -> bool:
    if (
        (uvicorn_args := _uvicorn_arguments(invocation.argv)) is None
        or _has_shutdown_timeout(uvicorn_args)
        or _is_local_dev(uvicorn_args)
    ):
        return False
    return not (invocation.shell_expanded and _has_unflagged_shell_var(uvicorn_args))


def _uvicorn_arguments(words: Sequence[str]) -> tuple[str, ...] | None:
    stripped = _strip_wrappers(words)
    if not stripped:
        return None
    first_bin = PurePosixPath(stripped[0]).name.casefold()
    if first_bin == "uvicorn":
        return stripped[1:]
    if _PYTHON_BIN.match(first_bin) is None:
        return None
    return _python_module_uvicorn_args(stripped)


def _python_module_uvicorn_args(words: Sequence[str]) -> tuple[str, ...] | None:
    index = 1
    while index < len(words):
        word = words[index]
        if word == "-m":
            return tuple(words[index + 2 :]) if index + 1 < len(words) and words[index + 1] == "uvicorn" else None
        if word in _PYTHON_FLAGS_WITH_VALUE and index + 1 < len(words):
            index += 2
            continue
        if word.startswith("-"):
            index += 1
            continue
        return None
    return None


def _strip_wrappers(words: Sequence[str]) -> tuple[str, ...]:
    index = 0
    total = len(words)
    while index < total:
        next_index = _advance_wrapper(words, index)
        if next_index == index:
            break
        index = next_index
    return tuple(words[index:])


def _advance_wrapper(words: Sequence[str], index: int) -> int:
    word = words[index]
    if _ENV_ASSIGN.match(word):
        return index + 1
    basename = PurePosixPath(word).name.casefold()
    if basename == "env":
        return _skip_env_wrapper(words, index + 1)
    if basename in _SIMPLE_WRAPPERS:
        return _skip_simple_wrapper(words, index + 1, basename)
    if basename in _RUNNER_BINS and index + 1 < len(words) and words[index + 1] == "run":
        return _skip_runner_flags(words, index + 2)
    return index


def _skip_env_wrapper(words: Sequence[str], index: int) -> int:
    total = len(words)
    while index < total and (words[index].startswith("-") or _ENV_ASSIGN.match(words[index])):
        index += 2 if words[index] in _ENV_FLAGS_WITH_VALUE and index + 1 < total else 1
    return index


def _skip_simple_wrapper(words: Sequence[str], index: int, basename: str) -> int:
    total = len(words)
    if basename in {"gosu", "su-exec"} and index < total:
        return index + 1
    while index < total and words[index].startswith("-"):
        if words[index] == "--":
            return index + 1
        index += 1
    return index


def _skip_runner_flags(words: Sequence[str], index: int) -> int:
    total = len(words)
    while index < total and words[index].startswith("-"):
        if words[index] == "--":
            return index + 1
        index += 2 if words[index] in _UV_RUN_FLAGS_WITH_VALUE and index + 1 < total else 1
    return index


def _has_shutdown_timeout(args: Sequence[str]) -> bool:
    for index, word in enumerate(args):
        if word == _SHUTDOWN_FLAG:
            return index + 1 < len(args) and bool(args[index + 1].strip())
        if word.startswith(f"{_SHUTDOWN_FLAG}="):
            return bool(word.partition("=")[2].strip())
    return False


def _is_local_dev(args: Sequence[str]) -> bool:
    return any(word == "--reload" or _is_loopback_host(args, index) for index, word in enumerate(args))


def _is_loopback_host(args: Sequence[str], index: int) -> bool:
    word = args[index]
    if word == "--host":
        return index + 1 < len(args) and args[index + 1] in _LOOPBACK_HOSTS
    return word.startswith("--host=") and word.partition("=")[2] in _LOOPBACK_HOSTS


def _has_unflagged_shell_var(args: Sequence[str]) -> bool:
    skip_next = False
    for word in args:
        if skip_next:
            skip_next = False
            continue
        if word.startswith("--"):
            if "=" not in word:
                skip_next = word not in _UVICORN_BOOLEAN_FLAGS
            continue
        if word.startswith("-") and len(word) == _SHORT_FLAG_LENGTH:
            skip_next = True
            continue
        if _SHELL_VAR.search(word) is not None:
            return True
    return False
