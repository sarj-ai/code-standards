import ast
from collections import Counter
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._inert_model_annotation import inert_model_annotation


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_MODEL_SOURCES = frozenset({"pydantic", "pydantic.main"})
_FIELD_SOURCES = frozenset({"pydantic", "pydantic.fields"})
_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_COLLECTIONS_SOURCES = frozenset({"collections"})
_MUTABLE_BUILTINS = frozenset({"list", "dict", "set", "bytearray"})
_MUTABLE_COLLECTIONS = frozenset({"deque", "defaultdict", "Counter", "OrderedDict", "ChainMap", "UserList", "UserDict"})
_COPY_SOURCES = frozenset({"copy"})
_COPY_SYMBOLS = frozenset({"copy", "deepcopy"})
_FROMKEYS_COLLECTIONS = frozenset({"OrderedDict", "UserDict", "defaultdict", "Counter"})
_MESSAGE = (
    "This default factory returns a shared mutable object, so separate model instances share its state. "
    "Construct a fresh value inside the factory or explicitly copy the intended initial state."
)


@final
class SharedMutablePydanticFactory(Rule):
    id = "shared-mutable-pydantic-factory"
    code = "SARJ459"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Pydantic default factories should not return a captured mutable singleton.",
        rationale=(
            "A default factory returning an existing mutable object gives different models the same state. "
            "Mutating one model can therefore silently change another model."
        ),
        remediation="Construct a fresh value in the factory, or deliberately copy the required initial state.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only direct module-level BaseModel subclasses without configuration or methods and public annotated Field declarations are inspected.",
            "Factories must be zero-argument lambdas or undecorated module functions containing one return, optionally after a docstring.",
            "Captured values require unique, acyclic module bindings to built-in mutable containers or direct unconfigured BaseModel instances.",
            "Rebound names, shadowed imports, inherited or configured models, unknown services, nested scopes, and generated files are excluded.",
            "Fields enabling default validation or supplying unknown keyword options are excluded because validation may copy or transform the factory result.",
            "Factories producing new values, explicit copies, or values derived from validated data are excluded; intentional sharing needs a local suppression.",
            "ERROR requires an inert body of plain field declarations, literal values, docstrings and pass statements. Descriptors, computed members and other class-creation effects retain WARNING because they can replace the source factory.",
        ),
        examples={
            "captured-list": RuleExample(
                title="A factory returns the same mutable list for every model",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel, Field\nSHARED = []\nclass Model(BaseModel):\n    values: list[int] = Field(default_factory=lambda: SHARED)\n"
                },
                focus_path="app/models.py",
                expected_count=1,
                public=True,
            ),
            "fresh-list": RuleExample(
                title="The factory creates an independent list",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from pydantic import BaseModel, Field\nclass Model(BaseModel):\n    values: list[int] = Field(default_factory=list)\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "default_factory" not in context.symbol_source or context.generated or context.tree is None:
            return []
        tree = context.tree
        imports = context.imports
        bindings = _stable_bindings(tree)
        models = {
            model for model in tree.body if isinstance(model, ast.ClassDef) and _unconfigured_model(model, imports)
        }
        inert_models = {model for model in models if _inert_factory_model(model, imports)}
        diagnostics: list[Diagnostic] = []
        for field in context.nodes(ast.AnnAssign):
            if context.parents.get(field) not in models:
                continue
            factory = _field_factory(field, imports)
            if factory is None:
                continue
            result = _factory_result(factory, bindings)
            if (
                not isinstance(result, ast.Name)
                or not _shared_mutable(result, bindings, imports)
                or context.suppressions.is_suppressed(field.lineno, self.code)
            ):
                continue
            diagnostics.append(
                _factory_diagnostic(
                    context.path,
                    field,
                    code=self.code,
                    inert=context.parents[field] in inert_models,
                )
            )
        return diagnostics


def _factory_diagnostic(path: Path, field: ast.AnnAssign, *, code: str, inert: bool) -> Diagnostic:
    message = (
        _MESSAGE
        if inert
        else "The source default factory returns a captured mutable value; review descriptor and class-creation effects before choosing a fresh default."
    )
    return Diagnostic(
        path=path,
        line=field.lineno,
        col=field.col_offset + 1,
        code=code,
        message=message,
        severity=Severity.ERROR if inert else Severity.WARNING,
    )


def _stable_bindings(tree: ast.Module) -> dict[str, ast.AST]:
    writes: Counter[str] = Counter()
    for node in walk_ast(tree):
        match node:
            case (
                ast.Name(id=name, ctx=ast.Store() | ast.Del())
                | ast.arg(arg=name)
                | ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
                | ast.ClassDef(name=name)
                | ast.ExceptHandler(name=str() as name)
                | ast.MatchAs(name=str() as name)
                | ast.MatchStar(name=str() as name)
                | ast.MatchMapping(rest=str() as name)
            ):
                writes[name] += 1
            case ast.Import(names=names):
                writes.update(alias.asname or alias.name.partition(".")[0] for alias in names)
            case ast.ImportFrom(names=names):
                writes.update(alias.asname or alias.name for alias in names)
            case _:
                pass
    bindings: dict[str, ast.AST] = {}
    for node in tree.body:
        match node:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                bindings[name] = value
            case ast.AnnAssign(target=ast.Name(id=name), value=value) if value is not None:
                bindings[name] = value
            case ast.FunctionDef(name=name) | ast.ClassDef(name=name):
                bindings[name] = node
            case _:
                pass
    return {name: value for name, value in bindings.items() if writes[name] == 1}


def _resolve(node: ast.AST, bindings: Mapping[str, ast.AST]) -> ast.AST | None:
    seen: set[str] = set()
    while isinstance(node, ast.Name):
        if node.id in seen or node.id not in bindings:
            return None
        seen.add(node.id)
        node = bindings[node.id]
    return node


def _unconfigured_model(node: ast.ClassDef, imports: ImportIndex) -> bool:
    return (
        len(node.bases) == 1
        and imports.resolves(node.bases[0], sources=_MODEL_SOURCES, symbol="BaseModel")
        and not node.decorator_list
        and not node.keywords
        and not any(_customizes_model(statement) for statement in node.body)
    )


def _inert_factory_model(node: ast.AST, imports: ImportIndex) -> bool:
    if not isinstance(node, ast.ClassDef) or node.type_params:
        return False
    for statement in node.body:
        match statement:
            case ast.Pass() | ast.Expr(value=ast.Constant(value=str())):
                continue
            case ast.AnnAssign(target=ast.Name(), annotation=annotation, value=value):
                if not inert_model_annotation(annotation, imports):
                    return False
                if (
                    value is None
                    or isinstance(value, ast.Constant)
                    or (
                        isinstance(value, ast.Call)
                        and imports.resolves(value.func, sources=_FIELD_SOURCES, symbol="Field")
                        and _inert_field_arguments(value)
                    )
                ):
                    continue
                return False
            case _:
                return False
    return True


def _inert_field_arguments(call: ast.Call) -> bool:
    if not all(isinstance(argument, ast.Constant) for argument in call.args):
        return False
    for keyword in call.keywords:
        if keyword.arg is None:
            return False
        if keyword.arg == "default_factory":
            if isinstance(keyword.value, ast.Name) or (
                isinstance(keyword.value, ast.Lambda) and _no_arguments(keyword.value.args)
            ):
                continue
            return False
        if not isinstance(keyword.value, ast.Constant):
            return False
    return True


def _field_factory(node: ast.stmt, imports: ImportIndex) -> ast.expr | None:
    if (
        not isinstance(node, ast.AnnAssign)
        or not isinstance(node.target, ast.Name)
        or node.target.id.startswith("_")
        or node.target.id == "model_config"
    ):
        return None
    annotation = node.annotation.value if isinstance(node.annotation, ast.Subscript) else node.annotation
    if (
        imports.resolves(annotation, sources=_TYPING_SOURCES, symbol="ClassVar")
        or not isinstance(node.value, ast.Call)
        or not imports.resolves(node.value.func, sources=_FIELD_SOURCES, symbol="Field")
    ):
        return None
    for keyword in node.value.keywords:
        if keyword.arg is None or (
            keyword.arg == "validate_default"
            and not (isinstance(keyword.value, ast.Constant) and keyword.value.value is False)
        ):
            return None
    return next((keyword.value for keyword in node.value.keywords if keyword.arg == "default_factory"), None)


def _factory_result(factory: ast.expr, bindings: Mapping[str, ast.AST]) -> ast.expr | None:
    resolved = _resolve(factory, bindings)
    if not isinstance(resolved, ast.Lambda | ast.FunctionDef) or not _no_arguments(resolved.args):
        return None
    if isinstance(resolved, ast.Lambda):
        return resolved.body
    if resolved.decorator_list:
        return None
    body = list(resolved.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    if len(body) == 1 and isinstance(body[0], ast.Return):
        return body[0].value
    return None


def _no_arguments(arguments: ast.arguments) -> bool:
    return not (arguments.posonlyargs or arguments.args or arguments.kwonlyargs or arguments.vararg or arguments.kwarg)


def _shared_mutable(reference: ast.Name, bindings: Mapping[str, ast.AST], imports: ImportIndex) -> bool:
    return _mutable_expr(reference, bindings, imports, frozenset())


def _mutable_expr(
    node: ast.AST | None,
    bindings: Mapping[str, ast.AST],
    imports: ImportIndex,
    seen: frozenset[str],
) -> bool:
    if isinstance(node, ast.Name):
        if node.id in seen or (target := bindings.get(node.id)) is None:
            return False
        return _mutable_expr(target, bindings, imports, seen | {node.id})
    match node:
        case ast.List() | ast.Dict() | ast.Set() | ast.ListComp() | ast.DictComp() | ast.SetComp():
            return True
        case ast.BinOp(op=ast.Add() | ast.BitOr() | ast.BitAnd() | ast.Sub() | ast.BitXor()):
            return _mutable_expr(node.left, bindings, imports, seen) and _mutable_expr(
                node.right, bindings, imports, seen
            )
        case ast.BinOp(op=ast.Mult()):
            return (_mutable_expr(node.left, bindings, imports, seen) and _is_int(node.right)) or (
                _is_int(node.left) and _mutable_expr(node.right, bindings, imports, seen)
            )
        case ast.Call():
            return _mutable_call(node, bindings, imports, seen)
        case _:
            return False


def _mutable_call(
    call: ast.Call,
    bindings: Mapping[str, ast.AST],
    imports: ImportIndex,
    seen: frozenset[str],
) -> bool:
    callee = call.func.value if isinstance(call.func, ast.Subscript) else call.func
    if (
        isinstance(callee, ast.Name) and callee.id in _MUTABLE_BUILTINS and imports.builtin_is_unshadowed(callee.id)
    ) or imports.resolved_symbol(callee, sources=_COLLECTIONS_SOURCES) in _MUTABLE_COLLECTIONS:
        return True
    if (
        imports.resolved_symbol(call.func, sources=_COPY_SOURCES) in _COPY_SYMBOLS
        and len(call.args) == 1
        and not call.keywords
    ):
        return _mutable_expr(call.args[0], bindings, imports, seen)
    if isinstance(call.func, ast.Attribute) and _mutable_method_call(call.func, call, bindings, imports, seen):
        return True
    model = _resolve(call.func, bindings)
    return isinstance(model, ast.ClassDef) and _unconfigured_model(model, imports)


def _mutable_method_call(
    func: ast.Attribute,
    call: ast.Call,
    bindings: Mapping[str, ast.AST],
    imports: ImportIndex,
    seen: frozenset[str],
) -> bool:
    owner = func.value.value if isinstance(func.value, ast.Subscript) else func.value
    if func.attr == "copy" and not call.args and not call.keywords:
        return _mutable_expr(func.value, bindings, imports, seen)
    if func.attr == "fromkeys":
        return (
            isinstance(owner, ast.Name) and owner.id == "dict" and imports.builtin_is_unshadowed("dict")
        ) or imports.resolved_symbol(owner, sources=_COLLECTIONS_SOURCES) in _FROMKEYS_COLLECTIONS
    return (
        func.attr == "fromhex"
        and isinstance(owner, ast.Name)
        and owner.id == "bytearray"
        and imports.builtin_is_unshadowed("bytearray")
    )


def _is_int(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is int


def _customizes_model(statement: ast.stmt) -> bool:
    match statement:
        case ast.ClassDef(name="Config") | ast.FunctionDef() | ast.AsyncFunctionDef():
            return True
        case ast.Assign(targets=targets):
            return any(isinstance(target, ast.Name) and target.id == "model_config" for target in targets)
        case ast.AnnAssign(target=ast.Name(id="model_config")):
            return True
        case _:
            return False
