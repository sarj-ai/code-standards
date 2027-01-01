import ast
from collections import defaultdict
from http import HTTPMethod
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._literal_domains import literal_aliases, string_literal_members
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _Domain = frozenset[str | None] | None

_TOKEN: Final = re.compile(r"[a-z][a-z0-9_]{0,40}")
_REFERENCE_WORD: Final = re.compile(r"\w+")
_KIND_SEPARATOR: Final = re.compile(r"[.-]")
_OPEN_PARAMETER: Final = re.compile(
    r"(^|_)(attr|attribute|builtin|code|description|env|event|field|key|label|lang|language|locale|log|member|message|"
    r"method|msg|name|path|prefix|prompt|query|suffix|symbol|template|text|title|url)s?$"
)
_OUTCOME_CODE_PARAMETER: Final = re.compile(r"(([a-z_]+_)?(err|error|failure|reason|refusal|rejection)_)?code")
_LOCALE_CODE: Final = re.compile(r"[a-z]{2,3}(_[a-z]{2,4})?")
_SEGMENT: Final = re.compile(r"[a-z][a-z_]{0,40}")
_OPEN_SEGMENTED_PARAMETER: Final = re.compile(
    r"(^|_)(binary|bucket|class|code|command|distribution|domain|executable|file|filename|font|header|host|icon|id|"
    r"image|model|module|package|ref|region|script|selector|skill|tag|topic|version|voice)s?$"
)
_FILE_SUFFIXES: Final = frozenset(
    {"cfg", "conf", "css", "csv", "env", "html", "ini", "js", "json", "lock", "log", "md", "py", "sh", "spec", "sql"}
    | {"toml", "ts", "tsv", "txt", "xml", "yaml", "yml", "zip"}
)
_HTTP_METHOD_PARAMETERS: Final = frozenset({"method", "http_method"})
_HTTP_METHODS: Final = frozenset(method.value for method in HTTPMethod)
_RPC_METHOD: Final = re.compile(r"[a-z][a-z0-9_]{0,40}(?:/[a-z][a-z0-9_]{0,40})*")
_RECEIVERS: Final = frozenset({"self", "cls"})
_BINDING_DECORATORS: Final = frozenset({"classmethod", "staticmethod"})
_KEY_VIEWS: Final = frozenset({"items", "keys"})
_GROWERS: Final = frozenset({"append", "extend"})
_KEYED_CONTAINERS: Final = frozenset(
    {"AbstractSet", "Counter", "Mapping", "MutableMapping", "MutableSet", "OrderedDict", "Set", "defaultdict", "dict"}
    | {"Sequence", "frozenset", "list", "set", "tuple"}
)
_MIN_VALUES: Final = 2
_PREVIEW: Final = 4

_MATCH = """\
from collections import Counter
from typing import Literal

type _SkipReason = Literal["overloaded", "late"]


class Handoff:
    def route(self, route_id: str, *, keyed: bool) -> None:
        if keyed:
            self._send(route_id, source="keypad")
        else:
            self._send(route_id, source="model")

    def _send(self, route_id: str, source: str) -> None:
        emit(route_id=route_id, source=source)


class Shadow:
    def __init__(self) -> None:
        self._skips: Counter[_SkipReason] = Counter()

    def flush(self) -> None:
        for reason, count in self._skips.items():
            self._skip(reason, count)

    def fail(self) -> None:
        self._skip("error")

    def _skip(self, reason: str, count: int = 1) -> None:
        skipped.labels(reason).inc(count)
"""

_NO_MATCH = """\
from collections import Counter
from typing import Literal

type _SkipReason = Literal["overloaded", "late"]
type _RouteSource = Literal["keypad", "model"]
type _ShadowSkip = _SkipReason | Literal["error"]


class Handoff:
    def route(self, route_id: str, *, keyed: bool) -> None:
        if keyed:
            self._send(route_id, source="keypad")
        else:
            self._send(route_id, source="model")

    def _send(self, route_id: str, source: _RouteSource) -> None:
        emit(route_id=route_id, source=source)


class Shadow:
    def __init__(self) -> None:
        self._skips: Counter[_SkipReason] = Counter()

    def flush(self) -> None:
        for reason, count in self._skips.items():
            self._skip(reason, count)

    def fail(self) -> None:
        self._skip("error")

    def _skip(self, reason: _ShadowSkip, count: int = 1) -> None:
        skipped.labels(reason).inc(count)
"""


