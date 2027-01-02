from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_NESTED: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_SINKS: Final = frozenset({"RedirectResponse", "HttpResponseRedirect", "HttpResponsePermanentRedirect", "redirect"})
_SINK_KEYWORDS: Final = frozenset({"url", "location", "redirect_to", "to"})
_HEADER_SETTER_METHODS: Final = frozenset({"add", "append", "replace", "set_header", "setdefault"})
_PARSERS: Final = frozenset({"urlparse", "urlsplit"})
_AUTHORITY_ATTRS: Final = frozenset({"hostname", "netloc"})
_STRIP_METHODS: Final = frozenset({"lstrip", "rstrip", "strip"})
_TEST_OWNERS: Final = (ast.If, ast.IfExp, ast.While, ast.Assert)
_BOTH: Final = frozenset({"scheme-relative", "backslash"})
_RAW_CHECK_TOKENS: Final = ("startswith", "urlparse", "urlsplit", "'/'", '"/"')
_DOUBLE_SLASH_LEN: Final = 2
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
        default_level=Severity.ERROR,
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
                "Reports a name (or same-function alias) that, within one function, is checked with `.startswith('/')` "
                "(or a tuple containing '/'), leading-character indexing/slicing (`[0] == '/'` or `[:1] == '/'`), or "
                "whose `urlparse`/`urlsplit` result's `netloc` or `hostname` is compared or tested for truth, and is "
                "then passed to `RedirectResponse`, `HttpResponseRedirect`, `redirect` or set as a `Location` header "
                "(subscript, dict literal, or header setter call), alone, through `str()`/strip normalization, in a "
                "conditional expression or as the leading part of an f-string or `+` concatenation. A target that "
                "starts with a fixed origin is not reported."
            ),
            (
                "A function that also rejects both `//` and a backslash on the same name (or its alias) is accepted. "
                "Checks and redirects in different functions and other redirect sinks are not traced; "
                "a check inside a shared helper is the intended form and is not reported."
            ),
            "Tests and generated files are excluded.",
        ),
        examples={
            "leading-slash-check": RuleExample(
                title="A leading-slash check lets a scheme-relative target through",
                outcome=ExampleOutcome.MATCH,
                files={"app/login.py": _BAD},
                focus_path="app/login.py",
                expected_count=1,
                public=True,
            ),
            "shared-helper": RuleExample(
                title="The redirect target goes through a shared helper",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/login.py": _GOOD},
                focus_path="app/login.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or is_test_path(context.path)
            or not _has_candidate_tokens(context)
            or context.tree is None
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
                        severity=Severity.ERROR,
                    )
                )
        return sorted(findings, key=lambda item: (item.line, item.col))


def _has_candidate_tokens(context: PythonFileContext) -> bool:
    symbol_source = context.symbol_source
    has_sink = any(sink in symbol_source for sink in _SINKS) or "location" in symbol_source.lower()
    return has_sink and any(token in context.source for token in _RAW_CHECK_TOKENS)


def _own_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    pending: list[ast.AST] = [statement for statement in function.body if not isinstance(statement, _NESTED)]
    while pending:
        node = pending.pop()
        yield node
        pending.extend(child for child in child_nodes(node) if not isinstance(child, _NESTED))


def _raw_checks(function: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, str]:
    own = list(_own_nodes(function))
    aliases = _alias_components(own)
    parsed = _parsed_names(own)
    authority_vars = _authority_vars(own, parsed)
    checks: dict[str, str] = {}
    hardening: dict[str, set[str]] = {}
    for node in own:
        _collect_node_check(node, checks, hardening, parsed, authority_vars)
    return _resolve_alias_checks(checks, hardening, aliases)


@dataclass(frozen=True, slots=True)
class _AuthorityRef:
    name: str
    attr: str


@dataclass(frozen=True, slots=True)
class _AliasPair:
    lhs: str
    rhs: str


