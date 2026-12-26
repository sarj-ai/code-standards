from pathlib import PurePosixPath
import re
import shlex
from typing import TYPE_CHECKING, Final

from sarj_python_lint.interpreter_argv import unwrap_command

from .shell_ast import ShellParseError, ShellSyntaxError, parse_shell, shell_nodes


if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic import JsonValue

    from sarj_standards.libs.diagnostics import Location, SourceDocument


SHELLCHECK_ARGS: Final = (
    "--norc",
    "--extended-analysis=true",
    (
        "--enable=avoid-negated-conditions,avoid-nullary-conditions,check-extra-masked-returns,check-set-e-suppressed,"
        "deprecate-which,quote-safe-variables,useless-use-of-cat"
    ),
    "--severity=style",
    "--exclude=SC2001",
    "--source-path=SCRIPTDIR",
    "--format=json1",
)
ACTION_EXCLUSIONS: Final = "SC1091,SC2194,SC2050,SC2153,SC2154,SC2157,SC2043"
WARNING_RULES: Final = frozenset({"SC2310", "SC2311"})
ERROR_RULES: Final = frozenset(
    {
        "SC1001",
        "SC1003",
        "SC1007",
        "SC1010",
        "SC1011",
        "SC1012",
        "SC1014",
        "SC1078",
        "SC1079",
        "SC1083",
        "SC1107",
        "SC1110",
        "SC1111",
        "SC1112",
        "SC1132",
    }
)
_FOREIGN_PROGRAM_OPTION_RE: Final = re.compile(rb"(?<=[ \t])--(?:command|jq)[= ]\Z")
_SCRIPT_LINES_RE: Final = re.compile(
    rb"(?<![^\s;&|({])printf[ \t]+'[^'\n]*'[ \t]+'#!/[^'\n]*'(?:[ \t]|\\\n|'[^']*')*\Z"
)
_TERRAFORM_INTERPOLATION_RE: Final = re.compile(rb"(?<!\$)\$\{[^{}']*\}")
_SHELL_EXPANSION_RE: Final = re.compile(rb"\$[{(0-9A-Za-z_]|`")


def quotes_foreign_program(quote: Location, document: SourceDocument) -> bool:
    if quote.region is None:
        return False
    source = document.text.encode("utf-8", errors="surrogateescape")
    start = quote.region.start.byte_offset
    before = source[:start]
    if _FOREIGN_PROGRAM_OPTION_RE.search(before) is not None or _writes_script(before, document.text):
        return True
    if document.path.suffix != ".tftpl":
        return False
    rendered = _TERRAFORM_INTERPOLATION_RE.sub(b"", source[start : quote.region.end.byte_offset])
    return _SHELL_EXPANSION_RE.search(rendered) is None


def _writes_script(before: bytes, source: str) -> bool:
    script = _SCRIPT_LINES_RE.search(before)
    if script is None:
        return False
    prefix = before[: script.start()].rstrip(b" \t")
    if not prefix or (prefix.endswith(b"\n") and not prefix.endswith(b"\\\n")):
        return True
    try:
        tree = parse_shell(source)
    except ShellParseError, ShellSyntaxError:
        return False
    for node in shell_nodes(dict(tree)):
        match node:
            case {"Type": "CallExpr", "Args": list() as args} if _printf_at(args, before, script.start()):
                return True
            case _:
                pass
    return False


def _printf_at(args: Sequence[JsonValue], before: bytes, offset: int) -> bool:
    words: list[str] = []
    for arg in args:
        match arg:
            case {"Pos": {"Offset": int(start)}, "End": {"Offset": int(end)}} if start <= offset:
                words.append(before[start:end].decode("utf-8", errors="surrogateescape"))
                if start == offset:
                    return _runs_printf(words)
            case _:
                break
    return False


def _runs_printf(words: Sequence[str]) -> bool:
    try:
        command = unwrap_command(shlex.split(" ".join(words)))
    except ValueError:
        return False
    match command:
        case ("printf",) | ("builtin", "printf") | ("builtin", "--", "printf"):
            return True
        case (program, "printf"):
            return PurePosixPath(program).name in {"busybox", "toybox"}
        case _:
            return False
