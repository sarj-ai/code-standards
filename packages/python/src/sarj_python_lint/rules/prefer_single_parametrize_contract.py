from __future__ import annotations

import ast
from dataclasses import dataclass
from io import StringIO
from itertools import product
from math import prod
import tokenize
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._local_source import unshadowed_import_namespace
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests
from sarj_python_lint.rules._pytest_contract_parameters import FixtureContractParameters


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef


_MIN_AXES = 2
_DECORATOR_ARGUMENTS = 2
_MAX_AXES = 8
_MAX_CASES = 256
_MAX_VALUES = 32
_MAX_ID_LENGTH = 256
_DIRECT_CANONICAL_PRIORITY = 0
_DIRECT_ALIAS_PRIORITY = 1
_MODULE_CANONICAL_PRIORITY = 2
_MODULE_ALIAS_PRIORITY = 3
_BAD = "from itertools import product\nimport pytest\n@pytest.mark.parametrize('mode', ['a', 'b'])\n@pytest.mark.parametrize('kind', [1, 2])\ndef test_value(kind, mode):\n    assert kind in (1, 2) and mode in ('a', 'b')\n"
_GOOD = "from itertools import product\nimport pytest\n@pytest.mark.parametrize(('kind', 'mode'), list(product([1, 2], ['a', 'b'])))\ndef test_value(kind, mode):\n    assert kind in (1, 2) and mode in ('a', 'b')\n"


@dataclass(frozen=True, slots=True)
class _Axis:
    name: str
    values_text: str


@dataclass(frozen=True, slots=True)
class _ProductCandidate:
    priority: int
    expression: str


@dataclass(frozen=True, slots=True)
class _ExpectedImport:
    kind: str
    module: str
    symbol: str | None


@dataclass(frozen=True, slots=True)
class _FixEnvironment:
    lines: tuple[str, ...]
    comment_lines: frozenset[int] | None
    source_hash: str
    itertools_unshadowed: bool


