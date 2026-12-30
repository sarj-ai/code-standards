from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, ClassVar, override

from sarj_python_lint._file_context import PythonFileContext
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
from sarj_python_lint.rules._annotation_origins import type_parameter_shadow
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import assigned_values, root_name
from sarj_python_lint.rules._local_source import unshadowed_import_namespace
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint.rules._imports import ImportIndex


_XFAIL = "xfail"
_MAX_FLAG_IMPORTS = 2

_DEFECT_RE = re.compile(r"\b(bug|broken|defect|regression|incorrect|wrong|fixme)\b", re.IGNORECASE)
_SHOULD_CONTRAST_RE = re.compile(r"\bshould\b.+\b(but|instead)\b", re.IGNORECASE)

_GITHUB_ISSUE_RE = re.compile(r"https?://github\.com/[^/\s]+/[^/\s]+/issues/\d+\b", re.IGNORECASE)

_NONDETERMINISM_RE = re.compile(r"intermittent|flak|sometimes|non-?deterministic|varies", re.IGNORECASE)

_NONDETERMINISTIC_MARKERS = frozenset({"real_llm", "flaky", "network"})

_PARAMETRIZE_ATTR = "parametrize"
_PYTEST_MARK = "mark"
_PYTEST = frozenset({"pytest"})
_PYTEST_MARK_MODULE = frozenset({"pytest.mark"})

_FUNC_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)
_PYTESTMARK = "pytestmark"


class DefectXfailRequiresExplicitStrict(Rule):
    id: str = "defect-xfail-requires-explicit-strict"
    code: str = "SARJ046"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        summary="A deterministic known-defect `xfail` must set literal `strict=True` so XPASS fails the suite.",
        rationale=(
            "A defect pin that relies on pytest's configurable strictness default can stay green after the defect is "
            "fixed, leaving stale coverage and markers behind. Literal local strictness keeps the invariant attached "
            "to the pin independently of repository configuration."
        ),
        remediation=(
            "Set literal `strict=True` so an unexpected pass fails. If only some parameter cases carry the defect, "
            "move the marker to those `pytest.param(...)` cases before making it strict. When the defect's exception "
            "type or group shape is independently known, native `raises=...`, where supported, can narrow unrelated failures; "
            "same-type failures still need an origin oracle. Keep intentional broad expected-failure policies."
        ),
        category=RuleCategory.TESTING,
        aliases=("defect-xfail-requires-strict", "xfail-requires-strict"),
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Safe fixes add a missing literal strict=True only where the test runs once: the marker is the only decorator "
                "of a module-level function without parameters, in a file that mentions no `pytestmark`, "
                "`autouse`, `pytest_generate_tests` or fixture `params`, where no `conftest.py` up to the pytest "
                "configuration defines the last two and that configuration sets no `usefixtures`. With several runs, one "
                "passing case would fail the suite. Fixtures of plugins, imported from another module, or made through an alias or `partial` are not visible."
            ),
            "Only markers resolved through an unambiguous pytest or pytest.mark import are analyzed.",
            "Only xfail reasons that explicitly identify a defect are analyzed.",
            "Exception narrowing and defect identity remain manual review; strictness or a typed marker alone does not establish failure origin.",
            "Nondeterministic, recognized Hypothesis, network, environment-gated, run=False, and statically disabled pins are excluded.",
            "Repository-level strict_xfail / xfail_strict configuration is intentionally not consulted: defect pins remain locally explicit.",
            "Default pytest test_/Test collection names are recognized; repositories with custom collection patterns may need a local suppression.",
        ),
        examples={
            "non-strict-defect-pin": RuleExample(
                title="Unexpected pass does not fail the suite",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_api.py": 'import pytest\n\n@pytest.mark.xfail(reason="BUG: wrong status code")\ndef test_status():\n    assert response_status() == 200\n'
                },
                focus_path="tests/test_api.py",
                expected_count=1,
                public=True,
            ),
            "strict-defect-pin": RuleExample(
                title="Unexpected pass fails the suite",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_api.py": 'import pytest\n\n@pytest.mark.xfail(reason="BUG: wrong status code", strict=True)\ndef test_status():\n    assert response_status() == 200\n'
                },
                focus_path="tests/test_api.py",
                expected_count=0,
                public=True,
            ),
            "safe-autofix-subset": RuleExample(
                title="A proven subset has a convergent automatic fix",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_service.py": "import pytest\n"
                    "@pytest.mark.xfail(reason='BUG: wrong output')\n"
                    "def test_output():\n"
                    "    assert result() == 1\n"
                },
                fixed_files={
                    "tests/test_service.py": "import pytest\n"
                    "@pytest.mark.xfail(reason='BUG: wrong output', strict=True)\n"
                    "def test_output():\n"
                    "    assert result() == 1\n"
                },
                focus_path="tests/test_service.py",
                expected_count=1,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not is_test_path(path) or path.name == "conftest.py" or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []

        imports = context.imports
        diags = [
            Diagnostic(
                path=path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                message=(
                    "this `xfail` pins a known defect but is not `strict=True`, so the day the bug is "
                    "fixed its XPASS may not fail the suite. Add literal `strict=True`; if only some "
                    "parameter cases fail, move the marker to those `pytest.param` cases first."
                ),
                severity=Severity.ERROR,
            )
            for node in _rotting_bug_pins(tree, imports)
            if not _named_platform_gate(node, context)
        ]
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


