from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING


if TYPE_CHECKING:
    from sarj_python_lint.rules.require_pydantic_for_mapping_shape import MappingShapeFacts


_SCHEMA_KEYS = frozenset(
    {
        "type",
        "properties",
        "required",
        "items",
        "enum",
        "anyOf",
        "oneOf",
        "allOf",
        "not",
        "$defs",
        "definitions",
        "$ref",
        "$schema",
        "title",
        "description",
        "format",
        "pattern",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "additionalProperties",
        "const",
        "default",
        "nullable",
        "prefixItems",
        "patternProperties",
        "propertyNames",
        "minItems",
        "maxItems",
        "discriminator",
        "examples",
        "example",
        "content",
        "schema",
        "requestBody",
        "parameters",
        "responses",
        "paths",
        "components",
        "schemas",
    }
)
_MIN_KEYS = 2
_SCHEMA_STRUCTURE_KEYS = frozenset(
    {"$defs", "$ref", "$schema", "additionalProperties", "allOf", "anyOf", "oneOf", "patternProperties", "properties"}
)
_COLLECTION_CONSTRUCTORS = ("sorted", "tuple", "list", "set", "frozenset")


@dataclass(frozen=True, slots=True)
class MappingRead:
    receiver: ast.expr
    key: ast.expr

    @classmethod
    def of(cls, node: ast.expr) -> MappingRead | None:
        match node:
            case ast.Call(func=ast.Attribute(value=receiver, attr="get"), args=[key, *_], keywords=[]):
                return cls(receiver, key) if len(node.args) in {1, 2} and not isinstance(key, ast.Starred) else None
            case ast.Subscript(value=receiver, slice=key, ctx=ast.Load()):
                return cls(receiver, key)
            case _:
                return None


def iterated_keys(key: ast.expr, facts: MappingShapeFacts) -> tuple[str, ...]:
    if not isinstance(key, ast.Name) or key.id in facts.provenance.external_bindings | facts.provenance.mutated:
        return ()
    if not isinstance(binding := facts.binding(key.id, key), ast.Name):
        return ()
    target: ast.AST = binding
    parent = facts.context.parents.get(binding)
    index = None
    if isinstance(parent, ast.List | ast.Tuple):
        index = parent.elts.index(binding)
        target, parent = parent, facts.context.parents.get(parent)
    if not isinstance(parent, ast.For | ast.comprehension) or parent.target is not target:
        return ()
    if isinstance(parent, ast.For) and not facts.provenance.contains(parent, key):
        return ()
    elements = _literal_elements(parent.iter, index, facts)
    if elements is None:
        return ()
    forms = tuple(_literal_key(element) for element in elements)
    if None in forms:
        return ()
    unique = tuple(dict.fromkeys(value for value in forms if value is not None))
    return unique if len(unique) >= _MIN_KEYS else ()


def _literal_elements(iterable: ast.expr, index: int | None, facts: MappingShapeFacts) -> list[ast.expr] | None:
    match iterable:
        case ast.Call(func=ast.Attribute(value=mapping, attr="items"), args=[], keywords=[]) if index == 0:
            return _literal_dict_keys(mapping, facts)
        case _:
            pass
    if not isinstance(literal := _literal_collection(iterable, facts), ast.List | ast.Tuple | ast.Set):
        return None
    if index is None:
        return literal.elts
    if not all(isinstance(element, ast.List | ast.Tuple) and index < len(element.elts) for element in literal.elts):
        return None
    return [element.elts[index] for element in literal.elts if isinstance(element, ast.List | ast.Tuple)]


def _literal_dict_keys(mapping: ast.expr, facts: MappingShapeFacts) -> list[ast.expr] | None:
    if not isinstance(literal := _literal_collection(mapping, facts), ast.Dict) or None in literal.keys:
        return None
    return [key for key in literal.keys if key is not None]


