from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, final, override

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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import parameters_with_defaults
from sarj_python_lint.rules._closed_helpers import has_member_import, stable_class
from sarj_python_lint.rules._local_source import unshadowed_import_namespace
from sarj_python_lint.rules._suite_flow import following_statements, statement_dominates
from sarj_python_lint.rules._test_composition import call_arguments, direct_nodes


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._test_composition import Function


_PYDANTIC = frozenset({"pydantic", "pydantic.root_model", "pydantic.type_adapter", "pydantic.types"})
_TYPE_ADAPTERS = frozenset({"pydantic.TypeAdapter", "pydantic.type_adapter.TypeAdapter"})
_DUMP_METHODS = frozenset({"dump_json", "dump_python"})
_TYPING = frozenset({"typing", "typing_extensions"})
_DECODERS = frozenset({"json.load", "json.loads", "tomllib.load", "tomllib.loads"})
_CALLABLES = frozenset({"collections.abc.Callable", "typing.Callable", "typing_extensions.Callable"})
_MAPPING_MUTATORS = frozenset(
    {"clear", "pop", "popitem", "update", "setdefault", "__setitem__", "__delitem__", "__ior__"}
)
_MAPPINGS = frozenset(
    {
        "collections.abc.Mapping",
        "collections.abc.MutableMapping",
        "typing.Dict",
        "typing.Mapping",
        "typing.MutableMapping",
    }
)
_PARSER_MESSAGE = "Replace this open JSON parser with a named model declaring the consumed fields."
_ALIAS_MESSAGE = (
    "This alias declares an open JSON or TOML value by hand. Parse the fields this module reads with a named "
    "Pydantic model and declare Pydantic as a dependency when needed."
)


