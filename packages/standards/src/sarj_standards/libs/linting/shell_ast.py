from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- catches bounded runner timeout, never executes here.
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sarj_python_lint.interpreter_argv import UnprovableCommandError, unwrap_command

from sarj_standards.libs.json_boundary import parse_json_result
from sarj_standards.libs.result import Failure, Success


if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from pydantic import JsonValue


_MAX_CACHE_CHARACTERS = 1_048_576
_MAX_CACHE_ENTRIES = 128


@dataclass(slots=True)
class _ShellParserState:
    executable: Path | None
    retained_characters: int = 0


class ShellParseError(RuntimeError):
    pass


class ShellSyntaxError(ValueError):  # sarj-noqa: SARJ542 -- Preserve native shell parser rejection.
    pass


SHELL_SCRIPT_SUFFIXES = frozenset({".sh", ".bash"})


class _CommentPosition(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, hide_input_in_errors=True)

    line: PositiveInt = Field(alias="Line")
    column: PositiveInt = Field(alias="Col")


class ShellComment(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, hide_input_in_errors=True)

    position: _CommentPosition = Field(alias="Hash")
    text: str = Field(default="", alias="Text")


def shell_comments(tree: Mapping[str, JsonValue]) -> Iterator[ShellComment]:
    for value in tree.values():
        yield from _shell_comments(value)


def _shell_comments(value: JsonValue) -> Iterator[ShellComment]:
    match value:
        case {"Hash": _}:
            yield ShellComment.model_validate(value)
        case dict():
            for key, child in value.items():
                if key != "Hdoc":
                    yield from _shell_comments(child)
        case list():
            for child in value:
                yield from _shell_comments(child)
        case _:
            return


def shell_nodes(value: JsonValue) -> Iterator[dict[str, JsonValue]]:
    match value:
        case dict():
            yield value
            for key, child in value.items():
                if key not in {"Pos", "End"}:
                    yield from shell_nodes(child)
        case list():
            for child in value:
                yield from shell_nodes(child)
        case _:
            return


def word_text(word: JsonValue) -> str:
    match word:
        case {"Type": "Lit" | "SglQuoted", "Value": str(value)}:
            return value
        case {"Type": "ParamExp" | "CmdSubst" | "ArithmExp" | "ProcSubst"}:
            return "$"
        case {"Parts": list() as parts}:
            return "".join(map(word_text, parts))
        case _:
            return ""


def command_words(node: Mapping[str, JsonValue]) -> tuple[str, ...]:
    match node:
        case {"Type": "CallExpr", "Args": list() as arguments}:
            words = tuple(map(word_text, arguments))
        case _:
            return ()
    try:
        return unwrap_command(words)
    except UnprovableCommandError:
        return words


def read_names(value: JsonValue) -> Iterator[str]:
    for node in shell_nodes(value):
        match node:
            case {"Type": "ParamExp", "Param": {"Value": str(name)}}:
                yield name
            case _:
                continue


def may_carry_options(argument: JsonValue) -> bool:
    match argument:
        case {"Parts": [{"Type": "ParamExp" | "CmdSubst"}, *_]}:
            return True
        case _:
            return expands_list(argument)


def expands_list(argument: JsonValue) -> bool:
    return any(map(_expands_list, shell_nodes(argument)))


def _expands_list(node: Mapping[str, JsonValue]) -> bool:
    match node:
        case {"Type": "ParamExp", "Index": dict()} | {"Type": "ParamExp", "Param": {"Value": "@" | "*"}}:
            return True
        case _:
            return False


def checked_executable() -> Path:
    return _checked_executable()


def _checked_executable() -> Path:
    from .devops_tools import NativeToolError, checked_tool  # ruff: ignore[import-outside-top-level] -- native registry imports the textlint adapter.

    try:
        tool = checked_tool("shfmt", root=Path.cwd())
        if tool.executable is None:
            msg = "checked shfmt did not resolve an absolute executable"
            raise ShellParseError(msg)
    except (OSError, subprocess.SubprocessError, NativeToolError) as error:
        msg = f"shfmt failed: {error}"
        raise ShellParseError(msg) from error
    else:
        return tool.executable


def make_shell_parser() -> Callable[[str], Mapping[str, JsonValue]]:
    callback_state = _ShellParserState(executable=None)
    cache: dict[str, str] = {}

    def parse(source: str) -> Mapping[str, JsonValue]:
        if callback_state.executable is None:
            callback_state.executable = _checked_executable()
        if source in cache:
            return _shell_tree(cache[source])
        payload = _shell_json(source, executable=callback_state.executable, dialect="bash")
        tree = _shell_tree(payload)
        size = len(source) + len(payload)
        if size <= _MAX_CACHE_CHARACTERS:
            if len(cache) >= _MAX_CACHE_ENTRIES or callback_state.retained_characters + size > _MAX_CACHE_CHARACTERS:
                cache.clear()
                callback_state.retained_characters = 0
            cache[source] = payload
            callback_state.retained_characters += size
        return tree

    return parse


def parse_shell(source: str, *, dialect: str = "bash") -> Mapping[str, JsonValue]:
    return _parse_shell(source, executable=_checked_executable(), dialect=dialect)


def _parse_shell(source: str, *, executable: Path, dialect: str) -> Mapping[str, JsonValue]:
    return _shell_tree(_shell_json(source, executable=executable, dialect=dialect))


def _shell_json(source: str, *, executable: Path, dialect: str) -> str:
    from .external import run_process_input  # ruff: ignore[import-outside-top-level] -- runner imports textlint; avoid a module cycle.

    if dialect not in {"bash", "posix", "mksh", "bats", "zsh"}:
        msg = f"unsupported shfmt dialect: {dialect}"
        raise ShellParseError(msg)
    try:
        result = run_process_input(
            [str(executable), "--to-json", f"--language-dialect={dialect}"], cwd=Path.cwd(), source=source
        )
    except (OSError, subprocess.SubprocessError) as error:
        msg = f"shfmt failed: {error}"
        raise ShellParseError(msg) from error
    if result.returncode == 1 and result.stderr.strip() and not result.stdout.strip():
        raise ShellSyntaxError(result.stderr.strip())
    if result.returncode != 0 or result.stderr.strip():
        msg = "shfmt did not complete the typed-JSON analysis protocol"
        raise ShellParseError(msg)
    return result.stdout


def _shell_tree(payload: str) -> Mapping[str, JsonValue]:
    match parse_json_result(payload):
        case Success(value=dict() as tree) if tree.get("Type") == "File":
            return dict(tree)
        case Success():
            msg = "shfmt returned no File AST"
        case Failure():
            msg = "shfmt returned invalid JSON"
    raise ShellParseError(msg)
