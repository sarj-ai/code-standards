from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, ClassVar, override

from sarj_python_lint.rule_base import (
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    is_suppressed,
)
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, scope_bound_names
from sarj_python_lint.rules._ast_index import children, nodes, walk as walk_ast
from sarj_python_lint.rules._fixed_record import builds_fixed_record
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._test_composition import direct_nodes


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._test_composition import Function


_DICT_CONVERSION_NAMES = frozenset({"asdict", "as_dict", "dict", "model_dump", "to_data", "to_dict"})
_DICT_CONVERSION_RE = re.compile(r"^(?:to|as)_[a-z0-9_]*(?:dict|data)$")
_DICT_ARG_COUNT = 2
_DOCUMENTATION_DIR_NAMES = frozenset({"docs", "docs_src"})


class NamedRecordAtBoundaries(Rule):
    id: str = "named-record-at-boundaries"
    code: str = "SARJ008"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Public Python API returns an unnamed fixed-shape record.",
        rationale="A named record makes field types and required keys explicit to callers and static tooling.",
        remediation="Define and return a `TypedDict`, Pydantic model, or frozen dataclass for a closed record shape. When the API intentionally exposes an extensible concrete dictionary, use one explicit named mapping type alias to preserve its dictionary contract and runtime API. Declare a shared return type on the abstract method when implementations override one.",
        category=RuleCategory.ARCHITECTURE,
        aliases=("pydantic-at-boundaries", "named-fixed-record-return"),
        limitations=(
            "Visible FastAPI routes are owned by SARJ094. Private functions and classes, closures, tests, generated files, documentation examples, recognized framework hooks, and dictionary conversion methods are excluded.",
            (
                "Record evidence is flow-sensitive but local: literals, proven built-in dict keyword construction, "
                "static string-key writes, and unique unconditional local type aliases are recognized. Dynamic keys, "
                "opaque escapes, ambiguous control flow, generic aliases, and cross-module aliases make the rule abstain."
            ),
            "An explicit unique local mapping type alias preserves a named open/pinned mapping contract. Type aliases do not add required-key validation; stricter Any-value typing remains owned by SARJ447.",
            "An abstract or Protocol stub receives a warning when its visible direct implementations in the same module all return literal dictionaries with identical keys across return paths.",
        ),
        examples={
            "untyped-dictionary-boundary": RuleExample(
                title="Public API returns an unnamed record",
                outcome=ExampleOutcome.MATCH,
                files={"service.py": "def build_payload(call) -> dict[str, object]:\n    return {'id': call.id}\n"},
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "typed-boundary-model": RuleExample(
                title="TypedDict names the returned record",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": "from typing import TypedDict\n\nclass CallPayload(TypedDict):\n    id: str\n\ndef build_payload(call) -> CallPayload:\n    return {'id': call.id}\n"
                },
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
            "abstract-declaration-with-fixed-implementation": RuleExample(
                scenario="abstract-return",
                title="The abstract method hides the event record",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/webhooks.py": (
                        "from abc import ABC, abstractmethod\nfrom typing import override\n\n"
                        "class EventWebhooks(ABC):\n"
                        "    @abstractmethod\n"
                        "    async def record(self, event_id: str) -> dict[str, str]: ...\n\n"
                        "class EventWebhooksImpl(EventWebhooks):\n"
                        "    @override\n"
                        "    async def record(self, event_id: str) -> dict[str, str]:\n"
                        "        return {'event_id': event_id}\n"
                    ),
                },
                focus_path="app/webhooks.py",
                expected_count=1,
                public=True,
            ),
            "abstract-declaration-with-typed-record": RuleExample(
                scenario="abstract-return",
                title="The abstract method declares the TypedDict",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/webhooks.py": (
                        "from abc import ABC, abstractmethod\nfrom typing import TypedDict, override\n\n"
                        "class RecordedCallEvent(TypedDict):\n    event_id: str\n\n"
                        "class EventWebhooks(ABC):\n"
                        "    @abstractmethod\n"
                        "    async def record(self, event_id: str) -> RecordedCallEvent: ...\n\n"
                        "class EventWebhooksImpl(EventWebhooks):\n"
                        "    @override\n"
                        "    async def record(self, event_id: str) -> RecordedCallEvent:\n"
                        "        return {'event_id': event_id}\n"
                    ),
                },
                focus_path="app/webhooks.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if is_test_path(path) or is_test_support_path(path) or context.generated or _is_documentation_path(path):
            return []
        tree = context.tree
        if tree is None:
            return []
        diags: list[Diagnostic] = []
        source_lines = context.source_lines
        local = _local_function_ids(tree)
        private_class_methods = _private_class_function_ids(tree)
        semantics = context.annotation_semantics
        imports = semantics.imports
        class_shadowed_annotations = _class_shadowed_annotation_ids(tree, semantics, node_index=context.node_index)

        def collect_boundary(node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
            if _is_overload(node, imports):
                return
            if node.name.startswith("_"):
                return
            if id(node) in local or id(node) in private_class_methods:
                return
            if id(node) in class_shadowed_annotations:
                return
            if _is_dict_conversion_name(node.name):
                return
            if _is_framework_hook(node, imports):
                return
            returns = semantics.parse(node.returns)
            if returns is None:
                return
            if _classify_return(returns, semantics) is None:
                return
            routes = context.fastapi.routes(node) if node.decorator_list else ()
            if any(not route.is_hidden for route in routes) or any(
                _has_named_response_model(route.keywords.get("response_model"), semantics) for route in routes
            ):
                return
            if not builds_fixed_record(node, imports=imports) or is_suppressed(source_lines, node.lineno, self.code):
                return
            ann_text = ast.unparse(returns)
            diags.append(
                Diagnostic(
                    path=path,
                    line=node.lineno,
                    col=node.col_offset + 1,
                    code=self.code,
                    message=(
                        f"`{node.name}` returns unnamed fixed record `{ann_text}` — define a "
                        "`TypedDict`, Pydantic model, or frozen dataclass for a closed shape, or name the intentionally open mapping contract with a type alias."
                    ),
                )
            )

        for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            collect_boundary(node)
        diags.extend(self._abstract_contract_findings(context, tree, class_shadowed_annotations))
        return sorted(diags, key=lambda diagnostic: (diagnostic.line, diagnostic.col, diagnostic.message))

    def _abstract_contract_findings(
        self, context: PythonFileContext, tree: ast.Module, shadowed: set[int]
    ) -> Iterator[Diagnostic]:
        classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
        subclasses = _direct_subclasses(classes)
        for owner in classes:
            implementations = subclasses.get(owner.name)
            if not implementations or owner.name.startswith("_"):
                continue
            if context.binding_inventory.bindings.get(tree, {}).get(owner.name) != (owner,):
                continue
            for node in _abstract_methods(owner, context, shadowed):
                if (finding := self._abstract_diagnostic(context, owner, node, implementations)) is not None:
                    yield finding

    def _abstract_diagnostic(
        self, context: PythonFileContext, owner: ast.ClassDef, node: Function, implementations: list[ast.ClassDef]
    ) -> Diagnostic | None:
        if is_suppressed(context.source_lines, node.lineno, self.code):
            return None
        semantics = context.annotation_semantics
        returns = semantics.parse(node.returns)
        if returns is None or _classify_return(returns, semantics) is None:
            return None
        records = _implementation_records(context, implementations, node.name)
        if not records or len(set(records.values())) != 1:
            return None
        implementation, keys = next(iter(records.items()))
        fields = ", ".join(repr(key) for key in sorted(keys))
        return Diagnostic(
            path=context.path,
            line=node.lineno,
            col=node.col_offset + 1,
            code=self.code,
            severity=Severity.WARNING,
            message=(
                f"`{owner.name}.{node.name}` declares `{ast.unparse(returns)}`, but "
                f"`{implementation}.{node.name}` returns the fixed record {{{fields}}}. "
                "Declare a `TypedDict` on the abstract method, or use a frozen dataclass or model "
                "when callers read the fields. Return that type from every implementation."
            ),
        )


def _base_expression(node: ast.expr) -> ast.expr:
    return node.value if isinstance(node, ast.Subscript) else node


def _direct_subclasses(classes: list[ast.ClassDef]) -> dict[str, list[ast.ClassDef]]:
    subclasses: dict[str, list[ast.ClassDef]] = {}
    for owner in classes:
        for base in owner.bases:
            target = _base_expression(base)
            if isinstance(target, ast.Name):
                subclasses.setdefault(target.id, []).append(owner)
    return subclasses


def _abstract_methods(owner: ast.ClassDef, context: PythonFileContext, shadowed: set[int]) -> Iterator[Function]:
    imports = context.annotation_semantics.imports
    protocol = any(_is_typing_type(_base_expression(base), imports, "Protocol") for base in owner.bases)
    bindings = context.binding_inventory.bindings.get(owner, {})
    for node in owner.body:
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or node.name.startswith("_"):
            continue
        if not _is_stub(node) or (not protocol and not _is_abstract(node, imports)):
            continue
        if id(node) in shadowed or bindings.get(node.name) != (node,):
            continue
        if _is_overload(node, imports) or _is_framework_hook(node, imports) or _is_dict_conversion_name(node.name):
            continue
        yield node


def _is_abstract(node: Function, imports: ImportIndex) -> bool:
    return any(
        imports.resolves(decorator, sources=frozenset({"abc"}), symbol="abstractmethod")
        for decorator in node.decorator_list
    )


def _is_stub(node: Function) -> bool:
    return all(
        isinstance(statement, ast.Pass)
        or (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and (isinstance(statement.value.value, str) or statement.value.value is Ellipsis)
        )
        for statement in node.body
    )


def _implementation_records(
    context: PythonFileContext,
    implementations: list[ast.ClassDef],
    name: str,
) -> dict[str, frozenset[str]]:
    records: dict[str, frozenset[str]] = {}
    bindings = context.binding_inventory.bindings
    imports = context.annotation_semantics.imports
    for owner in implementations:
        members = bindings.get(owner, {}).get(name, ())
        if not members:
            continue
        member = members[0]
        if (
            bindings.get(context.tree, {}).get(owner.name) != (owner,)
            or len(members) != 1
            or not isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)
            or member not in owner.body
            or _is_overload(member, imports)
        ):
            return {}
        if _is_abstract(member, imports):
            continue
        if any(
            not (
                _is_typing_type(decorator, imports, "override")
                or _is_typing_type(decorator, imports, "final")
                or _is_builtin(decorator, imports, "classmethod")
                or _is_builtin(decorator, imports, "staticmethod")
            )
            for decorator in member.decorator_list
        ):
            return {}
        keys = _fixed_return_keys(member, imports)
        if not keys:
            return {}
        records[owner.name] = keys
    return records


