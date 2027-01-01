from __future__ import annotations

import ast
import builtins
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from itertools import pairwise
import re
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint._source import python_source_lines
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._httpx_clients import stable_binding
from sarj_python_lint.rules._inline_proofs import (
    NESTED_DEFINITIONS,
    OPAQUE_SCOPES,
    builtin_instance,
    declares_plain_data,
    own_method,
    replaces_attribute,
)
from sarj_python_lint.rules._logging import LOG_METHODS
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._plain_records import PlainRecords
from sarj_python_lint.rules._quiet_values import QuietValues
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_BUILTIN_NAMES = frozenset(dir(builtins))
_COLLECTIONS = frozenset({"dict", "frozenset", "list", "reversed", "set", "sorted", "tuple"})
_DATA_CALLS = frozenset(
    {
        "Path",
        "PurePath",
        "PurePosixPath",
        "b64decode",
        "b64encode",
        "casefold",
        "decode",
        "digest",
        "dumps",
        "encode",
        "endswith",
        "hexdigest",
        "isoformat",
        "items",
        "keys",
        "loads",
        "lower",
        "lstrip",
        "model_dump",
        "model_dump_json",
        "model_json_schema",
        "model_validate",
        "model_validate_json",
        "normalize",
        "partition",
        "read_bytes",
        "read_text",
        "removeprefix",
        "removesuffix",
        "rpartition",
        "rsplit",
        "rstrip",
        "split",
        "splitlines",
        "startswith",
        "strftime",
        "strip",
        "timestamp",
        "total_seconds",
        "upper",
        "urlsafe_b64decode",
        "urlsafe_b64encode",
        "values",
        "zfill",
    }
)
_LAZY_VIEWS = frozenset({"enumerate", "filter", "iter", "map", "range", "zip"})
_PATTERN_CALLS = frozenset({"findall", "finditer", "fullmatch", "match", "search", "split", "sub"})
_TRANSLATIONS = frozenset({"_", "gettext", "ngettext", "pgettext"})
_PROCESS_CALLS = frozenset({"Popen", "call", "check_call", "check_output", "run"})
_SCALAR_BUILTINS = frozenset(
    {
        "abs",
        "ascii",
        "bool",
        "bytes",
        "float",
        "format",
        "hash",
        "hex",
        "id",
        "int",
        "len",
        "ord",
        "repr",
        "round",
        "str",
    }
)
_CLASS_NAME = re.compile(r"_*[A-Z](?=\w*[a-z])\w*")
_MAX_WALRUS_READS = 3
_MAX_LINE_LENGTH = 120
_MAX_VALUE_LENGTH = 80
_EXPLANATORY_VALUES = (ast.Name, ast.BinOp, ast.BoolOp, ast.Compare, ast.IfExp)
_POSTFIX_VALUES = (ast.Name, ast.Attribute, ast.Call, ast.Subscript)
_EFFECTS = (ast.Call, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr, *OPAQUE_SCOPES)


@dataclass(frozen=True)
class _Finding:
    assignment: ast.Assign
    name: str
    value: str
    walrus: bool
    read: ast.Name
    consumer: ast.stmt
    prefix: tuple[ast.AST, ...] | None
    usage: _ScopeUsage


