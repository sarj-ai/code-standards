from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import root_name as _root, terminal_name
from sarj_python_lint.rules._closed_helpers import closed_owner as _closed_owner
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_CALLABLE_ARITY = 2

_DATACLASSES = frozenset({"dataclasses.dataclass", "pydantic.dataclasses.dataclass"})

_OPAQUE_RESULTS = frozenset({"object", "Any"})

_CALLABLES = frozenset({"typing.Callable", "collections.abc.Callable", "typing_extensions.Callable"})


@final
class RequirePreciseFactorySignature(ProjectRule):
    id = "require-precise-factory-signature"
    code = "SARJ473"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Give an injected callable a precise signature when its calls, its default or its dataclass field show one.",
        rationale="Callable[..., T] and functools.partial[T] erase argument checking at injected boundaries, so misspelled keywords and incompatible factories pass strict typing and can fail at runtime.",
        remediation=(
            "If factory substitution is unnecessary, call the existing constructor directly. Otherwise reuse an "
            "existing precise callable contract; use type[T] when the dependency requires a class, accounting "
            "for subclass constructor compatibility. Introduce a callable Protocol only when a substitutable "
            "keyword factory actually needs a new contract; preserve the accepted keyword names instead of "
            "replacing them with unchecked **kwargs."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Private module-level functions with closed, statically resolved direct callers block as errors. Public, async, or escaped callable contracts retain advisory findings so published dynamic APIs are preserved.",
            "A `Callable[..., T]` parameter is also an error when its default is an undecorated first-party module function without type parameters that does not take both `*args` and `**kwargs`: that function already states the contract. An import the project index cannot resolve, or a name an enclosing function or class binds again, is not reported. Defaults that are lambdas, methods, partials, classes or third-party functions are not considered by this check.",
            "A dataclass field annotated `Callable[..., T]` is also an error: callers of a named field share one contract, so its arguments can be declared. A field that the same file calls with `*` or `**` unpacking, a field whose result is `object` or `Any`, an optional field, a registry of callables such as `Mapping[str, Callable[..., T]]`, and classes that are not dataclasses are not considered by this check.",
            "Only undecorated module-level functions with proven standard Callable[..., OwnedClass] or functools.partial[OwnedClass] parameters directly called with at least one named keyword are considered. Imported classes require scanned first-party declarations; direct partial construction and calls remain native type-checker ownership. A constructor parameter stored once on a private self field is also considered, as a warning, when every use of that field in the file is a direct fixed-keyword call from a method of the same class.",
            "Tests, test support, generated code, unresolved/string/generic annotations, positional-only calls, unpacking, forwarding, nested captures, rebinding and ambiguous imports are excluded. Import capture checks are conservative across the file, so an unrelated local pattern, exception or walrus binding can prevent a warning.",
            "A fixed call demonstrates signature erasure, not a current runtime defect. Genuine dynamic APIs can use a reasoned suppression. No autofix: the correct contract depends on whether classes or function factories are intended.",
        ),
        examples={
            "erased-default-function": RuleExample(
                title="The default function's signature is known but its parameter accepts any call",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/deploy.py": "from collections.abc import Callable\ndef command(tool: str, *args: str, capture: bool = False) -> str:\n    return tool\ndef version(run: Callable[..., str] = command) -> str:\n    return run('git', 'version', capture=True)\n"
                },
                focus_path="app/deploy.py",
                expected_count=1,
                scenario="default-function",
                public=True,
            ),
            "protocol-default-function": RuleExample(
                title="A callable Protocol carries the default function's arguments",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/deploy.py": "from typing import Protocol\nclass Run(Protocol):\n    def __call__(self, tool: str, *args: str, capture: bool = False) -> str: ...\ndef command(tool: str, *args: str, capture: bool = False) -> str:\n    return tool\ndef version(run: Run = command) -> str:\n    return run('git', 'version', capture=True)\n"
                },
                focus_path="app/deploy.py",
                expected_count=0,
                scenario="default-function",
                public=True,
            ),
            "erased-dataclass-field": RuleExample(
                title="A dataclass holds a function whose arguments nobody checks",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/startup.py": "from collections.abc import Callable\nfrom dataclasses import dataclass\n@dataclass(frozen=True)\nclass Startup:\n    dial: Callable[..., str]\ndef start(startup: Startup) -> str:\n    return startup.dial(number='1', timeout=5)\n"
                },
                focus_path="app/startup.py",
                expected_count=1,
                scenario="dataclass-field",
                public=True,
            ),
            "protocol-dataclass-field": RuleExample(
                title="A callable Protocol states the field's arguments",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/startup.py": "from dataclasses import dataclass\nfrom typing import Protocol\nclass Dial(Protocol):\n    def __call__(self, *, number: str, timeout: int) -> str: ...\n@dataclass(frozen=True)\nclass Startup:\n    dial: Dial\ndef start(startup: Startup) -> str:\n    return startup.dial(number='1', timeout=5)\n"
                },
                focus_path="app/startup.py",
                expected_count=0,
                scenario="dataclass-field",
                public=True,
            ),
            "erased-factory": RuleExample(
                title="Keyword arguments escape checking",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "from collections.abc import Callable\nclass Result: pass\ndef _build(factory: Callable[..., Result]):\n    return factory(size=4)\n_build(Result)\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "erased-partial-factory": RuleExample(
                title="An injected partial retains its result type but loses argument checking",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "from functools import partial\nclass Result: pass\ndef _build(factory: partial[Result]):\n    return factory(size=4)\n_build(Result)\n"
                },
                focus_path="app/service.py",
                expected_count=1,
                scenario="partial-erasure",
                public=True,
            ),
            "direct-partial-factory": RuleExample(
                title="Direct partial construction keeps native argument checking",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": "from functools import partial\nclass Result:\n    def __init__(self, *, size: int):\n        self.size = size\ndef build():\n    factory = partial(Result)\n    return factory(size=4)\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                scenario="partial-erasure",
                public=True,
            ),
            "exact-factory": RuleExample(
                title="Factory declares its keyword contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/service.py": "from typing import Protocol\nclass Result: pass\nclass Factory(Protocol):\n    def __call__(self, *, size: int) -> Result: ...\ndef build(factory: Factory):\n    return factory(size=4)\n"
                },
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated or is_test_path(context.path) or is_test_support_path(context.path):
            return []
        if any(alias.name == "*" for node in context.nodes(ast.ImportFrom) for alias in node.names):
            return []
        findings = [*self._default_findings(context), *self._field_findings(context)]
        reported = {(finding.line, finding.col) for finding in findings}
        findings.extend(
            finding for finding in self._factory_findings(tree, context) if (finding.line, finding.col) not in reported
        )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))

    def _factory_findings(self, tree: ast.Module, context: PythonFileContext) -> list[Diagnostic]:
        findings: list[Diagnostic] = []
        for node in tree.body:
            match node:
                case (
                    ast.FunctionDef(decorator_list=[], type_params=[])
                    | ast.AsyncFunctionDef(decorator_list=[], type_params=[])
                ):
                    findings.extend(self._function_findings(node, context))
                case ast.ClassDef(decorator_list=[], type_params=[]):
                    constructors = [
                        method
                        for method in node.body
                        if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) and method.name == "__init__"
                    ]
                    match constructors:
                        case [ast.FunctionDef(decorator_list=[]) as function]:
                            findings.extend(self._function_findings(function, context, node))
                        case _:
                            pass
                case _:
                    pass
        return findings

    def _default_findings(self, context: PythonFileContext) -> list[Diagnostic]:
        return [
            Diagnostic(
                path=context.path,
                line=default.argument.lineno,
                col=default.argument.col_offset + 1,
                code=self.code,
                message=(
                    f"`{default.argument.arg}` defaults to `{ast.unparse(default.value)}`, whose signature is known, but its "
                    "`Callable[..., T]` annotation accepts any arguments; declare a callable Protocol with the "
                    "arguments this code passes."
                ),
                severity=Severity.ERROR,
            )
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            for default in _defaults(function)
            if isinstance(annotation := default.argument.annotation, ast.Subscript)
            and context.module_imports.resolved_qualified_name(annotation.value) in _CALLABLES
            and _erased_result(annotation, context) is not None
            and _known_function(default.value, context)
            and not _shadowed(function, default.value, context)
        ]

    def _field_findings(self, context: PythonFileContext) -> list[Diagnostic]:
        return [
            Diagnostic(
                path=context.path,
                line=field.lineno,
                col=field.col_offset + 1,
                code=self.code,
                message=(
                    f"Field `{field.target.id}` of dataclass `{owner.name}` accepts any arguments; declare a callable "
                    "Protocol with the arguments its callers pass."
                ),
                severity=Severity.ERROR,
            )
            for owner in context.nodes(ast.ClassDef)
            if _is_dataclass(owner, context)
            for field in owner.body
            if isinstance(field, ast.AnnAssign)
            and isinstance(field.target, ast.Name)
            and isinstance(field.annotation, ast.Subscript)
            and context.module_imports.resolved_qualified_name(field.annotation.value) in _CALLABLES
            and (result := _erased_result(field.annotation, context)) is not None
            and terminal_name(result) not in _OPAQUE_RESULTS
            and not _forwarded(field.target.id, context)
        ]

    def _function_findings(
        self,
        function: ast.FunctionDef | ast.AsyncFunctionDef,
        context: PythonFileContext,
        owner: ast.ClassDef | None = None,
    ) -> list[Diagnostic]:
        parameters = (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
        arguments = parameters if owner is None else parameters[1:]
        findings: list[Diagnostic] = []
        for argument in arguments:
            result = _factory_result(argument.annotation, context)
            if result is None:
                continue
            if owner is None:
                fixed_calls = _fixed_calls(function, argument.arg, context)
            else:
                fixed_calls = _retained_calls(function, owner, parameters[0].arg, argument.arg, context)
            if not fixed_calls or not _owned_result(result, function, context):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=argument.lineno,
                    col=argument.col_offset + 1,
                    code=self.code,
                    message=(
                        f"`{argument.arg}` is called with fixed keywords but its factory annotation erases its "
                        "argument contract; remove unnecessary factory indirection or reuse a precise callable "
                        "contract that preserves the accepted keywords."
                    ),
                    severity=Severity.ERROR if owner is None and _closed_owner(function, context) else Severity.WARNING,
                )
            )
        return findings


