import ast
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PRIMARY_KEY: Final = "severity"
_SECONDARY_KEYS: Final = frozenset(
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
_ENVELOPE_KEYS: Final = _SECONDARY_KEYS | {_PRIMARY_KEY, "exception", "pid", "stack_trace"}
_OPEN_MAPPING_TYPES: Final = frozenset({"Any", "Mapping", "MutableMapping", "dict", "object"})
_RECORDS: Final = frozenset({"logging.LogRecord", "loguru.Message", "loguru.Record"})
_WRITERS: Final = frozenset({"json.dump", "json.dumps"})
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_MESSAGE: Final = (
    "Caller-supplied fields are merged after the JSON log envelope keys, so an extra field such as `severity`, "
    "`message` or `time` can overwrite the envelope. Unpack extra fields before the envelope keys, or skip keys "
    "already present in the entry."
)
_REJECTED = """\
import json
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from loguru import Message


def write_json(message: Message) -> None:
    record = message.record
    entry: dict[str, object] = {
        "severity": record["level"].name,
        "message": record["message"],
    }
    entry.update(record["extra"])
    sys.stdout.write(json.dumps(entry, default=str, allow_nan=False) + "\\n")
"""
_ACCEPTED = """\
import json
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from loguru import Message


def write_json(message: Message) -> None:
    record = message.record
    entry: dict[str, object] = {
        "severity": record["level"].name,
        "message": record["message"],
    }
    entry.update({key: value for key, value in record["extra"].items() if key not in entry})
    sys.stdout.write(json.dumps(entry, default=str, allow_nan=False) + "\\n")
"""


@final
class NoJsonLogEnvelopeOverwrite(Rule):
    id = "no-json-log-envelope-overwrite"
    code = "SARJ887"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not let extra fields overwrite JSON log envelope keys.",
        rationale=(
            "Structured log collectors read top-level envelope keys such as `severity`, `message`, `time` and trace "
            "fields from each JSON line. Merging caller-supplied extras after setting those keys lets any field with "
            "a matching name replace the record's severity or formatted message, breaking log filters and alerts."
        ),
        remediation=(
            "Unpack open-ended extra fields before setting envelope keys (`{**extra, 'severity': ..., 'message': ...}`), "
            "or filter colliding keys before updating (`entry.update({k: v for k, v in extra.items() if k not in entry})`)."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks JSON log sinks and line builders that construct a dict literal with `severity` and another "
                "standard envelope key (`message`, `event`, `time`, `timestamp`, `logger`, `logger_name` or a "
                "`logging.googleapis.com/*` key) inside a function that receives `logging.LogRecord`, `loguru.Message` "
                "or `loguru.Record`, writes JSON to a stream or `print`, or calls a same-file JSON-writing helper."
            ),
            (
                "Reports open-ended `**` unpacks placed after envelope keys, as well as `.update(...)` and `|=` on the "
                "envelope variable unless the merged mapping filters `key not in entry` or draws keys only from "
                "constant non-envelope literals."
            ),
            (
                "A `**kwargs` parameter cannot carry keys already bound as regular or keyword-only parameters of the "
                "same function, so those keys are excluded. Parameters annotated with a custom non-mapping type (such "
                "as a TypedDict) are excluded. Helpers in other files, tests and generated files are excluded."
            ),
        ),
        examples={
            "envelope-overwritten-by-extra": RuleExample(
                title="Extra fields overwrite the JSON log envelope",
                outcome=ExampleOutcome.MATCH,
                files={"app/logs.py": _REJECTED},
                focus_path="app/logs.py",
                expected_count=1,
                public=True,
            ),
            "envelope-protected-from-extra": RuleExample(
                title="Envelope keys are preserved when extras collide",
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
        if (
            "json" not in context.symbol_source
            or "severity" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
        ):
            return []
        module_consts = _module_string_sets(context.tree)
        json_helpers = _same_file_json_write_helpers(context)
        diagnostics: list[Diagnostic] = []
        for function in context.nodes(*_FUNCTIONS):
            if not _is_json_log_writer(function, context, json_helpers):
                continue
            diagnostics.extend(
                Diagnostic(
                    context.path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    _MESSAGE,
                    severity=Severity.WARNING,
                )
                for node in _overwrites_in_function(function, module_consts)
                if not context.suppressions.is_suppressed(node.lineno, self.code)
            )
        return diagnostics


def _own_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    stack: list[ast.AST] = list(reversed(function.body))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            continue
        stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _module_string_sets(tree: ast.Module) -> dict[str, frozenset[str]]:
    consts: dict[str, frozenset[str]] = {}
    for statement in tree.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                pass
            case ast.AnnAssign(target=ast.Name(id=name), value=value) if value is not None:
                pass
            case _:
                continue
        if (strings := _literal_string_set(value)) is not None:
            consts[name] = strings
    return consts


def _literal_string_set(expr: ast.expr) -> frozenset[str] | None:
    match expr:
        case ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts):
            items = elts
        case ast.Call(
            func=ast.Name(id="frozenset" | "set"),
            args=[ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts)],
            keywords=[],
        ):
            items = elts
        case _:
            return None
    values: list[str] = []
    for element in items:
        if not isinstance(element, ast.Constant) or not isinstance(element.value, str):
            return None
        values.append(element.value)
    return frozenset(values)


