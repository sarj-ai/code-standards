from __future__ import annotations

import ast
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    DiagnosticSubject,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._fixed_record import builds_fixed_record
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._test_composition import direct_nodes


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_MAPPING_TYPES = frozenset(
    {
        "builtins.dict",
        "typing.Dict",
        "typing.Mapping",
        "typing.MutableMapping",
        "collections.abc.Mapping",
        "collections.abc.MutableMapping",
    }
)
_PRIMITIVES = frozenset({"str", "int", "float", "bool", "bytes"})
_MAPPING_ARITY = 2
_MAX_WRAPPER_DEPTH = 8
_FIELD_READS = frozenset({"get", "pop", "setdefault"})


@final
class PreferNominalMappingKeys(Rule):
    id = "prefer-nominal-mapping-keys"
    code = "SARJ568"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Declare record shapes or nominal keys at primitive-keyed mapping boundaries.",
        rationale="A primitive mapping erases both fixed record keys and the domain identity of dynamic keys.",
        remediation="Use a TypedDict or validated model for a fixed record; for a dynamic domain mapping use a nominal NewType identifier or enum key. Preserve intentionally open transport and algorithm contracts with a reasoned local exception.",
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reviews public mapping boundaries when construction proves fixed fields or parameter accesses use an established nominal key type. Literal accesses alone do not establish a closed domain.",
            "Fixed-record returns must use a concrete dictionary annotation. Explicit mapping aliases and abstract mapping returns preserve an open interface.",
            "Private helpers, local variables, ClassVar/Final metadata, Any/object/JsonValue-valued mappings, nominal or enum keys, tests and generated files are excluded.",
            "Standard import aliases, Optional/Annotated wrappers, local mapping aliases and quoted annotations are recognized. Imported aliases and opaque value types are not expanded.",
            "No automatic TypedDict, NewType or enum construction is safe without knowing allowed keys, persistence and serialization contracts.",
        ),
        examples=(
            RuleExample(
                example_id="undeclared-domain",
                title="The contract is implicit",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "app/service.py",
                        "def timings(setup: float, run: float) -> dict[str, float]:\n"
                        "    return {'setup': setup, 'run': run}\n",
                    ),
                ),
                focus_path=PurePosixPath("app/service.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="declared-domain",
                title="The contract is explicit",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "app/service.py",
                        "from typing import TypedDict\nclass Timings(TypedDict):\n    total: float\nclass Report:\n    timings: Timings\n",
                    ),
                ),
                focus_path=PurePosixPath("app/service.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        facts = AnnotationOrigins(context)
        findings: list[Diagnostic] = []
        for anchor, annotation in _boundaries(context):
            if context.suppressions.is_suppressed(anchor.lineno, self.code):
                continue
            returned = _return_annotation(anchor, context)
            if not _primitive_boundary(annotation, facts, concrete=returned) or not _has_key_evidence(anchor, facts):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    anchor.lineno,
                    anchor.col_offset + 1,
                    self.code,
                    "This primitive-keyed mapping hides a record shape or key domain; use a TypedDict for fixed fields "
                    "or nominal identifier/enum keys for a dynamic domain mapping.",
                    severity=Severity.WARNING,
                    subject=DiagnosticSubject.RETURN if returned else None,
                )
            )
        return findings


def _boundaries(context: PythonFileContext) -> Iterator[tuple[ast.arg | ast.expr | ast.stmt, ast.expr]]:
    yield from _declaration_boundaries(context)
    yield from _callable_boundaries(context)


def _declaration_boundaries(context: PythonFileContext) -> Iterator[tuple[ast.stmt, ast.expr]]:
    for node in context.nodes(ast.AnnAssign):
        parent = context.parents.get(node)
        if isinstance(parent, ast.ClassDef) and not parent.name.startswith("_"):
            yield node, node.annotation


def _callable_boundaries(context: PythonFileContext) -> Iterator[tuple[ast.arg | ast.expr, ast.expr]]:
    for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        parent = context.parents.get(node)
        if isinstance(parent, ast.ClassDef) and parent.name.startswith("_"):
            continue
        if node.name.startswith("_") or not isinstance(context.parents.get(node), ast.Module | ast.ClassDef):
            continue
        for argument in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
            if argument.annotation is not None:
                yield argument, argument.annotation
        if node.returns is not None:
            yield node.returns, node.returns


