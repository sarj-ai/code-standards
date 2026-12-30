import ast
import builtins
from collections import defaultdict
import copy
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override
from weakref import WeakKeyDictionary

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_semantics import module_rebindings
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import SymbolRef
from sarj_python_lint.rules._scalar_aliases import new_type_supertype


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_BUILTINS: Final = frozenset(dir(builtins))
_TYPE_CHECKS: Final = frozenset({"isinstance", "issubclass"})
_OPAQUE: Final = (
    ast.AsyncFunctionDef,
    ast.Await,
    ast.ClassDef,
    ast.FunctionDef,
    ast.Global,
    ast.Import,
    ast.ImportFrom,
    ast.Lambda,
    ast.Nonlocal,
    ast.Yield,
    ast.YieldFrom,
)
_MOST_STATEMENTS: Final = 2
_WRAPPERS: Final = frozenset({"AfterValidator", "BeforeValidator", "PlainValidator"})
_PYDANTIC: Final = frozenset({"pydantic", "pydantic.functional_validators"})
_WRAPPER: Final = re.compile(r"\b(?:After|Before|Plain)Validator\b")
_WRAPPER_BYTES: Final = re.compile(rb"\b(?:After|Before|Plain)Validator\b")
_TYPES: Final = (
    "from uuid import UUID\n\n\ndef canonical_uuid(value: str) -> str:\n"
    '    """Return the usual spelling of a UUID."""\n    return str(UUID(value))\n'
)
_ORDERS: Final = (
    "from typing import Annotated\n\nfrom pydantic import AfterValidator\n\n"
    "from app.types import canonical_uuid\n\nOrderId = Annotated[str, AfterValidator(canonical_uuid)]\n"
)
_COPY: Final = (
    "from typing import Annotated\nfrom uuid import UUID\n\nfrom pydantic import AfterValidator\n\n\n"
    "def _refund_id(raw: str) -> str:\n    return str(UUID(raw))\n\n\n"
    "RefundId = Annotated[str, AfterValidator(_refund_id)]\n"
)
_FOCUS: Final = "app/refunds.py"
_BASE: Final[Mapping[str, str]] = {
    "app/__init__.py": '"""Application."""\n',
    "app/types.py": _TYPES,
    "app/orders.py": _ORDERS,
}


class _Validator(NamedTuple):
    path: Path
    module: str
    name: str
    line: int
    column: int
    rank: int
    body: str


class _Copy(NamedTuple):
    validator: _Validator
    earlier: Sequence[_Validator]


class _Uses(NamedTuple):
    own: Mapping[SourceUnit, frozenset[str]]
    imported: frozenset[SymbolRef]


class _NotComparableError(Exception):
    pass


type _Copies = Mapping[Path, Sequence[_Copy]]

_COPIES: WeakKeyDictionary[ProjectIndexSet, _Copies] = WeakKeyDictionary()


