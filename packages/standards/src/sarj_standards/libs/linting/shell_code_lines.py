from collections import deque
import re
from typing import TYPE_CHECKING, Final, NamedTuple


if TYPE_CHECKING:
    from collections.abc import Iterator


_CODE: Final = re.compile(
    r"""
      (?P<newline>\n)
    | (?P<space>[^\S\n]+)
    | (?P<comment>(?<![^\s;|&(])\#[^\n]*)
    | (?P<string>\$'(?:\\.|[^'\\])*'|'[^']*')
    | (?P<double>")
    | (?P<arithmetic>\(\((?:[^()\n]|\([^()\n]*\))*\)\))
    | (?P<open>\()
    | (?P<close>\))
    | (?P<here_string><<<)
    | (?P<heredoc><<(?P<strip>-?)[ \t]*(?P<word>(?:'[^'\n]*'|"[^"\n]*"|\\.|[^\s;|&()<>'"\\])+))
    | (?P<word_part>[\w./=,:@%+*?{}\[\]-]+|\\.|.)
    """,
    re.VERBOSE | re.DOTALL,
)
_DOUBLE_QUOTED: Final = re.compile(
    r"""
      (?P<close>")
    | (?P<arithmetic>\$\(\((?:[^()\n]|\([^()\n]*\))*\)\))
    | (?P<open>\$\()
    | (?P<text>[^"\\$]+|\\.|.)
    """,
    re.VERBOSE | re.DOTALL,
)
_NOT_CODE: Final = frozenset({"newline", "space", "comment", "text"})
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
        if kind not in _NOT_CODE and not (kind == "close" and contexts[-1] is _DOUBLE_QUOTED) and line != reported:
            yield line
            reported = line
        match kind:
            case "double":
                contexts.append(_DOUBLE_QUOTED)
            case "open":
                contexts.append(_CODE)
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