def _rotting_bug_pins(tree: ast.Module, imports: ImportIndex) -> list[ast.Call]:
    xfail_aliases = _module_xfail_aliases(tree, imports)
    collected = list(_collected_functions(tree.body))
    hits = (
        _rotting_markers(_module_pytest_markers(tree, imports, xfail_aliases), imports, xfail_aliases)
        if collected
        else []
    )
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or not node.name.startswith("Test"):
            continue
        methods = list(_collected_functions(node.body))
        if methods:
            hits.extend(_rotting_markers(node.decorator_list, imports, xfail_aliases))
        collected.extend(methods)
    for node in collected:
        if _is_fixture(node.decorator_list, imports):
            continue
        hits.extend(_rotting_markers(node.decorator_list, imports, xfail_aliases))
        hits.extend(_rotting_param_markers(node.decorator_list, imports, xfail_aliases))
    return hits


def _collected_functions(body: Sequence[ast.stmt]) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [node for node in body if isinstance(node, _FUNC_NODES) and node.name.startswith("test")]


def _rotting_markers(
    markers: Sequence[ast.expr], imports: ImportIndex, xfail_aliases: frozenset[str]
) -> list[ast.Call]:
    if _has_nondeterministic_marker(markers, imports):
        return []
    return [
        marker
        for marker in markers
        if isinstance(marker, ast.Call) and _is_rotting_xfail(marker, imports, xfail_aliases)
    ]


def _rotting_param_markers(
    decorators: Sequence[ast.expr], imports: ImportIndex, xfail_aliases: frozenset[str]
) -> list[ast.Call]:
    if _has_nondeterministic_marker(decorators, imports):
        return []
    return [
        nested
        for decorator in decorators
        if _pytest_marker_name(decorator, imports) == _PARAMETRIZE_ATTR
        for nested in walk(decorator)
        if isinstance(nested, ast.Call)
        and nested is not decorator
        and _is_rotting_xfail(nested, imports, xfail_aliases)
    ]


def _module_pytest_markers(tree: ast.Module, imports: ImportIndex, xfail_aliases: frozenset[str]) -> list[ast.expr]:
    values: list[ast.expr] = []
    for statement in tree.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=value) if name == _PYTESTMARK:
                values.append(value)
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value) if name == _PYTESTMARK:
                values.append(value)
            case _:
                continue
    if len(values) != 1:
        return []
    value = values[0]
    markers = list(value.elts) if isinstance(value, (ast.List, ast.Tuple)) else [value]
    return (
        markers
        if markers and all(_pytest_marker_name(marker, imports, xfail_aliases) is not None for marker in markers)
        else []
    )


def _has_nondeterministic_marker(decorators: Sequence[ast.expr], imports: ImportIndex) -> bool:
    return any(
        _pytest_marker_name(dec, imports) in _NONDETERMINISTIC_MARKERS or _is_property_based(dec, imports)
        for dec in decorators
    )


def _is_property_based(dec: ast.expr, imports: ImportIndex) -> bool:
    target = dec.func if isinstance(dec, ast.Call) else dec
    if imports.resolves(target, sources=frozenset({"hypothesis"}), symbol="given"):
        return True
    if not isinstance(target, ast.Attribute) or target.attr != _PARAMETRIZE_ATTR:
        return False
    return _pytest_marker_name(dec, imports) != _PARAMETRIZE_ATTR


def _pytest_marker_name(dec: ast.expr, imports: ImportIndex, xfail_aliases: frozenset[str] = frozenset()) -> str | None:
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Name) and target.id in xfail_aliases:
        return _XFAIL
    if not isinstance(target, ast.Attribute):
        return None
    if imports.resolves(target, sources=_PYTEST_MARK_MODULE, symbol=target.attr):
        return target.attr
    if imports.resolves(target.value, sources=_PYTEST, symbol=_PYTEST_MARK):
        return target.attr
    return None


