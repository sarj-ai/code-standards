from dataclasses import dataclass
from pathlib import PurePosixPath
import re
import shlex
from typing import TYPE_CHECKING, Final

from sarj_standards.libs.json_boundary import parse_json


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from pydantic import NonNegativeInt

_ESCAPE_DIRECTIVE: Final = re.compile(r"^\s*#\s*escape\s*=\s*(\S)\s*$", re.IGNORECASE)
_HEREDOC_START: Final = re.compile(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?")
_HEREDOC_INSTRUCTIONS: Final = frozenset({"COPY", "RUN"})
_PYTHON_BIN: Final = re.compile(r"^python(?:\d+(?:\.\d+)*)?$", re.IGNORECASE)
_ENV_ASSIGN: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SHELL_VAR: Final = re.compile(r"\$(?:[@*]|[A-Za-z_][A-Za-z0-9_]*|\{[^}]+\})")
_NUMERIC_LITERAL: Final = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")
_LOOPBACK_HOSTS: Final = frozenset({"127.0.0.1", "::1", "localhost"})
_TRUTHY_ENV_VALUES: Final = frozenset({"1", "on", "true", "yes"})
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
        "--http2",
        "--no-access-log",
        "--no-date-header",
        "--no-http2",
        "--no-proxy-headers",
        "--no-reset-contextvars",
        "--no-server-header",
        "--no-use-colors",
        "--proxy-headers",
        "--reload",
        "--reset-contextvars",
        "--server-header",
        "--use-colors",
    }
)
_SEPARATORS: Final = frozenset({"&&", ";", "|", "||"})
_CHAIN_SEPARATORS: Final = frozenset({"&&", ";"})
_FROM_ALIAS_MIN_PARTS: Final = 3
_ENV_PAIR_MIN_PARTS: Final = 2
_SHORT_FLAG_LENGTH: Final = 2
_UVICORN_HOST_ENV: Final = "UVICORN_HOST"
_UVICORN_RELOAD_ENV: Final = "UVICORN_RELOAD"


@dataclass(frozen=True, slots=True, kw_only=True)
class UvicornInvocation:
    args: tuple[str, ...]
    env: Mapping[str, str]
    line: int
    shell_expanded: bool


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
class _CommandSegment:
    argv: tuple[str, ...]
    env: Mapping[str, str]
    line: int
    shell_expanded: bool


def final_stage_uvicorn_invocations(path: Path, source: str) -> list[UvicornInvocation]:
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
    stage_env = _collect_stage_envs(instructions, stage_indices).get(final_start, {})
    final_instructions = instructions[final_start:]
    segments = _extract_command_segments(
        _last_instruction(final_instructions, "ENTRYPOINT"),
        _last_instruction(final_instructions, "CMD"),
        stage_env,
    )
    invocations: list[UvicornInvocation] = []
    for segment in segments:
        inv_env = dict(segment.env)
        uvicorn_args = _uvicorn_arguments(segment.argv, inv_env)
        if (
            uvicorn_args is None
            or _is_local_dev(uvicorn_args, inv_env)
            or (segment.shell_expanded and _has_unflagged_shell_var(uvicorn_args))
        ):
            continue
        invocations.append(
            UvicornInvocation(
                args=uvicorn_args,
                env=inv_env,
                line=segment.line,
                shell_expanded=segment.shell_expanded,
            )
        )
    return invocations


def last_flag_value(args: Sequence[str], flag: str) -> str | None:
    prefix = f"{flag}="
    found: str | None = None
    index = 0
    total = len(args)
    while index < total:
        word = args[index]
        if word == "--":
            break
        if word == flag:
            next_word = args[index + 1] if index + 1 < total else ""
            if not next_word or _looks_like_flag(next_word):
                found = ""
                index += 1
            else:
                found = next_word
                index += 2
            continue
        if word.startswith(prefix):
            found = word.partition("=")[2]
            index += 1
            continue
        if _takes_option_value(word):
            index += 2
            continue
        index += 1
    return found


def has_shell_var(value: str) -> bool:
    return _SHELL_VAR.search(value) is not None


def is_numeric_literal(value: str) -> bool:
    return _NUMERIC_LITERAL.fullmatch(value) is not None


def _looks_like_flag(word: str) -> bool:
    return word.startswith("-") and not is_numeric_literal(word)