def _is_dataclass(owner: ast.ClassDef, context: PythonFileContext) -> bool:
    decorators = (item.func if isinstance(item, ast.Call) else item for item in owner.decorator_list)
    return any(context.module_imports.resolved_qualified_name(item) in _DATACLASSES for item in decorators)


def _forwarded(field: str, context: PythonFileContext) -> bool:
    return any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr == field
        and (
            any(isinstance(argument, ast.Starred) for argument in call.args)
            or any(keyword.arg is None for keyword in call.keywords)
        )
        for call in context.nodes(ast.Call)
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class _Default:
    argument: ast.arg
    value: ast.expr


def _defaults(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[_Default]:
    positional = (*function.args.posonlyargs, *function.args.args)
    arguments = (*positional[len(positional) - len(function.args.defaults) :], *function.args.kwonlyargs)
    for argument, value in zip(arguments, (*function.args.defaults, *function.args.kw_defaults), strict=True):
        if value is not None:
            yield _Default(argument=argument, value=value)


def _known_function(default: ast.expr, context: PythonFileContext) -> bool:
    tree, project = context.tree, context.session.project
    if tree is None or not isinstance(default, (ast.Name, ast.Attribute)):
        return False
    root = _root(default)
    if root is None or _captured_import_root(root, context):
        return False
    if root not in context.module_imports.bindings:
        return isinstance(default, ast.Name) and _plain_function(tree, default.id)
    if project is None or (unit := project.unit_or_source(context.path, context.source, tree)) is None:
        return False
    symbol = project.resolve(unit, default)
    declaration = project.source_unit(symbol.module) if symbol is not None else None
    return (
        symbol is not None
        and declaration is not None
        and declaration.tree is not None
        and _plain_function(declaration.tree, symbol.name)
    )


def _shadowed(function: ast.FunctionDef | ast.AsyncFunctionDef, default: ast.expr, context: PythonFileContext) -> bool:
    root, owner = _root(default), None
    scope = context.parents.get(function)
    while scope is not None:
        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            owner = scope
        scope = context.parents.get(scope)
    return root is not None and owner is not None and any(_binds_name(node, root) for node in walk(owner))


def _plain_function(tree: ast.Module, name: str) -> bool:
    definitions = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    bindings = [
        node
        for node in tree.body
        if any(_binds_name(child, name) for child in ((node,) if isinstance(node, definitions) else walk(node)))
    ]
    match bindings:
        case [
            ast.FunctionDef(decorator_list=[], type_params=[], args=arguments)
            | ast.AsyncFunctionDef(decorator_list=[], type_params=[], args=arguments)
        ]:
            return arguments.vararg is None or arguments.kwarg is None
        case _:
            return False


def _factory_result(annotation: ast.expr | None, context: PythonFileContext) -> ast.Name | ast.Attribute | None:
    result = _erased_result(annotation, context)
    return result if isinstance(result, (ast.Name, ast.Attribute)) else None


def _erased_result(annotation: ast.expr | None, context: PythonFileContext) -> ast.expr | None:
    if not isinstance(annotation, ast.Subscript):
        return None
    carrier = context.module_imports.resolved_qualified_name(annotation.value)
    if carrier in _CALLABLES:
        if not isinstance(annotation.slice, ast.Tuple) or len(annotation.slice.elts) != _CALLABLE_ARITY:
            return None
        parameters, result = annotation.slice.elts
        if not isinstance(parameters, ast.Constant) or parameters.value is not Ellipsis:
            return None
    elif carrier == "functools.partial":
        result = annotation.slice
    else:
        return None
    root = _root(annotation.value)
    if (root is not None and _captured_import_root(root, context)) or any(
        isinstance(node.ctx, (ast.Store, ast.Del)) and _root(node) == root for node in context.nodes(ast.Attribute)
    ):
        return None
    return result


def _fixed_calls(function: ast.FunctionDef | ast.AsyncFunctionDef, name: str, context: PythonFileContext) -> bool:
    contents = [node for statement in function.body for node in walk(statement)]
    references = [node for node in contents if isinstance(node, ast.Name) and node.id == name]
    return (
        bool(references)
        and not any(_binds_name(node, name) for node in contents)
        and all(_direct_keyword_call(reference, function, context) for reference in references)
    )


def _direct_keyword_call(
    reference: ast.Name | ast.Attribute, function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> bool:
    call = context.parents.get(reference)
    if not isinstance(call, ast.Call) or call.func is not reference or not call.keywords:
        return False
    if any(keyword.arg is None for keyword in call.keywords) or any(isinstance(arg, ast.Starred) for arg in call.args):
        return False
    parent = context.parents.get(call)
    while parent is not None and parent is not function:
        if isinstance(
            parent,
            (
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.Lambda,
                ast.ClassDef,
                ast.ListComp,
                ast.SetComp,
                ast.DictComp,
                ast.GeneratorExp,
            ),
        ):
            return False
        parent = context.parents.get(parent)
    return parent is function


def _retained_calls(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    owner: ast.ClassDef,
    receiver: str,
    name: str,
    context: PythonFileContext,
) -> bool:
    target = _retained_field(function, receiver, name, context)
    if target is None:
        return False
    attributes = [node for node in context.nodes(ast.Attribute) if node.attr == target.attr]
    if [node for node in attributes if isinstance(node.ctx, ast.Store)] != [target]:
        return False
    calls = [node for node in attributes if node is not target]
    for attribute in calls:
        match attribute:
            case ast.Attribute(ctx=ast.Load(), value=ast.Name(id="self")):
                pass
            case _:
                return False
        method = context.parents.get(attribute)
        while method is not None and not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
            method = context.parents.get(method)
        if (
            not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
            or context.parents.get(method) is not owner
            or not _direct_keyword_call(attribute, method, context)
        ):
            return False
    return bool(calls)


def _retained_field(
    function: ast.FunctionDef | ast.AsyncFunctionDef, receiver: str, name: str, context: PythonFileContext
) -> ast.Attribute | None:
    contents = [node for statement in function.body for node in walk(statement)]
    references = [node for node in contents if isinstance(node, ast.Name) and node.id == name]
    if len(references) != 1 or any(_binds_name(node, name) for node in contents):
        return None
    reference = references[0]
    statement = context.parents.get(reference)
    match statement:
        case (
            ast.Assign(targets=[ast.Attribute(value=ast.Name(id=receiver_name), attr=field) as target], value=value)
            | ast.AnnAssign(target=ast.Attribute(value=ast.Name(id=receiver_name), attr=field) as target, value=value)
        ):
            if value is not reference or context.parents.get(statement) is not function:
                return None
        case _:
            return None
    if (
        receiver_name != receiver
        or not field.startswith("_")
        or field.startswith("__")
        or any(node.value == field for node in context.nodes(ast.Constant))
    ):
        return None
    return target


def _owned_result(
    result: ast.Name | ast.Attribute, function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> bool:
    tree = context.tree
    if tree is None:
        return False
    root = _root(result)
    if any(isinstance(node.ctx, (ast.Store, ast.Del)) and _root(node) == root for node in context.nodes(ast.Attribute)):
        return False
    local = next(
        (
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef) and isinstance(result, ast.Name) and node.name == result.id
        ),
        None,
    )
    if local is not None:
        return local.lineno < function.lineno and _stable_class(tree, local.name)
    if root not in context.module_imports.bindings or (root is not None and _captured_import_root(root, context)):
        return False
    project = context.session.project
    if project is None or (unit := project.unit_or_source(context.path, context.source, tree)) is None:
        return False
    summary = project.class_for(unit, result)
    if (
        summary is None
        or (declaration := project.source_unit(summary.symbol.module)) is None
        or declaration.tree is None
    ):
        return False
    return not (
        is_generated(declaration.path, declaration.source)
        or is_test_path(declaration.path)
        or is_test_support_path(declaration.path)
    ) and _stable_class(declaration.tree, summary.symbol.name)


def _stable_class(tree: ast.Module, name: str) -> bool:
    declarations = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == name]
    if len(declarations) != 1 or declarations[0].decorator_list:
        return False
    return not any(_binds_name(node, name) for node in walk(tree) if node is not declarations[0])


def _captured_import_root(name: str, context: PythonFileContext) -> bool:
    return (
        any(
            _binds_name(node, name)
            for node in context.nodes(ast.MatchAs, ast.MatchStar, ast.MatchMapping, ast.ExceptHandler)
        )
        or any(node.target.id == name for node in context.nodes(ast.NamedExpr))
        or _global_import_writer(name, context)
    )


def _global_import_writer(name: str, context: PythonFileContext) -> bool:
    for declaration in context.nodes(ast.Global):
        if name not in declaration.names:
            continue
        scope = context.parents.get(declaration)
        while scope is not None and not isinstance(scope, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = context.parents.get(scope)
        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
            _binds_name(node, name) for node in walk(scope)
        ):
            return True
    return False


def _binds_name(node: ast.AST, name: str) -> bool:
    match node:
        case (
            ast.Name(id=bound, ctx=(ast.Store() | ast.Del()))
            | ast.arg(arg=bound)
            | ast.FunctionDef(name=bound)
            | ast.AsyncFunctionDef(name=bound)
            | ast.ClassDef(name=bound)
            | ast.ExceptHandler(name=str() as bound)
            | ast.MatchAs(name=str() as bound)
            | ast.MatchStar(name=str() as bound)
            | ast.MatchMapping(rest=str() as bound)
        ):
            return bound == name
        case ast.alias(name=imported, asname=alias):
            return (alias or imported.split(".")[0]) == name
        case _:
            return False
