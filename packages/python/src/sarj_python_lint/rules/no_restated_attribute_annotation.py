import ast
import builtins
from collections import Counter
from dataclasses import dataclass
import sys
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._project_index import ProjectIndexSet


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import SourceUnit


_TYPING: Final = frozenset({"typing", "typing_extensions"})
_NARROWED_BY_INFERENCE: Final = frozenset({"ClassVar", "Final", "InitVar", "Literal", "LiteralString"})
_BASES_WITHOUT_ATTRIBUTES: Final = frozenset(
    {("abc", "ABC"), *((module, name) for module in _TYPING for name in ("Generic", "Protocol"))}
)
_MAX_DEPTH: Final = 8
_PATH: Final = "app/mailer.py"
_PACKAGE: Final = "app/__init__.py"
_EXPORT: Final = "from app.mailer import Mailer as Mailer\n"
_MAILER: Final = """\
class Mailer:
    def __init__(self, sender: str, retries: int) -> None:
        self.sender{annotation} = sender
        self.retries = retries
"""
_RESTATED: Final = _MAILER.format(annotation=": str")
_PLAIN: Final = _MAILER.format(annotation="")
_WIDENED: Final = _MAILER.format(annotation=": str | None")


@final
class NoRestatedAttributeAnnotation(ProjectRule):
    id = "no-restated-attribute-annotation"
    code = "SARJ815"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Store a constructor parameter without repeating its annotation on the attribute.",
        rationale=(
            "`self.sender: str = sender` says `str` twice, two lines apart. A type checker already gives the "
            "attribute the parameter's type, so the second annotation adds nothing to read but a chance to differ."
        ),
        remediation=(
            "Write `self.sender = sender`. Keep the annotation when it says something else than the parameter's, "
            "such as a wider type the attribute takes later."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports `self.name: T = parameter` directly in the body of `__init__` when the parameter is "
                "annotated with the same expression `T`, nothing else in the class declares or assigns the "
                "attribute, the parameter keeps its value, and no earlier compound or `assert` statement mentions it. "
                "A file outside a package is not checked."
            ),
            (
                "Every name in `T` must be a builtin, a type parameter, a standard-library name, or a project "
                "class, `NewType` or alias of such names. Stays silent for `Literal`, because a type checker "
                "widens it to `str` or `int` without the annotation, for `Final` and `ClassVar`, for quoted "
                "annotations, and for names from third-party packages, which may be aliases of `Literal`."
            ),
            (
                "Every base class must be `ABC`, `Generic`, `Protocol`, or a builtin or project class that does not "
                "mention the attribute: an inherited declaration can be wider."
            ),
            "Safe autofix deletes the colon and the annotation when they share one line with the attribute.",
        ),
        examples={
            "annotation-repeats-the-parameter": RuleExample(
                title="An attribute annotated like the parameter it stores",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _RESTATED, _PACKAGE: _EXPORT},
                fixed_files={_PATH: _PLAIN, _PACKAGE: _EXPORT},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "annotation-widens-the-parameter": RuleExample(
                title="An attribute with a wider type than the parameter",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _WIDENED, _PACKAGE: _EXPORT},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None:
            return []
        restated = [
            found
            for owner in context.nodes(ast.ClassDef)
            for found in _restated_parameters(owner)
            if not context.suppressions.is_suppressed(found.node.lineno, self.code)
        ]
        if not restated:
            return []
        project = self.project_indexes or ProjectIndexSet.single(context.path, context.source)
        if (unit := project.unit_or_source(context.path, context.source, context.tree)) is None:
            return []
        types = _ProjectTypes(project, context.type_parameter_names)
        return [
            self._diagnostic(context, found)
            for found in restated
            if types.keep_their_inferred_type(found.node.annotation, unit)
            and types.bases_do_not_mention(found.owner, found.attribute, unit)
        ]

    def _diagnostic(self, context: PythonFileContext, statement: _Restated) -> Diagnostic:
        node = statement.node
        return Diagnostic(
            context.path,
            node.lineno,
            node.col_offset + 1,
            self.code,
            f"`{statement.parameter}` already has this type; delete the annotation of `self.{statement.attribute}`.",
            severity=Severity.WARNING,
            fixes=_fixes(context, node),
        )


@dataclass(frozen=True, slots=True)
class _Restated:
    owner: ast.ClassDef
    node: ast.AnnAssign
    attribute: str
    parameter: str


@dataclass(frozen=True, slots=True)
class _Definition:
    statement: ast.stmt
    home: SourceUnit


class _ProjectTypes:
    def __init__(self, project: ProjectIndexSet, type_parameters: frozenset[str]) -> None:
        self.project = project
        self.type_parameters = type_parameters
        self._bindings: dict[str, dict[str, list[ast.stmt]]] = {}

    def keep_their_inferred_type(self, annotation: ast.expr, unit: SourceUnit, depth: int = 0) -> bool:
        if depth > _MAX_DEPTH:
            return False
        for node in walk(annotation):
            match node:
                case ast.Constant(value=str()):
                    return False
                case ast.Attribute(value=ast.Name()):
                    known = self._keeps_its_inferred_type(node, unit, depth)
                case ast.Attribute():
                    return False
                case ast.Name(id=name):
                    known = (
                        name in self.type_parameters
                        or _is_module(name, unit)
                        or self._keeps_its_inferred_type(node, unit, depth)
                    )
                case _:
                    continue
            if not known:
                return False
        return True

    def bases_do_not_mention(self, owner: ast.ClassDef, attribute: str, unit: SourceUnit, depth: int = 0) -> bool:
        if depth > _MAX_DEPTH:
            return False
        for base in owner.bases:
            expression = base.value if isinstance(base, ast.Subscript) else base
            if (symbol := self.project.resolve(unit, expression)) is None:
                return False
            if (symbol.module, symbol.name) in _BASES_WITHOUT_ATTRIBUTES:
                continue
            match self._definition(symbol.module, symbol.name):
                case None if symbol.module == unit.module and _is_builtin_without(symbol.name, attribute):
                    continue
                case _Definition(ast.ClassDef() as inherited, home) if not _mentions(inherited, attribute):
                    if not self.bases_do_not_mention(inherited, attribute, home, depth + 1):
                        return False
                case _:
                    return False
        return True

    def _keeps_its_inferred_type(self, node: ast.expr, unit: SourceUnit, depth: int) -> bool:
        if (symbol := self.project.resolve(unit, node)) is None:
            return False
        match self._definition(symbol.module, symbol.name):
            case _Definition(ast.ClassDef()):
                return True
            case _Definition(ast.TypeAlias(value=value), home):
                return self.keep_their_inferred_type(value, home, depth + 1)
            case _Definition(ast.Assign(value=ast.Call(func=ast.Name(id="NewType")))):
                return True
            case _Definition():
                return False
            case None:
                if symbol.module == unit.module:
                    return isinstance(vars(builtins).get(symbol.name), type)
                return (
                    symbol.module.partition(".")[0] in sys.stdlib_module_names or symbol.module == "typing_extensions"
                ) and symbol.name not in _NARROWED_BY_INFERENCE

    def _definition(self, module: str, name: str) -> _Definition | None:
        for _ in range(_MAX_DEPTH):
            if (home := self.project.source_unit(module)) is None or home.tree is None:
                return None
            if module not in self._bindings:
                self._bindings[module] = _bindings(home.tree)
            match self._bindings[module].get(name, []):
                case [statement] if statement in home.tree.body:
                    return _Definition(statement, home)
                case []:
                    if (imported := home.imports.get(name)) is None:
                        return None
                    module, name = imported.module, imported.name
                case _:
                    return _Definition(ast.Pass(), home)
        return None


def _bindings(tree: ast.Module) -> dict[str, list[ast.stmt]]:
    bindings: dict[str, list[ast.stmt]] = {}
    for node in walk(tree):
        if isinstance(node, ast.stmt):
            for name in _bound_names(node):
                bindings.setdefault(name, []).append(node)
    return bindings


def _bound_names(node: ast.AST) -> tuple[str, ...]:
    match node:
        case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            return (name,)
        case ast.TypeAlias(name=ast.Name(id=name)):
            return (name,)
        case ast.Assign(targets=targets):
            return tuple(target.id for target in targets if isinstance(target, ast.Name))
        case ast.AnnAssign(target=ast.Name(id=name)):
            return (name,)
        case _:
            return ()


def _is_builtin_without(name: str, attribute: str) -> bool:
    builtin = vars(builtins).get(name)
    return isinstance(builtin, type) and attribute not in dir(builtin)


def _is_module(name: str, unit: SourceUnit) -> bool:
    return (imported := unit.imports.get(name)) is not None and not imported.name


def _restated_parameters(owner: ast.ClassDef) -> Iterator[_Restated]:
    for method in owner.body:
        if (
            isinstance(method, ast.FunctionDef)
            and method.name == "__init__"
            and (positional := [*method.args.posonlyargs, *method.args.args])
        ):
            yield from _restated_in(owner, method, positional[0].arg)


def _restated_in(owner: ast.ClassDef, method: ast.FunctionDef, instance: str) -> Iterator[_Restated]:
    declared = _declared_attributes(owner)
    annotations = _settled_annotations(method)
    for statement in method.body:
        match statement:
            case ast.AnnAssign(
                target=ast.Attribute(value=ast.Name(id=target), attr=attribute),
                annotation=annotation,
                value=ast.Name(id=parameter),
            ) if target == instance and declared[attribute] == 1 and annotations.get(parameter) == ast.dump(annotation):
                yield _Restated(owner, statement, attribute, parameter)
            case ast.AnnAssign() | ast.Assign() | ast.Expr():
                pass
            case _:
                for name in _names(statement):
                    annotations.pop(name, None)


def _settled_annotations(method: ast.FunctionDef) -> dict[str, str]:
    arguments = method.args
    rebound = {node.id for node in walk(method) if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load)}
    return {
        parameter.arg: ast.dump(parameter.annotation)
        for parameter in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        if parameter.annotation is not None and parameter.arg not in rebound
    }


