import ast
from dataclasses import dataclass
import string
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._ast_names import enclosing_scope
from sarj_python_lint.rules._logging import LOG_METHODS
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._binding_inventory import BindingInventory


_LOGURU_LOGGER: Final = "loguru.logger"
_LOGURU_LOG_METHODS: Final = LOG_METHODS - {"fatal", "warn"}
_LOGURU_CONTEXT_METHODS: Final = frozenset({"bind", "contextualize"})
_LOGURU_CHAIN_METHODS: Final = frozenset({"bind", "opt", "patch"})
_STDLIB_LOG_METHODS: Final = LOG_METHODS - {"trace", "success"}
_STDLIB_MODULE_LOG_CALLS: Final = frozenset(f"logging.{method}" for method in _STDLIB_LOG_METHODS)
_STDLIB_LOGGER_FACTORIES: Final = frozenset({"logging.getLogger", "logging.LoggerAdapter"})
_STDLIB_LOGGER_ROOTS: Final = frozenset({"logging.root"})
_STDLIB_LOGGER_TYPES: Final = frozenset({"logging.Logger", "logging.LoggerAdapter"})
_JSON_DUMPS_TARGETS: Final = frozenset({"json.dumps", "simplejson.dumps", "ujson.dumps"})
_ORJSON_DUMPS_TARGETS: Final = frozenset({"orjson.dumps"})
_JSON_LOADS_TARGETS: Final = frozenset({"json.loads", "orjson.loads", "simplejson.loads", "ujson.loads"})
_DIRECT_SINK_PRIMARY_KEY: Final = "severity"
_DIRECT_SINK_SECONDARY_KEYS: Final = frozenset(
    {
        "event",
        "logger",
        "logger_name",
        "logging.googleapis.com/sourceLocation",
        "logging.googleapis.com/spanId",
        "logging.googleapis.com/trace",
        "logging.googleapis.com/trace_sampled",
        "message",
        "time",
        "timestamp",
    }
)
_DIRECT_SINK_WRITERS: Final = frozenset({"json.dump", "json.dumps", "orjson.dumps", "simplejson.dumps", "ujson.dumps"})
_DIRECT_SINK_SKIP_KEYS: Final = frozenset({"message", "msg"})
_SINK_RECORD_TYPES: Final = frozenset({"logging.LogRecord", "loguru.Message", "loguru.Record"})
_STREAM_WRITE_METHODS: Final = frozenset({"write", "writelines"})
_DICT_MUTATING_METHODS: Final = frozenset({"clear", "pop", "popitem", "setdefault", "update"})
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_UNION_WRAPPERS: Final = frozenset(
    {
        "typing.Annotated",
        "typing.Optional",
        "typing.Union",
        "typing_extensions.Annotated",
        "typing_extensions.Optional",
        "typing_extensions.Union",
    }
)
_TYPE_CHECKING_MODULES: Final = frozenset({"typing", "typing_extensions"})
_MAX_BINDING_DEPTH: Final = 6
_MAX_RECURSION_DEPTH: Final = 32
_EMPTY_NAMES: Final[frozenset[str]] = frozenset()
_MESSAGE: Final = (
    "This structured log field is pre-encoded as a JSON string, so a JSON log sink double-encodes it and hides its "
    'keys from structured queries and redactors. Pass a structured mapping or `model_dump(mode="json")` instead.'
)
_REJECTED = """\
from loguru import logger
from pydantic import BaseModel


class ProviderConfig(BaseModel):
    provider: str


def report(config: ProviderConfig) -> None:
    logger.info("Provider config created", config=config.model_dump_json())
"""
_ACCEPTED = """\
from loguru import logger
from pydantic import BaseModel


class ProviderConfig(BaseModel):
    provider: str


def report(config: ProviderConfig) -> None:
    logger.info("Provider config created", config=config.model_dump(mode="json"))
"""