def _collect_node_check(
    node: ast.AST,
    checks: dict[str, str],
    hardening: dict[str, set[str]],
    parsed: Mapping[str, str],
    authority_vars: Mapping[str, _AuthorityRef],
) -> None:
    match node:
        case ast.Call(func=ast.Attribute(value=receiver, attr="startswith"), args=[prefix, *_]):
            if (name := _unwrap_target_name(receiver)) is not None:
                literals = _string_literals(prefix)
                hardening.setdefault(name, set()).update(_hardening(literals))
                if "/" in literals:
                    checks.setdefault(name, "`startswith('/')`")
        case ast.Compare():
            _collect_compare_checks(node, checks, hardening, parsed, authority_vars)
        case _ if isinstance(node, _TEST_OWNERS):
            _record_authority(checks, _truth_tested(node.test), parsed, authority_vars)
        case _:
            pass


def _collect_compare_checks(
    node: ast.Compare,
    checks: dict[str, str],
    hardening: dict[str, set[str]],
    parsed: Mapping[str, str],
    authority_vars: Mapping[str, _AuthorityRef],
) -> None:
    if (
        len(node.ops) == 1
        and isinstance(node.ops[0], (ast.In, ast.NotIn))
        and isinstance(node.left, ast.Constant)
        and isinstance(node.left.value, str)
        and (name := _unwrap_target_name(node.comparators[0])) is not None
    ):
        hardening.setdefault(name, set()).update(_hardening((node.left.value,)))
        return
    if len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
        _record_subscript_slash_check(node.left, node.comparators[0], checks, hardening)
        _record_subscript_slash_check(node.comparators[0], node.left, checks, hardening)
    _record_authority(checks, (node.left, *node.comparators), parsed, authority_vars)


def _record_subscript_slash_check(
    expr: ast.expr,
    literal: ast.expr,
    checks: dict[str, str],
    hardening: dict[str, set[str]],
) -> None:
    if (
        not isinstance(expr, ast.Subscript)
        or not isinstance(literal, ast.Constant)
        or not isinstance(literal.value, str)
        or (name := _unwrap_target_name(expr.value)) is None
    ):
        return
    text = literal.value
    if _is_index_zero(expr.slice) and text == "/":
        checks.setdefault(name, "`[0] == '/'`")
    elif _is_prefix_slice(expr.slice, 1) and text == "/":
        checks.setdefault(name, "`[:1] == '/'`")
    elif (_is_prefix_slice(expr.slice, _DOUBLE_SLASH_LEN) and text == "//") or (
        _is_second_char_slice(expr.slice) and text == "/"
    ):
        hardening.setdefault(name, set()).add("scheme-relative")


