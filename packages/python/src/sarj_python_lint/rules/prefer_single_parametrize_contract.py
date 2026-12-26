from __future__ import annotations

import ast
import builtins
from dataclasses import dataclass
from io import StringIO
from itertools import product
from keyword import iskeyword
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
from sarj_python_lint.rules._parametrize_readers import reads_parametrize_marks
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests
from sarj_python_lint.rules._pytest_contract_parameters import FixtureContractParameters


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef


_BUILTINS = frozenset(dir(builtins))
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
_SOURCE_MODULES = frozenset(
    {
        "ast",
        "cProfile",
        "cloudpickle",
        "coverage",
        "dill",
        "dis",
        "inspect",
        "linecache",
        "profile",
        "tokenize",
        "trace",
        "traceback",
    }
)
_POSITION_MEMBERS = frozenset(
    {
        "__code__",
        "co_firstlineno",
        "co_lines",
        "co_positions",
        "currentframe",
        "f_back",
        "f_lineno",
        "getframeinfo",
        "getsource",
        "getsourcelines",
        "lineno",
        "repr_failure",
        "reprcrash",
        "setprofile",
        "settrace",
        "tb_lineno",
    }
)
_BAD = "from itertools import product\nimport pytest\n@pytest.mark.parametrize('mode', ['a', 'b'])\n@pytest.mark.parametrize('kind', [1, 2])\ndef test_value(kind, mode):\n    assert kind in (1, 2) and mode in ('a', 'b')\n"
_GOOD = "from itertools import product\nimport pytest\n@pytest.mark.parametrize(('kind', 'mode'), list(product([1, 2], ['a', 'b'])))\ndef test_value(kind, mode):\n    assert kind in (1, 2) and mode in ('a', 'b')\n"


@dataclass(frozen=True, slots=True)
class _Axis:
    name: str
    name_text: str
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
        remediation="Use one tuple of argument names and a compact Cartesian product of independent static axes, such as list(itertools.product(...)) or an equivalent literal-axis comprehension. Retain pytest's innermost-to-outermost axis order and verify collected IDs, case count and behavior. Do not expand the product into a repetitive literal table.",
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Warns once on a collected test with two through eight import-proven pytest.mark.parametrize decorators, two positional arguments each, one unique literal argument name per axis and nonempty literal list/tuple axes of scalar values. Default scalar IDs must be distinct within each axis and across the Cartesian product; ID components above 256 characters abstain. Products above 256 cases or axes above 32 values abstain. This explicit style preference does not claim a test defect or propose fewer cases.",
            'Single decorators, bytes, composite/unsupported values, duplicate or colliding default IDs, pytest.param, explicit IDs, marks, indirect/scope options, dynamic values, additional decorators, visible generation hooks, shadowed or patched pytest imports, generated files and unsupported/malformed forms abstain. Repository-specific collection plugins still require review; source-local analysis cannot certify their absence. The safe autofix writes one innermost-first contract: list(product(...)) when itertools.product is already imported at module runtime scope before the test and unshadowed, and otherwise a comprehension over the original literal axes, which binds no module name. It is withheld when any Python file of the repository can tell one parametrize mark from several, such as a conftest.py that counts iter_markers("parametrize") or reads own_markers, or defines pytest_make_parametrize_id; when that search fails; when the test module refers to the test function, imports itself or reads its own source, tracebacks or line numbers, or holds text that names the marks; for comments inside the stack; and for argument names that a comprehension cannot bind or that are builtins. Installed plugins are not searched, and reading pytestmark is only seen in the test module and the conftest.py files above it.',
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
        itertools_unshadowed=unshadowed_import_namespace(context.path, "itertools", facts=context.session.first_party),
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
    if fix_env.comment_lines is None or _observes_stack(function, context):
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
    names_tuple = ", ".join(axis.name_text for axis in axes)
    product_expr = (
        _runtime_product_expression(function, context)
        if fix_env.itertools_unshadowed and _list_builtin_unshadowed(function, context)
        else None
    )
    if (
        cases := _parameter_values(axes, product_expr)
    ) is None or context.session.parametrize_readers.repository_reads_marks(context):
        return ()
    edit = TextEdit(
        first.lineno,
        first.col_offset + 1,
        last.end_lineno,
        last.end_col_offset + 1,
        f"{callee}(({names_tuple}), {cases})",
    )
    return (
        Fix(
            "Collapse stacked pytest.mark.parametrize decorators",
            AutofixPolicy.SAFE,
            fix_env.source_hash,
            (edit,),
        ),
    )


