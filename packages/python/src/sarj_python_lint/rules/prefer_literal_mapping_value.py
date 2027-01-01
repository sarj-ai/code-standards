import ast
from collections import Counter
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import parameters_with_defaults, terminal_name
from sarj_python_lint.rules._model_scope import field_default
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex


_TOKEN: Final = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[._:/-][A-Za-z0-9]+)*")
_MAX_TOKEN: Final = 64
_OPEN_SLOT: Final = re.compile(
    r"(^|_)(description|display|label|message|msg|name|prompt|summary|text|title)s?$", re.IGNORECASE
)
_OPEN_KEY: Final = re.compile(
    r"(^|_)(class|color|column|country|currency|field|file|host|icon|id|lang|language|locale|mime_type|model|path|region|"
    r"timezone|tz|url|voice)s?$"
)
_ENTRY_READS: Final = frozenset({"get", "items", "keys", "values"})
_RECORD_KEY: Final = re.compile(r"[a-z][a-z0-9_]*")
_MAX_RECORD_VALUES: Final = 20
_LOG_LEVELS: Final = frozenset({"CRITICAL", "DEBUG", "ERROR", "INFO", "SUCCESS", "TRACE", "WARNING"})
_MAPPING_TYPES: Final = frozenset({"Dict", "Mapping", "MappingProxyType", "dict"})
_MAPPING_FACTORIES: Final = frozenset({"MappingProxyType", "dict"})
_MAPPING_WRITES: Final = frozenset({"__ior__", "__setitem__", "clear", "pop", "popitem", "setdefault", "update"})
_MIN_VALUES: Final = 2
_PREVIEW: Final = 4

_MATCH = """\
from typing import Final

from pydantic import BaseModel

_CHANNEL_NAMES: Final[dict[int, str]] = {1: "sms", 2: "voice", 3: "email"}


class Delivery(BaseModel):
    recipient: str
    channel: str | None = None


def delivery(recipient: str, code: int) -> Delivery:
    return Delivery(recipient=recipient, channel=_CHANNEL_NAMES.get(code))
"""

_NO_MATCH = """\
from typing import Final, Literal

from pydantic import BaseModel

type Channel = Literal["sms", "voice", "email"]

_CHANNEL_NAMES: Final[dict[int, Channel]] = {1: "sms", 2: "voice", 3: "email"}
_CHANNEL_LABELS: Final[dict[int, str]] = {1: "Text message", 2: "Phone call"}


class Delivery(BaseModel):
    recipient: str
    channel: Channel | None = None
    label: str = ""


def delivery(recipient: str, code: int) -> Delivery:
    return Delivery(recipient=recipient, channel=_CHANNEL_NAMES.get(code), label=_CHANNEL_LABELS[code])
"""


class _Mapping(NamedTuple):
    node: ast.Name
    values: frozenset[str]


class _Sink(NamedTuple):
    owner: str
    slot: str | None

    def problem(self) -> str:
        target = f"`{self.owner}.{self.slot}`" if self.slot is not None else f"the return of `{self.owner}`"
        return f"{target}; annotate the values and that slot with a named `Literal` or `StrEnum`."


class _UntypedSink(NamedTuple):
    target: str

    def problem(self) -> str:
        return f"{self.target}, which accepts any string; annotate the mapping's values with a named `Literal`."


class _Lookup(NamedTuple):
    mapping: _Mapping
    node: ast.expr
    receiver: ast.Name


