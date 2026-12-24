from collections import deque
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, NamedTuple


if TYPE_CHECKING:
    from collections.abc import Iterator


def _code_ending_at(closer: str) -> re.Pattern[str]:
    return re.compile(
        rf"""
          (?P<newline>\n)
        | (?P<space>[^\S\n]+)
        | (?P<comment>(?<![^\s;|&(])\#[^\n{closer if closer == "`" else ""}]*)
        | (?P<string>\$'(?:\\.|[^'\\])*'|'[^']*')
        | (?P<double>")
        | (?P<arithmetic>\(\((?:[^()\n]|\([^()\n]*\))*\)\))
        | (?P<open>\()
        | (?P<close>{re.escape(closer)})
        | (?P<here_string><<<)
        | (?P<heredoc><<(?P<strip>-?)[ \t]*(?P<word>(?:'[^'\n]*'|"[^"\n]*"|\\.|[^\s;|&()<>'"\\])+))
        | (?P<word_part>[\w./=,:@%+*?{{}}\[\]-]+|\\.|.)
        """,
        re.VERBOSE | re.DOTALL,
    )


def _text_ending_at(closer: str, literal: str) -> re.Pattern[str]:
    return re.compile(
        rf"""
          (?P<close>{re.escape(closer)})
        | (?P<arithmetic>\$\(\((?:[^()\n]|\([^()\n]*\))*\)\))
        | (?P<open>\$\()
        | (?P<expansion>\$\{{)
        | (?P<backtick>`)
        | (?P<double>")
        | (?P<text>{literal}|[^"'\\$`}}]+|\\.|.)
        """,
        re.VERBOSE | re.DOTALL,
    )


_CODE: Final = _code_ending_at(")")
_BACKTICKED: Final = _code_ending_at("`")
_DOUBLE_QUOTED: Final = _text_ending_at('"', "'")
_EXPANSION: Final = _text_ending_at("}", r"'[^'\n}]*'")
_NESTED: Final = MappingProxyType(
    {"double": _DOUBLE_QUOTED, "open": _CODE, "expansion": _EXPANSION, "backtick": _BACKTICKED}
)
_TEXT: Final = frozenset({_DOUBLE_QUOTED, _EXPANSION})
_NOT_CODE: Final = frozenset({"newline", "space", "comment", "text", "expansion"})
_QUOTING: Final = re.compile(r"['\"\\]")


class _Heredoc(NamedTuple):
    delimiter: str
    strip_tabs: bool


def shell_code_lines(source: str) -> Iterator[int]:
    contexts = [_CODE]
    heredocs: deque[_Heredoc] = deque()
    cursor, line, reported = 0, 1, 0
    while (token := contexts[-1].match(source, cursor)) is not None:
        kind, end = token.lastgroup, token.end()
        if kind not in _NOT_CODE and not (kind == "close" and contexts[-1] in _TEXT) and line != reported:
            yield line
            reported = line
        match kind:
            case "double" | "open" | "expansion" | "backtick":
                contexts.append(_NESTED[kind])
            case "close" if len(contexts) > 1:
                contexts.pop()
            case "heredoc":
                heredocs.append(_Heredoc(_QUOTING.sub("", token["word"]), token["strip"] == "-"))
            case "newline":
                end = _after_heredoc_bodies(source, end, heredocs)
            case _:
                pass
        line += source.count("\n", cursor, end)
        cursor = end


def _after_heredoc_bodies(source: str, start: int, heredocs: deque[_Heredoc]) -> int:
    while heredocs:
        heredoc = heredocs.popleft()
        indent = r"\t*" if heredoc.strip_tabs else ""
        terminator = re.compile(rf"^{indent}{re.escape(heredoc.delimiter)}(?:\n|\Z)", re.MULTILINE).search(
            source, start
        )
        if terminator is not None:
            start = terminator.end()
    return start