class _Parameter(NamedTuple):
    node: ast.arg
    position: int | None


class _RowWrite(NamedTuple):
    rows: tuple[ast.expr, ...] | None
    binds: bool


class _Candidate(NamedTuple):
    function: _Function
    parameters: tuple[_Parameter, ...]


class _Inference(NamedTuple):
    values: frozenset[str | None]
    uses_module_final: bool = False


class _FinalAssignment(NamedTuple):
    target: ast.Name
    annotation_root: ast.Name
    value: str


@final
class PreferLiteralArgumentDomain(Rule):
    id = "prefer-literal-argument-domain"
    code = "SARJ627"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Annotate a private `str` parameter with a `Literal` when every call passes one of a few fixed values.",
        rationale=(
            "When every call of a module-private function passes a string literal, or a member of a `Literal` "
            "the caller already holds, the parameter is a closed set that `str` hides. A misspelt value then "
            "type-checks, and readers and metric or event consumers cannot see which values exist."
        ),
        remediation=(
            "Name the values once as a `Literal` alias or `StrEnum` (reusing an existing one when it already "
            "names them) and annotate the parameter, and anything it is forwarded to, with it."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks parameters annotated `str` or `str | None` of functions and methods whose name starts with "
                "one underscore, defined once in the module, undecorated (except `staticmethod`/`classmethod`) "
                "and used only as direct calls (`_f(...)`, `self._f(...)`, `cls._f(...)`) in the same module. A "
                "parameter read only as f-string replacement fields, directly or through a zero-argument method "
                "such as `.upper()`, is an open name fragment and is skipped."
            ),
            (
                "Every call must supply the argument, or the parameter must have a string default. An argument "
                "counts when it is a string literal, `None`, a conditional expression of those, a local assigned "
                "once to a conditional of string literals before a direct call statement in the same block, a "
                "uniquely bound same-module `Final` string constant, a parameter of the calling function "
                "annotated with a module `Literal` alias, or a `str` parameter "
                "of another qualifying private function, the key of a `for` loop over a module or `self` "
                "attribute annotated as a `Counter`/`dict`/`Mapping`/`set` keyed by a module `Literal` alias, or "
                "an element of a `for` loop over list, tuple or set displays of string literals or of tuples with "
                "a string literal in that position, written inline or as a local variable that is only assigned "
                "such displays, extended with `+=`, `append` or `extend`, and iterated."
            ),
            (
                "Reports errors for at least two distinct lowercase token values on parameters with names other "
                "than open-text names (message, label, name, key, text, path, url and similar). A `code` "
                "parameter, or one ending in `err_code`, `error_code`, `failure_code`, `reason_code`, `refusal_code` "
                "or `rejection_code`, that is never reassigned gets a warning when a value contains "
                "an underscore and the values are not all shaped like a locale; other `*_code` names are skipped, and "
                "its values are not followed into another helper. "
                "A `method` or "
                "`http_method` parameter gets a warning when every proven value is a standard uppercase HTTP "
                "method and there are at least two distinct values. Findings that use module `Final` constants "
                "are warnings too. Public functions, tests and generated files are skipped."
            ),
            (
                "A private `method` parameter gets a warning when its unchanged binding supplies the `method` "
                "value of a literal JSON-RPC 2.0 envelope with an `id` and unique string keys. Locally resolved calls "
                "must collectively supply at least two distinct lowercase tokens or slash-separated token strings "
                "through literals, same-module `Final` strings, or unchanged private parameters."
            ),
            (
                "A required `kind: str` gets a warning when every direct call passes a string literal and the "
                "values include at least two distinct hyphenated tokens or dotted tokens with the same prefix before the "
                "last dot. Any other required `str` parameter gets it when all values are lowercase words without "
                "digits, either all dotted or at least one hyphenated. File names and parameters named like an "
                "identifier, file, command, host, header, model, module, icon, tag, topic or version are skipped. "
                "This covers module functions and ordinary instance methods on classes without bases. "
                "A helper named in a string literal, including an export or a dotted reference, is skipped."
            ),
        ),
        examples={
            "fixed-argument-values": RuleExample(
                title="Every call passes a fixed source or a skip reason",
                outcome=ExampleOutcome.MATCH,
                files={"app/handoff.py": _MATCH},
                focus_path="app/handoff.py",
                expected_count=2,
                public=True,
            ),
            "named-argument-domain": RuleExample(
                title="The parameters name their closed sets",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/handoff.py": _NO_MATCH},
                focus_path="app/handoff.py",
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
        candidates = _candidates(tree)
        if not candidates:
            return []
        domains = _Domains(tree, context, candidates)
        findings = [
            finding
            for candidate in candidates.values()
            for parameter in candidate.parameters
            if (finding := self._finding(context, domains, candidate, parameter)) is not None
        ]
        return sorted(findings, key=lambda item: (item.line, item.col))

    def _finding(
        self, context: PythonFileContext, domains: _Domains, candidate: _Candidate, parameter: _Parameter
    ) -> Diagnostic | None:
        inference = domains.parameter(candidate, parameter)
        if inference is None and parameter.node.arg == "method" and _rpc_envelope(context, candidate, parameter):
            inference = domains.parameter(candidate, parameter, rpc=True)
        if inference is None or context.suppressions.is_suppressed(parameter.node.lineno, self.code):
            return None
        strings = frozenset(value for value in inference.values if value is not None)
        if len(strings) < _MIN_VALUES:
            return None
        is_method = parameter.node.arg in _HTTP_METHOD_PARAMETERS
        is_code = _is_outcome_code(parameter.node.arg)
        segmented = not is_method and not all(_TOKEN.fullmatch(value) for value in strings)
        if (segmented and not domains.direct_segmented(candidate.function, parameter, strings)) or (
            is_code and not domains.keeps_argument(candidate.function, parameter)
        ):
            return None
        newly_proven = is_method or is_code or segmented or inference.uses_module_final
        severity = Severity.WARNING if newly_proven else Severity.ERROR
        shown = ", ".join(f'"{value}"' for value in sorted(strings)[:_PREVIEW])
        more = ", ..." if len(strings) > _PREVIEW else ""
        return Diagnostic(
            context.path,
            parameter.node.lineno,
            parameter.node.col_offset + 1,
            self.code,
            f"Every call passes `{parameter.node.arg}` to `{candidate.function.name}` as one of "
            f"{len(strings)} fixed values ({shown}{more}); annotate a named `Literal` or `StrEnum` "
            "instead of `str`.",
            severity=severity,
        )


def _rpc_envelope(context: PythonFileContext, candidate: _Candidate, parameter: _Parameter) -> bool:
    if "jsonrpc" not in context.symbol_source or context.dynamic_namespace or context.has_wildcard_import:
        return False
    return any(
        isinstance(node, ast.Dict)
        and (value := _rpc_method_value(node)) is not None
        and value.id == parameter.node.arg
        and _stable_parameter(context, candidate.function, parameter.node, value)
        for node in walk_ast(candidate.function)
    )


def _rpc_method_value(envelope: ast.Dict) -> ast.Name | None:
    fields: dict[str, ast.expr] = {}
    for key, value in zip(envelope.keys, envelope.values, strict=True):
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str) or key.value in fields:
            return None
        fields[key.value] = value
    match fields.get("jsonrpc"), fields.get("method"):
        case ast.Constant(value="2.0"), ast.Name() as method if "id" in fields:
            return method
        case _:
            return None


class _Domains:
    def __init__(self, tree: ast.Module, context: PythonFileContext, candidates: Mapping[str, _Candidate]) -> None:
        self._context = context
        self._candidates = candidates
        self._calls = _direct_calls(tree, candidates)
        self._aliases: Mapping[str, frozenset[str]] = {
            alias.name: alias.members for alias in literal_aliases(tree, context.imports)
        }
        self._collections = _annotated_collections(tree)
        self._final_assignments = _module_final_assignments(tree, context.imports)
        self._memo: dict[ast.arg, _Inference | None] = {}
        self._rpc_memo: dict[ast.arg, _Inference | None] = {}

    def parameter(self, candidate: _Candidate, parameter: _Parameter, *, rpc: bool = False) -> _Inference | None:
        key = parameter.node
        memo = self._rpc_memo if rpc else self._memo
        if key in memo:
            return memo[key]
        memo[key] = None
        values: set[str | None] = set()
        uses_module_final = False
        for call in self._calls.get(candidate.function.name, ()):
            if _unpacks(call) or (rpc and not _targets_helper(call, candidate.function, self._context)):
                return None
            argument = _argument(call, parameter)
            inference = (
                _inference(_string(_default(candidate.function, parameter)))
                if argument is None
                else self._value(argument, call, rpc=rpc)
            )
            if inference is None:
                return None
            values |= inference.values
            uses_module_final |= inference.uses_module_final
        result = frozenset(values)
        if rpc:
            if not result or not all(isinstance(value, str) and _RPC_METHOD.fullmatch(value) for value in result):
                return None
        elif not _named_domain(parameter.node.arg, result):
            return None
        inferred = _Inference(result, uses_module_final)
        memo[key] = inferred
        return inferred

    def keeps_argument(self, function: _Function, parameter: _Parameter) -> bool:
        return self._context.binding_inventory.bindings.get(function, {}).get(parameter.node.arg) == (parameter.node,)

    def direct_segmented(self, function: _Function, parameter: _Parameter, strings: frozenset[str]) -> bool:
        context = self._context
        node = parameter.node
        if (
            not isinstance(node.annotation, ast.Name)
            or _default(function, parameter) is not None
            or not (_kind_tokens(strings) if node.arg == "kind" else _segmented_tokens(node.arg, strings))
            or not _plain_helper(function, context)
        ):
            return False
        reads = context.binding_inventory.reads.get(node.arg, ())
        if not any(_stable_parameter(context, function, node, read) for read in reads):
            return False
        for call in self._calls[function.name]:
            if not _targets_helper(call, function, context):
                return False
            positional = parameter.position is not None and parameter.position < len(call.args)
            if (positional or node in function.args.posonlyargs) and any(kw.arg == node.arg for kw in call.keywords):
                return False
            argument = _argument(call, parameter)
            if not isinstance(argument, ast.Constant) or not isinstance(argument.value, str):
                return False
        return True

    def _value(self, argument: ast.expr, call: ast.Call, *, rpc: bool) -> _Inference | None:
        if (literal := _literal(argument)) is not None:
            return _Inference(literal)
        if not isinstance(argument, ast.Name):
            return None
        if (constant := self._module_final(argument)) is not None:
            return _Inference(frozenset({constant}), uses_module_final=True)
        if (caller := _enclosing_function(argument, self._context.parents)) is None:
            return None
        if (parameter := _parameter(caller, argument.id)) is not None:
            inferred = self._forwarded(caller, parameter, rpc=rpc)
            requires_stable_binding = rpc or (
                inferred is not None and (inferred.uses_module_final or inferred.values <= _HTTP_METHODS)
            )
            if requires_stable_binding and not _stable_parameter(self._context, caller, parameter, argument):
                return None
            return inferred
        if rpc:
            return None
        if (local := self._local_conditional(caller, argument, call)) is not None:
            return _Inference(local)
        keyed = self._loop_key(caller, argument.id)
        return _inference(keyed if keyed is not None else self._loop_element(caller, argument.id))

    def _module_final(self, argument: ast.Name) -> str | None:
        assignment = self._final_assignments.get(argument.id)
        context = self._context
        if assignment is None or context.has_wildcard_import or context.dynamic_namespace:
            return None
        inventory = context.binding_inventory
        scope = inventory.scope(argument)
        if scope is context.tree and argument.lineno <= assignment.target.lineno:
            return None
        bindings = context.runtime_bindings
        if bindings.lookup(scope, argument.id) != (assignment.target,):
            return None
        root = assignment.annotation_root
        match bindings.lookup(context.tree, root.id):
            case (ast.alias() as alias,) if (
                root.id not in inventory.mutated
                and (statement := context.parents.get(alias)) is not None
                and context.parents.get(statement) is context.tree
                and alias.lineno < assignment.target.lineno
            ):
                return assignment.value
            case _:
                return None

    def _local_conditional(self, caller: _Function, argument: ast.Name, call: ast.Call) -> _Domain:
        parents = self._context.parents
        statement = parents.get(call)
        if not isinstance(statement, ast.Expr | ast.Return) or statement.value is not call:
            return None
        owner = parents.get(statement)
        if owner is None or self._context.dynamic_namespace:
            return None

        bindings = self._context.binding_inventory
        name = argument.id
        if bindings.scope(argument) is not caller or name in bindings.external_bindings:
            return None
        match bindings.bindings.get(caller, {}).get(name):
            case (ast.Name(ctx=ast.Store()) as target,):
                assignment = parents.get(target)
            case _:
                return None
        match assignment:
            case (
                ast.Assign(targets=[ast.Name()], value=ast.IfExp() as conditional)
                | ast.AnnAssign(target=ast.Name(), value=ast.IfExp() as conditional)
            ) if assignment in previous_statements(statement, owner):
                domain = _literal(conditional)
                return domain if domain is not None and None not in domain else None
            case _:
                return None

    def _forwarded(self, caller: _Function, parameter: ast.arg, *, rpc: bool) -> _Inference | None:
        if (
            not rpc
            and parameter.annotation is not None
            and (domain := self._annotation(parameter.annotation)) is not None
        ):
            return _Inference(domain)
        candidate = self._candidates.get(caller.name)
        if candidate is None or candidate.function is not caller or _is_outcome_code(parameter.arg):
            return None
        forwarded = next((item for item in candidate.parameters if item.node is parameter), None)
        return None if forwarded is None else self.parameter(candidate, forwarded, rpc=rpc)

    def _loop_key(self, caller: _Function, name: str) -> _Domain:
        loops = [node for node in walk_ast(caller) if isinstance(node, ast.For) and _binds_key(node.target, name)]
        if len(loops) != 1 or _rebinds(caller, name, loops[0]):
            return None
        collection = _keyed_collection(loops[0].iter)
        annotation = self._collections.get(collection) if collection is not None else None
        return None if annotation is None else self._key_domain(annotation)

    def _loop_element(self, caller: _Function, name: str) -> _Domain:
        loops = [node for node in walk_ast(caller) if isinstance(node, ast.For) and _position(node.target, name) != -1]
        if len(loops) != 1 or _rebinds(caller, name, loops[0]):
            return None
        loop = loops[0]
        rows = _rows(loop.iter) if not isinstance(loop.iter, ast.Name) else self._local_rows(caller, loop.iter)
        if rows is None:
            return None
        position = _position(loop.target, name)
        values: set[str | None] = set()
        for row in rows:
            match row:
                case ast.Tuple(elts=cells) if position is not None and len(cells) == len(_names(loop.target)):
                    domain = _literal(cells[position])
                case _ if position is None:
                    domain = _literal(row)
                case _:
                    return None
            if domain is None:
                return None
            values |= domain
        return frozenset(values)

    def _local_rows(self, caller: _Function, sequence: ast.Name) -> list[ast.expr] | None:
        rows: list[ast.expr] = []
        bound = False
        for node in walk_ast(caller):
            match node:
                case ast.Name(id=name, ctx=ast.Load()) if name == sequence.id and not self._grows_or_iterates(node):
                    return None
                case _:
                    pass
            if (write := _row_write(node, sequence.id)) is None:
                continue
            if write.rows is None:
                return None
            rows.extend(write.rows)
            bound = bound or write.binds
        return rows if bound else None

    def _grows_or_iterates(self, node: ast.Name) -> bool:
        parents = self._context.parents
        match parents.get(node):
            case ast.For(iter=iterable):
                return iterable is node
            case ast.Attribute(attr=grow) as method if grow in _GROWERS:
                return isinstance(call := parents.get(method), ast.Call) and call.func is method
            case _:
                return False

    def _key_domain(self, annotation: ast.expr) -> _Domain:
        match annotation:
            case ast.Subscript(value=ast.Name(id=container) | ast.Attribute(attr=container), slice=key) if (
                container in _KEYED_CONTAINERS
            ):
                first = key.elts[0] if isinstance(key, ast.Tuple) and key.elts else key
                return self._annotation(first)
            case _:
                return None

    def _annotation(self, annotation: ast.expr) -> _Domain:
        match annotation:
            case ast.Name(id=name) if name in self._aliases:
                return self._aliases[name]
            case ast.Subscript() if _is_literal(annotation.value, self._context.imports):
                return string_literal_members(annotation, minimum=1)
            case ast.BinOp(op=ast.BitOr(), left=left, right=right):
                members: set[str | None] = set()
                for side in (left, right):
                    if _is_none(side):
                        members.add(None)
                        continue
                    if (part := self._annotation(side)) is None:
                        return None
                    members |= part
                return frozenset(members) if members else None
            case _:
                return None


def _inference(values: _Domain) -> _Inference | None:
    return _Inference(values) if values is not None else None


def _kind_tokens(strings: frozenset[str]) -> bool:
    if not all(_TOKEN.fullmatch(part) for value in strings for part in _KIND_SEPARATOR.split(value)):
        return False
    prefixes = {value.rpartition(".")[0] for value in strings}
    return len(prefixes) == 1 and (prefixes != {""} or all("-" in value for value in strings))


def _segmented_tokens(name: str, strings: frozenset[str]) -> bool:
    if _OPEN_SEGMENTED_PARAMETER.search(name):
        return False
    dotted = [value for value in strings if "." in value]
    if dotted and (len(dotted) != len(strings) or any(value.rpartition(".")[2] in _FILE_SUFFIXES for value in dotted)):
        return False
    return all(_SEGMENT.fullmatch(part) for value in strings for part in _KIND_SEPARATOR.split(value))


def _named_domain(name: str, values: frozenset[str | None]) -> bool:
    if name in _HTTP_METHOD_PARAMETERS:
        return values <= _HTTP_METHODS
    return not _is_outcome_code(name) or _outcome_codes(values)


def _is_outcome_code(name: str) -> bool:
    return _OUTCOME_CODE_PARAMETER.fullmatch(name) is not None


def _outcome_codes(values: frozenset[str | None]) -> bool:
    codes = [value for value in values if value is not None]
    return any("_" in code for code in codes) and not all(_LOCALE_CODE.fullmatch(code) for code in codes)


def _plain_helper(function: _Function, context: PythonFileContext) -> bool:
    if (
        function.decorator_list
        or context.dynamic_namespace
        or context.has_wildcard_import
        or not context.imports.builtin_is_unshadowed("str")
        or _referenced_by_name(function, context)
    ):
        return False
    positional = [*function.args.posonlyargs, *function.args.args]
    owner = context.parents.get(function)
    if owner is context.tree:
        return not positional or positional[0].arg not in _RECEIVERS
    return (
        isinstance(owner, ast.ClassDef)
        and not owner.bases
        and not owner.keywords
        and all(context.imports.resolves(item, sources=TYPING_SOURCES, symbol="final") for item in owner.decorator_list)
        and bool(positional)
        and positional[0].arg == "self"
        and context.binding_inventory.bindings.get(owner, {}).get(function.name) == (function,)
    )


def _referenced_by_name(function: _Function, context: PythonFileContext) -> bool:
    return (
        any(alias.name == function.name for alias in context.nodes(ast.alias))
        or any(function.name in pattern.kwd_attrs for pattern in context.nodes(ast.MatchClass))
        or any(
            isinstance(node.value, str) and function.name in _REFERENCE_WORD.findall(node.value)
            for node in context.nodes(ast.Constant)
        )
    )


def _targets_helper(call: ast.Call, function: _Function, context: PythonFileContext) -> bool:
    match call.func:
        case ast.Name(id=name) as callee:
            return context.runtime_bindings.lookup(context.binding_inventory.scope(callee), name) == (function,)
        case ast.Attribute(value=ast.Name() as receiver):
            owner = context.parents.get(function)
            caller = _enclosing_function(receiver, context.parents)
            if (
                not isinstance(owner, ast.ClassDef)
                or caller is None
                or context.parents.get(caller) is not owner
                or caller.decorator_list
                or function.decorator_list
            ):
                return False
            positional = [*caller.args.posonlyargs, *caller.args.args]
            return bool(positional and _stable_parameter(context, caller, positional[0], receiver))
        case _:
            return False


def _stable_parameter(context: PythonFileContext, function: _Function, parameter: ast.arg, read: ast.Name) -> bool:
    bindings = context.binding_inventory
    return (
        bindings.scope(read) is function
        and bindings.bindings.get(function, {}).get(read.id) == (parameter,)
        and read.id not in bindings.external_bindings
    )


def _module_final_assignments(tree: ast.Module, imports: ImportIndex) -> dict[str, _FinalAssignment]:
    assignments: dict[str, _FinalAssignment] = {}
    for statement in tree.body:
        match statement:
            case ast.AnnAssign(
                target=ast.Name() as target, annotation=annotation, value=ast.Constant(value=str() as value)
            ):
                final = annotation.value if isinstance(annotation, ast.Subscript) else annotation
                root = final.value if isinstance(final, ast.Attribute) else final
                if isinstance(root, ast.Name) and imports.resolves(final, sources=TYPING_SOURCES, symbol="Final"):
                    assignments[target.id] = _FinalAssignment(target, root, value)
            case _:
                continue
    return assignments


def _candidates(tree: ast.Module) -> dict[str, _Candidate]:
    functions: defaultdict[str, list[_Function]] = defaultdict(list)
    for node in walk_ast(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            functions[node.name].append(node)
    found: dict[str, _Candidate] = {}
    for name, defined in functions.items():
        if len(defined) != 1 or not _private(name) or not _plain(defined[0]):
            continue
        parameters = tuple(_string_parameters(defined[0]))
        if parameters:
            found[name] = _Candidate(defined[0], parameters)
    if not found:
        return found
    escaped = _escaped_references(tree, frozenset(found))
    return {name: candidate for name, candidate in found.items() if name not in escaped}


def _private(name: str) -> bool:
    return name.startswith("_") and not name.startswith("__")


def _plain(function: _Function) -> bool:
    return all(
        isinstance(decorator, ast.Name) and decorator.id in _BINDING_DECORATORS for decorator in function.decorator_list
    )


def _string_parameters(function: _Function) -> Iterator[_Parameter]:
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    bound = 1 if positional and positional[0].arg in _RECEIVERS and not _static(function) else 0
    interpolated = _interpolated_only(function)
    for index, node in enumerate(positional):
        if index >= bound and _candidate_parameter(node) and node.arg not in interpolated:
            yield _Parameter(node, index - bound)
    for node in arguments.kwonlyargs:
        if _candidate_parameter(node) and node.arg not in interpolated:
            yield _Parameter(node, None)


def _interpolated_only(function: _Function) -> frozenset[str]:
    interpolated = {_interpolated(node.value) for node in walk_ast(function) if isinstance(node, ast.FormattedValue)}
    reads = [node for node in walk_ast(function) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)]
    names = {read.id for read in reads if read in interpolated}
    return frozenset(names - {read.id for read in reads if read not in interpolated})


def _interpolated(value: ast.expr) -> ast.expr:
    match value:
        case ast.Call(func=ast.Attribute(value=ast.Name() as receiver), args=[], keywords=[]):
            return receiver
        case _:
            return value


def _candidate_parameter(node: ast.arg) -> bool:
    return _is_str(node.annotation) and (
        node.arg in _HTTP_METHOD_PARAMETERS or _is_outcome_code(node.arg) or not _OPEN_PARAMETER.search(node.arg)
    )


def _static(function: _Function) -> bool:
    return any(isinstance(item, ast.Name) and item.id == "staticmethod" for item in function.decorator_list)


def _is_str(annotation: ast.expr | None) -> bool:
    match annotation:
        case ast.Name(id="str"):
            return True
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return (_is_str(left) and _is_none(right)) or (_is_none(left) and _is_str(right))
        case _:
            return False


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _is_literal(node: ast.expr, imports: ImportIndex) -> bool:
    return imports.resolves(node, sources=TYPING_SOURCES, symbol="Literal")


def _escaped_references(tree: ast.Module, names: frozenset[str]) -> set[str]:
    called: set[int] = set()
    for node in walk_ast(tree):
        if isinstance(node, ast.Call) and _direct_callee(node.func) in names:
            called.add(id(node.func))
    escaped: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case ast.Name(id=name) | ast.Attribute(attr=name) if name in names and id(node) not in called:
                escaped.add(name)
            case _:
                pass
    return escaped


def _direct_callee(func: ast.expr) -> str | None:
    match func:
        case ast.Name(id=name):
            return name
        case ast.Attribute(value=ast.Name(id=receiver), attr=name) if receiver in _RECEIVERS:
            return name
        case _:
            return None


def _direct_calls(tree: ast.Module, candidates: Mapping[str, _Candidate]) -> dict[str, list[ast.Call]]:
    calls: defaultdict[str, list[ast.Call]] = defaultdict(list)
    for node in walk_ast(tree):
        if isinstance(node, ast.Call) and (name := _direct_callee(node.func)) is not None and name in candidates:
            calls[name].append(node)
    return calls


def _unpacks(call: ast.Call) -> bool:
    return any(isinstance(item, ast.Starred) for item in call.args) or any(
        keyword.arg is None for keyword in call.keywords
    )


def _argument(call: ast.Call, parameter: _Parameter) -> ast.expr | None:
    for keyword in call.keywords:
        if keyword.arg == parameter.node.arg:
            return keyword.value
    if parameter.position is not None and parameter.position < len(call.args):
        return call.args[parameter.position]
    return None


def _default(function: _Function, parameter: _Parameter) -> ast.expr | None:
    arguments = function.args
    if parameter.position is None:
        index = arguments.kwonlyargs.index(parameter.node)
        return arguments.kw_defaults[index]
    positional = [*arguments.posonlyargs, *arguments.args]
    offset = len(positional) - len(arguments.defaults)
    index = positional.index(parameter.node) - offset
    return arguments.defaults[index] if index >= 0 else None


def _string(node: ast.expr | None) -> _Domain:
    return None if node is None else _literal(node)


def _literal(node: ast.expr) -> _Domain:
    match node:
        case ast.Constant(value=str() as value):
            return frozenset({value})
        case ast.Constant(value=None):
            return frozenset({None})
        case ast.IfExp(body=body, orelse=orelse):
            left, right = _literal(body), _literal(orelse)
            return None if left is None or right is None else left | right
        case _:
            return None


def _enclosing_function(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> _Function | None:
    current = parents.get(node)
    while current is not None:
        match current:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return current
            case ast.Lambda() | ast.ClassDef():
                return None
            case _:
                current = parents.get(current)
    return None


def _parameter(function: _Function, name: str) -> ast.arg | None:
    arguments = function.args
    return next(
        (item for item in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs) if item.arg == name), None
    )


def _binds_key(target: ast.expr, name: str) -> bool:
    match target:
        case ast.Name(id=bound):
            return bound == name
        case ast.Tuple(elts=[ast.Name(id=bound), *_]):
            return bound == name
        case _:
            return False


def _rebinds(function: _Function, name: str, loop: ast.For) -> bool:
    for node in walk_ast(function):
        if node is loop:
            continue
        match node:
            case ast.Assign(targets=targets) if any(_assigns(target, name) for target in targets):
                return True
            case ast.AnnAssign(target=target) | ast.AugAssign(target=target) | ast.For(target=target) if _assigns(
                target, name
            ):
                return True
            case ast.NamedExpr(target=ast.Name(id=bound)) if bound == name:
                return True
            case _:
                pass
    return False


def _assigns(target: ast.expr, name: str) -> bool:
    return any(isinstance(node, ast.Name) and node.id == name for node in walk_ast(target))


def _position(target: ast.expr, name: str) -> int | None:
    match target:
        case ast.Name(id=bound) if bound == name:
            return None
        case ast.Tuple(elts=elements) if all(isinstance(item, ast.Name) for item in elements):
            return next((index for index, item in enumerate(_names(target)) if item == name), -1)
        case _:
            return -1


def _names(target: ast.expr) -> list[str]:
    return [item.id for item in target.elts if isinstance(item, ast.Name)] if isinstance(target, ast.Tuple) else []


def _rows(node: ast.expr | None) -> tuple[ast.expr, ...] | None:
    match node:
        case ast.List(elts=rows) | ast.Tuple(elts=rows) | ast.Set(elts=rows):
            return None if any(isinstance(row, ast.Starred) for row in rows) else tuple(rows)
        case _:
            return None


def _row_write(node: ast.AST, name: str) -> _RowWrite | None:
    match node:
        case (
            ast.Assign(targets=[ast.Name(id=target)], value=value)
            | ast.AnnAssign(target=ast.Name(id=target), value=value)
        ) if target == name:
            return _RowWrite(() if value is None else _rows(value), binds=True)
        case ast.AugAssign(target=ast.Name(id=target), op=ast.Add(), value=value) if target == name:
            return _RowWrite(_rows(value), binds=False)
        case ast.Call(func=ast.Attribute(value=ast.Name(id=target), attr=grow), args=[item], keywords=[]) if (
            target == name and grow in _GROWERS
        ):
            return _RowWrite((item,) if grow == "append" else _rows(item), binds=False)
        case _:
            return None


def _keyed_collection(iterable: ast.expr) -> str | None:
    match iterable:
        case ast.Call(func=ast.Attribute(value=inner, attr=view), args=[], keywords=[]) if view in _KEY_VIEWS:
            return _collection_name(inner)
        case _:
            return _collection_name(iterable)


def _collection_name(node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name):
            return name
        case ast.Attribute(value=ast.Name(id="self"), attr=attribute):
            return f"self.{attribute}"
        case _:
            return None


def _annotated_collections(tree: ast.Module) -> dict[str, ast.expr]:
    annotated: dict[str, ast.expr] = {}
    for statement in tree.body:
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            annotated[statement.target.id] = statement.annotation
    for node in walk_ast(tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Attribute):
            if (name := _collection_name(node.target)) is not None:
                annotated.setdefault(name, node.annotation)
        elif isinstance(node, ast.ClassDef):
            for statement in node.body:
                if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                    annotated.setdefault(f"self.{statement.target.id}", statement.annotation)
    return annotated
