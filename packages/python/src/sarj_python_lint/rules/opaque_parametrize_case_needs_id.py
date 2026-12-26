from __future__ import annotations

import ast
from typing import TYPE_CHECKING, ClassVar, NamedTuple, override

from sarj_python_lint.rule_base import (
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import assigned_values
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PARAMETRIZE = "parametrize"

_PARAM = "param"


class _UnnameableTable(NamedTuple):
    decorator: ast.Call
    case_count: int


_OPAQUE_NODES = (ast.Dict, ast.Set, ast.DictComp, ast.SetComp, ast.ListComp, ast.GeneratorExp)
_CONTAINER_LITERALS = (ast.Dict, ast.Set, ast.List, ast.Tuple)

_NAMEABLE_CONSTRUCTORS = frozenset({"str", "bytes", "int", "float", "bool", "complex", "type"})
_STRING_TRANSFORMS = frozenset({"encode", "format"})
_PYTEST_MARK_SOURCES = frozenset({"pytest.mark"})
_PYTEST_SOURCES = frozenset({"pytest"})
_RE_SOURCES = frozenset({"re"})
_TEXTWRAP_SOURCES = frozenset({"textwrap"})

_VALUES_ARG_INDEX = 1

_DECORATED_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


class OpaqueParametrizeCaseNeedsId(Rule):
    id: str = "opaque-parametrize-case-needs-id"
    code: str = "SARJ042"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Opaque static pytest parameter cases lack table-local semantic IDs.",
        rationale="Without a semantic naming owner, fallback IDs such as `payload0` are hard to diagnose and silently change when the table is reordered.",
        remediation=(
            "Check the owning pytest_make_parametrize_id hook before adding IDs; reuse an existing semantic naming owner. Otherwise give each opaque row a semantic `pytest.param(..., id=...)`, or use a semantic callable `ids=` when one "
            "mapping applies to the entire table."
        ),
        category=RuleCategory.TESTING,
        aliases=("parametrize-case-needs-id",),
        limitations=(
            "Only import-proven pytest parametrization over static list or tuple tables in maintained test files is analyzed.",
            "For tables passed by name, only module-level decorators with one string argument name and a single prior module assignment are checked. Only literal dict, set, list and tuple rows count. Lists must be used exclusively as pytest parameter tables. Starred ID sequences, inherited test classes and visible pytest_generate_tests hooks exclude named tables.",
            "Cases with a pytest-readable scalar column or a statically non-None explicit ID are allowed.",
            "Dynamic and callable IDs and repository-level pytest_make_parametrize_id hooks are not evaluated.",
        ),
        examples={
            "opaque-cases-without-ids": RuleExample(
                title="Dictionary cases receive generated names",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_handler.py": 'import pytest\n\n@pytest.mark.parametrize("payload", [{}, {"status": "invalid"}])\ndef test_handler(payload):\n    assert handle(payload)\n'
                },
                focus_path="tests/test_handler.py",
                expected_count=1,
                public=True,
            ),
            "opaque-cases-with-ids": RuleExample(
                title="Dictionary cases have stable names",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_handler.py": 'import pytest\n\n@pytest.mark.parametrize(\n    "payload",\n    [\n        pytest.param({}, id="empty-payload"),\n        pytest.param({"status": "invalid"}, id="invalid-status"),\n    ],\n)\ndef test_handler(payload):\n    assert handle(payload)\n'
                },
                focus_path="tests/test_handler.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if not is_test_path(path) or _PARAMETRIZE not in context.symbol_source or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []

        imports = _module_import_index(tree)
        diags = [
            Diagnostic(
                path=path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                message=_message(count),
                severity=Severity.WARNING,
            )
            for node, count in _tables_with_unnameable_cases(context, imports)
        ]
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


def _message(count: int) -> str:
    subject = "case lacks" if count == 1 else "cases lack"
    return (
        f"{count} {subject} a table-local semantic ID. Check the owning `pytest_make_parametrize_id` hook before "
        'adding IDs; reuse an existing semantic naming owner, or add semantic `pytest.param(..., id="...")` values '
        "or a semantic callable `ids=`. Without a semantic ID, pytest may use an argument-name-and-index fallback "
        "(for example, `payload0`), which renumbers when rows are reordered."
    )


def _tables_with_unnameable_cases(context: PythonFileContext, imports: ImportIndex) -> list[_UnnameableTable]:
    hits: list[_UnnameableTable] = []
    for node in _decorator_calls(context):
        if not _is_parametrize(node.func, imports):
            continue
        if count := _unnameable_case_count(context, node, imports):
            hits.append(_UnnameableTable(node, count))
    return hits


def _unnameable_case_count(context: PythonFileContext, node: ast.Call, imports: ImportIndex) -> int:
    argnames = _argument(node, 0, "argnames")
    values = _argument(node, _VALUES_ARG_INDEX, "argvalues")
    if argnames is None or values is None:
        return 0
    named = isinstance(values, ast.Name)
    table = _named_table(context, node, argnames, values) if named else values
    if not isinstance(table, (ast.List, ast.Tuple)):
        return 0
    width = _parametrize_width(argnames)
    if width is None:
        return 0
    explicit_ids = _explicit_decorator_ids(node, len(table.elts), named=named)
    if explicit_ids is None:
        return 0
    unnamed = (case for case, has_id in zip(table.elts, explicit_ids, strict=True) if not has_id)
    if named:
        return sum(isinstance(case, _CONTAINER_LITERALS) for case in unnamed)
    return sum(_is_unnameable(case, width, imports) for case in unnamed)


def _named_table(
    context: PythonFileContext, decorator: ast.Call, argnames: ast.expr, reference: ast.Name
) -> ast.List | ast.Tuple | None:
    if (
        not isinstance(argnames, ast.Constant)
        or not isinstance(argnames.value, str)
        or not argnames.value.strip().isidentifier()
        or any(isinstance(arg, ast.Starred) for arg in decorator.args)
        or any(keyword.arg is None for keyword in decorator.keywords)
    ):
        return None
    owner = context.parents[decorator]
    if context.tree is None or not _has_container_rows(context.tree, reference.id):
        return None
    provenance = context.static_resource_provenance
    if isinstance(owner, ast.ClassDef) and (owner.bases or "pytest_generate_tests" in provenance.bindings.get(owner, {})):
        return None
    binding = provenance.binding(reference.id, reference)
    if (
        not isinstance(binding, ast.Name)
        or not isinstance(provenance.scope(reference), ast.Module)
        or reference.id in provenance.external_bindings
        or "pytest_generate_tests" in provenance.bindings.get(context.tree, {})
        or any(attr.attr == "pytestmark" for attr in context.nodes(ast.Attribute))
    ):
        return None
    table = provenance.assignment_value(binding, reference)
    if (
        not isinstance(table, ast.List | ast.Tuple)
        or any(isinstance(row, ast.Starred) for row in table.elts)
        or provenance.runtime_import_name(decorator.func) != "pytest.mark.parametrize"
        or (
            isinstance(table, ast.List)
            and not all(_only_passed_as_argvalues(context, read) for read in provenance.reads[reference.id])
        )
    ):
        return None
    return table


def _has_container_rows(tree: ast.Module, name: str) -> bool:
    return any(
        isinstance(target, ast.Name)
        and target.id == name
        and isinstance(value, ast.List | ast.Tuple)
        and any(isinstance(row, _CONTAINER_LITERALS) for row in value.elts)
        for target, value in assigned_values(tree.body)
    )


def _only_passed_as_argvalues(context: PythonFileContext, read: ast.Name) -> bool:
    parent = context.parents.get(read)
    if isinstance(parent, ast.keyword):
        parent = context.parents.get(parent)
    if not isinstance(parent, ast.Call) or _argument(parent, _VALUES_ARG_INDEX, "argvalues") is not read:
        return False
    owner = context.parents.get(parent)
    return (
        isinstance(owner, _DECORATED_NODES)
        and parent in owner.decorator_list
        and context.static_resource_provenance.runtime_import_name(parent.func) == "pytest.mark.parametrize"
    )


def _decorator_calls(context: PythonFileContext) -> list[ast.Call]:
    return [
        dec
        for node in context.nodes(*_DECORATED_NODES)
        for dec in node.decorator_list
        if isinstance(dec, ast.Call)
    ]


def _is_parametrize(func: ast.expr, imports: ImportIndex) -> bool:
    return imports.resolves(func, sources=_PYTEST_MARK_SOURCES, symbol=_PARAMETRIZE)


def _argument(node: ast.Call, position: int, name: str) -> ast.expr | None:
    if len(node.args) > position:
        return None if _has_keyword(node, name) else node.args[position]
    return next((keyword.value for keyword in node.keywords if keyword.arg == name), None)


def _has_keyword(node: ast.Call, name: str) -> bool:
    return any(kw.arg == name for kw in node.keywords)


def _explicit_decorator_ids(node: ast.Call, case_count: int, *, named: bool) -> tuple[bool, ...] | None:
    ids = _argument(node, 3, "ids")
    if ids is None or _is_none(ids):
        return (False,) * case_count
    if (
        not isinstance(ids, ast.List | ast.Tuple)
        or len(ids.elts) != case_count
        or (named and any(isinstance(item, ast.Starred) for item in ids.elts))
    ):
        return None
    return tuple(not _is_none(item) for item in ids.elts)


def _parametrize_width(argnames: ast.expr) -> int | None:
    match argnames:
        case ast.Constant() if isinstance(argnames.value, str):
            names = [stripped_name for name in argnames.value.split(",") if (stripped_name := name.strip())]
            return len(names) or None
        case ast.List() | ast.Tuple():
            if not argnames.elts or not all(
                isinstance(elt, ast.Constant) and isinstance(elt.value, str) for elt in argnames.elts
            ):
                return None
            return len(argnames.elts)
        case _:
            pass
    return None


def _is_unnameable(case: ast.expr, width: int, imports: ImportIndex) -> bool:
    if isinstance(case, ast.Call) and _is_param_wrapper(case.func, imports):
        return _is_unnameable_param(case, width, imports)
    if width == 1:
        return _is_opaque_value(case, single_value=True, imports=imports)
    if not isinstance(case, (ast.Tuple, ast.List)):
        return False
    return bool(case.elts) and all(_is_opaque_value(elt, single_value=True, imports=imports) for elt in case.elts)


def _is_param_wrapper(func: ast.expr, imports: ImportIndex) -> bool:
    return imports.resolves(func, sources=_PYTEST_SOURCES, symbol=_PARAM)


def _is_opaque_value(value: ast.expr, *, single_value: bool, imports: ImportIndex) -> bool:
    if single_value and isinstance(value, (ast.Tuple, ast.List)):
        return True
    match value:
        case ast.Constant() if value.value is Ellipsis:
            return True
        case ast.Call():
            return not _is_nameable_call(value, imports)
        case _:
            pass
    return isinstance(value, _OPAQUE_NODES)


def _is_nameable_call(call: ast.Call, imports: ImportIndex) -> bool:
    if isinstance(call.func, ast.Name) and call.func.id in _NAMEABLE_CONSTRUCTORS:
        return imports.builtin_is_unshadowed(call.func.id)
    if imports.resolves(call.func, sources=_RE_SOURCES, symbol="compile") or imports.resolves(
        call.func, sources=_TEXTWRAP_SOURCES, symbol="dedent"
    ):
        return True
    return (
        isinstance(call.func, ast.Attribute)
        and call.func.attr in _STRING_TRANSFORMS
        and _is_static_string_value(call.func.value, imports)
    )


def _is_static_string_value(node: ast.expr, imports: ImportIndex) -> bool:
    return (isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))) or (
        isinstance(node, ast.Call) and _is_nameable_call(node, imports)
    )


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _module_import_index(tree: ast.Module) -> ImportIndex:
    body: list[ast.stmt] = []
    for statement in tree.body:
        match statement:
            case ast.ImportFrom() if statement.module == "pytest":
                _expand_pytest_mark_import(statement, body)
                continue
            case ast.Import() | ast.ImportFrom():
                body.append(statement)
                continue
            case _:
                pass
        body.extend(
            ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=ast.Constant(None))
            for name in _statement_bound_names(statement)
        )
    return ImportIndex.from_tree(ast.Module(body=body, type_ignores=[]))


def _statement_bound_names(statement: ast.stmt) -> frozenset[str]:
    if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return frozenset({statement.name})
    return frozenset(
        node.id
        for node in walk_ast(statement)
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del))
    )


def _is_unnameable_param(case: ast.Call, width: int, imports: ImportIndex) -> bool:
    case_id = next((keyword.value for keyword in case.keywords if keyword.arg == "id"), None)
    if not case.args or (case_id is not None and not _is_none(case_id)):
        return False
    if width == 1:
        return len(case.args) == 1 and _is_opaque_value(case.args[0], single_value=True, imports=imports)
    return all(_is_opaque_value(arg, single_value=True, imports=imports) for arg in case.args)


def _expand_pytest_mark_import(statement: ast.ImportFrom, body: list[ast.stmt]) -> None:
    regular_names = [alias for alias in statement.names if alias.name != "mark"]
    if regular_names:
        body.append(ast.ImportFrom(module=statement.module, names=regular_names, level=statement.level))
    body.extend(
        ast.Import(names=[ast.alias(name="pytest.mark", asname=alias.asname or alias.name)])
        for alias in statement.names
        if alias.name == "mark"
    )
