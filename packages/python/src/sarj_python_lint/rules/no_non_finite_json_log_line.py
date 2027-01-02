import ast
import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, final, override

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
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._imports import TYPING_SOURCES, ambiguous_import_names
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_WRITERS: Final = frozenset({"json.dump", "json.dumps"})
_ENCODER: Final = "json.JSONEncoder"
_LOGURU_SOURCES: Final = frozenset({"loguru"})
_LOGURU_CHAIN_METHODS: Final = frozenset({"bind", "contextualize", "opt", "patch"})
_LOGURU_MESSAGE: Final = "loguru.Message"
_LOGURU_RECORD: Final = "loguru.Record"
_RECORDS: Final = frozenset({_LOGURU_MESSAGE, _LOGURU_RECORD, "logging.LogRecord"})
_ENCODING_METHODS: Final = frozenset({"__init__", "encode", "iterencode"})
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_PAIR_LEN: Final = 2
_MAX_RESOLVE_DEPTH: Final = 5
_DIRECT_STREAMS: Final = frozenset(
    {
        "sys.__stderr__",
        "sys.__stderr__.write",
        "sys.__stdout__",
        "sys.__stdout__.write",
        "sys.stderr",
        "sys.stderr.write",
        "sys.stdout",
        "sys.stdout.write",
    }
)
_PATH_CONSTRUCTORS: Final = frozenset(
    {
        "pathlib.Path",
        "pathlib.PosixPath",
        "pathlib.PurePath",
        "pathlib.PurePosixPath",
        "pathlib.PureWindowsPath",
        "pathlib.WindowsPath",
    }
)
_PATH_METHODS: Final = frozenset(
    {"absolute", "expanduser", "joinpath", "resolve", "with_name", "with_stem", "with_suffix"}
)
_RAW_STREAM_CONSTRUCTORS: Final = frozenset(
    {
        "builtins.open",
        "codecs.open",
        "io.BufferedWriter",
        "io.BytesIO",
        "io.StringIO",
        "io.TextIOWrapper",
        "io.open",
        "os.fdopen",
        "tempfile.NamedTemporaryFile",
    }
)
_HANDLER_CONSTRUCTORS: Final = frozenset(
    {
        "logging.FileHandler",
        "logging.StreamHandler",
        "logging.handlers.DatagramHandler",
        "logging.handlers.HTTPHandler",
        "logging.handlers.MemoryHandler",
        "logging.handlers.NTEventLogHandler",
        "logging.handlers.QueueHandler",
        "logging.handlers.RotatingFileHandler",
        "logging.handlers.SocketHandler",
        "logging.handlers.SysLogHandler",
        "logging.handlers.TimedRotatingFileHandler",
        "logging.handlers.WatchedFileHandler",
    }
)
_DIRECT_SINK_CONSTRUCTORS: Final = (
    _PATH_CONSTRUCTORS | _RAW_STREAM_CONSTRUCTORS | _HANDLER_CONSTRUCTORS | frozenset({"os.fspath", "os.path.join"})
)
_RAW_STREAM_QUALIFIED_TYPES: Final = frozenset(
    {
        "io.BufferedWriter",
        "io.BytesIO",
        "io.StringIO",
        "io.TextIOBase",
        "io.TextIOWrapper",
        "typing.IO",
        "typing.TextIO",
        "typing_extensions.IO",
        "typing_extensions.TextIO",
    }
)
_PATH_QUALIFIED_TYPES: Final = frozenset(
    {
        "os.PathLike",
        "pathlib.Path",
        "pathlib.PosixPath",
        "pathlib.PurePath",
        "pathlib.PurePosixPath",
        "pathlib.PureWindowsPath",
        "pathlib.WindowsPath",
    }
)
_HANDLER_QUALIFIED_TYPES: Final = _HANDLER_CONSTRUCTORS | frozenset({"logging.Handler"})
_DIRECT_SINK_QUALIFIED_TYPES: Final = _RAW_STREAM_QUALIFIED_TYPES | _PATH_QUALIFIED_TYPES | _HANDLER_QUALIFIED_TYPES
_PATH_CLASSMETHODS: Final = frozenset({"cwd", "home"})
_PATH_STR_METHODS: Final = frozenset({"as_posix", "as_uri"})
_TYPING_OPTIONAL_FINAL: Final = frozenset(
    {"typing.Final", "typing.Optional", "typing_extensions.Final", "typing_extensions.Optional"}
)
_TYPING_ANNOTATED: Final = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_TYPING_UNION: Final = frozenset({"typing.Union", "typing_extensions.Union"})
_ENVELOPE_PRIMARY: Final = "severity"
_ENVELOPE_SECONDARY: Final = frozenset(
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
_OPEN_MAPPING_NAMES: Final = frozenset(
    {
        "Any",
        "ChainMap",
        "DefaultDict",
        "Dict",
        "Mapping",
        "MappingProxyType",
        "MutableMapping",
        "OrderedDict",
        "UserDict",
        "defaultdict",
        "dict",
        "object",
    }
)
_EXPLICIT_MAPPING_CONTAINERS: Final = _OPEN_MAPPING_NAMES - {"Any", "object"}
_SAFE_SCALARS: Final = frozenset(
    {
        "Literal",
        "LiteralString",
        "None",
        "Path",
        "PurePath",
        "UUID",
        "bool",
        "bytearray",
        "bytes",
        "date",
        "datetime",
        "int",
        "str",
        "time",
        "timedelta",
    }
)
_SAFE_CONVERTERS: Final = frozenset({"bool", "int", "len", "repr", "str"})
_SEQUENCE_CONTAINERS: Final = frozenset(
    {
        "AbstractSet",
        "Collection",
        "FrozenSet",
        "Iterable",
        "List",
        "MutableSequence",
        "MutableSet",
        "Sequence",
        "Set",
        "Tuple",
        "frozenset",
        "list",
        "set",
        "tuple",
    }
)
_MESSAGE: Final = (
    "This log line becomes invalid JSON when a field holds NaN or an infinity, because Python writes them as `NaN` and "
    "`Infinity`. The log reader then loses the severity and every field of the record. Turn those numbers into text "
    "first, for example with `json.loads(json.dumps(entry, default=str), parse_constant=str)`, and write the line with "
    "`allow_nan=False`. That option alone raises `ValueError` and loses the record."
)
_REJECTED = """\
import json
import logging


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({**vars(record), "severity": record.levelname}, default=str)
"""
_ACCEPTED = """\
import json
import logging


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {**vars(record), "severity": record.levelname}
        try:
            return json.dumps(entry, default=str, allow_nan=False)
        except ValueError:
            without_bare_nan = json.loads(json.dumps(entry, default=str), parse_constant=str)
            return json.dumps(without_bare_nan, allow_nan=False)
"""


@dataclass(frozen=True, slots=True)
class _ModuleTypes:
    aliases: Mapping[str, ast.expr]
    return_annotations: Mapping[str, ast.expr]
    method_returns: Mapping[ast.ClassDef, Mapping[str, ast.expr]]


@dataclass(frozen=True, slots=True)
class _EnvelopeSnapshot:
    closed_dicts: frozenset[str]
    open_vars: frozenset[str]
    envelope_vars: frozenset[str]
    open_envelope_vars: frozenset[str]
    literal_keys: Mapping[str, frozenset[str]]


@dataclass(frozen=True, slots=True)
class _EnvelopeInfo:
    is_envelope: bool
    is_open: bool
    is_closed: bool


@dataclass(frozen=True, slots=True)
class _Position:
    line: int
    col: int


@dataclass(frozen=True, slots=True)
class _BindingInfo:
    value: ast.expr | None
    annotation: ast.expr | None


@dataclass(frozen=True, slots=True)
class _HandlerSpec:
    sink: ast.expr | None
    serialize: ast.expr | None


@dataclass(slots=True)
class _FileAnalysis:
    context: PythonFileContext
    module_types: _ModuleTypes
    call_states: dict[ast.FunctionDef | ast.AsyncFunctionDef, dict[ast.Call, _EnvelopeSnapshot]]
    annotation_shadowed: frozenset[str] = frozenset()


@dataclass(slots=True)
class _EnvelopeState:
    closed_dicts: set[str]
    open_vars: set[str]
    envelope_vars: set[str]
    open_envelope_vars: set[str]
    literal_keys: dict[str, frozenset[str]]

    def copy(self) -> Self:
        return type(self)(
            closed_dicts=set(self.closed_dicts),
            open_vars=set(self.open_vars),
            envelope_vars=set(self.envelope_vars),
            open_envelope_vars=set(self.open_envelope_vars),
            literal_keys=dict(self.literal_keys),
        )

    def snapshot(self) -> _EnvelopeSnapshot:
        return _EnvelopeSnapshot(
            closed_dicts=frozenset(self.closed_dicts),
            open_vars=frozenset(self.open_vars),
            envelope_vars=frozenset(self.envelope_vars),
            open_envelope_vars=frozenset(self.open_envelope_vars),
            literal_keys=dict(self.literal_keys),
        )


@dataclass(slots=True)
class _WalkContext:
    function: ast.FunctionDef | ast.AsyncFunctionDef
    owner_class: ast.ClassDef | None
    module_types: _ModuleTypes
    calls_by_stmt: Mapping[ast.stmt, Sequence[ast.Call]]
    snapshots: dict[ast.Call, _EnvelopeSnapshot]


@final
class NoNonFiniteJsonLogLine(Rule):
    id = "no-non-finite-json-log-line"
    code = "SARJ868"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not let a log sink write NaN or Infinity into a JSON line.",
        rationale=(
            "`json.dumps` writes a float NaN or infinity as `NaN` or `Infinity`, which JSON does not allow. A log "
            "collector that parses strictly keeps such a line as plain text, so an error loses its severity, its "
            "correlation ids and its place in every filter and alert. One ratio with an empty denominator or one "
            "`math.inf` default is enough, and the code that logged it sees nothing wrong."
        ),
        remediation=(
            "Write the line with `allow_nan=False`, after turning the numbers into text. "
            "`json.loads(json.dumps(entry, default=str), parse_constant=str)` does that at any depth; do it for every "
            "line, or only on `ValueError` where logging is hot. `allow_nan=False` alone trades a broken line for a "
            "lost one."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks `json.dump` and `json.dumps` inside a function that has a parameter annotated `logging.LogRecord` or `loguru.Message`, a direct JSON log writer that writes a dict with `severity` and another standard envelope key (`message`, `event`, `time`, `timestamp`, `logger`, `logger_name` or `logging.googleapis.com/*`) plus open-ended unpacked or merged fields to a stream or `print`, a `json.JSONEncoder(default=...)` created at module or class level in a file that has a Loguru sink, and Loguru `logger.add(..., serialize=True)` or `logger.configure(handlers=[...])` when the sink is a stream, file path or `logging.Handler`.",
            "A helper in the same file is checked when it writes one of its parameters to a stream or `print` and either passes `default=` or `cls=` when called by a `logging.LogRecord`, `loguru.Message` or `loguru.Record` function, or receives an open-ended `severity` envelope dict from a caller in the same file. Helpers in other files, and calls through a second helper, are not followed.",
            "A call counts only when its fields are open-ended: it passes `default=` or `cls=` in a typed sink, unpacks or merges open-ended float-capable fields into a `severity` envelope, writes directly through Loguru's built-in `serialize=True`, or is in a Loguru sink and the payload is not a dict literal. Closed dict literals, custom non-mapping types (such as a `TypedDict`), mappings whose values are strictly non-float primitives (`str`, `int`, `bool`, `None`), and dumps that go straight into `json.loads` are accepted.",
            "An encoder class is followed only when the same file defines it and it does not override `encode`, `iterencode` or `__init__`. Options passed through `**` are accepted.",
            "Custom callable sinks passed to Loguru's `serialize=True` are checked through their own `loguru.Message` function. Other JSON libraries, tests and generated files are excluded.",
        ),
        examples={
            "formatter-writes-nan": RuleExample(
                title="A formatter writes whatever number a field holds",
                outcome=ExampleOutcome.MATCH,
                files={"app/logs.py": _REJECTED},
                focus_path="app/logs.py",
                expected_count=1,
                public=True,
            ),
            "formatter-replaces-nan": RuleExample(
                title="The record is still written, with the number as text",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/logs.py": _ACCEPTED},
                focus_path="app/logs.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        has_json = "json" in context.symbol_source
        has_loguru_serialize = "loguru" in context.symbol_source and "serialize" in context.symbol_source
        if (
            (not has_json and not has_loguru_serialize)
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
        ):
            return []
        shadowed: frozenset[str] = ambiguous_import_names(context) if has_loguru_serialize else frozenset()
        annotation_shadowed: frozenset[str] = (
            _annotation_shadowed_names(context) if has_loguru_serialize else frozenset()
        )
        analysis = _FileAnalysis(
            context=context,
            module_types=_collect_module_types(context.tree),
            call_states={},
            annotation_shadowed=annotation_shadowed,
        )
        diagnostics: list[Diagnostic] = []
        seen_positions: set[_Position] = set()
        for call in context.nodes(ast.Call):
            if has_json and _writes_non_finite_numbers(call, analysis):
                _record_diagnostic(
                    diagnostics, seen_positions, node=call, call_lineno=call.lineno, context=context, code=self.code
                )
            if has_loguru_serialize:
                for target in _non_finite_loguru_serialize_nodes(call, analysis, shadowed):
                    _record_diagnostic(
                        diagnostics,
                        seen_positions,
                        node=target,
                        call_lineno=call.lineno,
                        context=context,
                        code=self.code,
                    )
        diagnostics.sort(key=lambda item: (item.line, item.col))
        return diagnostics


def _writes_non_finite_numbers(call: ast.Call, analysis: _FileAnalysis) -> bool:
    context = analysis.context
    options = {item.arg: item.value for item in call.keywords}
    if not _allows_non_finite(options):
        return False
    name = context.imports.resolved_qualified_name(call.func)
    functions = list(_enclosing_functions(call, context))
    if name == _ENCODER:
        return not functions and "default" in options and _has_loguru_sink(context)
    if (
        name not in _WRITERS
        or _is_read_back(call, context)
        or ("cls" in options and not _keeps_number_encoding(options["cls"], context))
        or not functions
    ):
        return False
    return _call_writes_open_log_line(call, options, functions[0], functions, analysis)


def _allows_non_finite(options: Mapping[str | None, ast.expr]) -> bool:
    match options.get("allow_nan"):
        case None | ast.Constant(value=True) if None not in options:
            return True
        case _:
            return False


def _call_writes_open_log_line(
    call: ast.Call,
    options: Mapping[str | None, ast.expr],
    innermost: ast.FunctionDef | ast.AsyncFunctionDef,
    functions: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
    analysis: _FileAnalysis,
) -> bool:
    context = analysis.context
    records = {record for function in functions for record in _record_types(function, context)} - {_LOGURU_RECORD}
    has_open_option = "cls" in options or "default" in options
    typed_sink = bool(records) and (
        has_open_option or (_LOGURU_MESSAGE in records and not _is_dict_literal(call, context))
    )
    direct_envelope = (bool(records) or _writes_stream_directly(innermost, context)) and _call_serializes_open_envelope(
        call, options, innermost, analysis
    )
    return (
        typed_sink
        or direct_envelope
        or (has_open_option and _writes_entry_of_a_sink(call, options, innermost, context))
        or _writes_open_envelope_of_caller(call, options, innermost, analysis)
    )


def _serialized_payload(call: ast.Call, options: Mapping[str | None, ast.expr]) -> ast.expr | None:
    if call.args:
        return call.args[0]
    return options.get("obj")


def _enclosing_functions(node: ast.AST, context: PythonFileContext) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    scope = context.binding_inventory.scope(node)
    while scope is not None:
        if isinstance(scope, _FUNCTIONS):
            yield scope
        scope = context.binding_inventory.scope(scope)


def _record_types(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> Iterator[str]:
    for parameter in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
        match parameter.annotation:
            case ast.Constant(value=str() as text) if text.isidentifier():
                annotation: ast.expr | None = ast.Name(id=text)
            case annotation:
                pass
        if annotation is None:
            continue
        name = context.annotation_imports.resolved_qualified_name(annotation)
        if name in _RECORDS:
            yield name


def _writes_entry_of_a_sink(
    call: ast.Call,
    options: Mapping[str | None, ast.expr],
    helper: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
) -> bool:
    if _serialized_parameter_name(call, options, helper) is None or not _writes_stream_anywhere(helper, context):
        return False
    return any(
        _calls_helper(node, helper, context)
        and any(any(_record_types(function, context)) for function in _enclosing_functions(node, context))
        for node in context.nodes(ast.Call)
    )


def _writes_open_envelope_of_caller(
    call: ast.Call,
    options: Mapping[str | None, ast.expr],
    helper: ast.FunctionDef | ast.AsyncFunctionDef,
    analysis: _FileAnalysis,
) -> bool:
    context = analysis.context
    if (param_name := _serialized_parameter_name(call, options, helper)) is None or not _writes_stream_anywhere(
        helper, context
    ):
        return False
    param_index = _positional_parameter_index(helper, param_name, context)
    for caller_call in context.nodes(ast.Call):
        caller_scope = context.binding_inventory.scope(caller_call)
        if (
            not _calls_helper(caller_call, helper, context)
            or not isinstance(caller_scope, _FUNCTIONS)
            or (arg_expr := _argument_for_parameter(caller_call, param_name, param_index)) is None
        ):
            continue
        if _call_receives_open_envelope(caller_call, arg_expr, caller_scope, analysis):
            return True
    return False


def _serialized_parameter_name(
    call: ast.Call, options: Mapping[str | None, ast.expr], helper: ast.FunctionDef | ast.AsyncFunctionDef
) -> str | None:
    parameters = {item.arg for item in (*helper.args.posonlyargs, *helper.args.args, *helper.args.kwonlyargs)}
    match _serialized_payload(call, options):
        case ast.Name(id=name) if name in parameters:
            return name
        case _:
            return None


def _positional_parameter_index(
    helper: ast.FunctionDef | ast.AsyncFunctionDef, param_name: str, context: PythonFileContext
) -> int | None:
    positional = [*helper.args.posonlyargs, *helper.args.args]
    if isinstance(context.parents.get(helper), ast.ClassDef) and positional and positional[0].arg in {"self", "cls"}:
        positional = positional[1:]
    return next((index for index, param in enumerate(positional) if param.arg == param_name), None)


def _argument_for_parameter(call: ast.Call, param_name: str, param_index: int | None) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == param_name:
            return kw.value
    if param_index is not None and param_index < len(call.args):
        return call.args[param_index]
    return None


def _writes_stream_directly(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    return any(
        _is_write(node, context) and context.binding_inventory.scope(node) is function
        for node in context.nodes(ast.Call)
    )


def _writes_stream_anywhere(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    return any(
        _is_write(node, context) and function in _enclosing_functions(node, context) for node in context.nodes(ast.Call)
    )


def _is_write(node: ast.AST, context: PythonFileContext) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(attr="write")) | ast.Call(func=ast.Name(id="print")):
            return True
        case ast.Call(func=function):
            return context.imports.resolved_qualified_name(function) == "json.dump"
        case _:
            return False


def _calls_helper(call: ast.Call, helper: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    owner = context.parents.get(helper)
    match call.func:
        case ast.Name(id=name) if name == helper.name and isinstance(owner, ast.Module):
            inventory = context.binding_inventory
            scope = inventory.scope(call)
            while scope is not None and scope is not owner:
                if name in inventory.bindings.get(scope, {}):
                    return False
                scope = inventory.scope(scope)
            return list(inventory.bindings.get(owner, {}).get(name, ())) == [helper]
        case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name) if name == helper.name:
            return isinstance(owner, ast.ClassDef) and any(
                context.parents.get(function) is owner for function in _enclosing_functions(call, context)
            )
        case _:
            return False


def _is_read_back(call: ast.Call, context: PythonFileContext) -> bool:
    match context.parents.get(call):
        case ast.Call(func=reader, args=[text, *_]) if text is call:
            return context.imports.resolved_qualified_name(reader) == "json.loads"
        case _:
            return False


def _has_loguru_sink(context: PythonFileContext) -> bool:
    return any(_LOGURU_MESSAGE in _record_types(function, context) for function in context.nodes(*_FUNCTIONS))


def _keeps_number_encoding(encoder: ast.expr, context: PythonFileContext) -> bool:
    if context.imports.resolved_qualified_name(encoder) == _ENCODER:
        return True
    if not isinstance(encoder, ast.Name) or context.tree is None:
        return False
    match context.binding_inventory.bindings.get(context.tree, {}).get(encoder.id, ()):
        case [ast.ClassDef(bases=[base], body=body)]:
            return context.imports.resolved_qualified_name(base) == _ENCODER and not any(
                isinstance(item, _FUNCTIONS) and item.name in _ENCODING_METHODS for item in body
            )
        case _:
            return False


def _is_dict_literal(call: ast.Call, context: PythonFileContext) -> bool:
    match call.args:
        case [ast.Dict(), *_]:
            return True
        case [ast.Name(id=name) as payload, *_]:
            inventory = context.binding_inventory
            match inventory.bindings.get(inventory.scope(payload), {}).get(name, ()):
                case [ast.Name() as target]:
                    match context.parents.get(target):
                        case ast.Assign(value=ast.Dict()) | ast.AnnAssign(value=ast.Dict()):
                            return True
                        case _:
                            return False
                case _:
                    return False
        case _:
            return False


def _collect_module_types(tree: ast.Module) -> _ModuleTypes:
    aliases: dict[str, ast.expr] = {}
    return_annotations: dict[str, ast.expr] = {}
    def_counts: dict[str, int] = {}
    method_returns: dict[ast.ClassDef, dict[str, ast.expr]] = {}
    _collect_type_statements(tree.body, aliases, return_annotations, def_counts, method_returns)
    unique_returns = {name: ann for name, ann in return_annotations.items() if def_counts.get(name) == 1}
    return _ModuleTypes(aliases=aliases, return_annotations=unique_returns, method_returns=method_returns)


def _collect_type_statements(
    statements: Sequence[ast.stmt],
    aliases: dict[str, ast.expr],
    return_annotations: dict[str, ast.expr],
    def_counts: dict[str, int],
    method_returns: dict[ast.ClassDef, dict[str, ast.expr]],
) -> None:
    for statement in statements:
        match statement:
            case ast.TypeAlias(name=ast.Name(id=name), value=value):
                aliases[name] = value
            case ast.AnnAssign(target=ast.Name(id=name), annotation=ann, value=value) if (
                value is not None and terminal_name(ann) == "TypeAlias"
            ):
                aliases[name] = value
            case ast.Assign(targets=[ast.Name(id=name)], value=(ast.BinOp(op=ast.BitOr()) | ast.Subscript()) as value):
                aliases[name] = value
            case ast.FunctionDef(name=name, returns=returns) | ast.AsyncFunctionDef(name=name, returns=returns):
                def_counts[name] = def_counts.get(name, 0) + 1
                if returns is not None:
                    return_annotations[name] = returns
            case ast.ClassDef() as cls:
                _collect_class_method_returns(cls, method_returns)
            case ast.If(test=test, body=body) if terminal_name(test) == "TYPE_CHECKING":
                _collect_type_statements(body, aliases, return_annotations, def_counts, method_returns)
            case _:
                pass


def _collect_class_method_returns(cls: ast.ClassDef, method_returns: dict[ast.ClassDef, dict[str, ast.expr]]) -> None:
    counts: dict[str, int] = {}
    found: dict[str, ast.expr] = {}
    for item in cls.body:
        match item:
            case ast.FunctionDef(name=name, returns=returns) | ast.AsyncFunctionDef(name=name, returns=returns):
                counts[name] = counts.get(name, 0) + 1
                if returns is not None:
                    found[name] = returns
            case _:
                pass
    unique = {name: ann for name, ann in found.items() if counts.get(name) == 1}
    if unique:
        method_returns[cls] = unique


def _call_serializes_open_envelope(
    call: ast.Call,
    options: Mapping[str | None, ast.expr],
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    analysis: _FileAnalysis,
) -> bool:
    if (payload := _serialized_payload(call, options)) is None:
        return False
    return _call_receives_open_envelope(call, payload, function, analysis)


def _call_receives_open_envelope(
    call: ast.Call,
    expr: ast.expr,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    analysis: _FileAnalysis,
) -> bool:
    if function not in analysis.call_states:
        analysis.call_states[function] = _state_by_call(function, analysis.context, analysis.module_types)
    snapshot = analysis.call_states[function].get(call) or _empty_snapshot()
    owner_class = _enclosing_class(function, analysis.context)
    info = _expr_envelope_info(expr, function, owner_class, snapshot, analysis.module_types)
    return info.is_envelope and info.is_open


def _enclosing_class(
    function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> ast.ClassDef | None:
    parent = context.parents.get(function)
    return parent if isinstance(parent, ast.ClassDef) else None


def _empty_state() -> _EnvelopeState:
    return _EnvelopeState(set(), set(), set(), set(), {})


def _empty_snapshot() -> _EnvelopeSnapshot:
    return _EnvelopeSnapshot(frozenset(), frozenset(), frozenset(), frozenset(), {})


def _merge_states(states: Sequence[_EnvelopeState]) -> _EnvelopeState:
    if not states:
        return _empty_state()
    closed_dicts = set(states[0].closed_dicts)
    open_vars: set[str] = set()
    envelope_vars: set[str] = set()
    open_envelope_vars: set[str] = set()
    merged_keys: dict[str, set[str]] = {}
    for state in states:
        closed_dicts &= state.closed_dicts
        open_vars |= state.open_vars
        envelope_vars |= state.envelope_vars
        open_envelope_vars |= state.open_envelope_vars
        for var, keys in state.literal_keys.items():
            merged_keys.setdefault(var, set()).update(keys)
    return _EnvelopeState(
        closed_dicts=closed_dicts,
        open_vars=open_vars,
        envelope_vars=envelope_vars,
        open_envelope_vars=open_envelope_vars,
        literal_keys={var: frozenset(keys) for var, keys in merged_keys.items()},
    )


def _state_by_call(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    module_types: _ModuleTypes,
) -> dict[ast.Call, _EnvelopeSnapshot]:
    calls_by_stmt: dict[ast.stmt, list[ast.Call]] = {}
    for call in context.nodes(ast.Call):
        if context.binding_inventory.scope(call) is not function:
            continue
        if (owner_stmt := _owning_statement(call, function, context)) is not None:
            calls_by_stmt.setdefault(owner_stmt, []).append(call)
    walk = _WalkContext(
        function=function,
        owner_class=_enclosing_class(function, context),
        module_types=module_types,
        calls_by_stmt=calls_by_stmt,
        snapshots={},
    )
    _walk_block(function.body, _empty_state(), walk)
    return walk.snapshots


def _owning_statement(
    node: ast.AST, function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> ast.stmt | None:
    current = context.parents.get(node)
    while current is not None and current is not function:
        if isinstance(current, ast.stmt):
            return current
        current = context.parents.get(current)
    return None


def _block_terminates(statements: Sequence[ast.stmt]) -> bool:
    return bool(statements) and isinstance(statements[-1], (ast.Return, ast.Raise))


def _walk_block(statements: Sequence[ast.stmt], state: _EnvelopeState, walk: _WalkContext) -> _EnvelopeState:
    current = state
    for stmt in statements:
        snap = current.snapshot()
        for call in walk.calls_by_stmt.get(stmt, ()):
            walk.snapshots[call] = snap
        current = _walk_statement(stmt, current, walk)
    return current


def _walk_statement(stmt: ast.stmt, state: _EnvelopeState, walk: _WalkContext) -> _EnvelopeState:
    match stmt:
        case ast.Assign() | ast.AnnAssign():
            _apply_assignment(stmt, state, walk)
            return state
        case ast.AugAssign():
            _apply_mutation(stmt, state, walk)
            return state
        case ast.Expr(value=ast.Call() as call):
            _apply_mutation(call, state, walk)
            return state
        case ast.If(body=body, orelse=orelse):
            return _walk_if(body, orelse, state, walk)
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return _walk_block(body, state, walk)
        case ast.Try() | ast.TryStar():
            return _walk_try(stmt, state, walk)
        case (
            ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return _walk_loop(body, orelse, state, walk)
        case ast.Match(cases=cases):
            return _walk_match(cases, state, walk)
        case _:
            return state


def _walk_if(
    body: Sequence[ast.stmt], orelse: Sequence[ast.stmt], state: _EnvelopeState, walk: _WalkContext
) -> _EnvelopeState:
    then_state = _walk_block(body, state.copy(), walk)
    else_state = _walk_block(orelse, state.copy(), walk)
    surviving: list[_EnvelopeState] = []
    if not _block_terminates(body):
        surviving.append(then_state)
    if not _block_terminates(orelse):
        surviving.append(else_state)
    return _merge_states(surviving) if surviving else then_state


def _walk_try(stmt: ast.Try | ast.TryStar, state: _EnvelopeState, walk: _WalkContext) -> _EnvelopeState:
    pre_state = state.copy()
    try_state = _walk_block(stmt.body, state.copy(), walk)
    handler_base = _merge_states((pre_state, try_state))
    surviving: list[_EnvelopeState] = []
    if not _block_terminates(stmt.body):
        normal_state = _walk_block(stmt.orelse, try_state, walk)
        if not _block_terminates(stmt.orelse):
            surviving.append(normal_state)
    for handler in stmt.handlers:
        handler_state = _walk_block(handler.body, handler_base.copy(), walk)
        if not _block_terminates(handler.body):
            surviving.append(handler_state)
    joined = _merge_states(surviving) if surviving else try_state
    return _walk_block(stmt.finalbody, joined, walk)


def _walk_loop(
    body: Sequence[ast.stmt], orelse: Sequence[ast.stmt], state: _EnvelopeState, walk: _WalkContext
) -> _EnvelopeState:
    pre_state = state.copy()
    after_first = _merge_states((pre_state, _walk_block(body, state.copy(), walk)))
    if after_first != pre_state:
        after_first = _merge_states((after_first, _walk_block(body, after_first.copy(), walk)))
    return _walk_block(orelse, after_first, walk)


def _walk_match(cases: Sequence[ast.match_case], state: _EnvelopeState, walk: _WalkContext) -> _EnvelopeState:
    surviving = [_walk_block(case.body, state.copy(), walk) for case in cases if not _block_terminates(case.body)]
    for case in cases:
        if _block_terminates(case.body):
            _walk_block(case.body, state.copy(), walk)
    if not _has_irrefutable_case(cases):
        surviving.append(state.copy())
    return _merge_states(surviving) if surviving else state


def _has_irrefutable_case(cases: Sequence[ast.match_case]) -> bool:
    return any(
        case.guard is None and isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None for case in cases
    )


def _apply_assignment(node: ast.Assign | ast.AnnAssign, state: _EnvelopeState, walk: _WalkContext) -> None:
    match node:
        case ast.Assign(targets=[ast.Name(id=name)], value=value):
            declared_non_float = False
        case ast.AnnAssign(target=ast.Name(id=name), annotation=ann, value=value) if value is not None:
            declared_non_float = _is_explicitly_non_float_mapping(ann, walk.module_types.aliases)
        case _:
            return
    snapshot = state.snapshot()
    info = _expr_envelope_info(value, walk.function, walk.owner_class, snapshot, walk.module_types)
    rhs_open = _mapping_expr_is_open(value, walk.function, walk.owner_class, snapshot, walk.module_types)
    keys = _expr_literal_keys(value, snapshot)
    if (declared_non_float and not info.is_open) or not rhs_open:
        state.closed_dicts.add(name)
        state.open_vars.discard(name)
        state.open_envelope_vars.discard(name)
        if info.is_envelope:
            state.envelope_vars.add(name)
        else:
            state.envelope_vars.discard(name)
        state.literal_keys[name] = keys
        return
    state.closed_dicts.discard(name)
    state.open_vars.add(name)
    if info.is_envelope and info.is_open:
        state.envelope_vars.add(name)
        state.open_envelope_vars.add(name)
        state.literal_keys[name] = keys
    else:
        state.envelope_vars.discard(name)
        state.open_envelope_vars.discard(name)
        if keys:
            state.literal_keys[name] = keys
        else:
            state.literal_keys.pop(name, None)


def _apply_mutation(node: ast.Call | ast.AugAssign, state: _EnvelopeState, walk: _WalkContext) -> None:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=target), attr="update"), args=args, keywords=keywords):
            sources = [*args[:1], *(kw.value for kw in keywords if kw.arg is None)]
        case ast.AugAssign(target=ast.Name(id=target), op=ast.BitOr(), value=value):
            sources = [value]
        case _:
            return
    snapshot = state.snapshot()
    merged_keys = state.literal_keys.get(target, frozenset())
    for source in sources:
        merged_keys |= _expr_literal_keys(source, snapshot)
    if merged_keys:
        state.literal_keys[target] = merged_keys
        if _is_envelope_key_set(merged_keys):
            state.envelope_vars.add(target)
    if any(
        _mapping_expr_is_open(source, walk.function, walk.owner_class, snapshot, walk.module_types)
        for source in sources
    ):
        state.closed_dicts.discard(target)
        state.open_vars.add(target)
    if target in state.envelope_vars and target in state.open_vars:
        state.open_envelope_vars.add(target)


def _is_envelope_key_set(keys: frozenset[str]) -> bool:
    return _ENVELOPE_PRIMARY in keys and not keys.isdisjoint(_ENVELOPE_SECONDARY)


def _expr_literal_keys(expr: ast.expr, state: _EnvelopeSnapshot) -> frozenset[str]:
    match expr:
        case ast.Dict(keys=keys, values=values):
            found: set[str] = {k.value for k in keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            for key, value in zip(keys, values, strict=True):
                if key is None:
                    found.update(_expr_literal_keys(value, state))
            return frozenset(found)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _expr_literal_keys(left, state) | _expr_literal_keys(right, state)
        case ast.Name(id=name):
            return state.literal_keys.get(name, frozenset())
        case _:
            return frozenset()


def _expr_envelope_info(
    expr: ast.expr,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    owner_class: ast.ClassDef | None,
    state: _EnvelopeSnapshot,
    module_types: _ModuleTypes,
) -> _EnvelopeInfo:
    match expr:
        case ast.Dict(keys=keys, values=values):
            is_env = _is_envelope_key_set(_expr_literal_keys(expr, state))
            is_open = any(
                key is None and _mapping_expr_is_open(value, function, owner_class, state, module_types)
                for key, value in zip(keys, values, strict=True)
            )
            return _EnvelopeInfo(is_envelope=is_env, is_open=is_open, is_closed=not is_open)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            is_env = _is_envelope_key_set(_expr_literal_keys(expr, state))
            is_open = _mapping_expr_is_open(left, function, owner_class, state, module_types) or _mapping_expr_is_open(
                right, function, owner_class, state, module_types
            )
            return _EnvelopeInfo(is_envelope=is_env, is_open=is_open, is_closed=not is_open)
        case ast.Name(id=name):
            return _EnvelopeInfo(
                is_envelope=name in state.envelope_vars,
                is_open=name in state.open_envelope_vars,
                is_closed=name in state.closed_dicts,
            )
        case _:
            return _EnvelopeInfo(is_envelope=False, is_open=False, is_closed=False)


def _mapping_expr_is_open(
    expr: ast.expr,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    owner_class: ast.ClassDef | None,
    state: _EnvelopeSnapshot,
    module_types: _ModuleTypes,
) -> bool:
    match expr:
        case ast.Dict(keys=keys, values=values):
            return any(
                key is None and _mapping_expr_is_open(value, function, owner_class, state, module_types)
                for key, value in zip(keys, values, strict=True)
            )
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _mapping_expr_is_open(left, function, owner_class, state, module_types) or _mapping_expr_is_open(
                right, function, owner_class, state, module_types
            )
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_mapping_expr_is_open(val, function, owner_class, state, module_types) for val in values)
        case ast.IfExp(body=body, orelse=orelse):
            return _mapping_expr_is_open(body, function, owner_class, state, module_types) or _mapping_expr_is_open(
                orelse, function, owner_class, state, module_types
            )
        case ast.DictComp(value=value_expr, generators=generators):
            return not _iterates_fixed_pairs(generators) and not _expr_is_non_float(value_expr)
        case ast.GeneratorExp(elt=elt, generators=generators):
            return _generator_expr_is_open(elt, generators)
        case ast.Name(id=name):
            return _name_mapping_is_open(name, function, state, module_types)
        case ast.Call():
            return _call_mapping_is_open(expr, owner_class, module_types)
        case _:
            return True


def _generator_expr_is_open(elt: ast.expr, generators: Sequence[ast.comprehension]) -> bool:
    if _iterates_fixed_pairs(generators):
        return False
    match elt:
        case ast.Tuple(elts=[_, value_expr]):
            return not _expr_is_non_float(value_expr)
        case _:
            return True


def _call_mapping_is_open(call: ast.Call, owner_class: ast.ClassDef | None, module_types: _ModuleTypes) -> bool:
    match call.func:
        case ast.Name(id=fn_name) if (ret := module_types.return_annotations.get(fn_name)) is not None:
            return _mapping_type_can_hold_non_finite(ret, module_types.aliases)
        case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=method_name) if (
            owner_class is not None
            and (class_methods := module_types.method_returns.get(owner_class)) is not None
            and (ret := class_methods.get(method_name)) is not None
        ):
            return _mapping_type_can_hold_non_finite(ret, module_types.aliases)
        case _:
            return True


def _name_mapping_is_open(
    name: str,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    state: _EnvelopeSnapshot,
    module_types: _ModuleTypes,
) -> bool:
    if name in state.open_vars or name in state.open_envelope_vars:
        return True
    if name in state.closed_dicts:
        return False
    if function.args.kwarg is not None and function.args.kwarg.arg == name:
        return _type_can_hold_non_finite(function.args.kwarg.annotation, module_types.aliases)
    for param in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
        if param.arg == name:
            return _mapping_type_can_hold_non_finite(param.annotation, module_types.aliases)
    return True


def _expr_is_non_float(expr: ast.expr) -> bool:
    match expr:
        case ast.Constant(value=str() | int() | bool() | None) | ast.JoinedStr():
            return True
        case ast.Call(func=ast.Name(id=fn_name)) if fn_name in _SAFE_CONVERTERS:
            return True
        case _:
            return False


def _iterates_fixed_pairs(generators: Sequence[ast.comprehension]) -> bool:
    for gen in generators:
        match gen.iter:
            case ast.Tuple(elts=elts) | ast.List(elts=elts) if elts and all(
                isinstance(item, ast.Tuple) and len(item.elts) == _PAIR_LEN and isinstance(item.elts[0], ast.Constant)
                for item in elts
            ):
                return True
            case _:
                pass
    return False


def _parse_annotation(ann: ast.expr | None) -> ast.expr | None:
    if isinstance(ann, ast.Constant) and isinstance(ann.value, str):
        with contextlib.suppress(SyntaxError):
            return ast.parse(ann.value, mode="eval").body
        return None
    return ann


def _type_can_hold_non_finite(
    ann: ast.expr | None, aliases: Mapping[str, ast.expr], seen: frozenset[str] = frozenset()
) -> bool:
    if (parsed := _parse_annotation(ann)) is None:
        return True
    match parsed:
        case ast.Constant(value=None):
            return False
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _type_can_hold_non_finite(left, aliases, seen) or _type_can_hold_non_finite(right, aliases, seen)
        case ast.Name(id=name):
            if name in seen:
                return False
            if (aliased := aliases.get(name)) is not None:
                return _type_can_hold_non_finite(aliased, aliases, seen | {name})
            return name not in _SAFE_SCALARS
        case ast.Attribute(attr=name):
            return name not in _SAFE_SCALARS
        case ast.Subscript(value=base, slice=slice_node):
            return _subscript_can_hold_non_finite(base, slice_node, aliases, seen)
        case _:
            return True


def _subscript_elements(slice_node: ast.expr) -> Sequence[ast.expr]:
    return slice_node.elts if isinstance(slice_node, ast.Tuple) else [slice_node]


def _subscript_can_hold_non_finite(
    base: ast.expr, slice_node: ast.expr, aliases: Mapping[str, ast.expr], seen: frozenset[str]
) -> bool:
    match terminal_name(base):
        case "Literal":
            return False
        case "Optional" | "Final":
            return _type_can_hold_non_finite(slice_node, aliases, seen)
        case "Annotated":
            elts = _subscript_elements(slice_node)
            return _type_can_hold_non_finite(elts[0] if elts else slice_node, aliases, seen)
        case "Union":
            return any(_type_can_hold_non_finite(el, aliases, seen) for el in _subscript_elements(slice_node))
        case base_name:
            return _container_subscript_can_hold_non_finite(base_name, slice_node, aliases, seen)


def _container_subscript_can_hold_non_finite(
    base_name: str | None, slice_node: ast.expr, aliases: Mapping[str, ast.expr], seen: frozenset[str]
) -> bool:
    if base_name in _OPEN_MAPPING_NAMES:
        if isinstance(slice_node, ast.Tuple) and len(slice_node.elts) == _PAIR_LEN:
            return _type_can_hold_non_finite(slice_node.elts[1], aliases, seen)
        return True
    if base_name in _SEQUENCE_CONTAINERS:
        return any(
            _type_can_hold_non_finite(el, aliases, seen)
            for el in _subscript_elements(slice_node)
            if not (isinstance(el, ast.Constant) and el.value is Ellipsis)
        )
    if base_name is not None and base_name not in seen and (aliased := aliases.get(base_name)) is not None:
        return _type_can_hold_non_finite(aliased, aliases, seen | {base_name})
    return True


def _mapping_type_can_hold_non_finite(
    ann: ast.expr | None, aliases: Mapping[str, ast.expr], seen: frozenset[str] = frozenset()
) -> bool:
    if (parsed := _parse_annotation(ann)) is None:
        return True
    match parsed:
        case ast.Constant(value=None):
            return False
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _mapping_type_can_hold_non_finite(left, aliases, seen) or _mapping_type_can_hold_non_finite(
                right, aliases, seen
            )
        case ast.Name(id=name):
            if name in seen:
                return False
            if (aliased := aliases.get(name)) is not None:
                return _mapping_type_can_hold_non_finite(aliased, aliases, seen | {name})
            return name in _OPEN_MAPPING_NAMES
        case ast.Attribute(attr=name):
            return name in _OPEN_MAPPING_NAMES
        case ast.Subscript(value=base, slice=slice_node):
            return _mapping_subscript_can_hold_non_finite(base, slice_node, aliases, seen)
        case _:
            return False


def _mapping_subscript_can_hold_non_finite(
    base: ast.expr, slice_node: ast.expr, aliases: Mapping[str, ast.expr], seen: frozenset[str]
) -> bool:
    base_name = terminal_name(base)
    if base_name in {"Optional", "Final"}:
        return _mapping_type_can_hold_non_finite(slice_node, aliases, seen)
    if base_name == "Annotated":
        elts = _subscript_elements(slice_node)
        return _mapping_type_can_hold_non_finite(elts[0] if elts else slice_node, aliases, seen)
    if base_name == "Union":
        return any(_mapping_type_can_hold_non_finite(el, aliases, seen) for el in _subscript_elements(slice_node))
    if base_name in _OPEN_MAPPING_NAMES:
        if isinstance(slice_node, ast.Tuple) and len(slice_node.elts) == _PAIR_LEN:
            return _type_can_hold_non_finite(slice_node.elts[1], aliases, seen)
        return True
    if base_name is not None and base_name not in seen and (aliased := aliases.get(base_name)) is not None:
        return _mapping_type_can_hold_non_finite(aliased, aliases, seen | {base_name})
    return False


def _is_explicitly_non_float_mapping(
    ann: ast.expr | None, aliases: Mapping[str, ast.expr], seen: frozenset[str] = frozenset()
) -> bool:
    if (parsed := _parse_annotation(ann)) is None:
        return False
    match parsed:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            arms = _union_arms(left, right)
            non_none = [arm for arm in arms if not _is_none_annotation(arm)]
            return bool(non_none) and all(_is_explicitly_non_float_mapping(arm, aliases, seen) for arm in non_none)
        case ast.Name(id=name) if name not in seen and (aliased := aliases.get(name)) is not None:
            return _is_explicitly_non_float_mapping(aliased, aliases, seen | {name})
        case ast.Subscript(value=base, slice=slice_node):
            return _subscript_is_explicitly_non_float_mapping(base, slice_node, aliases, seen)
        case _:
            return False


def _union_arms(left: ast.expr, right: ast.expr) -> list[ast.expr]:
    arms: list[ast.expr] = []
    for side in (left, right):
        match side:
            case ast.BinOp(left=inner_left, op=ast.BitOr(), right=inner_right):
                arms.extend(_union_arms(inner_left, inner_right))
            case _:
                arms.append(side)
    return arms


def _is_none_annotation(ann: ast.expr) -> bool:
    match ann:
        case ast.Constant(value=None) | ast.Name(id="None"):
            return True
        case _:
            return False


def _subscript_is_explicitly_non_float_mapping(
    base: ast.expr, slice_node: ast.expr, aliases: Mapping[str, ast.expr], seen: frozenset[str]
) -> bool:
    match terminal_name(base):
        case "Optional" | "Final":
            return _is_explicitly_non_float_mapping(slice_node, aliases, seen)
        case "Annotated":
            elts = _subscript_elements(slice_node)
            return _is_explicitly_non_float_mapping(elts[0] if elts else slice_node, aliases, seen)
        case base_name if base_name in _EXPLICIT_MAPPING_CONTAINERS:
            return (
                isinstance(slice_node, ast.Tuple)
                and len(slice_node.elts) == _PAIR_LEN
                and not _type_can_hold_non_finite(slice_node.elts[1], aliases, seen)
            )
        case base_name if (
            base_name is not None and base_name not in seen and (aliased := aliases.get(base_name)) is not None
        ):
            return _is_explicitly_non_float_mapping(aliased, aliases, seen | {base_name})
        case _:
            return False


def _record_diagnostic(
    diagnostics: list[Diagnostic],
    seen_positions: set[_Position],
    *,
    node: ast.expr,
    call_lineno: int,
    context: PythonFileContext,
    code: str,
) -> None:
    pos = _Position(node.lineno, node.col_offset + 1)
    if (
        pos in seen_positions
        or context.suppressions.is_suppressed(node.lineno, code)
        or (call_lineno != node.lineno and context.suppressions.is_suppressed(call_lineno, code))
    ):
        return
    seen_positions.add(pos)
    diagnostics.append(Diagnostic(context.path, pos.line, pos.col, code, _MESSAGE, severity=Severity.WARNING))


def _non_finite_loguru_serialize_nodes(
    call: ast.Call, analysis: _FileAnalysis, shadowed: frozenset[str]
) -> tuple[ast.expr, ...]:
    if "*" in shadowed:
        return ()
    context = analysis.context
    match call.func:
        case ast.Attribute(value=receiver, attr="add") if _is_loguru_logger(receiver, context, shadowed):
            options = {item.arg: item.value for item in call.keywords}
            serialize = options.get("serialize")
            sink = call.args[0] if call.args and not isinstance(call.args[0], ast.Starred) else options.get("sink")
            if (
                serialize is not None
                and sink is not None
                and _is_true_flag(serialize, context)
                and _is_direct_loguru_sink(sink, analysis, shadowed)
            ):
                return (call,)
            return ()
        case ast.Attribute(value=receiver, attr="configure") if _is_loguru_logger(receiver, context, shadowed):
            options = {item.arg: item.value for item in call.keywords}
            if (handlers := options.get("handlers")) is None:
                return ()
            return _non_finite_configure_handlers(call, handlers, analysis, shadowed)
        case _:
            return ()


def _non_finite_configure_handlers(
    call: ast.Call, handlers_expr: ast.expr, analysis: _FileAnalysis, shadowed: frozenset[str]
) -> tuple[ast.expr, ...]:
    context = analysis.context
    resolved = _resolve_name_value(handlers_expr, context) if isinstance(handlers_expr, ast.Name) else handlers_expr
    if not isinstance(resolved, (ast.List, ast.Tuple)):
        return ()
    inline_list = resolved is handlers_expr
    hits: list[ast.expr] = []
    for element in resolved.elts:
        handler = _resolve_name_value(element, context) if isinstance(element, ast.Name) else element
        if handler is not None and _handler_spec_writes_non_finite(handler, analysis, shadowed):
            hits.append(handler if inline_list and handler is element else call)
    return tuple(hits)


def _handler_spec_writes_non_finite(handler: ast.expr, analysis: _FileAnalysis, shadowed: frozenset[str]) -> bool:
    context = analysis.context
    match handler:
        case ast.Dict(keys=keys, values=values):
            spec = _dict_handler_spec(keys, values)
        case ast.Call(func=ast.Name(id="dict"), args=[], keywords=keywords) if _builtin_unshadowed(
            "dict", context, shadowed
        ):
            spec = _call_handler_spec(keywords)
        case _:
            return False
    return (
        spec is not None
        and spec.sink is not None
        and spec.serialize is not None
        and _is_true_flag(spec.serialize, context)
        and _is_direct_loguru_sink(spec.sink, analysis, shadowed)
    )


def _dict_handler_spec(keys: Sequence[ast.expr | None], values: Sequence[ast.expr]) -> _HandlerSpec | None:
    sink: ast.expr | None = None
    serialize: ast.expr | None = None
    for key, value in zip(keys, values, strict=True):
        if key is None:
            return None
        match key:
            case ast.Constant(value="sink"):
                sink = value
            case ast.Constant(value="serialize"):
                serialize = value
            case _:
                pass
    return _HandlerSpec(sink, serialize)


def _call_handler_spec(keywords: Sequence[ast.keyword]) -> _HandlerSpec | None:
    sink: ast.expr | None = None
    serialize: ast.expr | None = None
    for kw in keywords:
        if kw.arg is None:
            return None
        if kw.arg == "sink":
            sink = kw.value
        elif kw.arg == "serialize":
            serialize = kw.value
    return _HandlerSpec(sink, serialize)


def _is_loguru_logger(receiver: ast.expr, context: PythonFileContext, shadowed: frozenset[str], depth: int = 0) -> bool:
    if depth > _MAX_RESOLVE_DEPTH:
        return False
    match receiver:
        case ast.Call(func=ast.Attribute(value=inner, attr=method)) if method in _LOGURU_CHAIN_METHODS:
            return _is_loguru_logger(inner, context, shadowed, depth + 1)
        case ast.Name(id=name):
            if name in shadowed:
                return False
            if context.imports.resolves(receiver, sources=_LOGURU_SOURCES, symbol="logger"):
                return True
            assigned = _resolve_name_value(receiver, context)
            return assigned is not None and _is_loguru_logger(assigned, context, shadowed, depth + 1)
        case ast.Attribute():
            return _resolved_unshadowed(receiver, context, shadowed) == "loguru.logger"
        case _:
            return False


def _is_true_flag(expr: ast.expr, context: PythonFileContext, depth: int = 0) -> bool:
    if depth > _MAX_RESOLVE_DEPTH:
        return False
    match expr:
        case ast.Constant(value=True):
            return True
        case ast.Name():
            assigned = _resolve_name_value(expr, context)
            return assigned is not None and _is_true_flag(assigned, context, depth + 1)
        case _:
            return False


def _builtin_unshadowed(name: str, context: PythonFileContext, shadowed: frozenset[str]) -> bool:
    return name not in shadowed and context.imports.builtin_is_unshadowed(name)


def _resolved_unshadowed(expr: ast.expr, context: PythonFileContext, shadowed: frozenset[str]) -> str | None:
    return _resolved_from_imports(expr, context.imports, shadowed)


def _resolved_annotation_unshadowed(expr: ast.expr, analysis: _FileAnalysis) -> str | None:
    return _resolved_from_imports(expr, analysis.context.annotation_imports, analysis.annotation_shadowed)


def _annotation_shadowed_names(context: PythonFileContext) -> frozenset[str]:
    return frozenset(
        alias.asname or alias.name.partition(".")[0]
        for node in context.nodes(ast.Import, ast.ImportFrom)
        for alias in node.names
        if (context.parents[node] is not context.tree and not _is_top_level_type_checking_import(node, context))
        or (isinstance(node, ast.ImportFrom) and node.level > 0)
        or alias.name == "*"
    )


def _is_top_level_type_checking_import(node: ast.Import | ast.ImportFrom, context: PythonFileContext) -> bool:
    parent = context.parents.get(node)
    return (
        isinstance(parent, ast.If)
        and context.parents.get(parent) is context.tree
        and node in parent.body
        and context.imports.resolves(parent.test, sources=TYPING_SOURCES, symbol="TYPE_CHECKING")
    )


def _resolved_from_imports(expr: ast.expr, imports: ImportIndex, shadowed: frozenset[str]) -> str | None:
    root = expr
    while isinstance(root, ast.Attribute):
        root = root.value
    if isinstance(root, ast.Name) and root.id in shadowed:
        return None
    if (resolved := imports.resolved_qualified_name(expr)) is not None:
        return resolved
    if isinstance(expr, ast.Attribute) and (parent_qname := imports.resolved_qualified_name(expr.value)) is not None:
        return f"{parent_qname}.{expr.attr}"
    return None


def _resolve_name_value(node: ast.Name, context: PythonFileContext) -> ast.expr | None:
    return _single_binding_info(node, context).value


def _single_binding_info(
    node: ast.Name,
    context: PythonFileContext,
    *,
    analysis: _FileAnalysis | None = None,
    shadowed: frozenset[str] = frozenset(),
    depth: int = 0,
) -> _BindingInfo:
    inventory = context.binding_inventory
    if node.id in inventory.external_bindings:
        return _BindingInfo(None, None)
    scope = inventory.scope(node)
    first_scope = True
    while scope is not None:
        if first_scope or not isinstance(scope, ast.ClassDef):
            bindings = inventory.bindings.get(scope, {}).get(node.id, ())
            if bindings:
                if len(bindings) != 1:
                    return _BindingInfo(None, None)
                return _extract_binding_value_and_annotation(
                    bindings[0], context, analysis=analysis, shadowed=shadowed, depth=depth
                )
        first_scope = False
        scope = inventory.scope(scope)
    return _BindingInfo(None, None)


def _extract_binding_value_and_annotation(
    binding: ast.AST,
    context: PythonFileContext,
    *,
    analysis: _FileAnalysis | None,
    shadowed: frozenset[str],
    depth: int,
) -> _BindingInfo:
    match binding:
        case ast.arg(annotation=ann):
            return _BindingInfo(None, ann)
        case ast.Name():
            match context.parents.get(binding):
                case ast.Assign(targets=[target], value=value) if target is binding:
                    return _BindingInfo(value, None)
                case ast.AnnAssign(target=target, annotation=ann, value=value) if target is binding:
                    return _BindingInfo(value, ann)
                case ast.withitem(context_expr=context_expr, optional_vars=target) if (
                    target is binding
                    and analysis is not None
                    and _is_raw_stream_expr(context_expr, analysis, shadowed, depth + 1)
                ):
                    return _BindingInfo(context_expr, None)
                case _:
                    return _BindingInfo(None, None)
        case _:
            return _BindingInfo(None, None)


def _module_helper_return_annotation(
    node: ast.Name, analysis: _FileAnalysis, shadowed: frozenset[str]
) -> ast.expr | None:
    context = analysis.context
    inventory = context.binding_inventory
    if node.id in shadowed or node.id in inventory.external_bindings or context.tree is None:
        return None
    scope = inventory.scope(node)
    first_scope = True
    while scope is not None and scope is not context.tree:
        if (first_scope or not isinstance(scope, ast.ClassDef)) and node.id in inventory.bindings.get(scope, {}):
            return None
        first_scope = False
        scope = inventory.scope(scope)
    bindings = inventory.bindings.get(context.tree, {}).get(node.id, ())
    if len(bindings) != 1 or not isinstance(bindings[0], _FUNCTIONS):
        return None
    return analysis.module_types.return_annotations.get(node.id)


def _is_direct_loguru_sink(expr: ast.expr, analysis: _FileAnalysis, shadowed: frozenset[str], depth: int = 0) -> bool:
    if depth > _MAX_RESOLVE_DEPTH:
        return False
    match expr:
        case ast.Constant(value=str()) | ast.JoinedStr():
            return True
        case ast.BinOp(op=ast.Div(), left=left, right=right):
            return _is_path_expr(left, analysis, shadowed, depth + 1) or _is_path_expr(
                right, analysis, shadowed, depth + 1
            )
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            return _is_string_expr(left, analysis, shadowed, depth + 1) or _is_string_expr(
                right, analysis, shadowed, depth + 1
            )
        case ast.BinOp(op=ast.Mod(), left=ast.Constant(value=str())):
            return True
        case ast.IfExp(body=body, orelse=orelse):
            return _is_direct_loguru_sink(body, analysis, shadowed, depth + 1) or _is_direct_loguru_sink(
                orelse, analysis, shadowed, depth + 1
            )
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_is_direct_loguru_sink(value, analysis, shadowed, depth + 1) for value in values)
        case ast.Call():
            return _call_returns_direct_sink(expr, analysis, shadowed, depth + 1)
        case ast.Attribute(value=inner, attr=attr):
            return _resolved_unshadowed(expr, analysis.context, shadowed) in _DIRECT_STREAMS or (
                attr == "write" and _is_raw_stream_expr(inner, analysis, shadowed, depth + 1)
            )
        case ast.Name():
            return _name_is_direct_sink(expr, analysis, shadowed, depth + 1)
        case _:
            return False


def _name_is_direct_sink(expr: ast.Name, analysis: _FileAnalysis, shadowed: frozenset[str], depth: int) -> bool:
    context = analysis.context
    if _resolved_unshadowed(expr, context, shadowed) in _DIRECT_STREAMS or (
        expr.id == "print" and _builtin_unshadowed("print", context, shadowed)
    ):
        return True
    binding = _single_binding_info(expr, context, analysis=analysis, shadowed=shadowed, depth=depth)
    if binding.value is not None and _is_direct_loguru_sink(binding.value, analysis, shadowed, depth):
        return True
    return binding.annotation is not None and _annotation_is_in_types(
        binding.annotation, _DIRECT_SINK_QUALIFIED_TYPES, analysis, allow_str=True
    )


def _call_returns_direct_sink(call: ast.Call, analysis: _FileAnalysis, shadowed: frozenset[str], depth: int) -> bool:
    context = analysis.context
    if _resolved_unshadowed(call.func, context, shadowed) in _DIRECT_SINK_CONSTRUCTORS:
        return True
    match call.func:
        case ast.Name(id="open" | "str" as builtin_name) if _builtin_unshadowed(builtin_name, context, shadowed):
            return True
        case ast.Attribute(value=ast.Constant(value=str()), attr="format"):
            return True
        case ast.Attribute(value=inner, attr=attr) if attr in _PATH_CLASSMETHODS:
            return _resolved_unshadowed(inner, context, shadowed) in _PATH_CONSTRUCTORS
        case ast.Attribute(value=inner, attr=attr) if (
            attr == "open" or attr in _PATH_METHODS or attr in _PATH_STR_METHODS
        ):
            return _is_path_expr(inner, analysis, shadowed, depth + 1)
        case ast.Name():
            ret = _module_helper_return_annotation(call.func, analysis, shadowed)
            return ret is not None and _annotation_is_in_types(
                ret, _DIRECT_SINK_QUALIFIED_TYPES, analysis, allow_str=True
            )
        case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=method_name):
            ret = _method_return_annotation(call, method_name, analysis)
            return ret is not None and _annotation_is_in_types(
                ret, _DIRECT_SINK_QUALIFIED_TYPES, analysis, allow_str=True
            )
        case _:
            return False


def _method_return_annotation(call: ast.Call, method_name: str, analysis: _FileAnalysis) -> ast.expr | None:
    context = analysis.context
    for function in _enclosing_functions(call, context):
        if (owner_cls := _enclosing_class(function, context)) is not None:
            return analysis.module_types.method_returns.get(owner_cls, {}).get(method_name)
    return None


def _is_path_expr(expr: ast.expr, analysis: _FileAnalysis, shadowed: frozenset[str], depth: int) -> bool:
    if depth > _MAX_RESOLVE_DEPTH:
        return False
    context = analysis.context
    match expr:
        case ast.BinOp(op=ast.Div(), left=left, right=right):
            return _is_path_expr(left, analysis, shadowed, depth + 1) or _is_path_expr(
                right, analysis, shadowed, depth + 1
            )
        case ast.Attribute(value=inner, attr="parent"):
            return _is_path_expr(inner, analysis, shadowed, depth + 1)
        case ast.Call(func=func) if _resolved_unshadowed(func, context, shadowed) in _PATH_CONSTRUCTORS:
            return True
        case ast.Call(func=ast.Attribute(value=inner, attr=attr)) if attr in _PATH_CLASSMETHODS:
            return _resolved_unshadowed(inner, context, shadowed) in _PATH_CONSTRUCTORS
        case ast.Call(func=ast.Attribute(value=inner, attr=attr)) if attr in _PATH_METHODS:
            return _is_path_expr(inner, analysis, shadowed, depth + 1)
        case ast.Call(func=ast.Name() as helper):
            ret = _module_helper_return_annotation(helper, analysis, shadowed)
            return ret is not None and _annotation_is_in_types(ret, _PATH_QUALIFIED_TYPES, analysis)
        case ast.Name():
            binding = _single_binding_info(expr, context)
            if binding.value is not None and _is_path_expr(binding.value, analysis, shadowed, depth + 1):
                return True
            return binding.annotation is not None and _annotation_is_in_types(
                binding.annotation, _PATH_QUALIFIED_TYPES, analysis
            )
        case _:
            return False


def _is_string_expr(expr: ast.expr, analysis: _FileAnalysis, shadowed: frozenset[str], depth: int) -> bool:
    if depth > _MAX_RESOLVE_DEPTH:
        return False
    match expr:
        case ast.Constant(value=str()) | ast.JoinedStr():
            return True
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            return _is_string_expr(left, analysis, shadowed, depth + 1) or _is_string_expr(
                right, analysis, shadowed, depth + 1
            )
        case ast.Call(func=ast.Attribute(value=inner, attr=attr)) if attr in _PATH_STR_METHODS:
            return _is_path_expr(inner, analysis, shadowed, depth + 1)
        case ast.Name():
            binding = _single_binding_info(expr, analysis.context)
            if binding.value is not None and _is_string_expr(binding.value, analysis, shadowed, depth + 1):
                return True
            return binding.annotation is not None and _annotation_is_in_types(
                binding.annotation, frozenset(), analysis, allow_str=True
            )
        case _:
            return False


def _is_raw_stream_expr(expr: ast.expr, analysis: _FileAnalysis, shadowed: frozenset[str], depth: int) -> bool:
    if depth > _MAX_RESOLVE_DEPTH:
        return False
    context = analysis.context
    if _resolved_unshadowed(expr, context, shadowed) in _DIRECT_STREAMS:
        return True
    match expr:
        case ast.Call(func=func) if _resolved_unshadowed(func, context, shadowed) in _RAW_STREAM_CONSTRUCTORS:
            return True
        case ast.Call(func=ast.Name(id="open")) if _builtin_unshadowed("open", context, shadowed):
            return True
        case ast.Call(func=ast.Attribute(value=inner, attr="open")):
            return _is_path_expr(inner, analysis, shadowed, depth + 1)
        case ast.Name():
            binding = _single_binding_info(expr, context, analysis=analysis, shadowed=shadowed, depth=depth)
            if binding.value is not None and _is_raw_stream_expr(binding.value, analysis, shadowed, depth + 1):
                return True
            return binding.annotation is not None and _annotation_is_in_types(
                binding.annotation, _RAW_STREAM_QUALIFIED_TYPES, analysis
            )
        case _:
            return False


def _annotation_is_in_types(
    ann: ast.expr | None,
    allowed: frozenset[str],
    analysis: _FileAnalysis,
    *,
    allow_str: bool = False,
    seen: frozenset[str] = frozenset(),
) -> bool:
    if (parsed := _parse_annotation(ann)) is None:
        return False
    context = analysis.context
    aliases = analysis.module_types.aliases
    match parsed:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _all_non_none_in_types(_union_arms(left, right), allowed, analysis, allow_str=allow_str, seen=seen)
        case ast.Name(id=name):
            if (
                allow_str and name == "str" and _builtin_unshadowed("str", context, analysis.annotation_shadowed)
            ) or _resolved_annotation_unshadowed(parsed, analysis) in allowed:
                return True
            return (
                name not in seen
                and (aliased := aliases.get(name)) is not None
                and _annotation_is_in_types(aliased, allowed, analysis, allow_str=allow_str, seen=seen | {name})
            )
        case ast.Attribute():
            return _resolved_annotation_unshadowed(parsed, analysis) in allowed
        case ast.Subscript(value=base, slice=slice_node):
            return _subscript_annotation_is_in_types(
                base, slice_node, allowed, analysis, allow_str=allow_str, seen=seen
            )
        case _:
            return False


def _subscript_annotation_is_in_types(
    base: ast.expr,
    slice_node: ast.expr,
    allowed: frozenset[str],
    analysis: _FileAnalysis,
    *,
    allow_str: bool,
    seen: frozenset[str],
) -> bool:
    qname = _resolved_annotation_unshadowed(base, analysis)
    if qname in _TYPING_OPTIONAL_FINAL:
        return _annotation_is_in_types(slice_node, allowed, analysis, allow_str=allow_str, seen=seen)
    if qname in _TYPING_ANNOTATED:
        elts = _subscript_elements(slice_node)
        return _annotation_is_in_types(
            elts[0] if elts else slice_node, allowed, analysis, allow_str=allow_str, seen=seen
        )
    if qname in _TYPING_UNION:
        return _all_non_none_in_types(
            _subscript_elements(slice_node), allowed, analysis, allow_str=allow_str, seen=seen
        )
    if qname in allowed:
        return True
    base_name = terminal_name(base)
    return (
        isinstance(base, ast.Name)
        and base_name is not None
        and base_name not in seen
        and (aliased := analysis.module_types.aliases.get(base_name)) is not None
        and _annotation_is_in_types(aliased, allowed, analysis, allow_str=allow_str, seen=seen | {base_name})
    )


def _all_non_none_in_types(
    arms: Sequence[ast.expr],
    allowed: frozenset[str],
    analysis: _FileAnalysis,
    *,
    allow_str: bool,
    seen: frozenset[str],
) -> bool:
    non_none = [arm for arm in arms if not _is_none_annotation(arm)]
    return bool(non_none) and all(
        _annotation_is_in_types(arm, allowed, analysis, allow_str=allow_str, seen=seen) for arm in non_none
    )