def _same_file_json_write_helpers(context: PythonFileContext) -> set[ast.FunctionDef | ast.AsyncFunctionDef]:
    return {
        function
        for function in context.nodes(*_FUNCTIONS)
        if _has_json_call(function, context) and _has_stream_write(function, context)
    }


def _has_json_call(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    return any(
        isinstance(node, ast.Call) and context.imports.resolved_qualified_name(node.func) in _WRITERS
        for node in _own_nodes(function)
    )


def _has_stream_write(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    for node in _own_nodes(function):
        match node:
            case ast.Call(func=ast.Attribute(attr="write")) | ast.Call(func=ast.Name(id="print")):
                return True
            case ast.Call(func=callee) if context.imports.resolved_qualified_name(callee) == "json.dump":
                return True
            case _:
                pass
    return False


def _is_json_log_writer(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    json_helpers: Collection[ast.FunctionDef | ast.AsyncFunctionDef],
) -> bool:
    if any(
        _has_record_annotation(arg, context)
        for arg in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
    ) or (_has_json_call(function, context) and _has_stream_write(function, context)):
        return True
    helper_names = {helper.name for helper in json_helpers if helper is not function}
    if not helper_names:
        return False
    for node in _own_nodes(function):
        match node:
            case ast.Call(func=ast.Name(id=name)) if name in helper_names:
                return True
            case ast.Call(func=ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name)) if name in helper_names:
                return True
            case _:
                pass
    return False


def _has_record_annotation(arg: ast.arg, context: PythonFileContext) -> bool:
    match arg.annotation:
        case ast.Constant(value=str() as text) if text.isidentifier():
            annotation: ast.expr | None = ast.Name(id=text)
        case annotation:
            pass
    if annotation is None:
        return False
    return context.annotation_imports.resolved_qualified_name(annotation) in _RECORDS


def _overwrites_in_function(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    module_consts: Mapping[str, frozenset[str]],
) -> list[ast.expr | ast.stmt]:
    findings: list[ast.expr | ast.stmt] = []
    env_vars: dict[str, frozenset[str]] = {}
    filtered_locals: dict[str, frozenset[str]] = {}
    for node in _own_nodes(function):
        if isinstance(node, ast.Dict):
            findings.extend(_dict_literal_overwrites(node, function, env_vars, module_consts, filtered_locals))
        elif _record_binding(node, env_vars, filtered_locals, module_consts):
            continue
        elif (overwrite := _mutation_overwrite(node, function, env_vars, module_consts, filtered_locals)) is not None:
            findings.append(overwrite)
    return findings


def _record_binding(
    node: ast.AST,
    env_vars: dict[str, frozenset[str]],
    filtered_locals: dict[str, frozenset[str]],
    module_consts: Mapping[str, frozenset[str]],
) -> bool:
    match node:
        case ast.Assign(targets=[ast.Name(id=name)], value=ast.Dict() as value):
            if env_keys := _envelope_keys_of_dict(value):
                env_vars[name] = env_keys
            return True
        case ast.AnnAssign(target=ast.Name(id=name), value=ast.Dict() as value):
            if env_keys := _envelope_keys_of_dict(value):
                env_vars[name] = env_keys
            return True
        case ast.Assign(targets=[ast.Name(id=name)], value=ast.DictComp() as value):
            if protected := _filtered_out_keys(value, env_vars, module_consts):
                filtered_locals[name] = protected
            return True
        case ast.AnnAssign(target=ast.Name(id=name), value=ast.DictComp() as value):
            if protected := _filtered_out_keys(value, env_vars, module_consts):
                filtered_locals[name] = protected
            return True
        case _:
            return False


def _mutation_overwrite(
    node: ast.AST,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    env_vars: Mapping[str, frozenset[str]],
    module_consts: Mapping[str, frozenset[str]],
    filtered_locals: Mapping[str, frozenset[str]],
) -> ast.expr | ast.stmt | None:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=entry_name), attr="update"), args=[arg, *_]):
            target = entry_name
        case ast.AugAssign(target=ast.Name(id=entry_name), op=ast.BitOr(), value=arg):
            target = entry_name
        case _:
            return None
    if target in env_vars and _can_overwrite(
        arg,
        env_vars[target],
        entry_name=target,
        function=function,
        module_consts=module_consts,
        filtered_locals=filtered_locals,
    ):
        return node
    return None