@final
class NoCopiedValidator(ProjectRule):
    id = "no-copied-validator"
    code = "SARJ838"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Import one validator function instead of copying it into another module.",
        rationale=(
            "Two modules that each write the same Pydantic validator hold one input rule twice. "
            "When one copy starts to accept or refuse something else, the other keeps the old rule and nothing fails."
        ),
        remediation=(
            "Keep one function in a module that both can import, pass it to the validator in each Annotated type and "
            "delete the copy. A copy that only returns another NewType needs no function of its own: "
            "Annotated[OrderId, AfterValidator(canonical_uuid)] already has that type."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only undecorated module-level functions with one parameter and at most two statements are compared, "
                "and only when a module passes them by name to Pydantic's AfterValidator, BeforeValidator or "
                "PlainValidator. SARJ760 reports longer copies."
            ),
            (
                "The function must use an imported name, isinstance or issubclass. A single builtin or method call, "
                "such as value.strip() or value or None, is too short to share."
            ),
            (
                "Parameter and local names, annotations and docstrings may differ, and a call to a NewType counts as "
                "its argument. Constants must be equal, and names are compared by the import they come from. "
                "A function that uses any other name of its own module is not compared."
            ),
            (
                "The copy is reported and the original is not: a function that another module already imports as a "
                "validator comes first, then the first path. Copies in modules that name no validator themselves are "
                "not reported. Field validator methods, lambdas, tests, generated "
                "files, copies in one module and packages that nothing links are not compared."
            ),
        ),
        examples={
            "copied-validator": RuleExample(
                title="A second module writes the shared validator again",
                outcome=ExampleOutcome.MATCH,
                files={**_BASE, _FOCUS: _COPY},
                focus_path=_FOCUS,
                expected_count=1,
                public=True,
            ),
            "imported-validator": RuleExample(
                title="The second module imports the shared validator",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, _FOCUS: _ORDERS.replace("OrderId", "RefundId")},
                focus_path=_FOCUS,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if (
            project is None
            or context.generated
            or _for_tests(context.path)
            or _WRAPPER.search(context.source) is None
            or (unit := project.unit(context.path)) is None
        ):
            return []
        findings: list[Diagnostic] = []
        for validator, earlier in _copies(project).get(unit.path, ()):
            original = next((other for other in earlier if _shares_code(context, project, validator, other)), None)
            if original is None or context.suppressions.is_suppressed(validator.line, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    validator.line,
                    validator.column + 1,
                    self.code,
                    f"`{validator.name}` repeats the validator `{original.name}` from `{original.module}`; "
                    "share one function and delete the copy.",
                    severity=Severity.WARNING,
                )
            )
        return findings


def _for_tests(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path)


def _shares_code(
    context: PythonFileContext, project: ProjectIndexSet, validator: _Validator, other: _Validator
) -> bool:
    session = context.session
    return other.path != validator.path and not session.nominal_project.proves_unlinked(
        validator.path, other.path, session.first_party, project
    )


def _copies(project: ProjectIndexSet) -> _Copies:
    if (cached := _COPIES.get(project)) is not None:
        return cached
    uses = _uses(project)
    wanted: dict[SourceUnit, set[str]] = defaultdict(set)
    for unit, names in uses.own.items():
        wanted[unit] |= names
    for symbol in uses.imported:
        owner = project.source_unit(symbol.module)
        if owner is not None and not _for_tests(owner.path) and not project.is_generated_unit(owner):
            wanted[owner].add(symbol.name)
    found: dict[str, list[_Validator]] = defaultdict(list)
    for unit, names in wanted.items():
        for validator in _validators(project, unit, names, uses):
            found[validator.body].append(validator)
    copies: dict[Path, list[_Copy]] = defaultdict(list)
    for validators in found.values():
        ordered = sorted(validators, key=lambda item: (item.rank, str(item.path), item.line))
        for index, validator in enumerate(ordered):
            copies[validator.path].append(_Copy(validator, ordered[:index]))
    _COPIES[project] = copies
    return copies


def _uses(project: ProjectIndexSet) -> _Uses:
    own: dict[SourceUnit, frozenset[str]] = {}
    imported: set[SymbolRef] = set()
    for unit in project.source_units:
        if (
            _for_tests(unit.path)
            or not project.unit_may_match_regex(unit, _WRAPPER_BYTES, _WRAPPER)
            or project.is_generated_unit(unit)
            or (tree := unit.tree_without_keeping_it()) is None
        ):
            continue
        names = frozenset(_used_names(tree))
        own[unit] = names - unit.imports.keys()
        imported.update(unit.imports[name] for name in names & unit.imports.keys())
    return _Uses(own, frozenset(imported))


def _used_names(tree: ast.Module) -> Iterator[str]:
    imports = ImportIndex.from_tree(tree, module_scope_only=True)
    for node in walk_ast(tree):
        match node:
            case ast.Call(func=wrapper, args=[ast.Name(id=name)], keywords=[]) if (
                imports.resolved_symbol(wrapper, sources=_PYDANTIC) in _WRAPPERS
            ):
                yield name
            case _:
                pass


