from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from sarj_python_lint._file_context import PythonFileContext


_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_NESTED: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_SINKS: Final = frozenset({"RedirectResponse", "HttpResponseRedirect", "HttpResponsePermanentRedirect", "redirect"})
_SINK_KEYWORDS: Final = frozenset({"url", "location", "redirect_to", "to"})
_PARSERS: Final = frozenset({"urlparse", "urlsplit"})
_TEST_OWNERS: Final = (ast.If, ast.IfExp, ast.While, ast.Assert)
_MESSAGE = (
    "`{name}` reaches a redirect after a raw {check} check. Browsers normalize targets such as `//evil.example`, "
    "`/\\evil.example` and `https:///evil.example` to another host, and these pass a `startswith('/')` or a parsed "
    "`netloc` comparison. Validate the target with one shared safe-redirect helper that parses it as a browser does."
)
_BAD = (
    "from starlette.responses import RedirectResponse\n"
    "def finish(next_url: str):\n"
    "    if not next_url.startswith('/'):\n"
    "        next_url = '/'\n"
    "    return RedirectResponse(next_url)\n"
)
_GOOD = (
    "from starlette.responses import RedirectResponse\n"
    "from app.redirects import safe_redirect_target\n"
    "def finish(next_url: str):\n"
    "    return RedirectResponse(safe_redirect_target(next_url, fallback='/'))\n"
)