@final
class InlineSingleUseLocal(Rule):
    id = "inline-single-use-local"
    code = "SARJ592"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Inline a local that only feeds the immediately following statement.",
        rationale=(
            "A one-line temporary that is read only by the next statement adds a name, a line and a "
            "reader indirection without carrying state forward. Writing the expression at its single use "
            "keeps the data flow local; binding it with `:=` at its first argument keeps one call self-contained "
            "when that call reads the value more than once."
        ),
        remediation=(
            "Replace `value = compute(); consume(value)` with `consume(compute())`. When the next call reads "
            "the value up to three times, bind it at its first argument: "
            "`Record(id=(record_id := new_id()), path=f'{record_id}.wav')`. Keep the separate statement when the "
            "name is an intentional debugging boundary or the inlined call would stop reading clearly."
        ),
        category=RuleCategory.STYLE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Only plain single-name assignments of one-line values inside non-test functions are checked; annotated, augmented and unpacking assignments, literals and aliases are excluded. Tests keep separately named arrange and act steps.",
            "Named arithmetic (including arithmetic passed to built-in int or float), comparisons, boolean expressions, conditional expressions and comprehensions are treated as explanatory variables and kept. The consumer must start on the next line; a blank line or comment marks an intentional paragraph boundary.",
            "Values containing lambdas or comprehensions, reads inside an existing assignment expression, positions that would need parentheses (an awaited value used as an attribute, subscript or callee target), f-string positions for values other than simple attribute, subscript or argument-free call reads, values longer than 80 characters and inlined lines longer than 120 columns are excluded. Augmented assignments are excluded so effectful values do not hide inside accumulation.",
            "The name must be bound exactly once in the function, must not be global, nonlocal or captured by a nested scope, and every read must be in the header of the immediately following statement (the whole simple statement, an if test, for iterable, with items or match subject).",
            "Reads inside lambdas, comprehensions, conditional expressions, non-first boolean operands, while tests and compound-statement bodies are excluded because inlining would change how often or whether the value is evaluated.",
            "The matcher excludes calls, awaits, yields, assignment expressions, comprehensions, subscripts and non-callee attribute reads evaluated before the first read. Callable lookup and implicit operations can still affect evaluation order.",
            "Single reads have an inline edit when removing the assignment preserves syntax and comments. The edit is applied when only constants, unchanged locals, builtins, names the module binds once, and attributes of imported modules, of classes, of built-in containers and compiled patterns, methods of the same class, or methods that the declared type of a name defines are read first, or when computing the value and what is read first cannot affect each other: a display, f-string, standard-library call or method of a built-in type over values of declared types runs no project code. If the receiver may be a property or has no declared type, the value must also read nothing that can change and be unable to fail. A property of a class in another file and values that contradict their annotations are not seen. Other calls moved after a method lookup require manual review. So does an object that could be freed earlier than before, which closes a socket or deletes a temporary file: the value must be plain data, such as a string, parsed JSON, a validated model, or the result of a function or method, in this file or an imported first-party one, whose return annotation names only plain data. A value with quotes, a backslash or a `#` is not moved into an f-string when the project supports Python before 3.12.",
            "The fix keeps the assignment when removing it would create code that Ruff asks to fold or simplify (such as SIM102, SIM105, SIM108, SIM110, SIM117, PLR5501, C414, G004), or inline a call with a literal string or f-string argument into a raise, which can trigger Ruff EM101 or EM102.",
            "`return name` is owned by Ruff RET504, assertions are excluded because optimized runs remove them, and exception-constructor arguments in `raise` are excluded because Ruff EM101/EM102 require the message variable.",
            "The `:=` form is suggested only when two or three reads sit inside the next statement's top-level call and the first read is a direct argument of that call. Comments between the statements, suppressions, generated files and stubs are respected.",
        ),
        examples={
            "single-use-temporary": RuleExample(
                title="A temporary only feeds the next call",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": "async def store(objects, path, audio):\n"
                    "    payload = encode(audio)\n"
                    "    await objects.upload(path=path, data=payload)\n"
                },
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "inlined-expression": RuleExample(
                title="The expression is written at its single use",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": "async def store(objects, path, audio):\n"
                    "    await objects.upload(path=path, data=encode(audio))\n"
                },
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
            "inline-literal-display": RuleExample(
                title="Inline a literal display into its first-argument use",
                outcome=ExampleOutcome.MATCH,
                files={"service.py": "def send(publish):\n    options = {'ready': True}\n    publish(options)\n"},
                fixed_files={"service.py": "def send(publish):\n    publish({'ready': True})\n"},
                focus_path="service.py",
                expected_count=1,
                public=False,
            ),
            "value-reused-later": RuleExample(
                title="A value that later statements read keeps its name",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": "async def store(objects, path, audio):\n"
                    "    payload = encode(audio)\n"
                    "    await objects.upload(path=path, data=payload)\n"
                    "    return len(payload)\n"
                },
                focus_path="service.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.path.suffix == ".pyi" or context.generated or is_test_path(context.path):
            return []
        if context.tree is None:
            return []
        comments = comment_line_numbers(context.source)
        diagnostics: list[Diagnostic] = []
        records = PlainRecords(context)
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            for finding in _function_findings(function, context.source_lines, comments):
                assignment = finding.assignment
                if context.suppressions.is_suppressed(assignment.lineno, self.code) or _numeric_conversion(
                    assignment.value, context
                ):
                    continue
                message = (
                    f"`{finding.name}` is only read by the next call; bind it at its first argument as "
                    f"`({finding.name} := {finding.value})` instead of a separate statement."
                    if finding.walrus
                    else f"`{finding.name}` only feeds the next statement; inline `{finding.value}` at its use."
                )
                diagnostics.append(
                    Diagnostic(
                        context.path,
                        assignment.lineno,
                        assignment.col_offset + 1,
                        self.code,
                        message,
                        severity=Severity.ERROR,
                        fixes=_fixes(context, finding, comments, records),
                    )
                )
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _function_findings(
    function: ast.FunctionDef | ast.AsyncFunctionDef, lines: Sequence[str], comments: frozenset[int]
) -> Iterator[_Finding]:
    usage = _ScopeUsage.of(function)
    for body in _blocks(function.body):
        for assignment, consumer in pairwise(body):
            if (finding := _finding(assignment, consumer, usage, lines, comments)) is not None:
                yield finding


def _finding(
    assignment: ast.stmt,
    consumer: ast.stmt,
    usage: _ScopeUsage,
    lines: Sequence[str],
    comments: frozenset[int],
) -> _Finding | None:
    match assignment:
        case ast.Assign(targets=[ast.Name(id=name)], value=value, type_comment=None):
            pass
        case _:
            return None
    if (
        consumer.lineno != (assignment.end_lineno or 0) + 1
        or comments.intersection(range(assignment.lineno, consumer.lineno))
        or name in usage.excluded
        or usage.stores.get(name, 0) != 1
    ):
        return None
    segment = _single_line_segment(value, lines)
    reads = usage.loads.get(name, [])
    if (
        segment is None
        or not _compact_value(value, segment)
        or not reads
        or (site := _first_safe_read(consumer, reads)) is None
    ):
        return None
    first, prefix = site
    walrus = len(reads) > 1
    replacement = f"({name} := {segment})" if walrus else segment
    if not _fits(first, name, replacement, lines) or _awkward_position(first, value, consumer):
        return None
    if _variant_blocked(consumer, name, first, reads, walrus=walrus):
        return None
    return _Finding(assignment, name, segment, walrus, first, consumer, prefix, usage)


def _fixes(
    context: PythonFileContext, finding: _Finding, comments: frozenset[int], records: PlainRecords
) -> tuple[Fix, ...]:
    read = finding.read
    assignment = finding.assignment
    if finding.walrus or read.end_col_offset is None or assignment.end_lineno != assignment.lineno:
        return ()
    if assignment.end_col_offset is None:
        return ()
    if comments.intersection(range(assignment.lineno - 1, read.lineno + 1)) or context.rebinds_names:
        return ()
    if (
        _ruff_would_fold(context.parents.get(assignment), finding)
        or _ruff_would_collect(context, finding)
        or _ruff_would_simplify(context, finding)
    ):
        return ()
    if (
        isinstance(finding.consumer, ast.Raise)
        and isinstance(assignment.value, ast.Call)
        and any(
            isinstance(argument, ast.JoinedStr)
            or (isinstance(argument, ast.Constant) and isinstance(argument.value, str))
            for argument in _call_arguments(assignment.value)
        )
    ):
        return ()
    raw = context.source_lines[assignment.lineno - 1].encode()
    if raw[: assignment.col_offset].strip() or raw[assignment.end_col_offset :].strip():
        return ()
    replacement = _replacement(context, finding)
    if replacement is None or _breaks_older_fstring(context, finding, replacement):
        return ()
    return (
        Fix(
            "Inline the single-use local",
            AutofixPolicy.SAFE if _prefix_unaffected(context, finding, records) else AutofixPolicy.SUGGESTION,
            python_source_hash(context.source),
            (
                TextEdit(assignment.lineno, 1, assignment.lineno + 1, 1, ""),
                TextEdit(read.lineno, read.col_offset + 1, read.lineno, read.end_col_offset + 1, replacement),
            ),
        ),
    )


def _breaks_older_fstring(context: PythonFileContext, finding: _Finding, replacement: str) -> bool:
    return (
        any(character in replacement for character in "'\"\\#")
        and any(
            isinstance(node, ast.JoinedStr) and _contains(node, finding.read) for node in walk_ast(finding.consumer)
        )
        and context.session.python_target.has_declared_support_before(context.path, (3, 12))
    )


def _replacement(context: PythonFileContext, finding: _Finding) -> str | None:
    consumer = finding.consumer
    read = finding.read
    segment = ast.get_source_segment(context.source, consumer)
    if segment is None or read.end_col_offset is None:
        return None
    lines = python_source_lines(segment)
    index = read.lineno - consumer.lineno
    indent = consumer.col_offset if index == 0 else 0
    line = lines[index].encode()
    start = read.col_offset - indent
    end = read.end_col_offset - indent
    expected = deepcopy(consumer, {id(read): finding.assignment.value})
    for replacement in (finding.value, f"({finding.value})"):
        if not _fits(read, finding.name, replacement, context.source_lines):
            return None
        lines[index] = (line[:start] + replacement.encode() + line[end:]).decode()
        try:
            parsed = ast.parse("\n".join(lines))
        except SyntaxError:
            continue
        if len(parsed.body) == 1 and ast.compare(parsed.body[0], expected):
            return replacement
    return None


def _numeric_conversion(value: ast.expr, context: PythonFileContext) -> bool:
    match value:
        case ast.Call(func=ast.Name(id="int" | "float") as callee, args=[argument], keywords=[]):
            return (
                isinstance(argument, ast.Constant | ast.BinOp | ast.UnaryOp)
                and _numeric_operand(argument)
                and RuntimeNames(context).builtin(callee)
            )
        case _:
            return False


def _numeric_operand(value: ast.expr) -> bool:
    match value:
        case ast.Constant(value=int() | float() | complex()) if not isinstance(value.value, bool):
            return True
        case ast.Name():
            return True
        case ast.Attribute(value=operand) | ast.UnaryOp(op=ast.UAdd() | ast.USub(), operand=operand):
            return _numeric_operand(operand)
        case ast.BinOp(
            left=left,
            op=ast.Add() | ast.Sub() | ast.Mult() | ast.Div() | ast.FloorDiv() | ast.Mod() | ast.Pow(),
            right=right,
        ):
            return _numeric_operand(left) and _numeric_operand(right)
        case _:
            return False


def _ruff_would_fold(parent: ast.AST | None, finding: _Finding) -> bool:
    pair = [finding.assignment, finding.consumer]
    match parent:
        case ast.If(body=body, orelse=[]) if body == pair:
            return isinstance(finding.consumer, ast.If) and not finding.consumer.orelse
        case ast.If(body=body, orelse=orelse) if pair in (body, orelse):
            return isinstance(finding.consumer, ast.Assign | ast.Return) or (
                orelse == pair and isinstance(finding.consumer, ast.If)
            )
        case ast.For(body=body) | ast.AsyncFor(body=body) if body == pair:
            return isinstance(finding.consumer, ast.If)
        case ast.With(body=body) | ast.AsyncWith(body=body) if body == pair:
            return isinstance(finding.consumer, ast.With | ast.AsyncWith)
        case ast.Try(body=body, handlers=[ast.ExceptHandler(body=[ast.Pass()])]) if body == pair:
            return True
        case _:
            return False


def _ruff_would_collect(context: PythonFileContext, finding: _Finding) -> bool:
    match finding.consumer:
        case ast.Expr(value=ast.Call(func=ast.Attribute(attr="append" | "add" | "discard" | "write"))):
            pass
        case ast.Assign(targets=[ast.Subscript()]):
            pass
        case _:
            return False
    body = [finding.assignment, finding.consumer]
    parent = context.parents.get(finding.assignment)
    if isinstance(parent, ast.If) and parent.body == body and not parent.orelse:
        body = [parent]
        parent = context.parents.get(parent)
    return isinstance(parent, ast.For | ast.AsyncFor) and parent.body == body


def _ruff_would_simplify(context: PythonFileContext, finding: _Finding) -> bool:
    parent = context.parents.get(finding.read)
    if isinstance(parent, ast.keyword):
        if parent.arg is None and isinstance(finding.assignment.value, ast.Dict):
            return True
        parent = context.parents.get(parent)
    display = isinstance(finding.assignment.value, ast.List | ast.Tuple | ast.Set | ast.Dict)
    if isinstance(parent, ast.BinOp | ast.Compare):
        return display or (isinstance(parent, ast.Compare) and _views_keys(finding.assignment.value))
    if not isinstance(parent, ast.Call):
        return False
    outer = terminal_name(parent.func)
    if (display and outer in {"fromkeys", "join"}) or (outer == "starmap" and _calls_zip(finding.assignment.value)):
        return True
    match finding.assignment.value:
        case ast.JoinedStr() | ast.BinOp() | ast.Call(func=ast.Attribute(attr="format") | ast.Name(id="str" | "repr")):
            return outer in LOG_METHODS or outer in _TRANSLATIONS
        case ast.List() | ast.Tuple() | ast.Set() | ast.Dict():
            return outer in _COLLECTIONS or outer in _PROCESS_CALLS
        case ast.Subscript(slice=ast.Slice()):
            return outer in _COLLECTIONS
        case ast.Call(func=callee):
            inner = terminal_name(callee)
            return (outer in _COLLECTIONS and inner in _COLLECTIONS) or outer in {"int", inner}
        case _:
            return False


def _calls_zip(value: ast.expr) -> bool:
    return isinstance(value, ast.Call) and terminal_name(value.func) == "zip"


def _views_keys(value: ast.expr) -> bool:
    return isinstance(value, ast.Call) and terminal_name(value.func) == "keys"


def _prefix_unaffected(context: PythonFileContext, finding: _Finding, records: PlainRecords) -> bool:
    if finding.prefix is None:
        return False
    before = [node for node in finding.prefix if isinstance(node, ast.expr) and not isinstance(node, ast.Constant)]
    if all(isinstance(node, ast.Name) and node.id in finding.usage.stable_parameters for node in before):
        return _plain_data(context, records, finding.assignment.value)
    value = finding.assignment.value
    if not _plain_data(context, records, value):
        return False
    if all(_keeps_meaning(node, context, finding, records) for node in before) and records.stays_the_same(
        value, before
    ):
        return True
    return _cannot_reach(context, records, value, before)


def _cannot_reach(
    context: PythonFileContext, records: PlainRecords, value: ast.expr, before: Sequence[ast.expr]
) -> bool:
    quiet = QuietValues(context, records)
    if any(word in context.source for word in ("ctypes", "weakref")) or not all(
        isinstance(node, ast.Name | ast.Attribute) or quiet.reads_only_fixed_values(node) for node in before
    ):
        return False
    before = [node for node in before if isinstance(node, ast.Name | ast.Attribute)]
    return quiet.is_certain(value) or (quiet.runs_no_own_code(value) and all(map(quiet.is_plain_lookup, before)))


def _keeps_meaning(node: ast.expr, context: PythonFileContext, finding: _Finding, records: PlainRecords) -> bool:
    match node:
        case ast.Name(id=name):
            return (
                name in finding.usage.stable_parameters
                or _constant_local(name, finding)
                or _constant_global(node, context)
            )
        case ast.Attribute(value=ast.Constant()):
            return True
        case ast.Attribute(value=ast.Name() as owner, attr=name):
            return (
                builtin_instance(owner, context)
                or own_method(node, context) is not None
                or (
                    _namespace(owner, context)
                    and not replaces_attribute(name, context)
                    and not records.may_be_reassigned(node)
                )
                or (records.has_fixed_method(node) and not replaces_attribute(name, context))
            )
        case _:
            return False


def _constant_local(name: str, finding: _Finding) -> bool:
    return (
        name in finding.usage.stores
        and name not in finding.usage.excluded
        and not any(isinstance(node, ast.NamedExpr) for node in walk_ast(finding.assignment.value))
    )


def _plain_data(context: PythonFileContext, records: PlainRecords, value: ast.expr) -> bool:
    match value:
        case ast.JoinedStr():
            return True
        case ast.Await(value=ast.Call() as inner):
            return declares_plain_data(context, value) or records.holds(value) or _plain_data(context, records, inner)
        case ast.Attribute(value=inner, attr=name):
            return not _may_be_built_on_read(context, name) and _plain_data(context, records, inner)
        case ast.Subscript(value=inner):
            return not _may_be_built_on_read(context, "__getitem__") and _plain_data(context, records, inner)
        case ast.Starred(value=inner):
            return _plain_data(context, records, inner)
        case ast.BinOp(left=left, right=right):
            return _all_plain(context, records, (left, right))
        case ast.Dict(keys=keys, values=values):
            return _all_plain(context, records, [item for item in (*keys, *values) if item is not None])
        case ast.List(elts=elements) | ast.Tuple(elts=elements) | ast.Set(elts=elements):
            return _all_plain(context, records, elements)
        case ast.Call():
            return _returns_plain_data(context, records, value)
        case _:
            return not any(
                isinstance(node, ast.Call | ast.Await | ast.Yield | ast.YieldFrom) for node in walk_ast(value)
            )


def _may_be_built_on_read(context: PythonFileContext, name: str) -> bool:
    return any(
        node.name == name
        and (
            name == "__getitem__"
            or any(terminal_name(decorator) in {"cached_property", "property"} for decorator in node.decorator_list)
        )
        and (
            node.returns is None
            or any(
                (isinstance(part, ast.Name) and part.id not in _SCALAR_BUILTINS | _COLLECTIONS)
                or (isinstance(part, ast.Constant) and isinstance(part.value, str))
                for part in walk_ast(node.returns)
            )
        )
        for node in context.nodes(ast.FunctionDef)
    )


def _all_plain(context: PythonFileContext, records: PlainRecords, values: Sequence[ast.expr]) -> bool:
    return all(_plain_data(context, records, value) for value in values)


def _returns_plain_data(context: PythonFileContext, records: PlainRecords, call: ast.Call) -> bool:
    quiet = QuietValues(context, records)
    if quiet.is_data_call(call):
        return True
    if quiet.is_holder_call(call):
        return _all_plain(context, records, _call_arguments(call))
    match call.func:
        case ast.Name(id=name) as callee if RuntimeNames(context).builtin(callee):
            return name in _SCALAR_BUILTINS or (
                name in _COLLECTIONS | _LAZY_VIEWS | {"max", "min"}
                and _all_plain(context, records, _call_arguments(call))
            )
        case ast.Attribute(attr=name, value=ast.Name() as owner) if name in _PATTERN_CALLS and builtin_instance(
            owner, context
        ):
            return True
        case ast.Attribute(attr="get" | "pop", value=owner) if records.is_data(owner):
            return _all_plain(context, records, _call_arguments(call))
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return (
                name in _DATA_CALLS
                or declares_plain_data(context, call)
                or records.holds(call)
                or RuntimeNames(context).imported_qualified(call.func) == "os.open"
            )
        case _:
            return False


def _constant_global(node: ast.Name, context: PythonFileContext) -> bool:
    if node.id in _BUILTIN_NAMES and RuntimeNames(context).builtin(node):
        return True
    binding = stable_binding(context, node.id, node)
    if isinstance(binding, ast.Name):
        return context.binding_inventory.scope(binding) is context.tree
    return isinstance(binding, ast.alias | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)


def _namespace(owner: ast.Name, context: PythonFileContext) -> bool:
    match stable_binding(context, owner.id, owner):
        case ast.ClassDef():
            return True
        case ast.alias() as alias:
            return isinstance(context.parents.get(alias), ast.Import) or _CLASS_NAME.fullmatch(alias.name) is not None
        case _:
            return False


def _first_safe_read(
    consumer: ast.stmt, reads: Sequence[ast.Name]
) -> tuple[ast.Name, tuple[ast.AST, ...] | None] | None:
    if (headers := _headers(consumer)) is None:
        return None
    ordered = [node for header in headers for node in _evaluation(header)]
    positions = {id(node): index for index, node in enumerate(ordered)}
    if not reads or any(id(read) not in positions for read in reads):
        return None
    first = min(reads, key=lambda read: positions[id(read)])
    before = ordered[: positions[id(first)]]
    if any(isinstance(node, _EFFECTS) for node in before) or _unsafe_before(before, headers):
        return None
    in_order = _contains(headers[0], first) and not _deferred_read(headers[0], first)
    return first, tuple(before) if in_order else None


def _deferred_read(header: ast.AST, read: ast.Name) -> bool:
    return any(_contains(operand, read) for node in walk_ast(header) for operand in _deferred_operands(node))


def _deferred_operands(node: ast.AST) -> Iterable[ast.AST]:
    match node:
        case ast.Call(keywords=keywords):
            unpack = next((index for index, keyword in enumerate(keywords) if keyword.arg is None), len(keywords))
            return (keyword.value for keyword in keywords[unpack + 1 :])
        case ast.Compare(comparators=[_, *later]):
            return later
        case ast.Dict(keys=[_, *keys], values=[_, *values]):
            return (item for item in (*keys, *values) if item is not None)
        case _:
            return ()


def _variant_blocked(
    consumer: ast.stmt, name: str, first: ast.Name, reads: Sequence[ast.Name], *, walrus: bool
) -> bool:
    if walrus:
        return len(reads) > _MAX_WALRUS_READS or not _direct_argument_of_top_call(consumer, first, reads)
    return _returns_name(consumer, name) or _raise_argument(consumer, first)


def _compact_value(value: ast.expr, segment: str) -> bool:
    return (
        value.lineno == value.end_lineno
        and len(segment) <= _MAX_VALUE_LENGTH
        and not isinstance(value, _EXPLANATORY_VALUES)
        and not _literal(value)
        and not any(isinstance(inner, OPAQUE_SCOPES) for inner in walk_ast(value))
    )


def _single_line_segment(value: ast.expr, lines: Sequence[str]) -> str | None:
    if value.lineno != value.end_lineno or value.end_col_offset is None or value.lineno > len(lines):
        return None
    return lines[value.lineno - 1].encode()[value.col_offset : value.end_col_offset].decode(errors="replace")


def _fits(read: ast.Name, name: str, replacement: str, lines: Sequence[str]) -> bool:
    line = lines[read.lineno - 1]
    return len(line) - len(name) + len(replacement) <= _MAX_LINE_LENGTH


def _awkward_position(read: ast.Name, value: ast.expr, consumer: ast.stmt) -> bool:
    for node in walk_ast(consumer):
        match node:
            case ast.Attribute(value=target) | ast.Subscript(value=target) | ast.Call(func=target) if target is read:
                return not isinstance(value, _POSTFIX_VALUES)
            case ast.NamedExpr(value=bound) if _contains(bound, read):
                return True
            case ast.JoinedStr() if _contains(node, read):
                return not _plain_lookup(value)
            case _:
                pass
    return False


def _contains(node: ast.AST, read: ast.Name) -> bool:
    return any(inner is read for inner in walk_ast(node))


def _plain_lookup(value: ast.expr) -> bool:
    match value:
        case ast.Attribute() | ast.Subscript() | ast.Call(args=[], keywords=[]):
            return True
        case _:
            return False


@dataclass(frozen=True)
class _ScopeUsage:
    loads: Mapping[str, list[ast.Name]]
    stores: Mapping[str, int]
    excluded: frozenset[str]
    stable_parameters: frozenset[str]

    @classmethod
    def of(cls, function: ast.FunctionDef | ast.AsyncFunctionDef) -> _ScopeUsage:
        loads: dict[str, list[ast.Name]] = {}
        stores: dict[str, int] = {}
        parameters = {argument.arg for argument in _arguments(function.args)}
        excluded: set[str] = set()
        for node, nested in _walk_scope(function):
            match node:
                case ast.Name(id=name, ctx=ast.Load()):
                    if nested:
                        excluded.add(name)
                    else:
                        loads.setdefault(name, []).append(node)
                case ast.Name(id=name):
                    if nested:
                        excluded.add(name)
                    stores[name] = stores.get(name, 0) + 1
                case ast.Global(names=names) | ast.Nonlocal(names=names):
                    excluded.update(names)
                case ast.ExceptHandler(name=str(name)) | ast.MatchAs(name=str(name)) | ast.MatchStar(name=str(name)):
                    excluded.add(name)
                case ast.MatchMapping(rest=str(name)):
                    excluded.add(name)
                case ast.alias(name=module, asname=asname):
                    excluded.add(asname or module.split(".")[0])
                case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                    excluded.add(name)
                case _:
                    pass
        return cls(loads, stores, frozenset(excluded | parameters), frozenset(parameters - excluded - stores.keys()))


def _arguments(arguments: ast.arguments) -> Iterator[ast.arg]:
    yield from arguments.posonlyargs
    yield from arguments.args
    yield from arguments.kwonlyargs
    if arguments.vararg is not None:
        yield arguments.vararg
    if arguments.kwarg is not None:
        yield arguments.kwarg


def _walk_scope(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[tuple[ast.AST, bool]]:
    pending: list[tuple[ast.AST, bool]] = [(statement, False) for statement in function.body]
    while pending:
        node, nested = pending.pop()
        yield node, nested
        inner = nested or isinstance(node, (*NESTED_DEFINITIONS, *OPAQUE_SCOPES))
        pending.extend((child, inner) for child in child_nodes(node))


def _blocks(body: list[ast.stmt]) -> Iterator[list[ast.stmt]]:
    yield body
    for statement in body:
        for nested in _child_blocks(statement):
            yield from _blocks(nested)


def _child_blocks(statement: ast.stmt) -> list[list[ast.stmt]]:
    match statement:
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return [body, orelse]
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return [body]
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=final)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=final)
        ):
            return [
                body,
                *(handler.body for handler in handlers),
                orelse,
                final,
            ]
        case ast.Match(cases=cases):
            return [case.body for case in cases]
        case _:
            return []