def _observes_stack(function: _Function, context: PythonFileContext) -> bool:
    return (
        context.tree is None
        or reads_parametrize_marks(context.tree)
        or _references_test_object(function, context)
        or _reads_own_source(context)
    )


def _reads_own_source(context: PythonFileContext) -> bool:
    return (
        not _SOURCE_MODULES.isdisjoint(_imported_roots(context))
        or not _POSITION_MEMBERS.isdisjoint(_member_names(context))
        or any(
            context.path.name in node.value or "pytest.mark" in node.value or "parametrize" in node.value
            for node in context.nodes(ast.Constant)
            if isinstance(node.value, str)
        )
        or any(_reads_this_file(node, context) for node in context.nodes(ast.Name))
    )


def _imported_roots(context: PythonFileContext) -> frozenset[str]:
    modules = [alias.name for node in context.nodes(ast.Import) for alias in node.names]
    modules += [node.module for node in context.nodes(ast.ImportFrom) if node.module is not None and not node.level]
    return frozenset(module.partition(".")[0] for module in modules)


def _member_names(context: PythonFileContext) -> frozenset[str]:
    names = [node.attr for node in context.nodes(ast.Attribute)]
    names += [name for node in context.nodes(ast.MatchClass) for name in node.kwd_attrs]
    names += [alias.name for node in context.nodes(ast.ImportFrom) for alias in node.names]
    return frozenset(names)


def _reads_this_file(name: ast.Name, context: PythonFileContext) -> bool:
    if name.id != "__file__":
        return name.id in {"__loader__", "__spec__"}
    current: ast.AST = name
    while isinstance(parent := context.parents.get(current), ast.expr):
        match parent:
            case ast.Attribute(attr="parent" | "parents" | "with_name") | ast.Call(func=ast.Attribute(attr="dirname")):
                return False
            case _:
                current = parent
    return True


def _references_test_object(function: _Function, context: PythonFileContext) -> bool:
    names = {function.name, context.path.stem}
    return (
        any(node.id == function.name for node in context.nodes(ast.Name))
        or any(node.attr == function.name for node in context.nodes(ast.Attribute))
        or any(alias.name in names for node in context.nodes(ast.ImportFrom) for alias in node.names)
        or any(
            alias.name.rpartition(".")[2] == context.path.stem
            for node in context.nodes(ast.Import)
            for alias in node.names
        )
        or any(
            node.module is not None and node.module.rpartition(".")[2] == context.path.stem
            for node in context.nodes(ast.ImportFrom)
        )
    )


def _parameter_values(axes: Sequence[_Axis], product_expr: str | None) -> str | None:
    if product_expr is not None:
        values_args = ", ".join(axis.values_text for axis in axes)
        return f"list({product_expr}({values_args}))"
    if any(not _is_plain_binding(axis.name) for axis in axes):
        return None
    row = ", ".join(axis.name for axis in axes)
    clauses = " ".join(f"for {axis.name} in {axis.values_text}" for axis in axes)
    return f"[({row}) {clauses}]"


def _is_plain_binding(name: str) -> bool:
    return name.isascii() and not iskeyword(name) and not name.startswith("__") and name not in _BUILTINS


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
        name_arg = decorator.args[0]
        if not isinstance(name_arg, ast.Constant) or not isinstance(name_arg.value, str) or "," in name_arg.value:
            return None
        name = name_arg.value.strip()
        name_text, values_text = (_source_segment(lines, argument) for argument in decorator.args)
        if not name.isidentifier() or name_text is None or values_text is None:
            return None
        quote = '"' if name_text.endswith('"') else "'"
        axes.append(_Axis(name=name, name_text=f"{quote}{name}{quote}", values_text=values_text))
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