def _takes_option_value(word: str) -> bool:
    if word.startswith("--"):
        return "=" not in word and word not in _UVICORN_BOOLEAN_FLAGS
    return word.startswith("-") and len(word) == _SHORT_FLAG_LENGTH and word != "-h"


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
        parts = joined.text.split(None, 1)
        keyword = parts[0].upper()
        arg = parts[1].strip() if len(parts) > 1 else ""
        instructions.append(_Instruction(keyword=keyword, arg=arg, line=start_line))
        next_index = joined.end_index + 1
        if keyword in _HEREDOC_INSTRUCTIONS:
            index = _skip_heredocs(lines, next_index, _HEREDOC_START.findall(arg))
        else:
            index = next_index
    return instructions


def _join_continued_line(lines: Sequence[str], index: int, first: str) -> _JoinedLine:
    total = len(lines)
    parts = [first]
    while parts[-1].endswith("\\") and not parts[-1].endswith("\\\\"):
        parts[-1] = parts[-1][:-1].rstrip()
        index += 1
        while index < total and (not lines[index].strip() or lines[index].strip().startswith("#")):
            index += 1
        if index < total:
            parts.append(lines[index].strip())
    return _JoinedLine(text=" ".join(part for part in parts if part), end_index=index)


def _skip_heredocs(lines: Sequence[str], index: int, delimiters: Sequence[str]) -> int:
    total = len(lines)
    cursor = index
    for delimiter in delimiters:
        probe = cursor
        while probe < total and lines[probe].strip() != delimiter:
            probe += 1
        if probe < total:
            cursor = probe + 1
    return cursor


def _collect_stage_envs(
    instructions: Sequence[_Instruction],
    stage_indices: Sequence[int],
) -> dict[int, dict[str, str]]:
    named_stages: dict[str, dict[str, str]] = {}
    stage_envs: dict[int, dict[str, str]] = {}
    for pos, start in enumerate(stage_indices):
        end = stage_indices[pos + 1] if pos + 1 < len(stage_indices) else len(instructions)
        clause = _parse_from(instructions[start].arg)
        env = dict(named_stages.get(clause.base_ref, {}))
        for instruction in instructions[start + 1 : end]:
            if instruction.keyword == "ENV":
                _apply_env_instruction(instruction.arg, env)
        stage_envs[start] = env
        if clause.alias is not None:
            named_stages[clause.alias] = env
    return stage_envs


def _parse_from(arg: str) -> _FromClause:
    non_flags = [word for word in arg.split() if not word.startswith("--")]
    if not non_flags:
        return _FromClause(base_ref="", alias=None)
    base_ref = non_flags[0].casefold()
    if len(non_flags) >= _FROM_ALIAS_MIN_PARTS and non_flags[1].upper() == "AS":
        return _FromClause(base_ref=base_ref, alias=non_flags[2].casefold())
    return _FromClause(base_ref=base_ref, alias=None)


def _apply_env_instruction(arg: str, env: dict[str, str]) -> None:
    try:
        words = shlex.split(arg)
    except ValueError:
        return
    if not words:
        return
    if "=" not in words[0]:
        value = " ".join(words[1:]) if len(words) >= _ENV_PAIR_MIN_PARTS else ""
        env[words[0]] = value
        return
    for word in words:
        key, sep, value = word.partition("=")
        if sep and key:
            env[key] = value


def _last_instruction(instructions: Sequence[_Instruction], keyword: str) -> _Instruction | None:
    found: _Instruction | None = None
    for instruction in instructions:
        if instruction.keyword == keyword:
            found = instruction
    return found


def _extract_command_segments(
    entrypoint: _Instruction | None,
    cmd: _Instruction | None,
    stage_env: Mapping[str, str],
) -> list[_CommandSegment]:
    ep_exec = _parse_json_exec_form(entrypoint.arg) if entrypoint is not None else None
    cmd_exec = _parse_json_exec_form(cmd.arg) if cmd is not None else None

    if entrypoint is not None and ep_exec is None:
        return _split_shell_command(entrypoint.arg, entrypoint.line, stage_env)
    if entrypoint is not None and ep_exec is not None and cmd is not None and cmd_exec is not None:
        line = cmd.line if any("uvicorn" in word.casefold() for word in cmd_exec) else entrypoint.line
        return _expand_exec_words(ep_exec + cmd_exec, line, stage_env)
    if entrypoint is not None and ep_exec is not None and cmd is None:
        return _expand_exec_words(ep_exec, entrypoint.line, stage_env)
    if cmd is not None:
        if cmd_exec is not None:
            return _expand_exec_words(cmd_exec, cmd.line, stage_env)
        effective_env = dict(stage_env)
        if ep_exec is not None:
            _strip_wrappers(ep_exec, effective_env)
        return _split_shell_command(cmd.arg, cmd.line, effective_env)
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


