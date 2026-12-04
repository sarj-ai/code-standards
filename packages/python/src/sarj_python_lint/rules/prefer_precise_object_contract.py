from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._local_source import LocalSourceFacts
from sarj_python_lint.rules._native_object_contracts import builtin_object, builtin_symbol
from sarj_python_lint.rules._opaque_contracts import REFINEMENT_TYPES, OpaqueContractFacts
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._test_composition import direct_nodes
from sarj_python_lint.rules.require_pydantic_for_mapping_shape import MappingShapeFacts


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_TYPING = frozenset({"typing", "typing_extensions"})
_MAX_TYPE_DEPTH = 32
_MAX_VALUE_DEPTH = 8
_SCALAR_TYPES = (str, bytes, bool, int, float, complex)
_SCALAR_TYPE_NAMES = frozenset({"str", "bytes", "bool", "int", "float", "complex"})
_PAIR = 2
_FRAMEWORK_METHODS = frozenset(
    {"__eq__", "__ne__", "__hash__", "__get_pydantic_core_schema__", "__get_pydantic_json_schema__", "model_post_init"}
)


@final
class PreferPreciseObjectContract(Rule):
    id = "prefer-precise-object-contract"
    code = "SARJ528"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use a precise type for declared application contracts instead of object.",
        rationale="When code builds a closed record or requires the type of a named field, an object annotation erases a contract the application already knows.",
        remediation="Declare the known type, a named record or a narrow Protocol. Keep object at opaque interfaces and raw validation boundaries.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Requires positive source evidence at function signatures or class fields. Recognizes fixed-key records, fixed-length tuple results, finite scalar results and named mapping reads that require a precise scalar. Direct pytest parameters can get their shape from literal records with a shared field.",
            "Return proof covers every reachable result and follows isolated assignments. Dynamic keys, opaque results and forwarding alone do not establish an application contract. Functions passed as callbacks, existing raw validation boundaries and framework contracts retain their unchecked signatures.",
            "Safe fixes narrow only a bare builtin object return annotation to builtin str for a closed private nested synchronous helper returning one exact string literal, with every call used directly as an if test and all containing return contracts explicit.",
        ),
        examples=(
            RuleExample(
                example_id="owned-record",
                title="The producer erases a known record shape",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app.py",
                        "def receipt() -> dict[str, object]:\n    return {'accepted': True, 'id': 'call'}\n",
                    ),
                ),
                focus_path=PurePosixPath("app.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="opaque-input",
                title="The parser checks an unknown input",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app.py",
                        "def parse(raw: object) -> str:\n    if not isinstance(raw, str):\n        raise TypeError\n    return raw\n",
                    ),
                ),
                focus_path=PurePosixPath("app.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="safe-autofix-subset",
                title="Existing source proof permits a narrow convergent fix",
                outcome=ExampleOutcome.MATCH,
                scenario="private-literal-truthiness",
                files=(
                    ExampleFile.python(
                        "app/contracts.py",
                        "def ready() -> bool:\n    def _value() -> object:\n        return 'ready'\n    if _value():\n        return True\n    return False\n",
                    ),
                ),
                fixed_files=(
                    ExampleFile.python(
                        "app/contracts.py",
                        "def ready() -> bool:\n    def _value() -> str:\n        return 'ready'\n    if _value():\n        return True\n    return False\n",
                    ),
                ),
                focus_path=PurePosixPath("app/contracts.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="safe-autofix-result",
                title="The proven private literal return already has its precise type",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="private-literal-truthiness",
                files=(
                    ExampleFile.python(
                        "app/contracts.py",
                        "def ready() -> bool:\n    def _value() -> str:\n        return 'ready'\n    if _value():\n        return True\n    return False\n",
                    ),
                ),
                focus_path=PurePosixPath("app/contracts.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or "object" not in context.symbol_source:
            return []
        facts = MappingShapeFacts(context)
        if facts.provenance.wildcard:
            return []
        opaque = OpaqueContractFacts(
            context, facts, local_source=LocalSourceFacts(source_inputs=context.session.source_inputs)
        )
        test_source = is_test_path(context.path)
        return [
            Diagnostic(
                context.path,
                annotation.lineno,
                annotation.col_offset + 1,
                self.code,
                "This contract has a known shape. Replace object with its precise type, a named record or a narrow Protocol.",
                severity=Severity.ERROR,
            )
            for owner, annotation in declared_object_contracts(context, facts)
            if _owned_shape(owner, annotation, opaque, test_source=test_source)
            and not has_explicit_opaque_boundary(owner, annotation, opaque, test_source=test_source)
        ]


def declared_object_contracts(
    context: PythonFileContext, facts: MappingShapeFacts
) -> Iterator[tuple[ast.AST, ast.expr]]:
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        for argument in (
            *function.args.posonlyargs,
            *function.args.args,
            *function.args.kwonlyargs,
            *((function.args.vararg,) if function.args.vararg else ()),
            *((function.args.kwarg,) if function.args.kwarg else ()),
        ):
            annotation = argument.annotation
            if annotation is not None and _has_object(annotation, context, facts, at=annotation):
                yield function, annotation
        result = function.returns
        if result is not None and _has_object(result, context, facts, at=result):
            yield function, result
    for field in context.nodes(ast.AnnAssign):
        if isinstance(context.parents.get(field), ast.ClassDef) and _has_object(
            field.annotation, context, facts, at=field.annotation
        ):
            yield field, field.annotation


def has_explicit_opaque_boundary(
    owner: ast.AST, annotation: ast.expr, opaque: OpaqueContractFacts, *, test_source: bool
) -> bool:
    context = opaque.context
    facts = opaque.facts
    if isinstance(owner, ast.AnnAssign):
        value = owner.value
        parsed = facts.context.annotation_semantics.parse(annotation)
        return (
            test_source
            and parsed is not None
            and builtin_object(parsed, facts, annotation)
            and isinstance(value, ast.Call)
            and not (value.args or value.keywords)
            and builtin_object(value.func, facts, value)
        )
    return isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef) and (
        _framework(owner, context)
        or facts.raw_boundary(annotation)
        or _refinement_boundary(owner, annotation, context, facts)
        or _module_getattr_result(owner, annotation, context)
        or opaque.owns(owner, annotation)
        or (test_source and opaque.test_input(owner, annotation))
    )


def _owned_shape(owner: ast.AST, annotation: ast.expr, opaque: OpaqueContractFacts, *, test_source: bool) -> bool:
    if isinstance(owner, ast.AnnAssign):
        return _literal_shape(owner.value) is True
    if not isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    if annotation is owner.returns:
        return _owned_return(owner, annotation, opaque)
    parameter = opaque.context.parents.get(annotation)
    return isinstance(parameter, ast.arg) and (
        _uses_named_scalar_field(owner, parameter, annotation, opaque)
        or (test_source and _literal_test_argument(owner, parameter, opaque.facts))
    )


def _owned_return(
    owner: ast.FunctionDef | ast.AsyncFunctionDef, annotation: ast.expr, opaque: OpaqueContractFacts
) -> bool:
    context = opaque.context
    for read in opaque.facts.provenance.binding_reads(owner.name, owner):
        call = context.parents.get(read)
        if not isinstance(call, ast.Call) or call.func is not read:
            return False
    nodes = list(direct_nodes(owner))
    if any(isinstance(node, ast.Yield | ast.YieldFrom) for node in nodes):
        return False
    tuple_arity = _unchecked_tuple_arity(annotation, opaque.facts)
    results = [
        _return_shape(node, owner, opaque.facts, tuple_arity=tuple_arity)
        for node in nodes
        if isinstance(node, ast.Return) and opaque.reachable(node, owner)
    ]
    return True in results and None not in results


def _unchecked_tuple_arity(annotation: ast.expr, facts: MappingShapeFacts) -> bool:
    resolved = facts.resolve_annotation(annotation)
    if resolved is None:
        return False
    match resolved.expression:
        case ast.Subscript(value=origin, slice=ast.Tuple(elts=[item, ast.Constant(value=marker)])):
            return (
                marker is Ellipsis
                and builtin_symbol(origin, "tuple", facts, resolved.at)
                and builtin_object(item, facts, resolved.at)
            )
        case _:
            return False


def _literal_shape(value: ast.expr | None, *, tuple_arity: bool = False, depth: int = 0) -> bool | None:
    if depth >= _MAX_VALUE_DEPTH:
        return None
    match value:
        case None | ast.Constant(value=None):
            return False
        case ast.Constant(value=constant) if isinstance(constant, _SCALAR_TYPES):
            return True
        case ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=ast.Constant(value=int() | float() | complex())):
            return True
        case ast.Dict() | ast.DictComp():
            return _fixed_record_shape(value)
        case ast.Tuple(elts=items) if tuple_arity and all(not isinstance(item, ast.Starred) for item in items):
            return bool(items)
        case ast.IfExp(body=left, orelse=right):
            first = _literal_shape(left, tuple_arity=tuple_arity, depth=depth + 1)
            second = _literal_shape(right, tuple_arity=tuple_arity, depth=depth + 1)
            return first or second if first is not None and second is not None else None
        case _:
            return None


def _fixed_record_shape(value: ast.Dict | ast.DictComp) -> bool | None:
    match value:
        case ast.Dict(keys=keys) if all(_string_key(key) for key in keys):
            return bool(keys)
        case ast.DictComp(
            key=ast.Name(id=name),
            generators=[
                ast.comprehension(
                    target=ast.Name(id=target),
                    iter=ast.Tuple(elts=keys) | ast.List(elts=keys),
                    ifs=[],
                    is_async=0,
                )
            ],
        ) if target == name and all(_string_key(key) for key in keys):
            return bool(keys)
        case _:
            return None


def _string_key(value: ast.expr | None) -> bool:
    return isinstance(value, ast.Constant) and isinstance(value.value, str)


def _return_shape(
    result: ast.Return,
    owner: ast.FunctionDef | ast.AsyncFunctionDef,
    facts: MappingShapeFacts,
    *,
    tuple_arity: bool,
) -> bool | None:
    value = result.value
    if not isinstance(value, ast.Name):
        return _literal_shape(value, tuple_arity=tuple_arity)
    binding = facts.provenance.runtime_binding(value.id, value)
    if (
        not isinstance(binding, ast.Name)
        or facts.context.dynamic_namespace
        or facts.provenance.binding_reads(value.id, binding) != [value]
    ):
        return None
    match facts.context.parents.get(binding):
        case (
            ast.Assign(targets=[target], value=assigned) | ast.AnnAssign(target=target, value=assigned)
        ) as statement if (
            target is binding
            and facts.context.parents.get(statement) is owner
            and (statement.lineno, statement.col_offset) < (result.lineno, result.col_offset)
        ):
            return _literal_shape(assigned, tuple_arity=tuple_arity)
        case _:
            return None


def _uses_named_scalar_field(
    owner: ast.FunctionDef | ast.AsyncFunctionDef,
    parameter: ast.arg,
    annotation: ast.expr,
    opaque: OpaqueContractFacts,
) -> bool:
    facts = opaque.facts
    if owner.returns is None or not facts.annotation(annotation, annotation, mapping=True):
        return False
    result = facts.resolve_annotation(owner.returns)
    if result is None:
        return False
    scalar = next(
        (name for name in _SCALAR_TYPE_NAMES if builtin_symbol(result.expression, name, facts, result.at)), None
    )
    return scalar is not None and any(
        facts.provenance.scope(read) is owner and _scalar_field_return(read, owner, scalar, opaque)
        for read in facts.provenance.binding_reads(parameter.arg, parameter)
    )


def _scalar_field_return(
    read: ast.Name, owner: ast.FunctionDef | ast.AsyncFunctionDef, scalar: str, opaque: OpaqueContractFacts
) -> bool:
    context = opaque.context
    facts = opaque.facts
    match context.parents.get(read):
        case ast.Subscript(value=receiver, slice=key, ctx=ast.Load()) as lookup if receiver is read and _string_key(
            key
        ):
            field = lookup
        case ast.Attribute(value=receiver, attr="get", ctx=ast.Load()) as method if receiver is read:
            call = context.parents.get(method)
            if (
                not isinstance(call, ast.Call)
                or call.func is not method
                or not call.args
                or not _string_key(call.args[0])
            ):
                return False
            field = call
        case _:
            return False
    result = context.parents.get(field)
    match result:
        case ast.Call(args=[target, argument], keywords=[]) if (
            argument is field
            and facts.qualified(result.func, result) in {"typing.cast", "typing_extensions.cast"}
            and builtin_symbol(target, scalar, facts, result)
        ):
            field = result
            result = context.parents.get(field)
        case _:
            pass
    return isinstance(result, ast.Return) and result.value is field and opaque.reachable(result, owner)


def _literal_test_argument(
    owner: ast.FunctionDef | ast.AsyncFunctionDef, parameter: ast.arg, facts: MappingShapeFacts
) -> bool:
    for decorator in owner.decorator_list:
        match decorator:
            case ast.Call(args=[ast.Constant(value=name), ast.List(elts=cases) | ast.Tuple(elts=cases)]) if (
                name == parameter.arg
                and facts.qualified(decorator.func, decorator) == "pytest.mark.parametrize"
                and all(keyword.arg == "ids" for keyword in decorator.keywords)
                and _has_shared_test_field(cases)
            ):
                return True
            case _:
                continue
    return False


def _has_shared_test_field(cases: list[ast.expr]) -> bool:
    keys = [_test_record_keys(case) for case in cases]
    if None in keys:
        return False
    nonempty = [record for record in keys if record]
    return bool(nonempty and nonempty[0].intersection(*nonempty[1:]))


def _test_record_keys(case: ast.expr) -> set[str] | None:
    if not isinstance(case, ast.Dict) or not all(
        isinstance(value, ast.Constant) and (value.value is None or isinstance(value.value, _SCALAR_TYPES))
        for value in case.values
    ):
        return None
    keys = {key.value for key in case.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)}
    return keys if len(keys) == len(case.keys) else None


