from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final

from sarj_python_lint.interpreter_argv import UnprovableCommandError, unwrap_command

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
        "SC2154",
    }
)
_FOREIGN_PROGRAM_OPTION_RE: Final = re.compile(rb"(?<=[ \t])--(?:command|jq)[= ]\Z")
_SCRIPT_LINES_RE: Final = re.compile(
    rb"(?<![^\s;&|({])printf[ \t]+'[^'\n]*'[ \t]+'#!/[^'\n]*'(?:[ \t]|\\\n|'[^']*')*\Z"
)
_TERRAFORM_INTERPOLATION_RE: Final = re.compile(rb"(?<!\$)\$\{[^{}']*\}")
_TERRAFORM_INPUT_RE: Final = re.compile(r"(?<!\$)\$\{[a-zA-Z_][a-zA-Z_0-9]*\}")
_TERRAFORM_ESCAPE_RE: Final = re.compile(r"(?<![\\$])(\\*)\$\$\{")
_SHELL_EXPANSION_RE: Final = re.compile(rb"\$[{(0-9A-Za-z_]|`")


def terraform_shell_variables(text: str) -> str:
    masked_inputs = _TERRAFORM_INPUT_RE.sub(lambda match: "." * len(match[0]), text)
    return _TERRAFORM_ESCAPE_RE.sub(r".\1${", masked_inputs)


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
        return True
    for node in shell_nodes(dict(tree)):
        match node:
            case {"Hash": {"Offset": int(start)}, "End": {"Offset": int(end)}} if start < script.start() < end:
                return False
            case {"Type": "CallExpr", "Args": list() as args} if _search_argument(args, script.start()):
                return False
            case _:
                pass
    return True


def _search_argument(args: Sequence[JsonValue], offset: int) -> bool:
    words: list[str] = []
    for arg in args:
        match arg:
            case {"Pos": {"Offset": int(start)}, "Parts": [{"Type": "Lit", "Value": str(word)}]} if start <= offset:
                if start == offset:
                    break
                words.append(word)
            case _:
                return False
    else:
        return False
    try:
        command = unwrap_command(words)
    except UnprovableCommandError:
        return False
    return bool(command) and PurePosixPath(command[0]).name in {"grep", "egrep", "fgrep"}