@final
class NoDoubleEncodedJsonLogField(Rule):
    id = "no-double-encoded-json-log-field"
    code = "SARJ852"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not pre-encode structured log fields as JSON strings.",
        rationale=(
            "Passing `json.dumps(...)`, `orjson.dumps(...).decode()`, `ujson.dumps(...)`, `simplejson.dumps(...)` or "
            "`model.model_dump_json()` as a structured log field causes the JSON log sink to serialize the text a "
            "second time. The field lands as an escaped string literal instead of a structured object, breaking log "
            "queries on nested keys, inflating log bytes, and hiding nested fields from key-based redactors."
        ),
        remediation=(
            'Pass structured Python values instead: use `model.model_dump(mode="json")` for Pydantic models or pass '
            "the underlying mapping directly, letting the JSON log sink serialize the record once."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks Loguru keyword fields and unpacked mappings on `logger.<level>(...)`, `logger.log(...)`, "
                "`logger.bind(...)` and `logger.contextualize(...)` (including `bind`/`opt`/`patch` chains and "
                "single-assigned logger aliases), stdlib `logging` `extra=` mappings, and direct JSON log dicts "
                "containing `severity` and a secondary envelope key serialized in a stream-writing or record-handling "
                "sink."
            ),
            (
                "Follows direct `json.dumps`, `ujson.dumps`, `simplejson.dumps`, `orjson.dumps(...).decode(...)` and "
                "`.model_dump_json(...)` calls, conditional expressions, walrus bindings, and un-rebound variables "
                "assigned to them in the same or an enclosing scope."
            ),
            (
                "Keyword arguments referenced as `{name}` placeholders in a static Loguru format string are accepted "
                "because they format human-readable message text. Derived scalars such as `len(json.dumps(...))`, "
                "round-tripped `json.loads(...)`, helper wrappers, cross-function variables, tests, test helpers, and "
                "generated files are not reported."
            ),
        ),
        examples={
            "double-encoded-model-dump-json": RuleExample(
                title="Pydantic model pre-encoded into a Loguru structured field",
                outcome=ExampleOutcome.MATCH,
                files={"app/startup.py": _REJECTED},
                focus_path="app/startup.py",
                expected_count=1,
                public=True,
            ),
            "structured-model-dump": RuleExample(
                title="Pydantic model passed as a JSON-compatible mapping",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/startup.py": _ACCEPTED},
                focus_path="app/startup.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if _should_skip_context(context):
            return []
        return _DoubleEncodedChecker(context).collect()


@dataclass(frozen=True, slots=True)
class _Position:
    line: int
    col: int


@dataclass(frozen=True, slots=True)
class _Finding:
    value: ast.expr
    owner_lines: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class _MappingEntry:
    key: str | None
    value: ast.expr


@dataclass(frozen=True, slots=True)
class _ScopedBinding:
    scope: ast.AST | None
    name: str


@dataclass(frozen=True, slots=True)
class _ScopedLookup:
    scope: ast.AST | None
    bindings: tuple[ast.AST, ...]


class _DoubleEncodedChecker:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._inventory: BindingInventory = context.binding_inventory
        self._mapping_mutated: frozenset[_ScopedBinding] = _mapping_mutated_bindings(context, self._inventory)
        self._attr_mutated: frozenset[_ScopedBinding] = _attribute_mutated_bindings(context, self._inventory)
        self._sink_scopes: frozenset[ast.AST | None] = _stream_writing_scopes(context, self._inventory)

    def collect(self) -> list[Diagnostic]:
        seen_positions: set[_Position] = set()
        diagnostics: list[Diagnostic] = []
        for call in self._context.nodes(ast.Call):
            for finding in self._offending_values(call):
                pos = _Position(finding.value.lineno, finding.value.col_offset + 1)
                if pos in seen_positions or self._is_suppressed(finding):
                    continue
                seen_positions.add(pos)
                diagnostics.append(
                    Diagnostic(
                        path=self._context.path,
                        line=pos.line,
                        col=pos.col,
                        code=NoDoubleEncodedJsonLogField.code,
                        message=_MESSAGE,
                        severity=Severity.WARNING,
                    )
                )
        return diagnostics

    def _is_suppressed(self, finding: _Finding) -> bool:
        return self._context.suppressions.is_suppressed(finding.value.lineno, NoDoubleEncodedJsonLogField.code) or any(
            self._context.suppressions.is_suppressed(line, NoDoubleEncodedJsonLogField.code)
            for line in finding.owner_lines
        )

    def _offending_values(self, call: ast.Call) -> Iterator[_Finding]:
        yield from self._check_loguru_call(call)
        yield from self._check_stdlib_call(call)
        yield from self._check_direct_json_log_call(call)

    def _yield_pre_encoded_entries(
        self,
        entries: Iterator[_MappingEntry],
        skip_keys: frozenset[str],
        owner_lines: tuple[int, ...],
    ) -> Iterator[_Finding]:
        for entry in _dedupe_mapping_entries(entries):
            if entry.key not in skip_keys and self._is_pre_encoded_json(entry.value, depth=0):
                yield _Finding(entry.value, owner_lines)

    def _check_loguru_call(self, call: ast.Call) -> Iterator[_Finding]:
        match call.func:
            case ast.Attribute(value=receiver, attr=method) if (
                method in _LOGURU_LOG_METHODS or method in _LOGURU_CONTEXT_METHODS
            ):
                pass
            case _:
                return
        if not call.keywords or not self._is_loguru_receiver(receiver, depth=0):
            return
        placeholder_names = (
            self._message_placeholder_names(call, method) if method in _LOGURU_LOG_METHODS else _EMPTY_NAMES
        )
        yield from self._yield_pre_encoded_entries(
            self._keyword_entries(call.keywords), placeholder_names, (call.lineno,)
        )

    def _keyword_entries(self, keywords: list[ast.keyword]) -> Iterator[_MappingEntry]:
        for keyword in keywords:
            if keyword.arg is None:
                yield from self._mapping_items(keyword.value, depth=0)
            else:
                yield _MappingEntry(keyword.arg, keyword.value)

    def _message_placeholder_names(self, call: ast.Call, method: str) -> frozenset[str]:
        msg_index = 1 if method == "log" else 0
        if len(call.args) <= msg_index:
            return _EMPTY_NAMES
        msg_text = self._static_string(call.args[msg_index], depth=0)
        if msg_text is None or "{" not in msg_text:
            return _EMPTY_NAMES
        names: set[str] = set()
        _collect_format_field_names(msg_text, names, depth=0)
        return frozenset(names)

    def _static_string(self, expr: ast.expr, *, depth: int) -> str | None:
        if depth >= _MAX_BINDING_DEPTH:
            return None
        match expr:
            case ast.Constant(value=str(text)):
                return text
            case ast.BinOp(left=left, op=ast.Add(), right=right):
                lhs = self._static_string(left, depth=depth + 1)
                rhs = self._static_string(right, depth=depth + 1)
                return None if lhs is None or rhs is None else lhs + rhs
            case ast.Name():
                rhs = self._single_rhs(expr)
                return None if rhs is None else self._static_string(rhs, depth=depth + 1)
            case _:
                return None

    def _is_loguru_receiver(self, node: ast.expr, *, depth: int) -> bool:
        if depth >= _MAX_BINDING_DEPTH:
            return False
        if self._resolves_qualified(node) == _LOGURU_LOGGER:
            return True
        match node:
            case ast.Call(func=ast.Attribute(value=inner, attr=method)) if method in _LOGURU_CHAIN_METHODS:
                return self._is_loguru_receiver(inner, depth=depth + 1)
            case ast.Name() if not self._is_attr_mutated(node):
                rhs = self._single_rhs(node)
                return rhs is not None and self._is_loguru_receiver(rhs, depth=depth + 1)
            case _:
                return False

    def _check_stdlib_call(self, call: ast.Call) -> Iterator[_Finding]:
        if not call.keywords:
            return
        extra_expr = next((kw.value for kw in call.keywords if kw.arg == "extra"), None)
        if extra_expr is None or not self._is_stdlib_log_call(call):
            return
        yield from self._yield_pre_encoded_entries(
            self._mapping_items(extra_expr, depth=0), _EMPTY_NAMES, (call.lineno,)
        )

    def _is_stdlib_log_call(self, call: ast.Call) -> bool:
        if self._resolves_qualified(call.func) in _STDLIB_MODULE_LOG_CALLS:
            return True
        match call.func:
            case ast.Attribute(value=receiver, attr=method) if method in _STDLIB_LOG_METHODS:
                return self._is_stdlib_logger(receiver, depth=0)
            case _:
                return False

    def _is_stdlib_logger(self, node: ast.expr, *, depth: int) -> bool:
        if depth >= _MAX_BINDING_DEPTH:
            return False
        if self._resolves_qualified(node) in _STDLIB_LOGGER_ROOTS:
            return True
        match node:
            case ast.Call(func=func) if self._resolves_qualified(func) in _STDLIB_LOGGER_FACTORIES:
                return True
            case ast.Call(func=ast.Attribute(value=inner, attr="getChild")):
                return self._is_stdlib_logger(inner, depth=depth + 1)
            case ast.Name() if not self._is_attr_mutated(node):
                if self._parameter_has_annotation(node, _STDLIB_LOGGER_TYPES):
                    return True
                rhs = self._single_rhs(node)
                return rhs is not None and self._is_stdlib_logger(rhs, depth=depth + 1)
            case _:
                return False

    def _check_direct_json_log_call(self, call: ast.Call) -> Iterator[_Finding]:
        qualified = self._resolves_qualified(call.func)
        if qualified not in _DIRECT_SINK_WRITERS:
            return
        payload = _json_dump_payload_arg(call)
        if (
            payload is None
            or self._is_roundtrip_or_measure_call(call)
            or (qualified != "json.dump" and not self._is_in_log_sink_context(call))
        ):
            return
        dict_node = self._resolve_dict_literal(payload, depth=0)
        if dict_node is None or not _is_cloud_log_envelope_dict(dict_node):
            return
        yield from self._yield_pre_encoded_entries(
            self._dict_literal_items(dict_node, depth=0),
            _DIRECT_SINK_SKIP_KEYS,
            (dict_node.lineno, call.lineno),
        )

    def _is_roundtrip_or_measure_call(self, call: ast.Call) -> bool:
        current: ast.AST = call
        parent = self._inventory.parents.get(current)
        if isinstance(parent, ast.Attribute) and parent.attr == "encode" and parent.value is current:
            encode_call = self._inventory.parents.get(parent)
            if isinstance(encode_call, ast.Call) and encode_call.func is parent:
                current = encode_call
                parent = self._inventory.parents.get(current)
        if isinstance(parent, ast.keyword) and parent.value is current:
            parent = self._inventory.parents.get(parent)
        if not isinstance(parent, ast.Call):
            return False
        if self._resolves_qualified(parent.func) in _JSON_LOADS_TARGETS:
            return True
        return (
            isinstance(parent.func, ast.Name)
            and parent.func.id == "len"
            and not _lookup_scoped_bindings(self._inventory.scope(parent.func), "len", self._inventory).bindings
        )

    def _is_in_log_sink_context(self, call: ast.Call) -> bool:
        if self._inventory.scope(call) in self._sink_scopes:
            return True
        fn = enclosing_scope(self._inventory.parents, call, _FUNCTIONS)
        if not isinstance(fn, _FUNCTIONS):
            return False
        return any(
            param.annotation is not None and self._annotation_matches(param.annotation, _SINK_RECORD_TYPES, depth=0)
            for param in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)
        )

    def _resolve_dict_literal(self, expr: ast.expr, *, depth: int) -> ast.Dict | None:
        if depth >= _MAX_BINDING_DEPTH:
            return None
        match expr:
            case ast.Dict():
                return expr
            case ast.Name() if not self._is_mapping_mutated(expr):
                rhs = self._single_rhs(expr)
                return None if rhs is None else self._resolve_dict_literal(rhs, depth=depth + 1)
            case _:
                return None

    def _mapping_items(self, expr: ast.expr, *, depth: int) -> Iterator[_MappingEntry]:
        if depth >= _MAX_BINDING_DEPTH:
            return
        match expr:
            case ast.Dict():
                yield from self._dict_literal_items(expr, depth=depth)
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                yield from self._mapping_items(left, depth=depth + 1)
                yield from self._mapping_items(right, depth=depth + 1)
            case ast.Call(func=ast.Name(id="dict") as func_name) if not _lookup_scoped_bindings(
                self._inventory.scope(func_name), "dict", self._inventory
            ).bindings:
                yield from self._dict_call_items(expr, depth=depth)
            case ast.Name() if not self._is_mapping_mutated(expr):
                rhs = self._single_rhs(expr)
                if rhs is not None:
                    yield from self._mapping_items(rhs, depth=depth + 1)
            case _:
                return

    def _dict_literal_items(self, dict_node: ast.Dict, *, depth: int) -> Iterator[_MappingEntry]:
        for key, value in zip(dict_node.keys, dict_node.values, strict=True):
            if key is None:
                yield from self._mapping_items(value, depth=depth + 1)
            else:
                yield _MappingEntry(_literal_str(key), value)

    def _dict_call_items(self, call: ast.Call, *, depth: int) -> Iterator[_MappingEntry]:
        match call.args:
            case [ast.List() | ast.Tuple() as pairs]:
                yield from _dict_pair_entries(pairs)
            case [arg] if not isinstance(arg, ast.Starred):
                yield from self._mapping_items(arg, depth=depth + 1)
            case _:
                pass
        for kw in call.keywords:
            if kw.arg is None:
                yield from self._mapping_items(kw.value, depth=depth + 1)
            else:
                yield _MappingEntry(kw.arg, kw.value)

    def _is_pre_encoded_json(self, expr: ast.expr, *, depth: int) -> bool:
        if depth >= _MAX_BINDING_DEPTH:
            return False
        match expr:
            case ast.Call(func=func) if self._resolves_qualified(func) in _JSON_DUMPS_TARGETS:
                return True
            case ast.Call(func=ast.Attribute(value=receiver, attr="decode")) if self._is_orjson_dumps(
                receiver, depth=depth + 1
            ):
                return True
            case ast.Call(func=ast.Attribute(attr="model_dump_json")):
                return True
            case ast.NamedExpr(value=value):
                return self._is_pre_encoded_json(value, depth=depth + 1)
            case ast.IfExp(body=body, orelse=orelse):
                return self._is_pre_encoded_json(body, depth=depth + 1) or self._is_pre_encoded_json(
                    orelse, depth=depth + 1
                )
            case ast.Name():
                rhs = self._single_rhs(expr)
                return rhs is not None and self._is_pre_encoded_json(rhs, depth=depth + 1)
            case _:
                return False

    def _is_orjson_dumps(self, expr: ast.expr, *, depth: int) -> bool:
        if depth >= _MAX_BINDING_DEPTH:
            return False
        match expr:
            case ast.Call(func=func) if self._resolves_qualified(func) in _ORJSON_DUMPS_TARGETS:
                return True
            case ast.Name():
                rhs = self._single_rhs(expr)
                return rhs is not None and self._is_orjson_dumps(rhs, depth=depth + 1)
            case _:
                return False

    def _resolves_qualified(self, node: ast.expr) -> str | None:
        attrs: list[str] = []
        current = node
        while isinstance(current, ast.Attribute):
            attrs.append(current.attr)
            current = current.value
        if not isinstance(current, ast.Name) or current.id in self._inventory.external_bindings:
            return None
        lookup = _lookup_scoped_bindings(self._inventory.scope(current), current.id, self._inventory)
        if (
            not lookup.bindings
            or _ScopedBinding(lookup.scope, current.id) in self._attr_mutated
            or (root := _unique_alias_qualified_name(lookup.bindings, self._context, self._inventory)) is None
        ):
            return None
        if not attrs:
            return root
        attrs.reverse()
        return f"{root}.{'.'.join(attrs)}"

    def _is_mapping_mutated(self, name_node: ast.Name) -> bool:
        lookup = _lookup_scoped_bindings(self._inventory.scope(name_node), name_node.id, self._inventory)
        return bool(lookup.bindings) and _ScopedBinding(lookup.scope, name_node.id) in self._mapping_mutated

    def _is_attr_mutated(self, name_node: ast.Name) -> bool:
        lookup = _lookup_scoped_bindings(self._inventory.scope(name_node), name_node.id, self._inventory)
        return bool(lookup.bindings) and _ScopedBinding(lookup.scope, name_node.id) in self._attr_mutated

    def _single_rhs(self, name_node: ast.Name) -> ast.expr | None:
        name = name_node.id
        if name in self._inventory.external_bindings:
            return None
        lookup = _lookup_scoped_bindings(self._inventory.scope(name_node), name, self._inventory)
        if len(lookup.bindings) != 1:
            return None
        binding = lookup.bindings[0]
        if binding is name_node:
            return None
        match self._inventory.parents.get(binding):
            case ast.Assign(targets=[target], value=value) if target is binding:
                return value
            case ast.AnnAssign(target=target, value=value) if target is binding and value is not None:
                return value
            case ast.NamedExpr(target=target, value=value) if target is binding:
                return value
            case _:
                return None

    def _parameter_has_annotation(self, name_node: ast.Name, qualified_types: frozenset[str]) -> bool:
        if name_node.id in self._inventory.external_bindings:
            return False
        lookup = _lookup_scoped_bindings(self._inventory.scope(name_node), name_node.id, self._inventory)
        if len(lookup.bindings) != 1:
            return False
        match lookup.bindings[0]:
            case ast.arg(annotation=annotation) if annotation is not None:
                return self._annotation_matches(annotation, qualified_types, depth=0)
            case _:
                return False

    def _annotation_matches(self, annotation: ast.expr, qualified_types: frozenset[str], *, depth: int) -> bool:
        if depth >= _MAX_RECURSION_DEPTH:
            return False
        if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
            try:
                annotation = ast.parse(annotation.value, mode="eval").body
            except SyntaxError, ValueError:
                return False
        match annotation:
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                return self._annotation_matches(left, qualified_types, depth=depth + 1) or self._annotation_matches(
                    right, qualified_types, depth=depth + 1
                )
            case ast.Subscript(value=base, slice=inner):
                return self._subscript_annotation_matches(base, inner, qualified_types, depth=depth + 1)
            case _:
                return self._context.annotation_imports.resolved_qualified_name(annotation) in qualified_types

    def _subscript_annotation_matches(
        self, base: ast.expr, inner: ast.expr, qualified_types: frozenset[str], *, depth: int
    ) -> bool:
        base_name = self._context.annotation_imports.resolved_qualified_name(base)
        if base_name in qualified_types:
            return True
        if base_name not in _UNION_WRAPPERS:
            return False
        elements = inner.elts if isinstance(inner, ast.Tuple) else (inner,)
        if base_name.endswith(".Annotated"):
            return bool(elements) and self._annotation_matches(elements[0], qualified_types, depth=depth)
        return any(self._annotation_matches(elem, qualified_types, depth=depth) for elem in elements)


def _unique_alias_qualified_name(
    bindings: tuple[ast.AST, ...], context: PythonFileContext, inventory: BindingInventory
) -> str | None:
    resolved: set[str] = set()
    for binding in bindings:
        if (
            not isinstance(binding, ast.alias)
            or (import_stmt := inventory.parents.get(binding)) is None
            or _is_type_checking_import(import_stmt, context)
            or (qualified := _alias_qualified_name(binding, import_stmt)) is None
        ):
            return None
        resolved.add(qualified)
    return next(iter(resolved)) if len(resolved) == 1 else None


def _is_type_checking_import(stmt: ast.AST, context: PythonFileContext) -> bool:
    parent = context.parents.get(stmt)
    while parent is not None:
        if (
            isinstance(parent, ast.If)
            and stmt in parent.body
            and context.imports.resolves(parent.test, sources=_TYPE_CHECKING_MODULES, symbol="TYPE_CHECKING")
        ):
            return True
        stmt = parent
        parent = context.parents.get(parent)
    return False


def _alias_qualified_name(alias: ast.alias, parent: ast.AST | None) -> str | None:
    match parent:
        case ast.Import():
            return alias.name if alias.asname else alias.name.partition(".")[0]
        case ast.ImportFrom(level=0, module=str(module)):
            return f"{module}.{alias.name}"
        case _:
            return None


def _lookup_scoped_bindings(scope: ast.AST | None, name: str, inventory: BindingInventory) -> _ScopedLookup:
    current = scope
    while current is not None:
        if isinstance(current, ast.ClassDef) and current is not scope:
            current = inventory.parents.get(current)
            continue
        scope_bindings = inventory.bindings.get(current)
        if scope_bindings and name in scope_bindings:
            return _ScopedLookup(current, scope_bindings[name])
        current = inventory.scope(current)
    return _ScopedLookup(None, ())


def _dedupe_mapping_entries(entries: Iterator[_MappingEntry]) -> list[_MappingEntry]:
    resolved: list[_MappingEntry] = []
    static_indices: dict[str, int] = {}
    for entry in entries:
        if entry.key is None:
            resolved.append(entry)
            continue
        if entry.key in static_indices:
            resolved[static_indices[entry.key]] = entry
        else:
            static_indices[entry.key] = len(resolved)
            resolved.append(entry)
    return resolved


def _literal_str(node: ast.expr) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _dict_pair_entries(pairs: ast.List | ast.Tuple) -> Iterator[_MappingEntry]:
    for elt in pairs.elts:
        match elt:
            case ast.List(elts=[k_node, v_node]) | ast.Tuple(elts=[k_node, v_node]):
                yield _MappingEntry(_literal_str(k_node), v_node)
            case _:
                pass


def _collect_format_field_names(template: str, names: set[str], *, depth: int) -> None:
    if depth >= _MAX_RECURSION_DEPTH:
        return
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError:
        return
    for _, field_name, format_spec, _ in parsed:
        if field_name:
            base = field_name.split(".", 1)[0].split("[", 1)[0]
            if base and not base.isdigit():
                names.add(base)
        if format_spec and "{" in format_spec:
            _collect_format_field_names(format_spec, names, depth=depth + 1)


def _json_dump_payload_arg(call: ast.Call) -> ast.expr | None:
    if call.args:
        return None if isinstance(call.args[0], ast.Starred) else call.args[0]
    return next((kw.value for kw in call.keywords if kw.arg == "obj"), None)


def _mapping_mutated_bindings(context: PythonFileContext, inventory: BindingInventory) -> frozenset[_ScopedBinding]:
    mutated: set[_ScopedBinding] = set()
    for sub in context.nodes(ast.Subscript):
        if isinstance(sub.ctx, ast.Store | ast.Del) and isinstance(sub.value, ast.Name):
            lookup = _lookup_scoped_bindings(inventory.scope(sub.value), sub.value.id, inventory)
            if lookup.bindings:
                mutated.add(_ScopedBinding(lookup.scope, sub.value.id))
    for call in context.nodes(ast.Call):
        match call.func:
            case ast.Attribute(value=ast.Name(id=name) as target, attr=method) if method in _DICT_MUTATING_METHODS:
                lookup = _lookup_scoped_bindings(inventory.scope(target), name, inventory)
                if lookup.bindings:
                    mutated.add(_ScopedBinding(lookup.scope, name))
            case _:
                pass
    return frozenset(mutated)


def _attribute_mutated_bindings(context: PythonFileContext, inventory: BindingInventory) -> frozenset[_ScopedBinding]:
    mutated: set[_ScopedBinding] = set()
    for attr in context.nodes(ast.Attribute):
        if not isinstance(attr.ctx, ast.Store | ast.Del):
            continue
        root = attr.value
        while isinstance(root, ast.Attribute):
            root = root.value
        if isinstance(root, ast.Name):
            lookup = _lookup_scoped_bindings(inventory.scope(root), root.id, inventory)
            if lookup.bindings:
                mutated.add(_ScopedBinding(lookup.scope, root.id))
    return frozenset(mutated)


def _stream_writing_scopes(context: PythonFileContext, inventory: BindingInventory) -> frozenset[ast.AST | None]:
    scopes: set[ast.AST | None] = set()
    for call in context.nodes(ast.Call):
        match call.func:
            case ast.Name(id="print") if not _lookup_scoped_bindings(
                inventory.scope(call.func), "print", inventory
            ).bindings:
                scopes.add(inventory.scope(call))
            case ast.Attribute(attr=attr) if attr in _STREAM_WRITE_METHODS:
                scopes.add(inventory.scope(call))
            case _:
                pass
    return frozenset(scopes)


def _should_skip_context(context: PythonFileContext) -> bool:
    if context.tree is None or context.generated or is_test_path(context.path) or is_test_support_path(context.path):
        return True
    return not _has_relevant_tokens(context.symbol_source) or context.binding_inventory.wildcard


def _has_relevant_tokens(source: str) -> bool:
    return ("dumps" in source or "model_dump_json" in source) and (
        "loguru" in source or "logging" in source or "severity" in source
    )


def _is_cloud_log_envelope_dict(dict_node: ast.Dict) -> bool:
    literal_keys = {key.value for key in dict_node.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)}
    return _DIRECT_SINK_PRIMARY_KEY in literal_keys and not literal_keys.isdisjoint(_DIRECT_SINK_SECONDARY_KEYS)