def _names(statement: ast.stmt) -> set[str]:
    return {node.id for node in walk(statement) if isinstance(node, ast.Name)}


def _declared_attributes(owner: ast.ClassDef) -> Counter[str]:
    declared = Counter(name for statement in owner.body for name in _bound_names(statement))
    declared.update(
        node.attr for node in walk(owner) if isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load)
    )
    return declared


def _mentions(owner: ast.ClassDef, attribute: str) -> bool:
    return any(
        (isinstance(node, ast.Attribute) and node.attr == attribute) or attribute in _bound_names(node)
        for node in walk(owner)
    )


def _fixes(context: PythonFileContext, node: ast.AnnAssign) -> tuple[Fix, ...]:
    match node:
        case ast.AnnAssign(
            lineno=line,
            target=ast.expr(end_lineno=target_line, end_col_offset=int(start)),
            annotation=ast.expr(col_offset=annotation_start, end_lineno=annotation_line, end_col_offset=int(end)),
            value=ast.expr(lineno=value_line, col_offset=value_start),
        ) if line == target_line == annotation_line == value_line:
            text = context.source_lines[line - 1].encode()
        case _:
            return ()
    if text[start:annotation_start].strip() != b":" or text[end:value_start].strip() != b"=":
        return ()
    edit = TextEdit(line, len(text[:start].decode()) + 1, line, len(text[:end].decode()) + 1, "")
    return (Fix("Delete the annotation", AutofixPolicy.SAFE, python_source_hash(context.source), (edit,)),)