def _headers(statement: ast.stmt) -> list[ast.AST] | None:
    match statement:
        case ast.If(test=test):
            return [test]
        case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable):
            return [iterable]
        case ast.With(items=items) | ast.AsyncWith(items=items):
            return [item.context_expr for item in items]
        case ast.Match(subject=subject):
            return [subject]
        case ast.Expr() | ast.Assign() | ast.AnnAssign() | ast.Return() | ast.Raise():
            return [statement]
        case _:
            return None


def _evaluation(node: ast.AST) -> Iterator[ast.AST]:
    match node:
        case ast.Assign(targets=targets, value=value):
            children: Sequence[ast.AST] = [value, *targets]
        case ast.AnnAssign(target=target, value=value):
            children = [target] if value is None else [value, target]
        case ast.Dict(keys=keys, values=values):
            children = [
                part for key, item in zip(keys, values, strict=True) for part in (key, item) if part is not None
            ]
        case ast.Call(func=func, args=args, keywords=keywords):
            children = [func, *args, *(keyword.value for keyword in keywords)]
        case ast.BoolOp(values=values):
            children = values[:1]
        case ast.IfExp(test=test):
            children = [test]
        case _ if isinstance(node, (*OPAQUE_SCOPES, *NESTED_DEFINITIONS)):
            children = []
        case _:
            children = list(child_nodes(node))
    for child in children:
        yield from _evaluation(child)
    yield node