def _literal_collection(node: ast.expr, facts: MappingShapeFacts) -> ast.expr | None:
    if isinstance(node, ast.Name):
        if (
            node.id in facts.provenance.external_bindings | facts.provenance.mutated
            or not isinstance(binding := facts.binding(node.id, node), ast.Name)
            or not isinstance(facts.provenance.scope(binding), ast.Module)
            or (value := facts.provenance.assignment_value(binding, node)) is None
        ):
            return None
        node = value
    match node:
        case ast.Call(func=func, args=[argument], keywords=[]) if any(
            facts.builtin(func, name, node) for name in _COLLECTION_CONSTRUCTORS
        ):
            return argument
        case _:
            return node


def membership_projection(node: ast.expr, read: MappingRead, facts: MappingShapeFacts) -> bool:
    match facts.context.parents.get(node):
        case ast.DictComp(key=ast.Name(id=key), value=value, generators=[generator]) if (
            value is node and isinstance(read.key, ast.Name) and key == read.key.id
        ):
            pass
        case ast.ListComp(elt=element, generators=[generator]) | ast.SetComp(elt=element, generators=[generator]) if (
            element is node
        ):
            pass
        case _:
            return False
    return (
        len(generator.ifs) == 1
        and isinstance(condition := generator.ifs[0], ast.Compare)
        and isinstance(condition.left, ast.Name)
        and isinstance(read.key, ast.Name)
        and condition.left.id == read.key.id
        and len(condition.ops) == 1
        and isinstance(condition.ops[0], ast.In)
        and _same_mapping(condition.comparators[0], read.receiver, facts)
    )


def _same_mapping(left: ast.expr, right: ast.expr, facts: MappingShapeFacts) -> bool:
    return (
        isinstance(left, ast.Name)
        and isinstance(right, ast.Name)
        and (binding := facts.binding(left.id, left)) is not None
        and binding is facts.binding(right.id, right)
    )


def _literal_key(node: ast.expr) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


@dataclass(frozen=True, slots=True)
class _BindingScope:
    binding: ast.AST
    scope: ast.AST | None


class MappingReadPatterns:
    def __init__(self, facts: MappingShapeFacts) -> None:
        self.facts = facts
        self.reads: defaultdict[_BindingScope, set[str]] = defaultdict(set)
        self.writes: defaultdict[_BindingScope, set[str]] = defaultdict(set)
        for node in facts.context.nodes(ast.Call, ast.Subscript):
            self._record(node)

    def _record(self, node: ast.expr) -> None:
        match node:
            case ast.Subscript(value=receiver, slice=key, ctx=ast.Store() | ast.Del()):
                self._record_write(receiver, key)
                return
            case ast.Call(func=ast.Attribute(value=receiver, attr="pop"), args=[key, *_], keywords=[]):
                self._record_write(receiver, key)
                return
            case _:
                pass
        if (read := MappingRead.of(node)) is not None and (scope := self._scope(read.receiver)) is not None:
            if (key := _literal_key(read.key)) is not None:
                self.reads[scope].add(key)
            else:
                self.reads[scope].update(iterated_keys(read.key, self.facts))

    def _record_write(self, receiver: ast.expr, key: ast.expr) -> None:
        if (scope := self._scope(receiver)) is None:
            return
        if (literal := _literal_key(key)) is not None:
            self.writes[scope].add(literal)
        else:
            self.writes[scope].update(iterated_keys(key, self.facts))

    def _scope(self, receiver: ast.expr) -> _BindingScope | None:
        if isinstance(receiver, ast.Name) and (binding := self.facts.binding(receiver.id, receiver)) is not None:
            return _BindingScope(binding, self.facts.callbacks.enclosing_function(receiver))
        return None

    def same_key_rewrite(self, read: MappingRead) -> bool:
        scope = self._scope(read.receiver)
        if scope is None or scope not in self.writes:
            return False
        keys = (key,) if (key := _literal_key(read.key)) is not None else iterated_keys(read.key, self.facts)
        return bool(keys) and self.writes[scope].issuperset(keys)

    def schema_document(self, read: MappingRead) -> bool:
        if (scope := self._scope(read.receiver)) is None:
            return False
        keys = self.reads.get(scope, set())
        return keys <= _SCHEMA_KEYS and (len(keys) >= _MIN_KEYS or not _SCHEMA_STRUCTURE_KEYS.isdisjoint(keys))