def _is_rotting_xfail(dec: ast.expr, imports: ImportIndex, xfail_aliases: frozenset[str]) -> bool:
    if not isinstance(dec, ast.Call) or _pytest_marker_name(dec, imports, xfail_aliases) != _XFAIL:
        return False
    if _is_strict(dec) or _cannot_xpass(dec) or _is_environment_gated(dec, imports):
        return False
    reason = _reason_text(dec)
    if reason is None or _NONDETERMINISM_RE.search(reason):
        return False
    return bool(_DEFECT_RE.search(reason) or _SHOULD_CONTRAST_RE.search(reason) or _GITHUB_ISSUE_RE.search(reason))


def _module_xfail_aliases(tree: ast.Module, imports: ImportIndex) -> frozenset[str]:
    stores = Counter(node.id for node in walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store))
    aliases = {
        alias for statement in tree.body if (alias := _unique_xfail_alias(statement, stores, imports)) is not None
    }
    return frozenset(aliases)


def _unique_xfail_alias(statement: ast.stmt, stores: Counter[str], imports: ImportIndex) -> str | None:
    target: ast.Name | None = None
    value: ast.expr | None = None
    match statement:
        case ast.AnnAssign() if isinstance(statement.target, ast.Name):
            target, value = statement.target, statement.value
        case ast.Assign() if len(statement.targets) == 1:
            assigned = statement.targets[0]
            if isinstance(assigned, ast.Name):
                target, value = assigned, statement.value
        case _:
            pass
    if target is None or value is None or stores[target.id] != 1:
        return None
    return target.id if _pytest_marker_name(value, imports) == _XFAIL else None


_ENV_PROBE_SYMBOLS = (
    ("sys", frozenset({"implementation", "platform", "version", "version_info", "pypy_version_info"})),
    ("os", frozenset({"environ", "getenv", "name", "uname"})),
    (
        "platform",
        frozenset(
            {"implementation", "machine", "platform", "python_implementation", "python_version", "release", "system"}
        ),
    ),
    ("sysconfig", frozenset({"get_config_var", "get_platform", "get_python_version"})),
)


def _is_environment_gated(dec: ast.Call, imports: ImportIndex) -> bool:
    conditions = [*dec.args, *(kw.value for kw in dec.keywords if kw.arg == "condition")]
    for condition in conditions:
        parsed_condition = condition
        if isinstance(condition, ast.Constant) and isinstance(condition.value, str):
            try:
                parsed_condition = ast.parse(condition.value, mode="eval").body
            except SyntaxError:
                continue
        if _has_environment_probe(parsed_condition, imports):
            return True
    return False


def _named_platform_gate(marker: ast.Call, context: PythonFileContext) -> bool:
    conditions = [*marker.args, *(kw.value for kw in marker.keywords if kw.arg == "condition")]
    match conditions:
        case [ast.Name(id=name) as flag]:
            scope = context.binding_inventory.scope(flag)
            if scope is not context.tree and (
                not isinstance(scope, ast.ClassDef)
                or name.startswith("__")
                or name in context.binding_inventory.bindings.get(scope, {})
            ):
                return False
            return not type_parameter_shadow(name, flag, context) and _platform_flag(context, name, hops=0)
        case _:
            return False


@dataclass(frozen=True, slots=True)
class _FlagImport:
    module: str
    level: int
    symbol: str


def _platform_flag(context: PythonFileContext, name: str, *, hops: int) -> bool:
    if (value := _module_value(context, name)) is not None:
        return _platform_comparison(context, value)
    if hops >= _MAX_FLAG_IMPORTS or (origin := _flag_import(context, name)) is None:
        return False
    symbol = origin.symbol
    sources = context.session.local_source
    path = sources.resolve_module(context.path, origin.module, origin.level, facts=context.session.first_party)
    if path is None or (provider := sources.read_module(path)) is None:
        return False
    owner = PythonFileContext(path, provider.source, context.session)
    if symbol == "*":
        if not _explicitly_exported(owner, name):
            return False
        symbol = name
    return _platform_flag(owner, symbol, hops=hops + 1)


def _module_value(context: PythonFileContext, name: str) -> ast.expr | None:
    tree = context.tree
    inventory = context.binding_inventory
    if tree is None or inventory.wildcard or name in inventory.external_bindings:
        return None
    bindings = inventory.bindings.get(tree, {}).get(name, ())
    if len(bindings) != 1:
        return None
    return next((value for target, value in assigned_values(tree.body) if target is bindings[0]), None)