def _is_index_zero(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is int and node.value == 0


def _is_prefix_slice(node: ast.expr, stop: int) -> bool:
    if not isinstance(node, ast.Slice) or node.step is not None:
        return False
    lower_ok = node.lower is None or _is_index_zero(node.lower)
    upper_ok = isinstance(node.upper, ast.Constant) and type(node.upper.value) is int and node.upper.value == stop
    return lower_ok and upper_ok


def _is_second_char_slice(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant) and type(node.value) is int and node.value == 1:
        return True
    if not isinstance(node, ast.Slice) or node.step is not None:
        return False
    lower_ok = isinstance(node.lower, ast.Constant) and type(node.lower.value) is int and node.lower.value == 1
    upper_ok = (
        isinstance(node.upper, ast.Constant) and type(node.upper.value) is int and node.upper.value == _DOUBLE_SLASH_LEN
    )
    return lower_ok and upper_ok


def _resolve_alias_checks(
    checks: Mapping[str, str],
    hardening: Mapping[str, Collection[str]],
    aliases: Mapping[str, frozenset[str]],
) -> dict[str, str]:
    resolved: dict[str, str] = {}
    all_names = set(checks) | set(aliases)
    for name in all_names:
        group = aliases.get(name, frozenset({name}))
        group_hardening: set[str] = set()
        for member in group:
            group_hardening.update(hardening.get(member, ()))
        if group_hardening == _BOTH:
            continue
        check = checks.get(name)
        if check is None:
            for member in sorted(group):
                if (member_check := checks.get(member)) is not None:
                    check = member_check
                    break
        if check is not None:
            resolved[name] = check
    return resolved


def _alias_components(own: Iterable[ast.AST]) -> dict[str, frozenset[str]]:
    edges: dict[str, set[str]] = {}
    for node in own:
        for pair in _alias_pairs(node):
            edges.setdefault(pair.lhs, set()).add(pair.rhs)
            edges.setdefault(pair.rhs, set()).add(pair.lhs)
    components: dict[str, frozenset[str]] = {}
    for start in edges:
        if start in components:
            continue
        visited: set[str] = set()
        stack = [start]
        while stack:
            current = stack.pop()
            if current in visited:
                continue
            visited.add(current)
            stack.extend(neighbor for neighbor in edges.get(current, ()) if neighbor not in visited)
        frozen = frozenset(visited)
        for member in frozen:
            components[member] = frozen
    return components


def _alias_pairs(node: ast.AST) -> Iterator[_AliasPair]:
    match node:
        case ast.Assign(targets=[ast.Name(id=lhs)], value=value):
            for rhs in _direct_alias_sources(value):
                if rhs != lhs:
                    yield _AliasPair(lhs, rhs)
        case ast.AnnAssign(target=ast.Name(id=lhs), value=value) if value is not None:
            for rhs in _direct_alias_sources(value):
                if rhs != lhs:
                    yield _AliasPair(lhs, rhs)
        case ast.NamedExpr(target=ast.Name(id=lhs), value=value):
            for rhs in _direct_alias_sources(value):
                if rhs != lhs:
                    yield _AliasPair(lhs, rhs)
        case _:
            pass


def _direct_alias_sources(expr: ast.expr) -> Iterator[str]:
    if (name := _unwrap_target_name(expr)) is not None:
        yield name
        return
    match expr:
        case ast.IfExp(body=body, orelse=orelse):
            yield from _direct_alias_sources(body)
            yield from _direct_alias_sources(orelse)
        case ast.BoolOp(op=ast.Or(), values=values):
            for value in values:
                yield from _direct_alias_sources(value)
        case _:
            pass


def _unwrap_target_name(expr: ast.expr) -> str | None:
    match expr:
        case ast.Name(id=name):
            return name
        case ast.NamedExpr(target=ast.Name(id=name)):
            return name
        case ast.Call(func=ast.Name(id="str"), args=[inner], keywords=[]):
            return _unwrap_target_name(inner)
        case ast.Call(func=ast.Attribute(value=inner, attr=attr), args=args, keywords=[]) if (
            attr in _STRIP_METHODS and len(args) <= 1
        ):
            return _unwrap_target_name(inner)
        case _:
            return None


def _hardening(literals: tuple[str, ...]) -> set[str]:
    kinds: set[str] = set()
    for text in literals:
        if text.startswith("//"):
            kinds.add("scheme-relative")
        if "\\" in text:
            kinds.add("backslash")
    return kinds


def _record_authority(
    checks: dict[str, str],
    sides: Iterable[ast.expr],
    parsed: Mapping[str, str],
    authority_vars: Mapping[str, _AuthorityRef],
) -> None:
    for side in sides:
        if (owner := _authority_owner(side, parsed, authority_vars)) is not None:
            checks.setdefault(owner.name, f"`{owner.attr}`")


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
        case ast.Call(func=ast.Name(id=parser) | ast.Attribute(attr=parser), args=args, keywords=keywords) if (
            parser in _PARSERS
        ):
            if args:
                return _unwrap_target_name(args[0])
            return next((_unwrap_target_name(keyword.value) for keyword in keywords if keyword.arg == "url"), None)
        case ast.NamedExpr(value=value):
            return _parser_argument(value)
        case _:
            return None


def _parsed_names(own: Iterable[ast.AST]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for node in own:
        match node:
            case ast.Assign(targets=[ast.Name(id=target)], value=value) if (
                source := _parser_argument(value)
            ) is not None:
                parsed[target] = source
            case ast.AnnAssign(target=ast.Name(id=target), value=value) if (
                value is not None and (source := _parser_argument(value)) is not None
            ):
                parsed[target] = source
            case ast.NamedExpr(target=ast.Name(id=target), value=value) if (
                source := _parser_argument(value)
            ) is not None:
                parsed[target] = source
            case _:
                pass
    return parsed


def _authority_vars(own: Iterable[ast.AST], parsed: Mapping[str, str]) -> dict[str, _AuthorityRef]:
    bound: dict[str, _AuthorityRef] = {}
    for node in own:
        match node:
            case ast.Assign(targets=[ast.Name(id=target)], value=value) if (
                owner := _direct_authority_owner(value, parsed)
            ) is not None:
                bound[target] = owner
            case ast.AnnAssign(target=ast.Name(id=target), value=value) if (
                value is not None and (owner := _direct_authority_owner(value, parsed)) is not None
            ):
                bound[target] = owner
            case ast.NamedExpr(target=ast.Name(id=target), value=value) if (
                owner := _direct_authority_owner(value, parsed)
            ) is not None:
                bound[target] = owner
            case _:
                pass
    return bound


def _direct_authority_owner(node: ast.expr, parsed: Mapping[str, str]) -> _AuthorityRef | None:
    match node:
        case ast.Attribute(value=ast.Name(id=name), attr=attr) if attr in _AUTHORITY_ATTRS:
            source = parsed.get(name)
            return _AuthorityRef(source, attr) if source is not None else None
        case ast.Attribute(value=value, attr=attr) if attr in _AUTHORITY_ATTRS:
            source = _parser_argument(value)
            return _AuthorityRef(source, attr) if source is not None else None
        case ast.NamedExpr(value=value):
            return _direct_authority_owner(value, parsed)
        case _:
            return None


def _authority_owner(
    node: ast.expr,
    parsed: Mapping[str, str],
    authority_vars: Mapping[str, _AuthorityRef],
) -> _AuthorityRef | None:
    if (direct := _direct_authority_owner(node, parsed)) is not None:
        return direct
    if isinstance(node, ast.Name):
        return authority_vars.get(node.id)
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
        case ast.Call():
            return _call_redirect_targets(node)
        case ast.Assign(targets=headers, value=value) if any(_is_location_header(item) for item in headers):
            return [value]
        case ast.Dict(keys=keys, values=values):
            return [value for key, value in zip(keys, values, strict=True) if _is_location_key(key)]
        case _:
            return []


def _call_redirect_targets(call: ast.Call) -> list[ast.expr]:
    match call:
        case ast.Call(func=ast.Name(id=sink) | ast.Attribute(attr=sink)) if sink in _SINKS:
            return _sink_targets(call)
        case ast.Call(func=ast.Attribute(attr=method), args=[key, value, *_]) if (
            method in _HEADER_SETTER_METHODS and _is_location_key(key)
        ):
            return [value]
        case ast.Call(func=ast.Attribute(attr="update"), keywords=keywords):
            return [kw.value for kw in keywords if kw.arg is not None and kw.arg.lower() == "location"]
        case _:
            return []


def _sink_targets(call: ast.Call) -> list[ast.expr]:
    return [*call.args[:1], *(keyword.value for keyword in call.keywords if keyword.arg in _SINK_KEYWORDS)]


def _is_location_header(node: ast.expr) -> bool:
    return isinstance(node, ast.Subscript) and _is_location_key(node.slice)


def _is_location_key(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.lower() == "location"


def _names_in(node: ast.expr) -> Iterator[str]:
    if (name := _unwrap_target_name(node)) is not None:
        yield name
        return
    match node:
        case ast.JoinedStr(values=[ast.FormattedValue(value=first), *_]):
            yield from _names_in(first)
        case ast.BinOp(op=ast.Add(), left=left):
            yield from _names_in(left)
        case ast.IfExp(body=body, orelse=orelse):
            yield from _names_in(body)
            yield from _names_in(orelse)
        case ast.BoolOp(op=ast.Or(), values=values):
            for value in values:
                yield from _names_in(value)
        case _:
            pass