@final
class PreferSingleParametrizeContract(Rule):
    id = "prefer-single-parametrize-contract"
    code = "SARJ583"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Prefer one explicit pytest parameter contract; preserve Cartesian products compactly.",
        rationale="Stacked static axes scatter the test input contract across decorators. One named contract can keep their Cartesian product compact without repeating literal rows.",
        remediation="Use one tuple of argument names and list(itertools.product(...)) for independent static axes. Retain pytest's innermost-to-outermost axis order and verify collected IDs, case count and behavior. Do not expand the product into a repetitive literal table.",
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Warns once on a collected test with two through eight import-proven pytest.mark.parametrize decorators, two positional arguments each, one unique literal argument name per axis and nonempty literal list/tuple axes of scalar values. Default scalar IDs must be distinct within each axis and across the Cartesian product; ID components above 256 characters abstain. Products above 256 cases or axes above 32 values abstain. This explicit style preference does not claim a test defect or propose fewer cases.",
            "Single decorators, bytes, composite/unsupported values, duplicate or colliding default IDs, pytest.param, explicit IDs, marks, indirect/scope options, dynamic values, additional decorators, visible generation hooks, shadowed or patched pytest imports, generated files and unsupported/malformed forms abstain. Repository-specific collection plugins still require review; source-local analysis cannot certify their absence. The safe autofix collapses stacked decorators into one innermost-first list(product(...)) contract only when itertools.product is already imported at module runtime scope before the test and unshadowed in enclosing scopes, the builtin list is unshadowed, every decorator passes a single string parameter name without keywords, and no comments or unsupported decorator formatting appear across the stack.",
            "Existing upstream pytest-style rules own argument-name/value formatting. This rule only addresses a complete static stack, keeps Cartesian coverage and deliberately allows compact products; it does not revive the retired literal-table detector.",
        ),
        examples={
            "rejects-antipattern": RuleExample(
                title="Reject the anti-pattern",
                outcome=ExampleOutcome.MATCH,
                files={"tests/test_value.py": _BAD},
                focus_path="tests/test_value.py",
                expected_count=1,
                public=True,
                fixed_files={"tests/test_value.py": _GOOD},
            ),
            "accepts-alternative": RuleExample(
                title="Accept the preferred alternative",
                outcome=ExampleOutcome.NO_MATCH,
                files={"tests/test_value.py": _GOOD},
                focus_path="tests/test_value.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or not is_test_path(context.path)
            or "parametrize" not in context.symbol_source
        ):
            return []
        functions = [function for function in collected_tests(context.tree.body) if _static_stack(function)]
        if not functions:
            return []
        if (
            context.has_wildcard_import
            or context.dynamic_namespace
            or context.resource_provenance.mock_namespace_patching
        ):
            return []
        if any(
            node.name in {"pytest_generate_tests", "pytest_make_parametrize_id"}
            for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            return []
        if not unshadowed_import_namespace(context.path, "pytest", facts=context.session.first_party):
            return []
        collected = {
            function for function, _ in FixtureContractParameters(context, DeclaredContracts(context), ()).parameters
        }
        matched = [
            function
            for function in functions
            if function in collected
            and _pytest_stack(function, context)
            and not context.suppressions.is_suppressed(function.decorator_list[0].lineno, self.code)
        ]
        if not matched:
            return []
        fix_env = _build_fix_environment(context)
        return [
            Diagnostic(
                context.path,
                function.decorator_list[0].lineno,
                function.decorator_list[0].col_offset + 1,
                self.code,
                self.description
                + " Use list(itertools.product(...)) in innermost-first axis order; preserve collected IDs, marks and every case.",
                severity=Severity.WARNING,
                fixes=_build_fix(function, context, fix_env),
            )
            for function in matched
        ]


def _build_fix_environment(context: PythonFileContext) -> _FixEnvironment:
    clean_source = context.source.removeprefix("\ufeff")
    return _FixEnvironment(
        lines=tuple(StringIO(clean_source, newline="").readlines()),
        comment_lines=_comment_lines(clean_source),
        source_hash=python_source_hash(context.source),
        itertools_unshadowed=unshadowed_import_namespace(
            context.path, "itertools", facts=context.session.first_party
        ),
    )


def _comment_lines(source: str) -> frozenset[int] | None:
    try:
        return frozenset(
            token.start[0]
            for token in tokenize.generate_tokens(StringIO(source, newline="").readline)
            if token.type == tokenize.COMMENT
        )
    except tokenize.TokenError, IndentationError:
        return None


def _build_fix(function: _Function, context: PythonFileContext, fix_env: _FixEnvironment) -> tuple[Fix, ...]:
    if (
        fix_env.comment_lines is None
        or not fix_env.itertools_unshadowed
        or not _list_builtin_unshadowed(function, context)
        or (product_expr := _runtime_product_expression(function, context)) is None
    ):
        return ()
    decorators = [decorator for decorator in function.decorator_list if isinstance(decorator, ast.Call)]
    if len(decorators) != len(function.decorator_list) or len(decorators) < _MIN_AXES:
        return ()
    first, last = decorators[0], decorators[-1]
    if (
        not _decorator_stack_is_clean(decorators, fix_env)
        or (callee := _single_line_callee(first.func, fix_env.lines)) is None
        or (axes := _extract_reversed_axes(decorators, fix_env.lines)) is None
        or last.end_lineno is None
        or last.end_col_offset is None
    ):
        return ()
    names_tuple = ", ".join(repr(axis.name) for axis in axes)
    values_args = ", ".join(axis.values_text for axis in axes)
    replacement = f"{callee}(({names_tuple}), list({product_expr}({values_args})))"
    edit = TextEdit(
        first.lineno,
        first.col_offset + 1,
        last.end_lineno,
        last.end_col_offset + 1,
        replacement,
    )
    return (
        Fix(
            "Collapse stacked pytest.mark.parametrize decorators",
            AutofixPolicy.SAFE,
            fix_env.source_hash,
            (edit,),
        ),
    )


def _decorator_stack_is_clean(decorators: Sequence[ast.Call], fix_env: _FixEnvironment) -> bool:
    if not decorators or fix_env.comment_lines is None:
        return False
    first, last = decorators[0], decorators[-1]
    if last.end_lineno is None or last.end_col_offset is None:
        return False
    return not any(first.lineno <= line <= last.end_lineno for line in fix_env.comment_lines) and all(
        _clean_decorator_lines(decorator, fix_env.lines) for decorator in decorators
    )


def _clean_decorator_lines(decorator: ast.Call, lines: Sequence[str]) -> bool:
    if (
        decorator.end_lineno is None
        or decorator.end_col_offset is None
        or decorator.lineno < 1
        or decorator.end_lineno > len(lines)
    ):
        return False
    prefix = lines[decorator.lineno - 1].encode("utf-8")[: decorator.col_offset].decode("utf-8")
    stripped_prefix = prefix.lstrip(" \t")
    if not stripped_prefix.startswith("@") or stripped_prefix[1:].strip(" \t"):
        return False
    trailing = lines[decorator.end_lineno - 1].encode("utf-8")[decorator.end_col_offset :].decode("utf-8")
    return not trailing.strip()


def _single_line_callee(node: ast.expr, lines: Sequence[str]) -> str | None:
    if node.end_lineno is None or node.lineno != node.end_lineno:
        return None
    return _source_segment(lines, node)


def _extract_reversed_axes(decorators: Sequence[ast.Call], lines: Sequence[str]) -> tuple[_Axis, ...] | None:
    axes: list[_Axis] = []
    for decorator in reversed(decorators):
        if len(decorator.args) != _DECORATOR_ARGUMENTS or decorator.keywords:
            return None
        name_arg, values_arg = decorator.args
        if not isinstance(name_arg, ast.Constant) or not isinstance(name_arg.value, str) or "," in name_arg.value:
            return None
        name = name_arg.value.strip()
        if not name.isidentifier() or (values_text := _source_segment(lines, values_arg)) is None:
            return None
        axes.append(_Axis(name=name, values_text=values_text))
    return tuple(axes)


def _source_segment(lines: Sequence[str], node: ast.expr) -> str | None:
    if node.end_lineno is None or node.end_col_offset is None or node.lineno < 1 or node.end_lineno > len(lines):
        return None
    if node.lineno == node.end_lineno:
        return lines[node.lineno - 1].encode("utf-8")[node.col_offset : node.end_col_offset].decode("utf-8")
    first = lines[node.lineno - 1].encode("utf-8")[node.col_offset :].decode("utf-8")
    middle = "".join(lines[node.lineno : node.end_lineno - 1])
    last = lines[node.end_lineno - 1].encode("utf-8")[: node.end_col_offset].decode("utf-8")
    return first + middle + last


def _list_builtin_unshadowed(function: _Function, context: PythonFileContext) -> bool:
    tree = context.tree
    if tree is None:
        return False
    inventory = context.binding_inventory
    if (
        not context.imports.builtin_is_unshadowed("list")
        or not context.resource_provenance.builtin_namespace_untouched
        or "list" in inventory.bindings.get(tree, {})
        or "list" in inventory.mutated
        or "list" in inventory.external_bindings
    ):
        return False
    return not _shadowed_in_enclosing_scopes("list", function, context)


def _runtime_product_expression(function: _Function, context: PythonFileContext) -> str | None:
    tree = context.tree
    if tree is None or (owner_index := _top_level_owner_index(function, tree, context)) is None:
        return None
    candidates = [
        candidate
        for statement in tree.body[:owner_index]
        for candidate in _statement_product_candidates(statement, function, context)
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda candidate: (candidate.priority, candidate.expression)).expression


def _statement_product_candidates(
    statement: ast.stmt, function: _Function, context: PythonFileContext
) -> tuple[_ProductCandidate, ...]:
    match statement:
        case ast.ImportFrom(module="itertools", level=0, names=aliases):
            return _from_itertools_candidates(aliases, function, context)
        case ast.Import(names=aliases):
            return _import_itertools_candidates(aliases, function, context)
        case _:
            return ()


def _from_itertools_candidates(
    aliases: Sequence[ast.alias], function: _Function, context: PythonFileContext
) -> tuple[_ProductCandidate, ...]:
    expected = _ExpectedImport("from", "itertools", "product")
    candidates: list[_ProductCandidate] = []
    for alias in aliases:
        local = alias.asname or "product"
        if alias.name == "product" and _import_is_unshadowed(local, expected, function, context):
            priority = _DIRECT_CANONICAL_PRIORITY if local == "product" else _DIRECT_ALIAS_PRIORITY
            candidates.append(_ProductCandidate(priority, local))
    return tuple(candidates)


def _import_itertools_candidates(
    aliases: Sequence[ast.alias], function: _Function, context: PythonFileContext
) -> tuple[_ProductCandidate, ...]:
    expected = _ExpectedImport("import", "itertools", None)
    candidates: list[_ProductCandidate] = []
    for alias in aliases:
        local = alias.asname or "itertools"
        if alias.name == "itertools" and _import_is_unshadowed(local, expected, function, context):
            priority = _MODULE_CANONICAL_PRIORITY if local == "itertools" else _MODULE_ALIAS_PRIORITY
            candidates.append(_ProductCandidate(priority, f"{local}.product"))
    return tuple(candidates)


def _top_level_owner_index(function: _Function, tree: ast.Module, context: PythonFileContext) -> int | None:
    current: ast.AST = function
    while (parent := context.parents.get(current)) is not None and parent is not tree:
        current = parent
    return next((index for index, statement in enumerate(tree.body) if statement is current), None)


def _import_is_unshadowed(
    local: str, expected: _ExpectedImport, function: _Function, context: PythonFileContext
) -> bool:
    tree = context.tree
    if tree is None:
        return False
    inventory = context.binding_inventory
    if local in inventory.mutated or local in inventory.external_bindings:
        return False
    module_bindings = inventory.bindings.get(tree, {}).get(local, ())
    if not module_bindings or not all(_matches_import(node, expected, context) for node in module_bindings):
        return False
    return not _shadowed_in_enclosing_scopes(local, function, context)


def _matches_import(node: ast.AST, expected: _ExpectedImport, context: PythonFileContext) -> bool:
    if not isinstance(node, ast.alias):
        return False
    parent = context.parents.get(node)
    if expected.kind == "from":
        return (
            isinstance(parent, ast.ImportFrom)
            and parent.module == expected.module
            and parent.level == 0
            and node.name == expected.symbol
        )
    return isinstance(parent, ast.Import) and node.name == expected.module


def _shadowed_in_enclosing_scopes(name: str, function: _Function, context: PythonFileContext) -> bool:
    tree = context.tree
    provenance = context.resource_provenance
    scope = provenance.scope(function.decorator_list[0])
    while scope is not None and scope is not tree:
        if name in context.binding_inventory.bindings.get(scope, {}) or _binds_type_parameter(scope, name):
            return True
        scope = provenance.scope(scope)
    return False


def _binds_type_parameter(scope: ast.AST, name: str) -> bool:
    return isinstance(scope, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and any(
        param.name == name
        for param in scope.type_params
        if isinstance(param, (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple))
    )


def _static_stack(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if not _MIN_AXES <= len(function.decorator_list) <= _MAX_AXES:
        return False
    axes: list[tuple[str, ...]] = []
    names: set[str] = set()
    for decorator in function.decorator_list:
        if not isinstance(decorator, ast.Call) or len(decorator.args) != _DECORATOR_ARGUMENTS or decorator.keywords:
            return False
        axis_names = _names(decorator.args[0])
        if len(axis_names) != 1 or names.intersection(axis_names):
            return False
        axis = _axis_ids(decorator.args[1])
        if axis is None:
            return False
        names.update(axis_names)
        axes.append(axis)
    count = prod(len(axis) for axis in axes)
    return count <= _MAX_CASES and len({"-".join(row) for row in product(*reversed(axes))}) == count


def _axis_ids(values: ast.expr) -> tuple[str, ...] | None:
    if not isinstance(values, ast.List | ast.Tuple) or not 1 <= len(values.elts) <= _MAX_VALUES:
        return None
    parts = [_id_part(value) for value in values.elts]
    if any(part is None for part in parts):
        return None
    axis = tuple(part for part in parts if part is not None)
    return axis if len(set(axis)) == len(axis) else None


def _pytest_stack(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    return all(
        isinstance(decorator, ast.Call)
        and context.resource_provenance.runtime_import_name(decorator.func) == "pytest.mark.parametrize"
        for decorator in function.decorator_list
    )


def _names(value: ast.expr) -> tuple[str, ...]:
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        names = tuple(item.strip() for item in value.value.split(","))
    elif isinstance(value, ast.List | ast.Tuple) and all(
        isinstance(item, ast.Constant) and isinstance(item.value, str) for item in value.elts
    ):
        names = tuple(
            item.value for item in value.elts if isinstance(item, ast.Constant) and isinstance(item.value, str)
        )
    else:
        return ()
    return names if all(name.isidentifier() for name in names) and len(set(names)) == len(names) else ()


def _id_part(node: ast.expr) -> str | None:
    match node:
        case ast.Constant(value=value):
            pass
        case ast.UnaryOp(
            op=ast.UAdd() | ast.USub() as operator,
            operand=ast.Constant(value=int() | float() as number),
        ) if not isinstance(number, bool):
            value = -number if isinstance(operator, ast.USub) else number
        case _:
            return None
    if not isinstance(value, str | int | float | bool | type(None)):
        return None
    part = str(value)
    return part if len(part) <= _MAX_ID_LENGTH else None