@final
class PreferLiteralMappingValue(Rule):
    id = "prefer-literal-mapping-value"
    code = "SARJ747"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Type a constant mapping's values with a `Literal` when they are fixed tokens fed into a `str` slot.",
        rationale=(
            "A module constant mapping annotated with `str` values that are all identifier-like tokens is a closed "
            "set the annotation hides. When a lookup in it feeds a `str` field, parameter or return of the same "
            "module, that slot erases the set too: a misspelt token type-checks and readers cannot see which "
            "values the slot carries."
        ),
        remediation=(
            "Name the values once as a `Literal` alias or `StrEnum` (reusing an existing one when it already names "
            "them), annotate the mapping's value type with it, and annotate the receiving field, parameter or "
            "return the same way."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks module-level `dict`/`Mapping`/`MappingProxyType` constants (optionally `Final`) whose value "
                "type is annotated `str` and whose value is a dict display (or `MappingProxyType`/`dict` of one) "
                "with at least two distinct string-constant values, each a token such as `udp` or `bb-stepup:sms-otp`."
                " Unannotated constants and mappings to free text are skipped."
            ),
            (
                "A lookup is `M[key]`, `M.get(key)`, `M.get(key, None)` or `M.get(key, <token>)`; other `.get` "
                "defaults make the result open. It reports when a lookup is a keyword argument to a same-module "
                "class whose field is annotated `str`/`str | None`, an argument to a same-module function whose "
                "parameter is annotated so, or the return value of a function whose return is annotated so."
            ),
            (
                "It gives a warning when a lookup, or a local assigned once from it, is the value of a constant key "
                "in a dict display, or the level of a `.log(...)` call on a mapping to log level names. The key must "
                "be lowercase words and not name open text, an id, model, language, country, currency, file, path or "
                "similar, the mapping has at most 20 values, and the module never copies it or passes it on whole."
            ),
            (
                "Every other same-module value reaching that slot (call arguments, the field default, other "
                "returns) must be a token string, `None` or another such lookup. Open-text slot names (label, "
                "message, name, text, title and similar) are skipped. Producers in other modules are not seen. "
                "Tests and generated files are skipped."
            ),
        ),
        examples={
            "token-values-into-str-field": RuleExample(
                title="Channel tokens from a constant mapping feed a `str` field",
                outcome=ExampleOutcome.MATCH,
                files={"app/delivery.py": _MATCH},
                focus_path="app/delivery.py",
                expected_count=1,
                public=True,
            ),
            "literal-mapping-values": RuleExample(
                title="The mapping and the field name the closed set; labels stay `str`",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/delivery.py": _NO_MATCH},
                focus_path="app/delivery.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated or is_test_path(context.path) or context.path.suffix == ".pyi":
            return []
        mappings = _token_mappings(tree)
        if not mappings:
            return []
        lookups = _bound_lookups(context, list(_lookups(tree, mappings, index=context.node_index)), mappings)
        if not lookups:
            return []
        sinks = _Sinks(tree, context, lookups)
        findings: list[Diagnostic] = []
        reported: set[str] = set()
        for mapping, sink in (
            *((mapping, sinks.closed_sink(node)) for node, mapping in lookups.items()),
            *((mapping, sinks.untyped_sink(node, mapping)) for node, mapping in lookups.items()),
        ):
            name = mapping.node.id
            if sink is None or name in reported or context.suppressions.is_suppressed(mapping.node.lineno, self.code):
                continue
            reported.add(name)
            values = sorted(mapping.values)
            shown = ", ".join(f'"{value}"' for value in values[:_PREVIEW]) + (", ..." if len(values) > _PREVIEW else "")
            findings.append(
                Diagnostic(
                    context.path,
                    mapping.node.lineno,
                    mapping.node.col_offset + 1,
                    self.code,
                    f"`{name}` maps to {len(values)} fixed tokens ({shown}) typed `str` and feeds {sink.problem()}",
                    severity=Severity.WARNING if isinstance(sink, _UntypedSink) else Severity.ERROR,
                )
            )
        return sorted(findings, key=lambda item: (item.line, item.col))


def _token_mappings(tree: ast.Module) -> dict[str, _Mapping]:
    assigned = Counter(name for statement in tree.body for name in _assigned_names(statement))
    declared = (_declared_mapping(statement) for statement in tree.body)
    return {mapping.node.id: mapping for mapping in declared if mapping is not None and assigned[mapping.node.id] == 1}


def _assigned_names(statement: ast.stmt) -> Iterator[str]:
    match statement:
        case ast.AnnAssign(target=ast.Name(id=name)) | ast.AugAssign(target=ast.Name(id=name)):
            yield name
        case ast.Assign(targets=targets):
            for target in targets:
                yield from (node.id for node in walk_ast(target) if isinstance(node, ast.Name))
        case _:
            return


def _declared_mapping(statement: ast.stmt) -> _Mapping | None:
    match statement:
        case ast.AnnAssign(target=ast.Name() as target, annotation=annotation, value=ast.expr() as value) if (
            _str_value_type(annotation)
        ):
            display = _display(value)
        case _:
            return None
    if display is None or None in display.keys:
        return None
    values = fixed_tokens(display)
    return _Mapping(target, values) if values else None


def fixed_tokens(display: ast.Dict) -> frozenset[str]:
    tokens = [_token(item) for item in display.values]
    values = frozenset(token for token in tokens if token is not None)
    return values if len(values) >= _MIN_VALUES and None not in tokens else frozenset()


def _str_value_type(annotation: ast.expr) -> bool:
    match annotation:
        case ast.Subscript(value=head, slice=inner) if terminal_name(head) == "Final":
            return _str_value_type(inner)
        case ast.Subscript(value=head, slice=ast.Tuple(elts=[_, ast.Name(id="str")])):
            return terminal_name(head) in _MAPPING_TYPES
        case _:
            return False


def _display(value: ast.expr) -> ast.Dict | None:
    match value:
        case ast.Dict():
            return value
        case ast.Call(func=func, args=[ast.Dict() as inner], keywords=[]) if terminal_name(func) in _MAPPING_FACTORIES:
            return inner
        case _:
            return None


def _token(node: ast.expr | None) -> str | None:
    match node:
        case ast.Constant(value=str(value)) if len(value) <= _MAX_TOKEN and _TOKEN.fullmatch(value):
            return value
        case _:
            return None


def _lookups(
    tree: ast.Module, mappings: Mapping[str, _Mapping], *, index: NodeIndex | None = None
) -> Iterator[_Lookup]:
    nodes = walk_ast(tree) if index is None else index.query((ast.Call, ast.Subscript))
    for node in nodes:
        if (
            isinstance(node, ast.expr)
            and (receiver := _lookup_receiver(node)) is not None
            and (mapping := mappings.get(receiver.id)) is not None
        ):
            yield _Lookup(mapping, node, receiver)


def _lookup_receiver(node: ast.expr) -> ast.Name | None:
    match node:
        case ast.Subscript(value=ast.Name() as receiver, ctx=ast.Load()):
            return receiver
        case ast.Call(func=ast.Attribute(value=ast.Name() as receiver, attr="get"), args=[_], keywords=[]):
            return receiver
        case ast.Call(func=ast.Attribute(value=ast.Name() as receiver, attr="get"), args=[_, default], keywords=[]) if (
            _closed_constant(default)
        ):
            return receiver
        case _:
            return None


def _bound_lookups(
    context: PythonFileContext, lookups: Sequence[_Lookup], mappings: Mapping[str, _Mapping]
) -> dict[ast.expr, _Mapping]:
    if not lookups:
        return {}
    inventory = context.binding_inventory
    ambiguous = {
        name
        for bindings in inventory.bindings.values()
        for name, sites in bindings.items()
        if (mapping := mappings.get(name)) is not None and sites != (mapping.node,)
    }

    def resolves(receiver: ast.Name, mapping: _Mapping) -> bool:
        return receiver.id not in ambiguous or context.runtime_bindings.lookup(
            inventory.scope(receiver), receiver.id
        ) == (mapping.node,)

    parents = context.parents
    written = {
        name
        for name, mapping in mappings.items()
        if any(
            _mapping_write(receiver, parents) and resolves(receiver, mapping)
            for receiver in inventory.reads.get(name, ())
        )
    }
    return {
        lookup.node: lookup.mapping
        for lookup in lookups
        if lookup.receiver.id not in written and resolves(lookup.receiver, lookup.mapping)
    }


def _mapping_write(receiver: ast.Name, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parents.get(receiver):
        case ast.Subscript(value=value, ctx=ast.Store() | ast.Del()):
            return value is receiver
        case ast.AugAssign(target=target):
            return target is receiver
        case ast.Attribute(value=value, attr=method) as attribute if value is receiver and method in _MAPPING_WRITES:
            call = parents.get(attribute)
            return isinstance(call, ast.Call) and call.func is attribute
        case _:
            return False


def _closed_constant(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=None):
            return True
        case _:
            return _token(node) is not None


class _Sinks:
    def __init__(self, tree: ast.Module, context: PythonFileContext, lookups: Mapping[ast.expr, _Mapping]) -> None:
        self._inventory = context.binding_inventory
        self._parents = context.parents
        self._lookups = lookups
        self._classes: Mapping[str, ast.ClassDef] = {
            node.name: node for node in tree.body if isinstance(node, ast.ClassDef)
        }
        self._functions: Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef] = {
            node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self._calls: dict[str, list[ast.Call]] = {}
        for node in context.nodes(ast.Call):
            if isinstance(node.func, ast.Name):
                self._calls.setdefault(node.func.id, []).append(node)

    def closed_sink(self, lookup: ast.expr) -> _Sink | None:
        match self._parents.get(lookup):
            case ast.keyword(arg=str(slot)) as keyword:
                match self._parents.get(keyword):
                    case ast.Call(func=ast.Name(id=callee)):
                        return self._keyword_sink(callee, slot)
                    case _:
                        return None
            case ast.Call(func=ast.Name(id=callee), args=args) if lookup in args:
                return self._positional_sink(callee, args.index(lookup))
            case ast.Return():
                return self._return_sink(lookup)
            case _:
                return None

    def untyped_sink(self, lookup: ast.expr, mapping: _Mapping) -> _UntypedSink | None:
        if not all(self._reads_without_sharing(read) for read in self._inventory.reads.get(mapping.node.id, ())):
            return None
        return next(
            (
                sink
                for node in (lookup, *self._local_reads(lookup))
                if (sink := self._untyped_target(node, lookup, mapping)) is not None
            ),
            None,
        )

    def _reads_without_sharing(self, read: ast.Name) -> bool:
        match self._parents.get(read):
            case ast.Subscript(value=value):
                return value is read
            case ast.Attribute(attr=attr):
                return attr in _ENTRY_READS
            case ast.Compare() | ast.For() | ast.comprehension():
                return True
            case _:
                return False

    def _untyped_target(self, node: ast.expr, lookup: ast.expr, mapping: _Mapping) -> _UntypedSink | None:
        match self._parents.get(node):
            case ast.Dict(keys=keys, values=values) if node in values:
                match keys[values.index(node)]:
                    case ast.Constant(value=str(key)) if _record_key(key) and len(mapping.values) <= _MAX_RECORD_VALUES:
                        return _UntypedSink(f'the "{key}" value of a dict')
                    case _:
                        return None
            case ast.Call(func=ast.Attribute(attr="log"), args=[level, *_]) if (
                level is node and mapping.values | _default_token(lookup) <= _LOG_LEVELS
            ):
                return _UntypedSink("a `log` call's level")
            case _:
                return None

    def _local_reads(self, lookup: ast.expr) -> Sequence[ast.Name]:
        match self._parents.get(lookup):
            case (
                ast.Assign(targets=[ast.Name() as target])
                | ast.AnnAssign(target=ast.Name() as target)
                | ast.NamedExpr(target=ast.Name() as target)
            ):
                scope = self._inventory.scope(target)
            case _:
                return ()
        if (
            not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef))
            or target.id in self._inventory.external_bindings
            or self._inventory.bindings.get(scope, {}).get(target.id) != (target,)
        ):
            return ()
        return [read for read in self._inventory.reads.get(target.id, ()) if self._inventory.scope(read) is scope]

    def _keyword_sink(self, callee: str, slot: str) -> _Sink | None:
        if (function := self._functions.get(callee)) is not None:
            if any(parameter.arg == slot for parameter in function.args.posonlyargs):
                return None
            return self._parameter_sink(function, slot)
        owner = self._classes.get(callee)
        field = None if owner is None or _OPEN_SLOT.search(slot) else _field(owner, slot)
        if field is None or not _str_slot(field.annotation) or not self._closed(field_default(field.value)):
            return None
        calls = self._calls.get(callee, [])
        if any(call.args or _unpacks(call) for call in calls):
            return None
        values = [item.value for call in calls for item in call.keywords if item.arg == slot]
        return _Sink(callee, slot) if all(self._closed(value) for value in values) else None

    def _positional_sink(self, callee: str, position: int) -> _Sink | None:
        function = self._functions.get(callee)
        positional = [] if function is None else _positional(function)
        if function is None or position >= len(positional):
            return None
        return self._parameter_sink(function, positional[position])

    def _parameter_sink(self, function: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> _Sink | None:
        arguments = function.args
        parameters = parameters_with_defaults(arguments)
        index = next((index for index, item in enumerate(parameters) if item.parameter.arg == name), None)
        if index is None or not _str_slot(parameters[index].parameter.annotation) or _OPEN_SLOT.search(name):
            return None
        calls = self._calls.get(function.name, [])
        if any(_unpacks(call) for call in calls):
            return None
        keyword = name if index >= len(arguments.posonlyargs) else None
        position = index if index < len(arguments.posonlyargs) + len(arguments.args) else None
        default = parameters[index].default
        closed = all(self._closed(_argument(call, position, keyword, default)) for call in calls)
        return _Sink(function.name, name) if closed else None

    def _return_sink(self, lookup: ast.expr) -> _Sink | None:
        function = self._enclosing_function(lookup)
        if function is None or not _str_slot(function.returns):
            return None
        closed = all(self._closed(node.value) for node in _own_returns(function))
        return _Sink(function.name, None) if closed else None

    def _closed(self, node: ast.expr | None) -> bool:
        return node is None or _closed_constant(node) or node in self._lookups

    def _enclosing_function(self, node: ast.AST) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
        current = self._parents.get(node)
        while current is not None and not isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            current = self._parents.get(current)
        return current if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)) else None