@final
class NoRawRedirectTargetCheck(Rule):
    id = "no-raw-redirect-target-check"
    code = "SARJ641"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not validate a redirect target with a raw `startswith('/')` or `netloc` comparison.",
        rationale=(
            "A same-site redirect check written as `target.startswith('/')` accepts `//evil.example` and "
            "`/\\evil.example`, which browsers follow to another host. A check on `urlparse(target).netloc` sees an "
            "empty or different authority for `https:///evil.example` and backslash forms than the browser does. "
            "Both become open redirects."
        ),
        remediation=(
            "Route every redirect target through one shared helper that normalizes the value as browsers do (strip "
            "control characters, treat backslash as slash, reject scheme-relative and user-info forms) and checks the "
            "result against an allowlist, and test it with those bypass forms."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a name that, within one function, is checked with `.startswith('/')` (or a tuple containing "
                "'/') or whose `urlparse`/`urlsplit` result's `netloc` is compared or tested for truth, and is then "
                "passed to `RedirectResponse`, `HttpResponseRedirect`, `redirect` or set as a `Location` header "
                "(subscript or dict literal), alone, through `str()`, in a conditional expression or as the leading "
                "part of an f-string or `+` concatenation. A target that starts with a fixed origin is not reported."
            ),
            (
                "A function that also rejects both `//` and a backslash on the same name is accepted. Checks and redirects "
                "in different functions, values copied to another name, and other redirect sinks are not traced; "
                "a check inside a shared helper is the intended form and is not reported."
            ),
            "Tests and generated files are excluded.",
        ),
        examples=(
            RuleExample(
                example_id="leading-slash-check",
                title="A leading-slash check lets a scheme-relative target through",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/login.py", _BAD),),
                focus_path=PurePosixPath("app/login.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="shared-helper",
                title="The redirect target goes through a shared helper",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/login.py", _GOOD),),
                focus_path=PurePosixPath("app/login.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        source = context.symbol_source
        if (
            (not any(sink in source for sink in _SINKS) and "location" not in source.lower())
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
        ):
            return []
        findings: list[Diagnostic] = []
        for function in context.nodes(*_FUNCTIONS):
            checks = _raw_checks(function)
            if not checks:
                continue
            for redirect in _redirected_names(function):
                check = checks.get(redirect.name)
                if check is None or context.suppressions.is_suppressed(redirect.line, self.code):
                    continue
                findings.append(
                    Diagnostic(
                        context.path,
                        redirect.line,
                        redirect.col + 1,
                        self.code,
                        _MESSAGE.format(name=redirect.name, check=check),
                        severity=Severity.WARNING,
                    )
                )
        return sorted(findings, key=lambda item: (item.line, item.col))


def _own_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    pending: list[ast.AST] = [statement for statement in function.body if not isinstance(statement, _NESTED)]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(child for child in ast.iter_child_nodes(node) if not isinstance(child, _NESTED))


def _raw_checks(function: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, str]:
    parsed = _parsed_names(function)
    checks: dict[str, str] = {}
    hardening: dict[str, set[str]] = {}
    for node in _own_nodes(function):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="startswith"), args=[prefix, *_]):
                literals = _string_literals(prefix)
                hardening.setdefault(name, set()).update(_hardening(literals))
                if "/" in literals:
                    checks.setdefault(name, "`startswith('/')`")
            case ast.Compare(
                left=ast.Constant(value=str() as text), ops=[ast.In() | ast.NotIn()], comparators=[ast.Name(id=name)]
            ):
                hardening.setdefault(name, set()).update(_hardening((text,)))
            case ast.Compare():
                _record_netloc(checks, (node.left, *node.comparators), parsed)
            case _ if isinstance(node, _TEST_OWNERS):
                _record_netloc(checks, _truth_tested(node.test), parsed)
            case _:
                pass
    return {name: check for name, check in checks.items() if hardening.get(name, set()) != _BOTH}


_BOTH: Final = frozenset({"scheme-relative", "backslash"})


def _hardening(literals: tuple[str, ...]) -> set[str]:
    kinds: set[str] = set()
    for text in literals:
        if text.startswith("//"):
            kinds.add("scheme-relative")
        if "\\" in text:
            kinds.add("backslash")
    return kinds


def _record_netloc(checks: dict[str, str], sides: Iterable[ast.expr], parsed: dict[str, str]) -> None:
    for side in sides:
        name = _netloc_owner(side, parsed)
        if name is not None:
            checks.setdefault(name, "`netloc`")


def _truth_tested(node: ast.expr) -> Iterator[ast.expr]:
    match node:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            yield from _truth_tested(operand)
        case ast.BoolOp(values=values):
            for value in values:
                yield from _truth_tested(value)
        case _:
            yield node


def _string_literals(node: ast.expr) -> tuple[str, ...]:
    match node:
        case ast.Constant(value=str() as text):
            return (text,)
        case ast.Tuple(elts=elements):
            return tuple(
                item.value for item in elements if isinstance(item, ast.Constant) and isinstance(item.value, str)
            )
        case _:
            return ()


def _parser_argument(node: ast.expr) -> str | None:
    match node:
        case ast.Call(func=ast.Name(id=parser) | ast.Attribute(attr=parser), args=[ast.Name(id=name), *_]) if (
            parser in _PARSERS
        ):
            return name
        case _:
            return None


def _parsed_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for node in _own_nodes(function):
        match node:
            case ast.Assign(targets=[ast.Name(id=target)], value=value) if (
                source := _parser_argument(value)
            ) is not None:
                parsed[target] = source
            case _:
                pass
    return parsed


def _netloc_owner(node: ast.expr, parsed: dict[str, str]) -> str | None:
    match node:
        case ast.Attribute(value=ast.Name(id=name), attr="netloc"):
            return parsed.get(name)
        case ast.Attribute(value=value, attr="netloc"):
            return _parser_argument(value)
        case _:
            return None


@dataclass(frozen=True, slots=True)
class _Redirect:
    line: int
    col: int
    name: str


def _redirected_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[_Redirect]:
    for node in _own_nodes(function):
        targets = _redirect_targets(node)
        if targets and isinstance(node, (ast.expr, ast.stmt)):
            yield from (
                _Redirect(node.lineno, node.col_offset, name) for target in targets for name in _names_in(target)
            )


def _redirect_targets(node: ast.AST) -> list[ast.expr]:
    match node:
        case ast.Call(func=ast.Name(id=sink) | ast.Attribute(attr=sink)) if sink in _SINKS:
            return _sink_targets(node)
        case ast.Assign(targets=headers, value=value) if any(_is_location_header(item) for item in headers):
            return [value]
        case ast.Dict(keys=keys, values=values):
            return [value for key, value in zip(keys, values, strict=True) if _is_location_key(key)]
        case _:
            return []


def _sink_targets(call: ast.Call) -> list[ast.expr]:
    return [*call.args[:1], *(keyword.value for keyword in call.keywords if keyword.arg in _SINK_KEYWORDS)]


def _is_location_header(node: ast.expr) -> bool:
    return isinstance(node, ast.Subscript) and _is_location_key(node.slice)


def _is_location_key(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.lower() == "location"


def _names_in(node: ast.expr) -> Iterator[str]:
    match node:
        case ast.Name(id=name):
            yield name
        case ast.JoinedStr(values=[ast.FormattedValue(value=ast.Name(id=name)), *_]):
            yield name
        case ast.BinOp(op=ast.Add(), left=left):
            yield from _names_in(left)
        case ast.IfExp(body=body, orelse=orelse):
            yield from _names_in(body)
            yield from _names_in(orelse)
        case ast.Call(func=ast.Name(id="str"), args=[inner], keywords=[]):
            yield from _names_in(inner)
        case _:
            pass