def _has_object(
    annotation: ast.expr,
    context: PythonFileContext,
    facts: MappingShapeFacts,
    *,
    at: ast.expr,
    depth: int = 0,
    aliases: dict[str, int] | None = None,
) -> bool:
    if depth >= _MAX_TYPE_DEPTH:
        return False
    node = context.annotation_semantics.parse(annotation)
    if node is None or (isinstance(node, ast.Name) and facts.shadowed(node.id, at)):
        return False
    if aliases is None:
        aliases = {}
    if isinstance(node, ast.Name) and node.id in context.annotation_semantics.aliases:
        value = facts.alias_value(node, at)
        if value is None or depth >= aliases.get(node.id, _MAX_TYPE_DEPTH):
            return False
        aliases[node.id] = depth
        return _has_object(value, context, facts, at=value, depth=depth + 1, aliases=aliases)
    members = _type_arguments(node, facts, at)
    if members is None:
        return _opaque(node, facts, at)
    return any(_has_object(member, context, facts, at=at, depth=depth + 1, aliases=aliases) for member in members)


def _type_arguments(node: ast.expr, facts: MappingShapeFacts, at: ast.expr) -> list[ast.expr] | None:
    match node:
        case ast.Subscript():
            wrapper = facts.qualified(node.value, at)
            if wrapper in {"typing.Literal", "typing_extensions.Literal"}:
                return []
            members = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if wrapper in {"typing.Annotated", "typing_extensions.Annotated"}:
                return members[:1]
            if len(members) == 1 and (
                builtin_symbol(node.value, "type", facts, at)
                or (isinstance(node.value, ast.Name) and wrapper == "builtins.type")
                or wrapper in {"typing.Type", "typing_extensions.Type"}
            ):
                argument = facts.resolve_annotation(members[0], at=at)
                if argument is not None and _opaque(argument.expression, facts, argument.at):
                    return []
            return members
        case ast.BinOp(op=ast.BitOr()):
            return [node.left, node.right]
        case ast.List() | ast.Tuple():
            return node.elts
        case _:
            return None