def _fixed_return_keys(node: Function, imports: ImportIndex) -> frozenset[str]:
    keys: frozenset[str] = frozenset()
    for item in direct_nodes(node):
        if not isinstance(item, ast.Return):
            continue
        value = item.value
        if value is None or (isinstance(value, ast.Constant) and value.value is None):
            continue
        returned_keys = _literal_return_keys(value, imports)
        if not returned_keys or (keys and keys != returned_keys):
            return frozenset()
        keys = returned_keys
    return keys if keys and builds_fixed_record(node, imports=imports) else frozenset()


def _literal_return_keys(value: ast.expr, imports: ImportIndex) -> frozenset[str]:
    if isinstance(value, ast.Dict):
        keys = frozenset(
            key.value for key in value.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)
        )
        return keys if len(keys) == len(value.keys) else frozenset()
    if isinstance(value, ast.Call) and not value.args and _is_builtin(value.func, imports, "dict"):
        keys = frozenset(keyword.arg for keyword in value.keywords if keyword.arg is not None)
        return keys if len(keys) == len(value.keywords) else frozenset()
    return frozenset()


def _local_function_ids(tree: ast.Module) -> set[int]:
    out: set[int] = set()
    stack: list[tuple[ast.AST, bool]] = [(tree, False)]
    while stack:
        node, inside = stack.pop()
        for child in children(node):
            child_is_func = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            if child_is_func and inside:
                out.add(id(child))
            stack.append((child, inside or child_is_func))
    return out


