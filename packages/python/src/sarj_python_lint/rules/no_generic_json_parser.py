from __future__ import annotations

import ast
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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import parameters_with_defaults
from sarj_python_lint.rules._closed_helpers import has_member_import, stable_class
from sarj_python_lint.rules._local_source import unshadowed_import_namespace
from sarj_python_lint.rules._test_composition import call_arguments, direct_nodes


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._test_composition import Function


_PYDANTIC = frozenset({"pydantic", "pydantic.root_model", "pydantic.type_adapter", "pydantic.types"})
_TYPING = frozenset({"typing", "typing_extensions"})
_DECODERS = frozenset({"json.load", "json.loads", "tomllib.load", "tomllib.loads"})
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
        remediation="Declare only the fields the consumer needs in a named Pydantic model and use model_validate_json or model_validate. Allow unrelated fields when the wire contract permits them. Document an exact-code exception for genuinely schema-agnostic infrastructure.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports import-proven TypeAdapter construction and RootModel bases containing JsonValue, Json, Any or object, including module-local explicit type aliases. Inline RootModel validation is checked only for the optional open record described below; ordinary inline JSON plumbing remains unchanged. Tests remain in scope; generated files are excluded.",
            "A private module-level InstanceOf guard for Mapping[object, object], MutableMapping[object, object] or list[object] can check an existing Python container. It is skipped only when every visible use reads model_validate(value).root directly from a required, unreassigned function parameter. This file-local check does not trace arguments through callers.",
            "A direct stable total=False TypedDict whose nonempty field set is entirely JsonValue, Any or object also leaves every value open. Required, mixed/domain-valued, inherited, decorated and configured records remain allowed, as do ordinary annotations and arbitrary-JSON model fields.",
            "Also reports stable module-local recursive unions used in an import-resolved JSON or TOML decoder's return contract. Direct calls, callable bindings, functools.partial and local loader wrappers with a proven decoder default are recognized. The alias must recurse through a string-keyed mapping. Generic aliases used independently of decoding, imported aliases and unresolved decoder configurations abstain.",
            "Generic schema infrastructure may need a reasoned local suppression. No model or complete request schema is synthesized automatically.",
        ),
        examples={
            "generic-response-parser": RuleExample(
                title="An open JSON mapping does not declare the response fields",
                outcome=ExampleOutcome.MATCH,
                files={
                    "tests/test_api.py": "from pydantic import JsonValue, RootModel\nclass Response(RootModel[dict[str, JsonValue]]):\n    pass\n"
                },
                focus_path="tests/test_api.py",
                expected_count=1,
                public=True,
            ),
            "partial-declarative-response": RuleExample(
                title="Declare just the field this consumer needs",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/test_api.py": "from pydantic import BaseModel\nclass Response(BaseModel):\n    version: int\n"
                },
                focus_path="tests/test_api.py",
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
from pydantic import BaseModel


class Environment(BaseModel):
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


def _recursive_decoder_aliases(context: PythonFileContext) -> Iterator[ast.Name]:
    if not any(module in context.symbol_source for module in ("json", "tomllib")):
        return
    facts = AnnotationOrigins(context)
    if not context.annotation_semantics.aliases or facts.provenance.wildcard or facts.provenance.dynamic_namespace:
        return
    declarations: set[ast.Name] = set()
    for annotation in _decoded_annotations(facts):
        if (parsed := context.annotation_semantics.parse(annotation)) is None:
            continue
        for node in walk_ast(parsed):
            if (
                isinstance(node, ast.Name)
                and isinstance(binding := facts.binding(node.id, annotation), ast.Name)
                and facts.recursive_json_alias(node, annotation)
            ):
                declarations.add(binding)
    yield from declarations


def _decoded_annotations(facts: AnnotationOrigins) -> Iterator[ast.expr]:
    for node in facts.context.nodes(ast.AnnAssign):
        if node.value is not None and _decoder_binding(node.value, facts):
            yield node.annotation
    for function in facts.context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if function.returns is not None and any(
            isinstance(node, ast.Call)
            and (_decoder_symbol(node.func, facts) or _default_decoder(node, function, facts))
            for node in direct_nodes(function)
        ):
            yield function.returns


def _decoder_binding(value: ast.expr, facts: AnnotationOrigins) -> bool:
    match value:
        case ast.Call(func=func, args=[decoder, *_]) if facts.qualified(func, value) == "functools.partial":
            return _decoder_symbol(decoder, facts)
        case ast.Call(func=func):
            return _decoder_symbol(func, facts)
        case _:
            return _decoder_symbol(value, facts)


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
        if schema is not None and _open_schema(schema, imports, aliases, context=context, records=records):
            candidates.append(call)
    for owner in context.nodes(ast.ClassDef):
        bases = _open_root_bases(owner, imports, aliases, context=context, records=records)
        if bases and not _python_instance_guard(owner, bases[0], context):
            candidates.extend(bases)
    return sorted(candidates, key=lambda node: (node.lineno, node.col_offset))


def _python_instance_guard(owner: ast.ClassDef, base: ast.Subscript, context: PythonFileContext) -> bool:
    if not owner.name.startswith("_") or "__" in owner.name or len(owner.bases) != 1 or owner.type_params:
        return False
    schema = base.slice
    if not isinstance(schema, ast.Subscript) or not isinstance(schema.slice, ast.Subscript):
        return False
    facts = AnnotationOrigins(context)
    if facts.qualified(base.value, base) not in {
        "pydantic.RootModel",
        "pydantic.root_model.RootModel",
    } or facts.qualified(schema.value, base) not in {
        "pydantic.InstanceOf",
        "pydantic.functional_validators.InstanceOf",
    }:
        return False
    provenance = facts.provenance
    reads = provenance.reads.get(owner.name, ())
    return (
        bool(reads)
        and stable_class(context, owner, provenance)
        and not provenance.wildcard
        and not provenance.dynamic_namespace
        and owner.name not in provenance.external_bindings
        and _instance_container(schema.slice, facts)
        and all(_guard_member(member, facts) for member in owner.body)
        and all(facts.binding(read.id, read) is owner and _reads_validated_root(read, facts) for read in reads)
        and not has_member_import(context.tree, owner.name, node_index=context.node_index)
        and not any(node.attr == owner.name for node in context.nodes(ast.Attribute))
        and not any(_possible_guard_reference(node, owner.name, context) for node in context.nodes(ast.Constant))
    )


def _possible_guard_reference(node: ast.Constant, name: str, context: PythonFileContext) -> bool:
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
        and _guard_parameter(value, facts)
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