def _opaque(node: ast.expr, facts: MappingShapeFacts, at: ast.AST) -> bool:
    return builtin_object(node, facts, at)


def _framework(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    owner = context.parents.get(function)
    return isinstance(owner, ast.ClassDef) and (
        function.name in _FRAMEWORK_METHODS
        or (
            bool(owner.bases)
            and any(
                context.imports.resolves(node, sources=_TYPING, symbol="override") for node in function.decorator_list
            )
        )
    )


def _refinement_boundary(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    annotation: ast.expr,
    context: PythonFileContext,
    facts: MappingShapeFacts,
) -> bool:
    guard = context.annotation_semantics.parse(function.returns)
    if not isinstance(guard, ast.Subscript) or (
        function.returns is None or facts.qualified(guard.value, function.returns) not in REFINEMENT_TYPES
    ):
        return False
    if annotation is function.returns:
        return True
    positional = (*function.args.posonlyargs, *function.args.args)
    bound = isinstance(context.parents.get(function), ast.ClassDef) and not any(
        facts.builtin(decorator, "staticmethod", decorator) for decorator in function.decorator_list
    )
    index = int(bound)
    if len(positional) <= index:
        return False
    parameter = positional[index]
    if annotation is parameter.annotation:
        parsed = context.annotation_semantics.parse(annotation)
        return parsed is not None and _opaque(parsed, facts, annotation)
    return False


def _module_getattr_result(
    function: ast.FunctionDef | ast.AsyncFunctionDef, annotation: ast.expr, context: PythonFileContext
) -> bool:
    return (
        annotation is function.returns
        and context.parents.get(function) is context.tree
        and isinstance(function, ast.FunctionDef)
        and function.name == "__getattr__"
        and len((*function.args.posonlyargs, *function.args.args)) == 1
        and not function.args.kwonlyargs
        and function.args.vararg is None
        and function.args.kwarg is None
        and not function.decorator_list
    )
