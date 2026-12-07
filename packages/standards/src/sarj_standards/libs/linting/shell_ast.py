from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- catches bounded runner timeout, never executes here.
from typing import TYPE_CHECKING

from sarj_standards.libs.json_boundary import parse_json_result
from sarj_standards.libs.result import Failure, Success


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from pydantic import JsonValue


_MAX_CACHE_CHARACTERS = 1_048_576
_MAX_CACHE_ENTRIES = 128


@dataclass(slots=True)
class _ShellParserState:
    executable: Path | None = None
    retained_characters: int = 0


class ShellParseError(RuntimeError):
    pass


class ShellSyntaxError(ValueError):  # sarj-noqa: SARJ542 -- Preserve native shell parser rejection.
    pass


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