def _record_key(key: str) -> bool:
    return bool(_RECORD_KEY.fullmatch(key)) and not (_OPEN_SLOT.search(key) or _OPEN_KEY.search(key))


def _default_token(lookup: ast.expr) -> frozenset[str]:
    match lookup:
        case ast.Call(args=[_, ast.Constant(value=str(default))]):
            return frozenset({default})
        case _:
            return frozenset()


def _field(owner: ast.ClassDef, slot: str) -> ast.AnnAssign | None:
    for item in owner.body:
        match item:
            case ast.AnnAssign(target=ast.Name(id=name)) if name == slot:
                return item
            case _:
                pass
    return None


def _str_slot(annotation: ast.expr | None) -> bool:
    match annotation:
        case ast.Name(id="str"):
            return True
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return (_str_slot(left) and _is_none(right)) or (_is_none(left) and _str_slot(right))
        case ast.Subscript(value=head, slice=inner) if terminal_name(head) == "Optional":
            return _str_slot(inner)
        case ast.Subscript(value=head, slice=ast.Tuple(elts=[left, right])) if terminal_name(head) == "Union":
            return (_str_slot(left) and _is_none(right)) or (_is_none(left) and _str_slot(right))
        case ast.Subscript(value=head, slice=ast.Tuple(elts=[first, *_])) if terminal_name(head) == "Annotated":
            return _str_slot(first)
        case _:
            return False


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _unpacks(call: ast.Call) -> bool:
    return any(isinstance(item, ast.Starred) for item in call.args) or any(item.arg is None for item in call.keywords)


def _positional(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    return [item.arg for item in (*function.args.posonlyargs, *function.args.args)]


def _argument(call: ast.Call, position: int | None, keyword: str | None, default: ast.expr | None) -> ast.expr | None:
    if position is not None and position < len(call.args):
        return call.args[position]
    if keyword is None:
        return default
    return next((item.value for item in call.keywords if item.arg == keyword), default)


def _own_returns(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.Return]:
    pending: list[ast.AST] = list(function.body)
    while pending:
        match pending.pop():
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                continue
            case ast.Return() as node:
                yield node
            case node:
                pending.extend(child_nodes(node))