@final
class NoGenericJsonParser(Rule):
    id = "no-generic-json-parser"
    code = "SARJ552"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Parse consumed JSON fields with a bespoke declarative model instead of an open JSON parser.",
        rationale="An open JSON domain validates syntax and value kinds without declaring required fields or their relationships; consumers must then reconstruct the contract manually.",
        remediation=(
            "Declare the fields you read in a named Pydantic model and call `model_validate_json` or "
            "`model_validate`. Set `extra` on each `BaseModel` subclass, including nested models. "
            "Use `extra='ignore'` to discard unrelated fields in partial responses and `extra='forbid'` "
            "to reject unknown fields in closed inputs. Use `extra='allow'` only when you must retain "
            "or forward unknown fields. It includes them in `model_dump()` by default. "
            "For an exact relay, preserve the original bytes. `RootModel` does not support `extra`. "
            "Document an exact-code exception for genuinely schema-agnostic infrastructure."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports import-proven TypeAdapter construction and RootModel bases containing JsonValue, Json, Any or object, including module-local explicit type aliases. Inline RootModel validation is checked only for the optional open record described below; ordinary inline JSON plumbing remains unchanged. Tests remain in scope; generated files are excluded.",
            "Skips a TypeAdapter used directly for dump_json or dump_python, including a private module-level assignment when every visible use directly calls one of those methods. Possible indirect references and ambiguous bindings keep the warning. Any explicit assignment to or deletion of a TypeAdapter, dump_json or dump_python attribute in the file also keeps the warning, even on unrelated objects. This file-local check cannot infer dynamic modification or use, or imports of private names in other files.",
            "A private module-level InstanceOf guard for Mapping[object, object], MutableMapping[object, object] or list[object] can check an existing Python container. Every visible use must read model_validate(value).root from a required, unreassigned parameter or a literal-key member narrowed by an explicit mapping check. For the latter, the function must have no recognized decoder calls. This file-local check does not trace arguments through callers.",
            "A direct stable total=False TypedDict whose nonempty field set is entirely JsonValue, Any or object also leaves every value open. Required, mixed/domain-valued, inherited, decorated and configured records remain allowed, as do ordinary annotations and arbitrary-JSON model fields.",
            "Also reports stable module-local recursive unions used in an import-resolved JSON or TOML decoder's return contract. Direct calls, callable bindings, functools.partial and local loader wrappers with a proven decoder default are recognized. The alias must recurse through a string-keyed mapping. The rule follows explicit local result aliases through string-keyed mapping values and the return slot of an imported Callable. For an indirect function result, it recognizes a returned decoder call, a single local assignment or a module helper declaring the same recursive input and result alias. Imported aliases and unresolved decoder configurations abstain.",
            "Generic schema infrastructure may need a reasoned local suppression. No model or complete request schema is synthesized automatically.",
        ),
        examples={
            "generic-response-parser": RuleExample(
                title="An open JSON mapping leaves the caller to validate the response flag",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/api.py": """
from typing import ClassVar

from pydantic import ConfigDict, JsonValue, RootModel


class ActionResponse(RootModel[dict[str, JsonValue]]):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True, frozen=True)


def action_succeeded(raw: bytes) -> bool:
    ok = ActionResponse.model_validate_json(raw).root.get("ok")
    if isinstance(ok, bool):
        return ok
    msg = "Expected a boolean response flag"
    raise ValueError(msg)
"""
                },
                focus_path="app/api.py",
                expected_count=1,
                public=True,
            ),
            "partial-declarative-response": RuleExample(
                title="Validate the response flag and discard unrelated fields",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/api.py": """
from typing import ClassVar

from pydantic import BaseModel, ConfigDict


class ActionResponse(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True, frozen=True, extra="ignore")
    ok: bool


def action_succeeded(raw: bytes) -> bool:
    return ActionResponse.model_validate_json(raw).ok
"""
                },
                focus_path="app/api.py",
                expected_count=0,
                public=True,
            ),
            "recursive-decoder-alias": RuleExample(
                scenario="decoder-record",
                title="A decoder annotation declares arbitrary JSON without named fields",
                outcome=ExampleOutcome.MATCH,
                files={
                    "scripts/environment.py": """
import json
from collections.abc import Callable


type JsonValue = str | list[JsonValue] | dict[str, JsonValue] | None
decode: Callable[[str], JsonValue] = json.loads


def environment_name(source: str) -> str:
    raw = decode(source)
    if not isinstance(raw, dict) or not isinstance(name := raw.get("name"), str):
        raise ValueError("Selected environment requires a name")
    return name
"""
                },
                focus_path="scripts/environment.py",
                expected_count=1,
                public=True,
            ),
            "declarative-decoder-record": RuleExample(
                scenario="decoder-record",
                title="A named model validates the environment's fields",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "scripts/environment.py": """# /// script
# dependencies = ["pydantic>=2"]
# ///
from typing import ClassVar

from pydantic import BaseModel, ConfigDict


class Environment(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(strict=True, frozen=True, extra="ignore")
    name: str


def environment_name(source: str) -> str:
    return Environment.model_validate_json(source).name
"""
                },
                focus_path="scripts/environment.py",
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
        candidates: dict[ast.expr, str] = {}
        if any(name in context.symbol_source for name in ("TypeAdapter", "RootModel")):
            aliases = _type_aliases(context.tree, context)
            candidates.update(dict.fromkeys(_open_parser_nodes(context, context.imports, aliases), _PARSER_MESSAGE))
        candidates.update(dict.fromkeys(_recursive_decoder_aliases(context), _ALIAS_MESSAGE))
        return [
            Diagnostic(
                context.path,
                node.lineno,
                node.col_offset + 1,
                self.code,
                message,
                severity=Severity.WARNING,
            )
            for node, message in sorted(candidates.items(), key=lambda item: (item[0].lineno, item[0].col_offset))
            if not context.suppressions.is_suppressed(node.lineno, self.code)
        ]


@dataclass(frozen=True, slots=True)
class _DecoderContract:
    annotation: ast.expr
    kind: Literal["callable", "value", "unrelated"]


def _recursive_decoder_aliases(context: PythonFileContext) -> Iterator[ast.Name]:
    if not any(module in context.symbol_source for module in ("json", "tomllib")):
        return
    facts = AnnotationOrigins(context)
    if not context.annotation_semantics.aliases or facts.provenance.wildcard or facts.provenance.dynamic_namespace:
        return
    declarations: set[ast.Name] = set()
    for contract in _decoded_annotations(facts):
        annotation = contract.annotation
        if (parsed := context.annotation_semantics.parse(annotation)) is None:
            continue
        for node in walk_ast(parsed):
            if isinstance(node, ast.Name) and (binding := _recursive_declaration(node, annotation, facts)) is not None:
                declarations.add(binding)
        if contract.kind != "unrelated" and (indirect := _decoder_result_alias(contract, facts)) is not None:
            declarations.add(indirect)
    yield from declarations


def _recursive_declaration(node: ast.Name, at: ast.expr, facts: AnnotationOrigins) -> ast.Name | None:
    binding = facts.binding(node.id, at)
    return binding if isinstance(binding, ast.Name) and facts.recursive_json_alias(node, at) else None


def _decoder_result_alias(contract: _DecoderContract, facts: AnnotationOrigins) -> ast.Name | None:
    current = at = contract.annotation
    callable_binding = contract.kind == "callable"
    blocked = set(facts.provenance.external_bindings) | facts.provenance.mutated
    while (node := facts.context.annotation_semantics.parse(current)) is not None:
        match node:
            case ast.Name(id=name):
                if name in blocked or (value := facts.alias_value(node, at)) is None:
                    return None
                blocked.add(name)
                if not callable_binding and (binding := _recursive_declaration(node, at, facts)) is not None:
                    return binding
                current = at = value
            case ast.Subscript(value=origin, slice=inner) if facts.qualified(origin, at) in {
                "typing.Final",
                "typing_extensions.Final",
            }:
                current = inner
            case _:
                if (result := _result_member(node, at, facts, callable_binding=callable_binding)) is None:
                    return None
                current = result
                callable_binding = False
    return None


def _result_member(
    node: ast.expr, at: ast.expr, facts: AnnotationOrigins, *, callable_binding: bool
) -> ast.expr | None:
    match node:
        case ast.Subscript(value=origin, slice=ast.Tuple(elts=[key, result])):
            if callable_binding:
                return result if facts.qualified(origin, at) in _CALLABLES else None
            if facts.builtin(key, "str", at) and (
                facts.builtin(origin, "dict", at) or facts.qualified(origin, at) in _MAPPINGS
            ):
                return result
        case _:
            pass
    return None


def _decoded_annotations(facts: AnnotationOrigins) -> Iterator[_DecoderContract]:
    for node in facts.context.nodes(ast.AnnAssign):
        if node.value is not None and (contract := _decoder_binding(node.value, node.annotation, facts)) is not None:
            yield contract
    for function in facts.context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if (contract := _decoder_function(function, facts)) is not None:
            yield contract


def _decoder_function(function: Function, facts: AnnotationOrigins) -> _DecoderContract | None:
    if function.returns is None:
        return None
    contract = None
    for call in _decoder_calls(function, facts):
        if not call.keywords and _returned_decoder(call, function.returns, facts) and not _writes_mapping(function):
            return _DecoderContract(function.returns, "value")
        contract = _DecoderContract(function.returns, "unrelated")
    return contract


def _writes_mapping(function: Function) -> bool:
    return any(
        (isinstance(node, ast.Attribute) and node.attr in _MAPPING_MUTATORS)
        or (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store | ast.Del))
        for node in direct_nodes(function)
    )


def _decoder_calls(function: Function, facts: AnnotationOrigins) -> Iterator[ast.Call]:
    for node in direct_nodes(function):
        if isinstance(node, ast.Call) and (
            _decoder_symbol(node.func, facts) or _default_decoder(node, function, facts)
        ):
            yield node


def _returned_decoder(call: ast.Call, annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    parents = facts.context.parents
    match parents.get(call):
        case ast.Return():
            return True
        case ast.Call(func=ast.Name() as name, args=[arg], keywords=[]) as wrapper if arg is call:
            return isinstance(parents.get(wrapper), ast.Return) and _decoder_wrapper(name, annotation, facts)
        case (
            ast.Assign(targets=[ast.Name() as target], value=value)
            | ast.AnnAssign(target=ast.Name() as target, value=value)
        ) if value is call:
            return target.id not in facts.provenance.external_bindings and any(
                isinstance(parents.get(read), ast.Return)
                and facts.provenance.scope(read) is facts.provenance.scope(target)
                and facts.binding(read.id, read) is target
                for read in facts.provenance.reads.get(target.id, ())
            )
        case _:
            return False


def _decoder_wrapper(name: ast.Name, annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    helper = facts.binding(name.id, name)
    if (
        not isinstance(helper, ast.FunctionDef)
        or facts.context.parents.get(helper) is not facts.context.tree
        or helper.decorator_list
        or helper.returns is None
        or name.id in facts.provenance.external_bindings
    ):
        return False
    expected = facts.resolve_annotation(annotation)
    actual = facts.resolve_annotation(helper.returns)
    if expected is None or actual is None or expected.at is not actual.at:
        return False
    match [*helper.args.posonlyargs, *helper.args.args]:
        case [ast.arg(annotation=ast.expr() as parameter) as argument]:
            node = facts.context.annotation_semantics.parse(parameter)
            return (
                isinstance(node, ast.Name)
                and (binding := _recursive_declaration(node, parameter, facts)) is not None
                and binding is _decoder_result_alias(_DecoderContract(annotation, "value"), facts)
                and _returns_input_mapping(helper, argument, facts)
            )
        case _:
            return False


def _returns_input_mapping(helper: ast.FunctionDef, argument: ast.arg, facts: AnnotationOrigins) -> bool:
    if _writes_mapping(helper):
        return False
    match [node.value for node in direct_nodes(helper) if isinstance(node, ast.Return)]:
        case [ast.Name() as value]:
            return facts.binding(value.id, value) is argument
        case [
            ast.DictComp(
                key=key,
                value=ast.Name() as item,
                generators=[
                    ast.comprehension(
                        target=ast.Tuple(elts=[ast.Name() as original, ast.Name() as member]),
                        iter=ast.Call(
                            func=ast.Attribute(value=ast.Name() as source, attr="items"), args=[], keywords=[]
                        ),
                        ifs=[],
                    )
                ],
            )
        ]:
            return (
                facts.binding(item.id, item) is member
                and _copies_mapping_key(key, original, facts)
                and facts.binding(source.id, source) is argument
            )
        case _:
            return False


def _copies_mapping_key(key: ast.expr, original: ast.Name, facts: AnnotationOrigins) -> bool:
    match key:
        case ast.Call(func=func, args=[argument], keywords=[]) if facts.builtin(func, "str", func):
            key = argument
        case _:
            pass
    return isinstance(key, ast.Name) and facts.binding(key.id, key) is original


def _decoder_binding(value: ast.expr, annotation: ast.expr, facts: AnnotationOrigins) -> _DecoderContract | None:
    match value:
        case ast.Call(func=func, args=[decoder, *_]) if facts.qualified(func, value) == "functools.partial":
            if not _decoder_symbol(decoder, facts):
                return None
            return _DecoderContract(annotation, "unrelated" if value.keywords else "callable")
        case ast.Call(func=func):
            if not _decoder_symbol(func, facts):
                return None
            return _DecoderContract(annotation, "unrelated" if value.keywords else "value")
        case _:
            return _DecoderContract(annotation, "callable") if _decoder_symbol(value, facts) else None


def _decoder_symbol(node: ast.expr, facts: AnnotationOrigins) -> bool:
    return _known_decoder(facts.qualified(node, node), facts)


def _known_decoder(qualified: str | None, facts: AnnotationOrigins) -> bool:
    return (
        qualified is not None
        and qualified in _DECODERS
        and unshadowed_import_namespace(
            facts.context.path, qualified.partition(".")[0], facts=facts.context.session.first_party
        )
    )


def _default_decoder(call: ast.Call, function: Function, facts: AnnotationOrigins) -> bool:
    match call.func:
        case ast.Attribute(value=ast.Name() as receiver, attr="load" | "loads" as method):
            binding = facts.binding(receiver.id, receiver)
        case _:
            return False
    positional = [*function.args.posonlyargs, *function.args.args]
    positional_defaults = zip(
        positional[len(positional) - len(function.args.defaults) :], function.args.defaults, strict=True
    )
    keyword_defaults = zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True)
    for parameter, default in (*positional_defaults, *keyword_defaults):
        if parameter is binding and default is not None:
            reference = ast.Attribute(value=default, attr=method, ctx=ast.Load())
            return _known_decoder(facts.qualified(reference, default), facts)
    return False


def open_root_model(owner: ast.ClassDef, context: PythonFileContext) -> bool:
    tree = context.tree
    return tree is not None and bool(
        _open_root_bases(
            owner,
            context.imports,
            _type_aliases(tree, context),
            context=context,
            records=_optional_records(tree, context.imports),
        )
    )


def _type_aliases(tree: ast.Module, context: PythonFileContext) -> dict[str, ast.expr]:
    aliases: dict[str, ast.expr] = {}
    for statement in tree.body:
        match statement:
            case ast.TypeAlias(name=ast.Name(id=alias_name), value=value):
                aliases[alias_name] = value
            case ast.AnnAssign(target=ast.Name(id=alias_name), annotation=annotation, value=ast.expr() as value) if (
                context.imports.resolves(annotation, sources=_TYPING, symbol="TypeAlias")
            ):
                aliases[alias_name] = value
            case _:
                pass
    return aliases


def _optional_records(tree: ast.Module, imports: ImportIndex) -> dict[str, ast.ClassDef]:
    return {
        statement.name: statement
        for statement in tree.body
        if isinstance(statement, ast.ClassDef) and _optional_record_declaration(statement, imports)
    }


def _open_parser_nodes(
    context: PythonFileContext, imports: ImportIndex, aliases: Mapping[str, ast.expr]
) -> list[ast.expr]:
    tree = context.tree
    if tree is None:
        return []
    candidates: list[ast.expr] = []
    records = _optional_records(tree, imports)
    for call in context.nodes(ast.Call):
        schema = _parser_schema(call, context, imports, records)
        if (
            schema is not None
            and _open_schema(schema, imports, aliases, context=context, records=records)
            and not _serialization_only(call, context)
        ):
            candidates.append(call)
    for owner in context.nodes(ast.ClassDef):
        bases = _open_root_bases(owner, imports, aliases, context=context, records=records)
        if bases and not _python_instance_guard(owner, bases[0], context):
            candidates.extend(bases)
    return sorted(candidates, key=lambda node: (node.lineno, node.col_offset))


def _python_instance_guard(owner: ast.ClassDef, base: ast.Subscript, context: PythonFileContext) -> bool:
    if (facts := _instance_guard_origins(owner, base, context)) is None:
        return False
    reads = facts.provenance.reads.get(owner.name, ())
    return bool(reads) and all(
        facts.binding(read.id, read) is owner and _reads_validated_root(read, facts) for read in reads
    )


def _instance_guard_origins(
    owner: ast.ClassDef, base: ast.Subscript, context: PythonFileContext
) -> AnnotationOrigins | None:
    if not owner.name.startswith("_") or "__" in owner.name or len(owner.bases) != 1 or owner.type_params:
        return None
    schema = base.slice
    if not isinstance(schema, ast.Subscript) or not isinstance(schema.slice, ast.Subscript):
        return None
    facts = AnnotationOrigins(context)
    if facts.qualified(base.value, base) not in {
        "pydantic.RootModel",
        "pydantic.root_model.RootModel",
    } or facts.qualified(schema.value, base) not in {
        "pydantic.InstanceOf",
        "pydantic.functional_validators.InstanceOf",
    }:
        return None
    if (
        _stable_guard(owner, facts)
        and _instance_container(schema.slice, facts)
        and _direct_references_only(owner.name, context)
    ):
        return facts
    return None


def _stable_guard(owner: ast.ClassDef, facts: AnnotationOrigins) -> bool:
    provenance = facts.provenance
    return (
        stable_class(facts.context, owner, provenance)
        and not provenance.wildcard
        and not provenance.dynamic_namespace
        and owner.name not in provenance.external_bindings
        and all(_guard_member(member, facts) for member in owner.body)
    )


def _direct_references_only(name: str, context: PythonFileContext) -> bool:
    return (
        not has_member_import(context.tree, name, node_index=context.node_index)
        and not any(node.attr == name for node in context.nodes(ast.Attribute))
        and not any(_possible_reference(node, name, context) for node in context.nodes(ast.Constant))
    )


def _possible_reference(node: ast.Constant, name: str, context: PythonFileContext) -> bool:
    if not isinstance(node.value, str) or id(node) in context.docstring_node_ids:
        return False
    parent = context.parents.get(node)
    return name in node.value or (
        "_" in node.value and isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.Add)
    )


def _instance_container(container: ast.Subscript, facts: AnnotationOrigins) -> bool:
    if facts.builtin(container.value, "list", container):
        return facts.builtin(container.slice, "object", container)
    if facts.qualified(container.value, container) not in {
        "collections.abc.Mapping",
        "collections.abc.MutableMapping",
        "typing.Mapping",
        "typing.MutableMapping",
    }:
        return False
    match container.slice:
        case ast.Tuple(elts=[key, value]):
            return facts.builtin(key, "object", container) and facts.builtin(value, "object", container)
        case _:
            return False


def _guard_member(member: ast.stmt, facts: AnnotationOrigins) -> bool:
    match member:
        case ast.Pass() | ast.Expr(value=ast.Constant()):
            return True
        case ast.Assign(targets=[ast.Name(id="model_config")], value=ast.Call(func=func, args=[], keywords=options)):
            return facts.qualified(func, func) in {"pydantic.ConfigDict", "pydantic.config.ConfigDict"} and all(
                option.arg is not None and isinstance(option.value, ast.Constant) for option in options
            )
        case _:
            return False


def _reads_validated_root(read: ast.Name, facts: AnnotationOrigins) -> bool:
    parents = facts.context.parents
    method = parents.get(read)
    if not isinstance(method, ast.Attribute) or method.attr != "model_validate":
        return False
    call = parents.get(method)
    if not isinstance(call, ast.Call) or call.func is not method:
        return False
    arguments = call_arguments(call, ("obj",))
    value = arguments.get("obj") if arguments else None
    root = parents.get(call)
    return (
        isinstance(value, ast.Name)
        and (_guard_parameter(value, facts) or _checked_mapping_member(value, facts))
        and isinstance(root, ast.Attribute)
        and root.attr == "root"
        and isinstance(root.ctx, ast.Load)
    )


def _guard_parameter(value: ast.Name, facts: AnnotationOrigins) -> bool:
    parameter = facts.binding(value.id, value)
    if not isinstance(parameter, ast.arg) or "__" in value.id or value.id in facts.provenance.external_bindings:
        return False
    function = facts.provenance.scope(parameter)
    return isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) and any(
        argument is parameter and default is None for argument, default in parameters_with_defaults(function.args)
    )


def _checked_mapping_member(value: ast.Name, facts: AnnotationOrigins) -> bool:
    provenance = facts.provenance
    scope = provenance.scope(value)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) or "__" in value.id:
        return False
    writes = provenance.bindings.get(scope, {}).get(value.id, ())
    if not writes or value.id in provenance.external_bindings or any(_decoder_calls(scope, facts)):
        return False
    first, *rest = (facts.context.parents.get(write) for write in writes)
    match first:
        case ast.Assign(
            targets=[ast.Name()], value=ast.Subscript(value=ast.Name() as source, slice=ast.Constant(value=str()))
        ):
            return (
                _parameter_source(source, scope, facts)
                and _narrowed_member(first, value, facts)
                and all(_guarded_reassignment(write, value.id, facts) for write in rest)
            )
        case _:
            return False


def _parameter_source(source: ast.Name, scope: Function, facts: AnnotationOrigins) -> bool:
    binding = facts.binding(source.id, source)
    if "__" in source.id or source.id in facts.provenance.external_bindings:
        return False
    parameter = source
    if isinstance(binding, ast.Name):
        match facts.context.parents.get(binding):
            case ast.Assign(targets=[ast.Name()], value=ast.Name() as original) as assignment if statement_dominates(
                assignment, source, facts.context.parents
            ):
                parameter = original
            case _:
                return False
    return (
        _guard_parameter(parameter, facts)
        and parameter.id in facts.provenance.bindings.get(scope, {})
        and not any(_possible_mapping_write(node, source, parameter) for node in walk_ast(scope))
    )


def _possible_mapping_write(node: ast.AST, source: ast.Name, parameter: ast.Name) -> bool:
    match node:
        case ast.Attribute(attr=method) if method in _MAPPING_MUTATORS:
            return True
        case ast.Subscript(ctx=ast.Store() | ast.Del()):
            return node.lineno <= source.lineno
        case ast.Attribute(value=ast.Name(id=name), attr=method):
            return node.lineno <= source.lineno and name in {source.id, parameter.id} and method != "get"
        case _:
            return False


def _narrowed_member(assignment: ast.Assign, value: ast.Name, facts: AnnotationOrigins) -> bool:
    parents = facts.context.parents
    match following_statements(assignment, parents[assignment]):
        case [
            ast.If(
                test=ast.UnaryOp(
                    op=ast.Not(), operand=ast.Call(func=check, args=[ast.Name(id=name), kind], keywords=[])
                ),
                body=[*_, ast.Return() | ast.Raise()],
                orelse=[],
            ) as guard,
            *_,
        ]:
            return (
                name == value.id
                and facts.builtin(check, "isinstance", check)
                and facts.qualified(kind, kind) in _MAPPINGS
                and statement_dominates(guard, value, parents)
            )
        case _:
            return False


def _guarded_reassignment(write: ast.AST | None, name: str, facts: AnnotationOrigins) -> bool:
    match write:
        case ast.Assign(
            targets=[ast.Name()],
            value=ast.Attribute(
                value=ast.Call(
                    func=ast.Attribute(value=ast.Name() as guard, attr="model_validate"),
                    args=[ast.Name(id=argument)],
                    keywords=[],
                ),
                attr="root",
            ),
        ) if argument == name:
            owner = facts.binding(guard.id, guard)
            return (
                isinstance(owner, ast.ClassDef)
                and guard.id not in facts.provenance.mutated
                and bool(owner.bases)
                and isinstance(owner.bases[0], ast.Subscript)
                and _instance_guard_origins(owner, owner.bases[0], facts.context) is not None
            )
        case _:
            return False


def _parser_schema(
    call: ast.Call, context: PythonFileContext, imports: ImportIndex, records: Mapping[str, ast.ClassDef]
) -> ast.expr | None:
    if not imports.resolves(call.func, sources=_PYDANTIC, symbol="TypeAdapter"):
        schema = _inline_root_schema(call, context)
        return (
            schema
            if (
                isinstance(schema, ast.Name)
                and schema.id in records
                and _open_optional_record(records[schema.id], schema, context)
            )
            else None
        )
    if call.args:
        return call.args[0]
    return next((keyword.value for keyword in call.keywords if keyword.arg == "type"), None)


def _serialization_only(call: ast.Call, context: PythonFileContext) -> bool:
    facts = AnnotationOrigins(context)
    provenance = facts.provenance
    if (
        provenance.wildcard
        or provenance.dynamic_namespace
        or facts.qualified(call.func, call) not in _TYPE_ADAPTERS
        or any(
            (node.attr == "TypeAdapter" or node.attr in _DUMP_METHODS) and isinstance(node.ctx, ast.Store | ast.Del)
            for node in context.nodes(ast.Attribute)
        )
    ):
        return False
    if _direct_dump(call, context):
        return True
    assignment = context.parents.get(call)
    match assignment:
        case (
            ast.Assign(targets=[ast.Name() as target], value=value)
            | ast.AnnAssign(target=ast.Name() as target, value=value)
        ) if value is call and context.parents.get(assignment) is context.tree:
            name = target.id
        case _:
            return False
    if not name.startswith("_") or "__" in name or name in provenance.external_bindings:
        return False
    reads = provenance.reads.get(name, ())
    return (
        bool(reads)
        and all(facts.binding(name, read) is target and _direct_dump(read, context) for read in reads)
        and _direct_references_only(name, context)
    )


def _direct_dump(receiver: ast.expr, context: PythonFileContext) -> bool:
    method = context.parents.get(receiver)
    if not isinstance(method, ast.Attribute) or method.attr not in _DUMP_METHODS:
        return False
    call = context.parents.get(method)
    return isinstance(call, ast.Call) and call.func is method


def _open_root_bases(
    owner: ast.ClassDef,
    imports: ImportIndex,
    aliases: Mapping[str, ast.expr],
    *,
    context: PythonFileContext,
    records: Mapping[str, ast.ClassDef],
) -> list[ast.Subscript]:
    return [
        base
        for base in owner.bases
        if isinstance(base, ast.Subscript)
        and imports.resolves(base.value, sources=_PYDANTIC, symbol="RootModel")
        and _open_schema(base.slice, imports, aliases, context=context, records=records)
    ]


def _open_schema(
    node: ast.expr,
    imports: ImportIndex,
    aliases: Mapping[str, ast.expr],
    seen: frozenset[str] = frozenset(),
    *,
    context: PythonFileContext,
    records: Mapping[str, ast.ClassDef],
) -> bool:
    facts = AnnotationOrigins(context)
    for item in walk_ast(node):
        if not isinstance(item, ast.expr):
            continue
        if facts.qualified(item, item) in {
            "pydantic.JsonValue",
            "pydantic.types.JsonValue",
            "pydantic.Json",
            "pydantic.types.Json",
            "typing.Any",
            "typing_extensions.Any",
            "builtins.object",
        }:
            return True
        if isinstance(item, ast.Name):
            record = records.get(item.id)
            if record is not None and _open_optional_record(record, item, context):
                return True
            if facts.builtin(item, "object", item):
                return True
            if (
                item.id in aliases
                and item.id not in seen
                and not facts.shadowed(item.id, item)
                and facts.alias_value(item, item) is aliases[item.id]
                and _open_schema(aliases[item.id], imports, aliases, seen | {item.id}, context=context, records=records)
            ):
                return True
    return False


def _inline_root_schema(call: ast.Call, context: PythonFileContext) -> ast.expr | None:
    target = call.func
    if isinstance(target, ast.Attribute) and target.attr in {
        "model_validate",
        "model_validate_json",
        "model_validate_strings",
    }:
        target = target.value
    if not isinstance(target, ast.Subscript):
        return None
    qualified = AnnotationOrigins(context).qualified(target.value, call)
    return target.slice if qualified in {"pydantic.RootModel", "pydantic.root_model.RootModel"} else None


def _optional_record_declaration(node: ast.ClassDef, imports: ImportIndex) -> bool:
    return (
        not node.decorator_list
        and not node.type_params
        and len(node.bases) == 1
        and imports.resolves(node.bases[0], sources=_TYPING, symbol="TypedDict")
        and len(node.keywords) == 1
        and node.keywords[0].arg == "total"
        and isinstance(node.keywords[0].value, ast.Constant)
        and node.keywords[0].value.value is False
    )


def _open_optional_record(node: ast.ClassDef, use: ast.Name, context: PythonFileContext) -> bool:
    facts = AnnotationOrigins(context)
    provenance = facts.provenance
    if (
        facts.shadowed(use.id, use)
        or provenance.wildcard
        or provenance.dynamic_namespace
        or use.id in provenance.mutated | provenance.external_bindings
        or provenance.binding(use.id, use) is not node
    ):
        return False
    fields: list[ast.expr] = []
    for statement in node.body:
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name) and statement.value is None:
            fields.append(statement.annotation)
        elif not (
            isinstance(statement, ast.Pass)
            or (
                isinstance(statement, ast.Expr)
                and isinstance(statement.value, ast.Constant)
                and isinstance(statement.value.value, str)
            )
        ):
            return False
    return bool(fields) and all(_arbitrary_value(field, facts) for field in fields)


def _arbitrary_value(node: ast.expr, facts: AnnotationOrigins) -> bool:
    resolved = facts.resolve_annotation(node)
    if resolved is None:
        return False
    value, at = resolved.expression, resolved.at
    return facts.builtin(value, "object", at) or facts.qualified(value, at) in {
        "pydantic.JsonValue",
        "pydantic.types.JsonValue",
        "typing.Any",
        "typing_extensions.Any",
    }