def _unsafe_before(before: Sequence[ast.AST], headers: Sequence[ast.AST]) -> bool:
    callees = {
        id(part)
        for header in headers
        for call in walk_ast(header)
        if isinstance(call, ast.Call)
        for part in walk_ast(call.func)
    }
    return any(
        isinstance(node, ast.Subscript) or (isinstance(node, ast.Attribute) and id(node) not in callees)
        for node in before
    )


def _literal(node: ast.expr) -> bool:
    match node:
        case ast.Constant() | ast.UnaryOp(operand=ast.Constant()):
            return True
        case _:
            return False


def _returns_name(statement: ast.stmt, name: str) -> bool:
    return isinstance(statement, ast.Return) and isinstance(statement.value, ast.Name) and statement.value.id == name


def _raise_argument(statement: ast.stmt, read: ast.Name) -> bool:
    if not isinstance(statement, ast.Raise) or statement.exc is None:
        return False
    return any(
        isinstance(call, ast.Call)
        and any(node is read for argument in _call_arguments(call) for node in walk_ast(argument))
        for call in walk_ast(statement.exc)
    )


def _call_arguments(call: ast.Call) -> list[ast.expr]:
    return [*call.args, *(keyword.value for keyword in call.keywords)]


def _direct_argument_of_top_call(statement: ast.stmt, first: ast.Name, reads: Sequence[ast.Name]) -> bool:
    match statement:
        case ast.Expr(value=value) | ast.Assign(value=value) | ast.Return(value=value) | ast.AnnAssign(value=value):
            pass
        case _:
            return False
    if isinstance(value, ast.Await):
        value = value.value
    if not isinstance(value, ast.Call):
        return False
    arguments = _call_arguments(value)
    if not any(argument is first for argument in arguments):
        return False
    inside = {id(node) for argument in arguments for node in walk_ast(argument)}
    return all(id(read) in inside for read in reads)