def _is_documentation_path(path: Path) -> bool:
    return any(part.lower() in _DOCUMENTATION_DIR_NAMES for part in path.parts)


def _class_shadowed_annotation_ids(
    tree: ast.Module, semantics: AnnotationSemantics, *, node_index: NodeIndex | None = None
) -> set[int]:
    shadowed: set[int] = set()
    for class_node in nodes(tree, ast.ClassDef, index=node_index):
        bindings = scope_bound_names(class_node.body)
        for statement in class_node.body:
            if not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            annotation = semantics.parse(statement.returns)
            if annotation is not None and any(
                isinstance(child, ast.Name) and child.id in bindings for child in walk_ast(annotation)
            ):
                shadowed.add(id(statement))
    return shadowed


def _is_dict_conversion_name(name: str) -> bool:
    return name in _DICT_CONVERSION_NAMES or _DICT_CONVERSION_RE.fullmatch(name) is not None


def _is_overload(node: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> bool:
    for dec in node.decorator_list:
        if isinstance(dec, (ast.Name, ast.Attribute)) and _is_typing_type(dec, imports, "overload"):
            return True
    return False


_PYDANTIC_HOOKS = frozenset(
    {"field_serializer", "field_validator", "model_serializer", "model_validator", "root_validator", "validator"}
)


def _is_framework_hook(node: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> bool:
    for dec in node.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if not isinstance(target, (ast.Name, ast.Attribute)):
            continue
        if any(imports.resolves(target, sources=frozenset({"pydantic"}), symbol=symbol) for symbol in _PYDANTIC_HOOKS):
            return True
        if imports.resolves(target, sources=frozenset({"pytest"}), symbol="fixture"):
            return True
        if imports.resolves(target, sources=frozenset({"marshmallow", "marshmallow.decorators"}), symbol="post_dump"):
            return True
        if imports.resolves(
            target,
            sources=frozenset({"typing", "typing_extensions"}),
            symbol="override",
        ):
            return True
    return False


def _private_class_function_ids(tree: ast.Module) -> set[int]:
    private: set[int] = set()
    pending: list[tuple[ast.AST, bool]] = [(tree, False)]
    while pending:
        node, inside_private_class = pending.pop()
        if isinstance(node, ast.ClassDef):
            inside_private_class = inside_private_class or node.name.startswith("_")
        if inside_private_class and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            private.add(id(node))
        pending.extend((child, inside_private_class) for child in reversed(children(node)))
    return private


def _resolve_annotation(node: ast.expr | None) -> ast.expr | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return ast.parse(node.value.strip(), mode="eval").body
        except SyntaxError, UnicodeError:
            return None
    return node


def _classify_return(
    node: ast.expr,
    semantics: AnnotationSemantics,
    *,
    seen: frozenset[str] = frozenset(),
) -> str | None:
    imports = semantics.imports
    node = semantics.parse(node) or node
    if isinstance(node, ast.Name) and node.id in semantics.aliases:
        return None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _classify_return(node.left, semantics, seen=seen) or _classify_return(node.right, semantics, seen=seen)

    if _is_type(node, imports, builtin="dict", typing_symbol="Dict"):
        return "dict"

    if not isinstance(node, ast.Subscript):
        return None

    return _classify_subscript_return(node, semantics, seen=seen)


def _classify_subscript_return(
    node: ast.Subscript,
    semantics: AnnotationSemantics,
    *,
    seen: frozenset[str],
) -> str | None:
    imports = semantics.imports

    if _is_typing_type(node.value, imports, "Annotated"):
        return _classify_return(_first_type_argument(node.slice), semantics, seen=seen)
    if _is_typing_type(node.value, imports, "Optional"):
        return _classify_return(node.slice, semantics, seen=seen)
    if _is_typing_type(node.value, imports, "Union"):
        return _classify_union_return(node, semantics, seen=seen)
    if _is_type(node.value, imports, builtin="list", typing_symbol="List"):
        return "dict" if _classify_return(node.slice, semantics, seen=seen) == "dict" else None
    if _is_type(node.value, imports, builtin="dict", typing_symbol="Dict"):
        return "dict" if _is_named_record_dict_args(node.slice, imports) else None
    return None


def _first_type_argument(node: ast.expr) -> ast.expr:
    if isinstance(node, ast.Tuple) and node.elts:
        return node.elts[0]
    return node


def _is_named_record_dict_args(slice_node: ast.expr, imports: ImportIndex) -> bool:
    if not isinstance(slice_node, ast.Tuple) or len(slice_node.elts) != _DICT_ARG_COUNT:
        return False
    key = _resolve_annotation(slice_node.elts[0])
    if key is None or not _is_builtin(key, imports, "str"):
        return False
    return _resolve_annotation(slice_node.elts[1]) is not None


def _is_type(node: ast.expr, imports: ImportIndex, *, builtin: str, typing_symbol: str) -> bool:
    return _is_builtin(node, imports, builtin) or _is_typing_type(node, imports, typing_symbol)


def _is_builtin(node: ast.expr, imports: ImportIndex, name: str) -> bool:
    return (isinstance(node, ast.Name) and node.id == name and imports.builtin_is_unshadowed(name)) or imports.resolves(
        node, sources=frozenset({"builtins"}), symbol=name
    )


def _is_typing_type(node: ast.expr, imports: ImportIndex, symbol: str) -> bool:
    return imports.resolves(
        node,
        sources=frozenset({"typing", "typing_extensions"}),
        symbol=symbol,
    )


def _has_named_response_model(node: ast.expr | None, semantics: AnnotationSemantics) -> bool:
    imports = semantics.imports
    resolved = _resolve_annotation(node)
    if resolved is None or (isinstance(resolved, ast.Constant) and resolved.value is None):
        return False
    if _classify_return(resolved, semantics) is not None:
        return False
    return not (_is_builtin(resolved, imports, "object") or _is_typing_type(resolved, imports, "Any"))


def _classify_union_return(
    node: ast.Subscript,
    semantics: AnnotationSemantics,
    *,
    seen: frozenset[str],
) -> str | None:
    if isinstance(node.slice, ast.Tuple):
        for elt in node.slice.elts:
            if (kind := _classify_return(elt, semantics, seen=seen)) is not None:
                return kind
        return None
    return _classify_return(node.slice, semantics, seen=seen)