def _primitive_boundary(annotation: ast.expr, facts: AnnotationOrigins, *, concrete: bool) -> bool:
    node, at = annotation, annotation
    for _ in range(_MAX_WRAPPER_DEPTH):
        resolved = facts.resolve_annotation(node, at=at)
        if resolved is None or (concrete and resolved.at is not at):
            return False
        node, at = resolved.expression, resolved.at
        match node:
            case (
                ast.BinOp(left=ast.Constant(value=None), op=ast.BitOr(), right=other)
                | ast.BinOp(left=other, op=ast.BitOr(), right=ast.Constant(value=None))
            ):
                node = other
            case ast.Subscript(value=wrapper, slice=items) if facts.qualified(wrapper, at) in {
                "typing.Annotated",
                "typing_extensions.Annotated",
                "typing.Optional",
                "typing_extensions.Optional",
            }:
                node = items.elts[0] if isinstance(items, ast.Tuple) and items.elts else items
            case _:
                return _primitive_mapping(node, at, facts, concrete=concrete)
    return False


def _has_key_evidence(anchor: ast.AST, facts: AnnotationOrigins) -> bool:
    parents = facts.context.parents
    parent = parents.get(anchor)
    if isinstance(anchor, ast.arg) and isinstance(parent, ast.arguments):
        owner = parents.get(parent)
        return isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef) and _parameter_keys(anchor, owner, facts)
    if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef) and parent.returns is anchor:
        return builds_fixed_record(parent, imports=facts.context.module_imports)
    if isinstance(anchor, ast.AnnAssign) and isinstance(anchor.value, ast.Dict) and anchor.value.keys:
        return all(isinstance(key, ast.Constant) for key in anchor.value.keys)
    return False


def _parameter_keys(
    parameter: ast.arg, owner: ast.FunctionDef | ast.AsyncFunctionDef, facts: AnnotationOrigins
) -> bool:
    keys: list[ast.expr] = []
    for node in direct_nodes(owner):
        if not isinstance(node, ast.Name) or node.id != parameter.arg or facts.binding(node.id, node) is not parameter:
            continue
        key = _access_key(node, facts.context)
        if key is None:
            return False
        keys.append(key)
    domains = {facts.context.domain_boundaries.expression_domain(key) for key in keys}
    return len(domains) == 1 and None not in domains


def _access_key(receiver: ast.Name, context: PythonFileContext) -> ast.expr | None:
    parent = context.parents.get(receiver)
    match parent:
        case ast.Subscript(value=value, slice=key) if value is receiver:
            return key
        case ast.Attribute(value=value, attr=method) if value is receiver and method in _FIELD_READS:
            call = context.parents.get(parent)
            if isinstance(call, ast.Call) and call.func is parent and call.args and not call.keywords:
                return call.args[0]
        case _:
            pass
    return None


def _return_annotation(node: ast.AST, context: PythonFileContext) -> bool:
    parent = context.parents.get(node)
    return isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef) and parent.returns is node


def _primitive_mapping(node: ast.AST, at: ast.expr, facts: AnnotationOrigins, *, concrete: bool) -> bool:
    if (
        not isinstance(node, ast.Subscript)
        or not isinstance(node.slice, ast.Tuple)
        or len(node.slice.elts) != _MAPPING_ARITY
    ):
        return False
    qualified = facts.qualified(node.value, at)
    mapping_types = {"typing.Dict"} if concrete else _MAPPING_TYPES
    if not (facts.builtin(node.value, "dict", at) or qualified in mapping_types):
        return False
    key, value = node.slice.elts
    return _primitive(key, at, facts) and any(
        isinstance(member, ast.expr) and _primitive(member, at, facts) for member in ast.walk(value)
    )


def _primitive(node: ast.expr, at: ast.expr, facts: AnnotationOrigins) -> bool:
    resolved = facts.resolve_annotation(node, at=at)
    return (
        resolved is not None
        and isinstance(resolved.expression, ast.Name)
        and resolved.expression.id in _PRIMITIVES
        and facts.builtin(resolved.expression, resolved.expression.id, resolved.at)
    )