def _expand_exec_words(
    words: tuple[str, ...],
    line: int,
    stage_env: Mapping[str, str],
) -> list[_CommandSegment]:
    wrapper_env = dict(stage_env)
    if (unwrapped := _unwrap_shell_exec(words, wrapper_env)) is not None:
        return _split_shell_command(unwrapped, line, wrapper_env)
    return [_CommandSegment(argv=words, env=stage_env, line=line, shell_expanded=False)]


def _unwrap_shell_exec(words: tuple[str, ...], env: dict[str, str]) -> str | None:
    stripped = _strip_wrappers(words, env)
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


def _split_shell_command(
    command: str,
    line: int,
    stage_env: Mapping[str, str],
) -> list[_CommandSegment]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:
        return []
    segments: list[_CommandSegment] = []
    current: list[str] = []
    running_env = dict(stage_env)
    for word in words:
        if word in _SEPARATORS:
            if current:
                _record_shell_segment(current, line, running_env, segments)
                if word not in _CHAIN_SEPARATORS:
                    running_env = dict(stage_env)
                current = []
        else:
            current.append(word)
    if current:
        _record_shell_segment(current, line, running_env, segments)
    return segments


def _record_shell_segment(
    words: Sequence[str],
    line: int,
    running_env: dict[str, str],
    segments: list[_CommandSegment],
) -> None:
    if not words:
        return
    if words[0] == "export":
        for assignment in words[1:]:
            if _ENV_ASSIGN.match(assignment):
                key, _, value = assignment.partition("=")
                running_env[key] = value
        return
    if words[0] == "unset":
        for name in words[1:]:
            if not name.startswith("-"):
                running_env.pop(name, None)
        return
    segments.append(_CommandSegment(argv=tuple(words), env=dict(running_env), line=line, shell_expanded=True))


def _uvicorn_arguments(words: Sequence[str], env: dict[str, str]) -> tuple[str, ...] | None:
    stripped = _strip_wrappers(words, env)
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


def _strip_wrappers(words: Sequence[str], env: dict[str, str]) -> tuple[str, ...]:
    index = 0
    total = len(words)
    while index < total:
        next_index = _advance_wrapper(words, index, env)
        if next_index == index:
            break
        index = next_index
    return tuple(words[index:])


def _advance_wrapper(words: Sequence[str], index: int, env: dict[str, str]) -> int:
    word = words[index]
    if _ENV_ASSIGN.match(word):
        key, _, value = word.partition("=")
        env[key] = value
        return index + 1
    basename = PurePosixPath(word).name.casefold()
    if basename == "env":
        return _skip_env_wrapper(words, index + 1, env)
    if basename in _SIMPLE_WRAPPERS:
        return _skip_simple_wrapper(words, index + 1, basename)
    if basename in _RUNNER_BINS and index + 1 < len(words) and words[index + 1] == "run":
        return _skip_runner_flags(words, index + 2)
    return index


def _skip_env_wrapper(words: Sequence[str], index: int, env: dict[str, str]) -> int:
    total = len(words)
    while index < total:
        word = words[index]
        if word == "--":
            return index + 1
        if word in {"-", "-i", "--ignore-environment"}:
            env.clear()
            index += 1
            continue
        if word in {"-u", "--unset"} and index + 1 < total:
            env.pop(words[index + 1], None)
            index += 2
            continue
        if word.startswith("-u") and len(word) > _SHORT_FLAG_LENGTH:
            env.pop(word[_SHORT_FLAG_LENGTH:], None)
            index += 1
            continue
        if word.startswith("--unset="):
            env.pop(word.partition("=")[2], None)
            index += 1
            continue
        if word in _ENV_FLAGS_WITH_VALUE and index + 1 < total:
            index += 2
            continue
        if word.startswith("-"):
            index += 1
            continue
        if _ENV_ASSIGN.match(word):
            key, _, value = word.partition("=")
            env[key] = value
            index += 1
            continue
        break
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


def _is_local_dev(args: Sequence[str], env: Mapping[str, str]) -> bool:
    if (
        any(word == "--reload" for word in args)
        or env.get(_UVICORN_RELOAD_ENV, "").strip().casefold() in _TRUTHY_ENV_VALUES
    ):
        return True
    if (cli_host := last_flag_value(args, "--host")) is not None:
        return cli_host in _LOOPBACK_HOSTS
    return env.get(_UVICORN_HOST_ENV, "") in _LOOPBACK_HOSTS


def _has_unflagged_shell_var(args: Sequence[str]) -> bool:
    skip_next = False
    for word in args:
        if skip_next:
            skip_next = False
            continue
        if word == "--":
            break
        if _takes_option_value(word):
            skip_next = True
            continue
        if word.startswith("-"):
            continue
        if _SHELL_VAR.search(word) is not None:
            return True
    return False