def _envelope_keys_of_dict(node: ast.Dict) -> frozenset[str]:
    literal_keys = {k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    if _PRIMARY_KEY in literal_keys and not literal_keys.isdisjoint(_SECONDARY_KEYS):
        return frozenset(literal_keys & _ENVELOPE_KEYS)
    return frozenset()


def _dict_literal_overwrites(
    node: ast.Dict,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    env_vars: Mapping[str, frozenset[str]],
    module_consts: Mapping[str, frozenset[str]],
    filtered_locals: Mapping[str, frozenset[str]],
) -> list[ast.expr]:
    is_envelope_literal = bool(_envelope_keys_of_dict(node)) or any(
        k is None and isinstance(v, ast.Name) and v.id in env_vars for k, v in zip(node.keys, node.values, strict=True)
    )
    if not is_envelope_literal:
        return []
    seen: set[str] = set()
    overwrites: list[ast.expr] = []
    for key, value in zip(node.keys, node.values, strict=True):
        match key:
            case ast.Constant(value=str() as name) if name in _ENVELOPE_KEYS:
                seen.add(name)
            case None:
                if isinstance(value, ast.Name) and value.id in env_vars and not seen:
                    seen.update(env_vars[value.id])
                elif seen and _can_overwrite(
                    value,
                    frozenset(seen),
                    entry_name="",
                    function=function,
                    module_consts=module_consts,
                    filtered_locals=filtered_locals,
                ):
                    overwrites.append(value)
            case _:
                pass
    return overwrites


def _can_overwrite(
    expr: ast.expr,
    protected: frozenset[str],
    *,
    entry_name: str,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    module_consts: Mapping[str, frozenset[str]],
    filtered_locals: Mapping[str, frozenset[str]],
) -> bool:
    if _is_safe_mapping_expr(expr, entry_name, protected, module_consts):
        return False
    if isinstance(expr, ast.Name):
        if expr.id in filtered_locals and protected <= filtered_locals[expr.id]:
            return False
        if function.args.kwarg is not None and expr.id == function.args.kwarg.arg:
            bound_params = {arg.arg for arg in (*function.args.args, *function.args.kwonlyargs)}
            return bool(protected - bound_params)
        if _is_closed_typed_parameter(expr.id, function):
            return False
    return True


def _is_closed_typed_parameter(name: str, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for arg in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
        if arg.arg != name or arg.annotation is None:
            continue
        ann = arg.annotation.value if isinstance(arg.annotation, ast.Subscript) else arg.annotation
        match ann:
            case ast.Name(id=type_name) | ast.Attribute(attr=type_name):
                return type_name not in _OPEN_MAPPING_TYPES
            case _:
                return False
    return False


def _is_safe_mapping_expr(
    expr: ast.expr,
    entry_name: str,
    protected: frozenset[str],
    module_consts: Mapping[str, frozenset[str]],
) -> bool:
    match expr:
        case ast.Dict(keys=keys):
            return all(
                isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value not in protected
                for key in keys
            )
        case ast.DictComp(generators=generators):
            return _generators_protect(generators, entry_name, protected, module_consts)
        case ast.GeneratorExp(generators=generators):
            return _generators_protect(generators, entry_name, protected, module_consts) or _iterates_safe_pairs(
                generators, protected
            )
        case _:
            return False


def _generators_protect(
    generators: Sequence[ast.comprehension],
    entry_name: str,
    protected: frozenset[str],
    module_consts: Mapping[str, frozenset[str]],
) -> bool:
    for gen in generators:
        keys = _resolve_string_set(gen.iter, module_consts)
        if keys is not None and keys.isdisjoint(protected):
            return True
        for condition in gen.ifs:
            if _excludes_protected(condition, entry_name, protected, module_consts):
                return True
    return False


def _filtered_out_keys(
    comp: ast.DictComp,
    env_vars: Mapping[str, frozenset[str]],
    module_consts: Mapping[str, frozenset[str]],
) -> frozenset[str]:
    for gen in comp.generators:
        for condition in gen.ifs:
            match condition:
                case ast.Compare(ops=[ast.NotIn()], comparators=[ast.Name(id=target)]) if target in env_vars:
                    return env_vars[target]
                case ast.Compare(ops=[ast.NotIn()], comparators=[comp_expr]):
                    if (keys := _resolve_string_set(comp_expr, module_consts)) is not None:
                        return keys
                case _:
                    pass
    return frozenset()


def _excludes_protected(
    condition: ast.expr,
    entry_name: str,
    protected: frozenset[str],
    module_consts: Mapping[str, frozenset[str]],
) -> bool:
    match condition:
        case ast.Compare(ops=[ast.NotIn()], comparators=[ast.Name(id=name)]) if entry_name and name == entry_name:
            return True
        case ast.Compare(ops=[ast.NotIn()], comparators=[comp_expr]):
            keys = _resolve_string_set(comp_expr, module_consts)
            return keys is not None and protected <= keys
        case _:
            return False


def _resolve_string_set(expr: ast.expr, module_consts: Mapping[str, frozenset[str]]) -> frozenset[str] | None:
    if isinstance(expr, ast.Name) and expr.id in module_consts:
        return module_consts[expr.id]
    return _literal_string_set(expr)


def _iterates_safe_pairs(generators: Sequence[ast.comprehension], protected: frozenset[str]) -> bool:
    for gen in generators:
        match gen.iter:
            case ast.Tuple(elts=elts) | ast.List(elts=elts) if elts:
                if all(_is_safe_pair(item, protected) for item in elts):
                    return True
            case _:
                pass
    return False


def _is_safe_pair(item: ast.expr, protected: frozenset[str]) -> bool:
    match item:
        case ast.Tuple(elts=[ast.Constant(value=str() as key), _]):
            return key not in protected
        case _:
            return False