def _validators(
    project: ProjectIndexSet, unit: SourceUnit, names: Collection[str], uses: _Uses
) -> Iterator[_Validator]:
    if not names or (module := unit.module) is None or (tree := unit.tree_without_keeping_it()) is None:
        return
    rebound = module_rebindings(tree)
    for statement in tree.body:
        match statement:
            case ast.FunctionDef(
                name=name,
                decorator_list=[],
                args=ast.arguments(
                    posonlyargs=[], args=[parameter], vararg=None, kwonlyargs=[], kwarg=None, defaults=[]
                ),
            ) if name in names and name not in rebound:
                try:
                    body = _Body(project, unit, tree, statement, parameter.arg).describe()
                except _NotComparableError:
                    continue
                if body is not None:
                    rank = _rank(
                        used_here=name in uses.own.get(unit, ()), imported=SymbolRef(module, name) in uses.imported
                    )
                    yield _Validator(unit.path, module, name, statement.lineno, statement.col_offset, rank, body)
            case _:
                pass


def _rank(*, used_here: bool, imported: bool) -> int:
    if not used_here:
        return 0
    return 1 if imported else 2


@final
class _Body(ast.NodeTransformer):
    def __init__(
        self, project: ProjectIndexSet, unit: SourceUnit, tree: ast.Module, function: ast.FunctionDef, parameter: str
    ) -> None:
        self._project = project
        self._unit = unit
        self._tree = tree
        self._statements = function.body[ast.get_docstring(function) is not None :]
        self._locals = {parameter: "<0>"}
        self._decides = False

    def describe(self) -> str | None:
        nodes = [node for statement in self._statements for node in walk_ast(statement)]
        if (
            any(isinstance(node, _OPAQUE) for node in nodes)
            or sum(isinstance(node, ast.stmt) for node in nodes) > _MOST_STATEMENTS
        ):
            return None
        for node in nodes:
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                self._locals.setdefault(node.id, f"<{len(self._locals)}>")
        body = self.generic_visit(ast.Module(copy.deepcopy(self._statements), []))
        return ast.dump(body) if self._decides else None

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        if node.value is None:
            return ast.Pass()
        return self.generic_visit(ast.Assign(targets=[node.target], value=node.value))

    def visit_Call(self, node: ast.Call) -> ast.AST:
        argument: ast.expr = node
        while (inner := self._new_type_argument(argument)) is not None:
            argument = inner
        return self.visit_Name(argument) if isinstance(argument, ast.Name) else self.generic_visit(argument)

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if (known := self._locals.get(node.id)) is not None:
            return ast.Name(known)
        if (symbol := self._unit.imports.get(node.id)) is not None:
            self._decides = True
            return ast.Name(f"{symbol.module}.{symbol.name}".rstrip("."))
        if node.id not in _BUILTINS or not ImportIndex.from_tree(
            self._tree, module_scope_only=True
        ).builtin_is_unshadowed(node.id):
            raise _NotComparableError
        self._decides |= node.id in _TYPE_CHECKS
        return ast.Name(node.id)

    def _new_type_argument(self, node: ast.expr) -> ast.expr | None:
        match node:
            case ast.Call(func=ast.Name() | ast.Attribute() as function, args=[value], keywords=[]) if (
                self._is_new_type(function)
            ):
                return value
            case _:
                return None

    def _is_new_type(self, function: ast.Name | ast.Attribute) -> bool:
        if (isinstance(function, ast.Name) and function.id in self._locals) or (
            symbol := self._project.resolve(self._unit, function)
        ) is None:
            return False
        if symbol.module == self._unit.module:
            return new_type_supertype(self._tree, symbol.name) is not None
        owner = self._project.source_unit(symbol.module)
        tree = owner.tree_without_keeping_it() if owner is not None else None
        return tree is not None and new_type_supertype(tree, symbol.name) is not None