def _platform_comparison(context: PythonFileContext, value: ast.expr) -> bool:
    match value:
        case ast.Compare(left=probe, ops=[ast.Eq() | ast.NotEq()], comparators=[ast.Constant(value=str())]):
            pass
        case _:
            return False
    if isinstance(probe, ast.Call) and not probe.args and not probe.keywords:
        if not unshadowed_import_namespace(context.path, "platform", facts=context.session.first_party):
            return False
        probe = probe.func
        allowed = {"platform.system", "platform.machine", "platform.python_implementation"}
    else:
        allowed = {"sys.platform", "sys.implementation.name", "os.name"}
    root = root_name(probe)
    inventory = context.binding_inventory
    return (
        root is not None
        and root not in inventory.external_bindings
        and root not in inventory.mutated
        and len(inventory.bindings.get(context.tree, {}).get(root, ())) == 1
        and context.module_imports.resolved_qualified_name(probe) in allowed
    )


def _flag_import(context: PythonFileContext, name: str) -> _FlagImport | None:
    inventory = context.binding_inventory
    bindings = inventory.bindings.get(context.tree, {})
    aliases = bindings.get(name, ())
    if name in inventory.external_bindings or (inventory.wildcard and aliases):
        return None
    if not aliases:
        aliases = bindings.get("*", ())
    origins: set[_FlagImport] = set()
    for alias in aliases:
        if not isinstance(alias, ast.alias):
            return None
        statement = context.parents[alias]
        if (
            not isinstance(statement, ast.ImportFrom)
            or not statement.module
            or context.parents[statement] is not context.tree
        ):
            return None
        origins.add(_FlagImport(module=statement.module, level=statement.level, symbol=alias.name))
    return next(iter(origins)) if len(origins) == 1 else None


def _explicitly_exported(context: PythonFileContext, name: str) -> bool:
    exports = _module_value(context, "__all__")
    return (
        isinstance(exports, ast.List | ast.Tuple)
        and "__all__" not in context.binding_inventory.reads
        and all(isinstance(item, ast.Constant) and isinstance(item.value, str) for item in exports.elts)
        and any(isinstance(item, ast.Constant) and item.value == name for item in exports.elts)
    )


def _is_fixture(decorators: Sequence[ast.expr], imports: ImportIndex) -> bool:
    return any(
        imports.resolves(dec.func if isinstance(dec, ast.Call) else dec, sources=_PYTEST, symbol="fixture")
        for dec in decorators
    )


def _is_strict(dec: ast.Call) -> bool:
    for kw in dec.keywords:
        if kw.arg is None:
            return True
        if kw.arg == "strict":
            return isinstance(kw.value, ast.Constant) and kw.value.value is True
    return False


def _cannot_xpass(dec: ast.Call) -> bool:
    for kw in dec.keywords:
        if kw.arg == "run" and _is_statically_false(kw.value):
            return True
        if kw.arg == "condition" and _is_statically_false(kw.value, parse_string=True):
            return True
    return bool(dec.args and _is_statically_false(dec.args[0], parse_string=True))


def _is_statically_false(value: ast.expr, *, parse_string: bool = False) -> bool:
    candidate = value
    if parse_string and isinstance(value, ast.Constant) and isinstance(value.value, str):
        try:
            candidate = ast.parse(value.value, mode="eval").body
        except SyntaxError:
            return False
    if not isinstance(candidate, ast.Constant):
        return False
    match candidate.value:
        case None | False | 0 | "":
            return True
        case _:
            return False


def _reason_text(dec: ast.Call) -> str | None:
    for kw in dec.keywords:
        if kw.arg == "reason":
            return _literal_text(kw.value)
    return None


def _literal_text(value: ast.expr) -> str | None:
    match value:
        case ast.Constant(value=str() as text):
            return text
        case ast.JoinedStr(values=parts):
            fragments: list[str] = []
            for part in parts:
                if not isinstance(part, ast.Constant) or not isinstance(part.value, str):
                    return None
                fragments.append(part.value)
            return "".join(fragments)
        case ast.BinOp(left=left_node, op=ast.Add(), right=right_node):
            left, right = _literal_text(left_node), _literal_text(right_node)
            return f"{left}{right}" if left is not None and right is not None else None
        case _:
            return None


def _has_environment_probe(condition: ast.expr, imports: ImportIndex) -> bool:
    for node in walk(condition):
        if not isinstance(node, ast.expr):
            continue
        for module, symbols in _ENV_PROBE_SYMBOLS:
            if any(imports.resolves(node, sources=frozenset({module}), symbol=symbol) for symbol in symbols):
                return True
    return False
