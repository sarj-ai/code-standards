import ast
import keyword
import re
from typing import TYPE_CHECKING, ClassVar, final, override
from unicodedata import normalize

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_FIELD_PREFIX = re.compile(r":(?:param(?:eter)?|arg(?:ument)?|keyword|kwarg|kwparam)\s+")
_EXAMPLE_HEADINGS = frozenset({"example", "examples", "example:", "examples:", "example::", "examples::"})
_HTTP_METHODS = frozenset({"delete", "get", "head", "options", "patch", "post", "put"})
_BAD = '''\
def render_routes(routes, *, queue_slug):
    """Build the routing report.

    :param routes: Destinations in failover order.
    :param str queue_name: Queue identifier for the heading.
    """
    return f"{queue_slug} -> {' / '.join(routes)}"
'''
_GOOD = _BAD.replace("queue_name", "queue_slug")


@final
class StaleDocstringParameter(Rule):
    id = "stale-docstring-parameter"
    code = "SARJ826"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A Sphinx parameter field names an argument absent from the function signature.",
        rationale="After a rename, generated documentation and runtime help can suggest an obsolete keyword.",
        remediation="Correct the name in the field or remove the field if the argument no longer exists.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks top-level Sphinx parameter fields with an identifier and optional inline type.",
            "Requires a matching field unless one field describes a signature with one argument besides self or cls.",
            (
                "Skips indented fields relative to the opening docstring line, stops at example headings or code "
                "fences, and skips docstrings starting with a literal block. Does not parse full reStructuredText."
            ),
            "Skips generated files, variadic signatures and HTTP methods taking request.",
            "Skips decorated functions except for bare classmethod and staticmethod.",
        ),
        examples={
            "obsolete-keyword": RuleExample(
                title="The routing report still advertises the old keyword",
                outcome=ExampleOutcome.MATCH,
                files={"app/routes.py": _BAD},
                focus_path="app/routes.py",
                expected_count=1,
                public=True,
            ),
            "current-keyword": RuleExample(
                title="The documented keyword matches the signature",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/routes.py": _GOOD},
                focus_path="app/routes.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not any(marker in context.source for marker in (":param", ":arg", ":kw", ":keyword"))
            or context.generated
            or context.tree is None
        ):
            return []
        findings: list[Diagnostic] = []
        for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            stale = _stale_fields(node, context.source_lines)
            if not stale or context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            names = ", ".join(f"`{name}`" for name in sorted(stale))
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    message=(
                        f"`{node.name}` documents {names} outside its signature. "
                        "Correct the parameter names or remove obsolete fields."
                    ),
                    severity=Severity.WARNING,
                )
            )
        return sorted(findings, key=lambda finding: finding.line)


def _stale_fields(node: ast.FunctionDef | ast.AsyncFunctionDef, source_lines: Sequence[str]) -> set[str]:
    args = node.args
    if (
        args.vararg
        or args.kwarg
        or any(
            not isinstance(item, ast.Name) or item.id not in {"classmethod", "staticmethod"}
            for item in node.decorator_list
        )
    ):
        return set()
    raw_docstring = ast.get_docstring(node, clean=False)
    if not raw_docstring:
        return set()
    parameters = {arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)}
    if node.name in _HTTP_METHODS and "request" in parameters:
        return set()
    fields = _field_names(raw_docstring, _opening_column(node.body[0], source_lines))
    single_argument = len(fields) == 1 and len(parameters - {"self", "cls"}) == 1
    if not single_argument and fields.isdisjoint(parameters):
        return set()
    return fields - parameters


def _opening_column(doc_expr: ast.stmt, source_lines: Sequence[str]) -> int:
    line_index = doc_expr.lineno - 1
    if 0 <= line_index < len(source_lines):
        prefix = source_lines[line_index].encode("utf-8")[: doc_expr.col_offset].decode("utf-8", errors="ignore")
        return len(prefix.expandtabs())
    return doc_expr.col_offset


def _field_names(raw_docstring: str, opening_col: int) -> set[str]:
    names: set[str] = set()
    for line in _docstring_lines(raw_docstring, opening_col):
        stripped = line.rstrip()
        if stripped.startswith(("```", "~~~")) or stripped.lstrip("#").strip().casefold() in _EXAMPLE_HEADINGS:
            break
        if name := _parse_field_name(line):
            names.add(name)
    return names


def _docstring_lines(raw_docstring: str, opening_col: int) -> list[str]:
    expanded = raw_docstring.expandtabs().splitlines()
    if not expanded or expanded[0].rstrip().endswith("::"):
        return []
    first = expanded[0].strip()
    rest = expanded[1:]
    subsequent_indents = [len(line) - len(line.lstrip()) for line in rest if line.strip()]
    if not subsequent_indents:
        return [first] if first else []
    margin = min(opening_col, *subsequent_indents)
    lines = [first] if first else []
    lines.extend(line[margin:] if line.strip() else "" for line in rest)
    return lines


def _parse_field_name(line: str) -> str | None:
    match = _FIELD_PREFIX.match(line)
    if match is None:
        return None
    header = _field_header(line, match.end())
    if not header:
        return None
    name = normalize("NFKC", header.split()[-1])
    if not name.isidentifier() or keyword.iskeyword(name):
        return None
    return name


def _field_header(line: str, start: int) -> str | None:
    depth = 0
    index = start
    while index < len(line):
        char = line[index]
        if char in {"'", '"'}:
            if (end := _skip_quoted(line, index)) is None:
                return None
            index = end
            continue
        if char in {"(", "[", "{"}:
            depth += 1
        elif char in {")", "]", "}"}:
            if depth == 0:
                return None
            depth -= 1
        elif char == "," and depth == 0:
            return None
        elif char == ":" and depth == 0 and (index + 1 == len(line) or line[index + 1].isspace()):
            return line[start:index].strip()
        index += 1
    return None


def _skip_quoted(line: str, start: int) -> int | None:
    quote = line[start]
    index = start + 1
    while index < len(line):
        if line[index] == "\\":
            index += 2
            continue
        if line[index] == quote:
            return index + 1
        index += 1
    return None
