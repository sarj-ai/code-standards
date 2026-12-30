import ast
from dataclasses import dataclass
import re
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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import NodeIndex, children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._nonempty_guards import assigned_value, in_try_except
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._runtime_names import RuntimeNames
from sarj_python_lint.rules._suite_flow import previous_statements, statement_dominates


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_SPLIT_METHODS: Final = frozenset({"rsplit", "split", "splitlines"})
_INDEX_EXCEPTIONS: Final = frozenset({"Exception", "IndexError", "LookupError"})
_RE_SOURCES: Final = frozenset({"re", "regex"})
_NON_STR_SPLIT_SOURCES: Final = frozenset({"ntpath", "numpy", "os.path", "posixpath", "re", "regex", "shlex", "torch"})
_OS_SOURCES: Final = frozenset({"os"})
_EXITS: Final = (ast.Return, ast.Raise, ast.Break, ast.Continue)
_LEAF_SEPARATORS: Final = frozenset({".", "/", "_", ",", "\n", "\r", b".", b"/", b"_", b",", b"\n", b"\r"})
_STRIP_METHODS: Final = frozenset({"lstrip", "rstrip", "strip"})
_RIGHT_STRIP_METHODS: Final = frozenset({"rstrip", "strip"})
_CASE_METHODS: Final = frozenset({"casefold", "lower", "upper"})
_FIND_METHODS: Final = frozenset({"find", "rfind"})
_SPLIT_CALL_RE: Final = re.compile(r"\.(?:r?split|splitlines)\s*\(")
_CALL_SUBSCRIPT_RE: Final = re.compile(r"\)(?:[\s\\]|#[^\n]*)*\[")
_DICT_ROWS_RE: Final = re.compile(
    r"dict(?:[\s\\)]|#[^\n]*+)*+\((?:[\s\\(\[]|#[^\n]*+)*+"
    r"(?:\w|[^\x00-\x7f])++(?:[\s\\)]|#[^\n]*+)*+\."
    r"(?:[\s\\]|#[^\n]*+)*+(?:r?split|[lr]?strip)(?:[\s\\)]|#[^\n]*+)*+\("
)
_PAIR_SPLIT_RE: Final = re.compile(
    r",(?:[\s\\(]|#[^\n]*+)*+(?:\w|[^\x00-\x7f])++(?:[\s\\),\]]|#[^\n]*+)*+="
    r"(?:[\s\\(]|#[^\n]*+)*+(?:\w|[^\x00-\x7f])++(?:[\s\\)]|#[^\n]*+)*+\."
    r"(?:[\s\\]|#[^\n]*+)*+r?split(?:[\s\\)]|#[^\n]*+)*+\("
)
_MAX_GUARD_DEPTH: Final = 4
_TWO_PARTS: Final = 2
_MIN_NEG_OUT_OF_RANGE: Final = -2
_MAXSPLIT_ARG_COUNT: Final = 2
_FLIP_OP: Final[Mapping[type[ast.cmpop], type[ast.cmpop]]] = {
    ast.Eq: ast.Eq,
    ast.Gt: ast.Lt,
    ast.GtE: ast.LtE,
    ast.Lt: ast.Gt,
    ast.LtE: ast.GtE,
    ast.NotEq: ast.NotEq,
}

_BAD_EXAMPLE = """\
def extract_bearer_token(authorization: str) -> str:
    return authorization.split(" ", 1)[1]
"""

_GOOD_EXAMPLE = """\
def extract_bearer_token(authorization: str) -> str | None:
    scheme, sep, token = authorization.partition(" ")
    if not sep or scheme.casefold() != "bearer":
        return None
    return token
"""


@dataclass(frozen=True, slots=True)
class _ExprKey:
    name: str | None
    const_value: object
    is_const: bool
    node_type: type[ast.AST]
    dump: str | None
    prefix_names: frozenset[str]
    prefix_dumps: frozenset[str]


@dataclass(frozen=True, slots=True)
class _SepInfo:
    node: ast.expr
    key: _ExprKey
    value: str | bytes | None


@dataclass(frozen=True, slots=True)
class _GuardSpec:
    receiver: ast.expr
    recv_key: _ExprKey
    method: str
    sep: _SepInfo | None
    maxsplit: int | None
    min_parts: int
    at: ast.AST
    context: PythonFileContext


@final
class NoUnguardedSplitIndex(Rule):
    id = "no-unguarded-split-index"
    code = "SARJ718"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Guard split(), rsplit(), and splitlines() indexing or use partition() and rpartition().",
        rationale=(
            "Indexing `s.split(...)[1]` without proving the delimiter is present raises `IndexError` on malformed "
            "input, while `s.rsplit(sep, 1)[-1]` silently returns the entire input when `sep` is absent. "
            "A limit of one split guarantees at most two parts. Unpacking into two targets raises `ValueError` "
            "when there is only one part. Constructing a dictionary from split rows raises "
            "`ValueError` if any row has fewer or more than two parts."
        ),
        remediation=(
            "Use `head, sep, tail = s.partition(sep)` / `rpartition(sep)` and check `sep`, or guard with "
            "`if sep in s:` or `try ... except IndexError` before indexing. Catch `ValueError` if unpacking instead. "
            "For dictionary input, validate each row has exactly two parts or handle `ValueError` at construction."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Flags `s.split(...)[k]`, `s.rsplit(...)[k]`, and `s.splitlines()[k]` in production code when `k >= 1`, `k <= -2`, `splitlines()[0]` or `splitlines()[-1]`, or when `k == -1` on `split(sep)`/`rsplit(sep)` with an explicit non-leaf delimiter (excluding `.`, `/`, `_`, `,`, `\\n`, `\\r` and their `bytes` equivalents).",
            "Exempts constant, f-string, and literal-loop receivers with sufficient parts, non-`str` splits (`re`, `regex`, `os.path`, `posixpath`, `ntpath`, `shlex`, `numpy`, `torch`, and compiled regexes), `s.split(sep)[0]`, `try ... except IndexError`, and dominating `in`, `startswith`/`endswith` (including `.strip()`/`.lower()`/`.casefold()` wrappers and single-assignment boolean flags), `count()`, `find()`/`rfind()`, `len(s.split(...))`, and non-emptiness guards for `splitlines()[0]`/`[-1]`, with invalidation on receiver rebinding.",
            (
                "Warns on direct two-name unpacking of `split(sep, 1)` or `rsplit(sep, 1)` in the function body, "
                "outside nested blocks. Requires a nonempty matching literal separator and the first direct use of a "
                "`str` or `bytes` parameter. Ignores earlier branches that reject inputs containing a nonempty literal "
                "substring. Skips dynamic namespaces, wildcard imports, potentially mangled names and other bindings "
                "of the parameter except reuse as an unpack target."
            ),
            (
                "The unpacking warning does not infer caller guarantees, overload contracts, control flow across "
                "functions or whether the function deliberately raises `ValueError`."
            ),
            (
                "Warns on direct assignments and returns of `dict()` over a single generator or list comprehension "
                "in the function body. Looks for rows split on a nonempty string literal, optionally with a limit "
                "of one, from `sys.stdin`, `read_text().splitlines()` or a first-use `str` parameter split into rows. "
                "Skips decorated functions and filters other than row truthiness and negative prefix checks. "
                "Ignores a leading docstring. Requires stdin in the first statement. File paths must come from "
                "a first-use `pathlib.Path` parameter, a first-statement `Path` assignment with literal arguments "
                "or a local `argparse.ArgumentParser.parse_args()` result with a fallback filename. Requires any "
                "path assignment immediately before use. Skips intervening uses of the options other than reads "
                "of unrelated attributes. Requires literal arguments to read and split the input into rows. "
                "Assumes ordinary text and command-line APIs. Does not infer validation in callers."
            ),
            "Test files, test-support modules, and generated files are excluded.",
        ),
        examples={
            "unguarded-split-index": RuleExample(
                title="Indexing split()[1] without checking the delimiter raises IndexError on malformed input",
                outcome=ExampleOutcome.MATCH,
                files={"app/auth.py": _BAD_EXAMPLE},
                focus_path="app/auth.py",
                expected_count=1,
                public=True,
            ),
            "total-partition": RuleExample(
                title="Use partition() to destructure into a total 3-tuple",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/auth.py": _GOOD_EXAMPLE},
                focus_path="app/auth.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if is_test_path(context.path) or is_test_support_path(context.path):
            return []
        source = context.symbol_source
        check_subscripts = _has_split_subscript(source)
        check_pairs = "split" in source and "1" in source and _PAIR_SPLIT_RE.search(source) is not None
        check_rows = _has_split_rows(source)
        if not (check_subscripts or check_pairs or check_rows) or context.generated or (tree := context.tree) is None:
            return []
        findings: list[Diagnostic] = []
        if check_pairs:
            findings.extend(
                finding
                for node in context.nodes(ast.Assign)
                if (finding := _check_unpack(node, context, self.code)) is not None
            )
        if check_rows:
            findings.extend(_dict_findings(context, self.code))
        if check_subscripts:
            findings.extend(
                finding
                for node in _candidate_subscripts(context, tree)
                if (finding := _check_subscript(node, context, self.code)) is not None
            )
        return findings


def _has_split_rows(source: str) -> bool:
    return "split" in source and "dict" in source and _DICT_ROWS_RE.search(source) is not None


def _dict_findings(context: PythonFileContext, code: str) -> list[Diagnostic]:
    return [
        finding for node in context.nodes(ast.Call) if (finding := _check_dict_rows(node, context, code)) is not None
    ]


def _has_split_subscript(source: str) -> bool:
    match = _SPLIT_CALL_RE.search(source)
    return match is not None and _CALL_SUBSCRIPT_RE.search(source, match.end()) is not None


def _candidate_subscripts(context: PythonFileContext, tree: ast.Module) -> list[ast.Subscript]:
    subscripts = (
        context.nodes(ast.Subscript)
        if NodeIndex.shared(tree) is not None
        else (node for node in walk_ast(tree) if isinstance(node, ast.Subscript))
    )
    return [
        node
        for node in subscripts
        if isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and node.value.func.attr in _SPLIT_METHODS
    ]


def _check_unpack(node: ast.Assign, context: PythonFileContext, code: str) -> Diagnostic | None:
    match node:
        case ast.Assign(
            targets=[ast.Tuple(elts=targets) | ast.List(elts=targets)],
            value=ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="split" | "rsplit" as method)) as call,
        ) if len(targets) == _TWO_PARTS and all(isinstance(target, ast.Name) for target in targets):
            pass
        case _:
            return None
    sep = _separator_arg(call, method)
    if (
        sep is None
        or not (value := _str_or_bytes_literal(sep))
        or _maxsplit_literal(call, method) != 1
        or len(call.args) + len(call.keywords) != _MAXSPLIT_ARG_COUNT
        or not _first_parameter_use(node, name, targets, value, context)
    ):
        return None
    preferred = "rpartition" if method == "rsplit" else "partition"
    return Diagnostic(
        path=context.path,
        line=node.lineno,
        col=node.col_offset + 1,
        code=code,
        severity=Severity.WARNING,
        message=(
            f"Unpacking `.{method}(sep, 1)` into two values raises `ValueError` when the delimiter is absent. "
            f"Use `{preferred}()` and check the separator or handle `ValueError`."
        ),
    )


def _first_parameter_use(
    node: ast.stmt, name: str, targets: Sequence[ast.expr], separator: str | bytes, context: PythonFileContext
) -> bool:
    if name.startswith("_") and "__" in name:
        return False
    scope = context.parents.get(node)
    if (
        not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef)
        or context.binding_inventory.wildcard
        or name in context.binding_inventory.external_bindings
    ):
        return False
    bindings = context.binding_inventory.bindings.get(scope, {}).get(name, ())
    match [binding for binding in bindings if binding not in targets]:
        case [ast.arg(annotation=ast.Name() as annotation) as arg] if (
            arg is not scope.args.vararg
            and arg is not scope.args.kwarg
            and not any(_may_check_input(stmt, name) for stmt in previous_statements(node, scope))
        ):
            return not context.dynamic_namespace and AnnotationOrigins(context).builtin(
                annotation, type(separator).__name__, annotation
            )
        case _:
            return False


def _may_check_input(stmt: ast.stmt, name: str) -> bool:
    match stmt:
        case ast.If(
            test=ast.Compare(
                left=ast.Constant(value=str() | bytes() as literal), ops=[ast.In()], comparators=[ast.Name(id=receiver)]
            ),
            body=[*_, ast.Return() | ast.Raise()],
            orelse=[],
        ) if receiver == name and literal:
            return False
        case _:
            return any(isinstance(part, ast.Name) and part.id == name for part in walk_ast(stmt))


def _check_dict_rows(node: ast.Call, context: PythonFileContext, code: str) -> Diagnostic | None:
    match node:
        case ast.Call(func=ast.Name(id="dict"), args=[ast.GeneratorExp() | ast.ListComp() as rows], keywords=[]) if (
            len(rows.generators) == 1
        ):
            generator = rows.generators[0]
        case _:
            return None
    match generator, rows.elt:
        case (
            ast.comprehension(target=ast.Name(id=name), is_async=0),
            ast.Call(func=ast.Attribute(value=row, attr="split" | "rsplit" as method)) as split,
        ):
            pass
        case _:
            return None
    separator = _dict_separator(split, method)
    if (
        not separator
        or not _is_row(row, name)
        or not _simple_row_filters(generator.ifs, name)
        or not _text_rows(node, generator.iter, separator, context)
    ):
        return None
    return Diagnostic(
        path=context.path,
        line=node.lineno,
        col=node.col_offset + 1,
        code=code,
        severity=Severity.WARNING,
        message=(
            "`dict()` raises `ValueError` when a row lacks the separator. "
            "Check that each split yields exactly two parts or handle `ValueError` at construction."
        ),
    )


def _dict_separator(split: ast.Call, method: str) -> str | None:
    count = len(split.args) + len(split.keywords)
    if count == 1 or (count == _MAXSPLIT_ARG_COUNT and _maxsplit_literal(split, method) == 1):
        sep = _separator_arg(split, method)
        if isinstance(sep, ast.Constant) and isinstance(sep.value, str):
            return sep.value
    return None


def _is_row(row: ast.expr, name: str) -> bool:
    match row:
        case ast.Name(id=receiver):
            return receiver == name
        case ast.Call(
            func=ast.Attribute(value=ast.Name(id=receiver), attr=attr),
            args=[] | [ast.Constant(value=str())],
            keywords=[],
        ):
            return receiver == name and attr in _STRIP_METHODS
        case _:
            return False


def _simple_row_filters(filters: Sequence[ast.expr], name: str) -> bool:
    pending = list(filters)
    while pending:
        match pending.pop():
            case ast.BoolOp(op=ast.And(), values=values):
                pending.extend(values)
            case test if _is_row(test, name):
                continue
            case ast.UnaryOp(
                op=ast.Not(),
                operand=ast.Call(
                    func=ast.Attribute(value=ast.Name(id=row), attr="startswith"),
                    args=[ast.Constant(value=str() as prefix)],
                    keywords=[],
                ),
            ) if row == name and prefix:
                continue
            case _:
                return False
    return True


def _text_rows(call: ast.Call, rows: ast.expr, separator: str, context: PythonFileContext) -> bool:
    statement = context.parents.get(call)
    if not isinstance(statement, ast.Assign | ast.AnnAssign | ast.Return) or statement.value is not call:
        return False
    scope = context.parents.get(statement)
    if (
        not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef)
        or scope.decorator_list
        or context.binding_inventory.wildcard
        or context.dynamic_namespace
    ):
        return False
    origins = AnnotationOrigins(context)
    if not origins.builtin(call.func, "dict", statement):
        return False
    previous = previous_statements(statement, scope)
    if ast.get_docstring(scope, clean=False) is not None:
        previous = previous[1:]
    match rows:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="split" | "rsplit" | "splitlines")) if (
            _literal_arguments(rows)
        ):
            return _first_parameter_use(statement, name, (), separator, context)
        case ast.Call(
            func=ast.Attribute(
                value=ast.Call(func=ast.Attribute(value=path, attr="read_text")) as read, attr="splitlines"
            )
        ) if _literal_arguments(read) and _literal_arguments(rows):
            return _fresh_path(path, scope.args, previous, origins)
        case _:
            return not previous and origins.qualified(rows, statement) == "sys.stdin"


def _literal_arguments(call: ast.Call) -> bool:
    return all(isinstance(arg, ast.Constant) for arg in call.args) and all(
        isinstance(keyword.value, ast.Constant) for keyword in call.keywords
    )


def _fresh_path(path: ast.expr, args: ast.arguments, previous: Sequence[ast.stmt], origins: AnnotationOrigins) -> bool:
    match path:
        case ast.Name() as source:
            pass
        case ast.BinOp(left=ast.Name() as source, op=ast.Div(), right=ast.Constant(value=str())):
            pass
        case _:
            return False
    binding = origins.binding(source.id, source)
    if isinstance(binding, ast.arg) and binding.annotation is not None:
        return (
            binding in {*args.posonlyargs, *args.args, *args.kwonlyargs}
            and origins.qualified(binding.annotation, binding.annotation) == "pathlib.Path"
            and not any(_may_check_input(stmt, source.id) for stmt in previous)
        )
    if not isinstance(binding, ast.Name) or not previous or origins.context.parents.get(binding) is not previous[-1]:
        return False
    match assigned_value(previous[-1], binding):
        case ast.Call(func=func) as constructor if _literal_arguments(constructor):
            return len(previous) == 1 and origins.qualified(func, func) == "pathlib.Path"
        case ast.BoolOp(
            op=ast.Or(),
            values=[
                ast.Attribute(value=ast.Name(id=config) as options, attr=override),
                ast.BinOp(
                    left=ast.Attribute(value=ast.Name(id=base)),
                    op=ast.Div(),
                    right=ast.Constant(value=str() as filename),
                ),
            ],
        ) if config == base and filename:
            return _fresh_option(options, override, args, previous[:-1], origins)
        case _:
            return False


def _fresh_option(
    options: ast.Name, override: str, args: ast.arguments, previous: Sequence[ast.stmt], origins: AnnotationOrigins
) -> bool:
    parents = origins.context.parents
    parsed = RuntimeNames(origins.context).assigned_value(options)
    match parsed:
        case ast.Call(func=ast.Attribute(value=ast.Name() as parser, attr="parse_args")) if parents.get(
            parsed
        ) in previous and _argument_parser(parser, args, origins):
            pass
        case _:
            return False
    for statement in previous:
        for part in walk_ast(statement):
            if isinstance(part, ast.Name) and part.id == options.id and isinstance(part.ctx, ast.Load):
                match parents.get(part):
                    case ast.Attribute(attr=field, ctx=ast.Load()) if field != override:
                        continue
                    case _:
                        return False
    return True


def _argument_parser(parser: ast.Name, args: ast.arguments, origins: AnnotationOrigins) -> bool:
    binding = origins.binding(parser.id, parser)
    if isinstance(binding, ast.arg) and binding.annotation is not None:
        return (
            binding in {*args.posonlyargs, *args.args, *args.kwonlyargs}
            and origins.qualified(binding.annotation, binding.annotation) == "argparse.ArgumentParser"
        )
    constructor = RuntimeNames(origins.context).assigned_value(parser)
    return (
        isinstance(constructor, ast.Call)
        and origins.qualified(constructor.func, constructor) == "argparse.ArgumentParser"
    )


def _check_subscript(node: ast.Subscript, context: PythonFileContext, code: str) -> Diagnostic | None:
    call = node.value
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
        return None
    if (index := _int_literal(node.slice)) is None:
        return None
    method = call.func.attr
    receiver = call.func.value
    sep_node = _separator_arg(call, method)
    sep_value = _str_or_bytes_literal(sep_node) if sep_node is not None else None
    if (classification := _classify_split_index(method, index, sep_node, sep_value)) is None:
        return None
    kind, min_parts = classification
    maxsplit = _maxsplit_literal(call, method)
    bounded_out = maxsplit is not None and maxsplit >= 0 and min_parts > maxsplit + 1
    if (
        not bounded_out
        and isinstance(receiver, ast.Constant)
        and (sep_node is None or sep_value is not None)
        and _literal_has_min_parts(receiver.value, method, sep_value, maxsplit, min_parts)
    ):
        return None
    if _is_non_str_split(call, context) or in_try_except(node, context, _INDEX_EXCEPTIONS):
        return None
    if not bounded_out:
        sep_info = (
            _SepInfo(node=sep_node, key=_make_expr_key(sep_node), value=sep_value) if sep_node is not None else None
        )
        spec = _GuardSpec(
            receiver=receiver,
            recv_key=_make_expr_key(receiver),
            method=method,
            sep=sep_info,
            maxsplit=maxsplit,
            min_parts=min_parts,
            at=node,
            context=context,
        )
        if _receiver_provably_has_parts(spec) or _dominated_by_split_guard(spec):
            return None
    return Diagnostic(
        path=context.path,
        line=node.lineno,
        col=node.col_offset + 1,
        code=code,
        severity=Severity.ERROR,
        message=_format_message(
            kind=kind,
            method=method,
            index=index,
            min_parts=min_parts,
            sep_node=sep_node,
            bounded_out=bounded_out,
        ),
    )


def _classify_split_index(
    method: str, index: int, sep_node: ast.expr | None, sep_value: str | bytes | None
) -> tuple[str, int] | None:
    if index == 0:
        return ("out_of_range", 1) if method == "splitlines" else None
    if index >= 1:
        return ("out_of_range", index + 1)
    if index <= _MIN_NEG_OUT_OF_RANGE:
        return ("out_of_range", -index)
    if method == "splitlines":
        return ("out_of_range", 1)
    if sep_node is not None and sep_value not in _LEAF_SEPARATORS:
        return ("silent_whole", _TWO_PARTS)
    return None


def _maxsplit_literal(call: ast.Call, method: str) -> int | None:
    if method == "splitlines":
        return None
    if len(call.args) >= _MAXSPLIT_ARG_COUNT:
        return _int_literal(call.args[1])
    return next((_int_literal(kw.value) for kw in call.keywords if kw.arg == "maxsplit"), None)


def _is_non_str_split(call: ast.Call, context: PythonFileContext) -> bool:
    func = call.func
    if not isinstance(func, ast.Attribute) or func.attr != "split":
        return False
    if context.imports.resolves(func, sources=_NON_STR_SPLIT_SOURCES, symbol="split"):
        return True
    receiver = func.value
    if context.imports.resolves(receiver, sources=_OS_SOURCES, symbol="path"):
        return True
    if isinstance(receiver, ast.Call):
        return context.imports.resolves(receiver.func, sources=_RE_SOURCES, symbol="compile")
    if not isinstance(receiver, ast.Name):
        return False
    if (binding := context.static_resource_provenance.binding(receiver.id, call)) is None:
        return False
    value = assigned_value(context.parents.get(binding), binding)
    return isinstance(value, ast.Call) and context.imports.resolves(value.func, sources=_RE_SOURCES, symbol="compile")


def _receiver_provably_has_parts(spec: _GuardSpec) -> bool:
    receiver = spec.receiver
    sep_value = spec.sep.value if spec.sep is not None else None
    if isinstance(receiver, ast.JoinedStr):
        return _joined_str_has_min_parts(receiver, spec.method, sep_value, spec.min_parts)
    if not isinstance(receiver, ast.Name):
        return False
    if (binding := spec.context.static_resource_provenance.binding(receiver.id, spec.at)) is None:
        return False
    parent = spec.context.parents.get(binding)
    if (value := assigned_value(parent, binding)) is not None:
        if not _is_single_constant_binding(receiver.id, binding, spec.context):
            return False
        if isinstance(value, ast.Constant) and (spec.sep is None or sep_value is not None):
            return _literal_has_min_parts(value.value, spec.method, sep_value, spec.maxsplit, spec.min_parts)
        return isinstance(value, ast.JoinedStr) and _joined_str_has_min_parts(
            value, spec.method, sep_value, spec.min_parts
        )
    if spec.sep is not None and sep_value is None:
        return False
    return _loop_binding_has_min_parts(receiver.id, binding, parent, spec)


def _joined_str_has_min_parts(expr: ast.JoinedStr, method: str, sep_value: str | bytes | None, min_parts: int) -> bool:
    if method == "splitlines":
        return min_parts == 1 and any(
            isinstance(part, ast.Constant) and isinstance(part.value, str) and bool(part.value) for part in expr.values
        )
    if isinstance(sep_value, str) and sep_value:
        total = sum(
            part.value.count(sep_value)
            for part in expr.values
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
        return total >= min_parts - 1
    return False


def _loop_binding_has_min_parts(name: str, binding: ast.AST, parent: ast.AST | None, spec: _GuardSpec) -> bool:
    match parent:
        case (
            ast.For(target=target, iter=iter_expr, body=body) | ast.AsyncFor(target=target, iter=iter_expr, body=body)
        ) if (
            target is binding
            and _is_single_constant_binding(name, binding, spec.context)
            and _node_in_suite(spec.at, body, spec.context)
        ):
            pass
        case ast.comprehension(target=target, iter=iter_expr) if target is binding:
            pass
        case _:
            return False
    seq = _resolve_literal_sequence(iter_expr, parent, spec.context)
    if seq is None or not seq.elts:
        return False
    sep_value = spec.sep.value if spec.sep is not None else None
    return all(
        isinstance(elt, ast.Constant)
        and _literal_has_min_parts(elt.value, spec.method, sep_value, spec.maxsplit, spec.min_parts)
        for elt in seq.elts
    )


def _node_in_suite(node: ast.AST, suite: Sequence[ast.stmt], context: PythonFileContext) -> bool:
    current: ast.AST | None = node
    while current is not None:
        if isinstance(current, ast.stmt) and current in suite:
            return True
        current = context.parents.get(current)
    return False


def _resolve_literal_sequence(
    expr: ast.expr, at: ast.AST, context: PythonFileContext
) -> ast.Tuple | ast.List | ast.Set | None:
    if isinstance(expr, ast.Tuple | ast.List | ast.Set):
        return expr
    if not isinstance(expr, ast.Name):
        return None
    if (binding := context.static_resource_provenance.binding(expr.id, at)) is None:
        return None
    if not _is_single_constant_binding(expr.id, binding, context):
        return None
    value = assigned_value(context.parents.get(binding), binding)
    return value if isinstance(value, ast.Tuple | ast.List | ast.Set) else None


def _dominated_by_split_guard(spec: _GuardSpec) -> bool:
    current: ast.AST = spec.at
    while (parent := spec.context.parents.get(current)) is not None:
        if isinstance(current, ast.stmt):
            for sibling in reversed(previous_statements(current, parent)):
                if _stmt_guards_split(sibling, spec):
                    return True
                if _spec_rebound_by(sibling, spec):
                    return False
        if _branch_guards_split(parent, current, spec):
            return True
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return False
        current = parent
    return False


def _stmt_guards_split(statement: ast.stmt, spec: _GuardSpec) -> bool:
    match statement:
        case ast.If(test=test, body=body, orelse=orelse):
            if body and isinstance(body[-1], _EXITS):
                return not any(_spec_rebound_by(stmt, spec) for stmt in orelse) and _negative_split_guard(test, spec)
            if orelse and isinstance(orelse[-1], _EXITS) and not isinstance(orelse[0], ast.If):
                return not any(_spec_rebound_by(stmt, spec) for stmt in body) and _positive_split_guard(test, spec)
            return False
        case ast.Assert(test=test):
            return _positive_split_guard(test, spec)
        case _:
            return False


def _branch_guards_split(parent: ast.AST, child: ast.AST, spec: _GuardSpec) -> bool:
    match parent:
        case ast.If(test=test, body=body, orelse=orelse):
            if child in body:
                return _positive_split_guard(test, spec)
            if child in orelse:
                return _negative_split_guard(test, spec)
        case ast.IfExp(test=test, body=body, orelse=orelse):
            if child is body:
                return _positive_split_guard(test, spec)
            if child is orelse:
                return _negative_split_guard(test, spec)
        case ast.BoolOp(op=op, values=values) if isinstance(child, ast.expr) and child in values:
            predicate = _positive_split_guard if isinstance(op, ast.And) else _negative_split_guard
            return any(predicate(prev, spec) for prev in values[: values.index(child)])
        case ast.comprehension() | ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
            return _comp_guards_split(parent, child, spec)
        case _:
            pass
    return False


def _comp_guards_split(
    parent: ast.comprehension | ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp,
    child: ast.AST,
    spec: _GuardSpec,
) -> bool:
    if isinstance(parent, ast.comprehension):
        if isinstance(child, ast.expr) and child in parent.ifs:
            return any(_positive_split_guard(cond, spec) for cond in parent.ifs[: parent.ifs.index(child)])
        return False
    gens = parent.generators
    prior_gens = gens[: gens.index(child)] if isinstance(child, ast.comprehension) and child in gens else gens
    return any(_positive_split_guard(cond, spec) for gen in prior_gens for cond in gen.ifs)


def _positive_split_guard(test: ast.expr, spec: _GuardSpec, *, depth: int = 0) -> bool:
    if depth >= _MAX_GUARD_DEPTH:
        return False
    if spec.method == "splitlines" and spec.min_parts == 1 and _positive_nonempty_guard(test, spec):
        return True
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_positive_split_guard(v, spec, depth=depth + 1) for v in values)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _negative_split_guard(operand, spec, depth=depth + 1)
        case ast.Call():
            return _positive_call_guard(test, spec)
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _positive_compare_guard(left, op, right, spec)
        case ast.Name():
            guard_expr = _resolve_flag_expr(test, spec)
            return guard_expr is not None and _positive_split_guard(guard_expr, spec, depth=depth + 1)
        case _:
            return False


def _negative_split_guard(test: ast.expr, spec: _GuardSpec, *, depth: int = 0) -> bool:
    if depth >= _MAX_GUARD_DEPTH:
        return False
    if spec.method == "splitlines" and spec.min_parts == 1 and _negative_nonempty_guard(test, spec):
        return True
    match test:
        case ast.BoolOp(op=ast.Or(), values=values):
            return any(_negative_split_guard(v, spec, depth=depth + 1) for v in values)
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _positive_split_guard(operand, spec, depth=depth + 1)
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            return _negative_compare_guard(left, op, right, spec)
        case ast.Name():
            guard_expr = _resolve_flag_expr(test, spec)
            return guard_expr is not None and _negative_split_guard(guard_expr, spec, depth=depth + 1)
        case _:
            return False


def _positive_nonempty_guard(test: ast.expr, spec: _GuardSpec) -> bool:
    if _matches_receiver(test, spec, allow_strip=True, allow_case=True):
        return True
    match test:
        case ast.Call(func=ast.Name(id="bool" | "len"), args=[inner], keywords=[]):
            return _matches_receiver(inner, spec, allow_strip=True, allow_case=True)
        case ast.Compare(left=left, ops=[ast.In()], comparators=[right]):
            return _matches_receiver(right, spec, allow_strip=True, allow_case=True) and not (
                isinstance(left, ast.Constant) and not left.value
            )
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            if _is_empty_str_neq(left, op, right, spec):
                return True
            if (norm := _normalize_compare(left, op, right)) is None:
                return False
            lhs, op_type, num = norm
            return _is_len_of_receiver(lhs, spec) and _proves_at_least(op_type, num, 1, min_possible=0)
        case _:
            return False


def _negative_nonempty_guard(test: ast.expr, spec: _GuardSpec) -> bool:
    match test:
        case ast.Compare(left=left, ops=[ast.NotIn()], comparators=[right]):
            return _matches_receiver(right, spec, allow_strip=True, allow_case=True) and not (
                isinstance(left, ast.Constant) and not left.value
            )
        case ast.Compare(left=left, ops=[op], comparators=[right]):
            if _is_empty_str_eq(left, op, right, spec):
                return True
            if (norm := _normalize_compare(left, op, right)) is None:
                return False
            lhs, op_type, num = norm
            return _is_len_of_receiver(lhs, spec) and _proves_below(op_type, num, 1, min_possible=0)
        case _:
            return False


def _is_empty_str_neq(left: ast.expr, op: ast.cmpop, right: ast.expr, spec: _GuardSpec) -> bool:
    if not isinstance(op, ast.NotEq):
        return False
    return (_is_empty_literal(right) and _matches_receiver(left, spec, allow_strip=True, allow_case=True)) or (
        _is_empty_literal(left) and _matches_receiver(right, spec, allow_strip=True, allow_case=True)
    )


def _is_empty_str_eq(left: ast.expr, op: ast.cmpop, right: ast.expr, spec: _GuardSpec) -> bool:
    if not isinstance(op, ast.Eq):
        return False
    return (_is_empty_literal(right) and _matches_receiver(left, spec, allow_strip=True, allow_case=True)) or (
        _is_empty_literal(left) and _matches_receiver(right, spec, allow_strip=True, allow_case=True)
    )


def _positive_call_guard(call: ast.Call, spec: _GuardSpec) -> bool:
    if spec.min_parts == _TWO_PARTS and _is_matching_count_call(call, spec):
        return True
    if not isinstance(call.func, ast.Attribute) or call.func.attr not in {"startswith", "endswith"}:
        return False
    if not call.args or call.keywords:
        return False
    if not _matches_receiver(call.func.value, spec, allow_strip=True, allow_case=_sep_case_invariant(spec)):
        return False
    affixes = _resolve_affixes(call.args[0], spec)
    if not affixes:
        return False
    return _affixes_guarantee_parts(affixes, call.func.attr, spec, single_arg=len(call.args) == 1)


def _resolve_affixes(expr: ast.expr, spec: _GuardSpec) -> tuple[str | bytes, ...] | None:
    if (direct := _extract_affix_literals(expr)) is not None:
        return direct
    if not isinstance(expr, ast.Name):
        return None
    if (binding := spec.context.static_resource_provenance.binding(expr.id, spec.at)) is None:
        return None
    if not _is_single_constant_binding(expr.id, binding, spec.context):
        return None
    value = assigned_value(spec.context.parents.get(binding), binding)
    return _extract_affix_literals(value) if value is not None else None


def _extract_affix_literals(expr: ast.expr) -> tuple[str | bytes, ...] | None:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str | bytes):
        return (expr.value,)
    if isinstance(expr, ast.Tuple) and expr.elts:
        values: list[str | bytes] = []
        for elt in expr.elts:
            if not isinstance(elt, ast.Constant) or not isinstance(elt.value, str | bytes):
                return None
            values.append(elt.value)
        return tuple(values)
    return None


def _affixes_guarantee_parts(
    affixes: tuple[str | bytes, ...], attr: str, spec: _GuardSpec, *, single_arg: bool
) -> bool:
    if spec.method == "splitlines":
        if spec.min_parts == 1:
            return all(bool(affix) for affix in affixes)
        return all(len(affix.splitlines()) >= spec.min_parts for affix in affixes)
    if spec.sep is not None:
        sep_val = spec.sep.value
        if sep_val is None or not sep_val:
            return False
        return all(_affix_count(affix, sep_val) >= spec.min_parts - 1 for affix in affixes)
    right_stripped = attr == "startswith" and single_arg and _receiver_is_right_stripped(spec)
    return all(
        len(affix.split()) >= spec.min_parts
        or (right_stripped and affix != affix.rstrip() and len(affix.split()) >= spec.min_parts - 1)
        for affix in affixes
    )


def _affix_count(affix: str | bytes, sep: str | bytes) -> int:
    if isinstance(affix, str) and isinstance(sep, str):
        return affix.count(sep)
    if isinstance(affix, bytes) and isinstance(sep, bytes):
        return affix.count(sep)
    return 0


def _receiver_is_right_stripped(spec: _GuardSpec) -> bool:
    recv = spec.receiver
    if _is_plain_right_strip_call(recv):
        return True
    if not isinstance(recv, ast.Name):
        return False
    if (binding := spec.context.static_resource_provenance.binding(recv.id, spec.at)) is None:
        return False
    if not _is_single_constant_binding(recv.id, binding, spec.context):
        return False
    parent = spec.context.parents.get(binding)
    value = assigned_value(parent, binding)
    return (
        value is not None
        and _is_plain_right_strip_call(value)
        and isinstance(parent, ast.stmt)
        and statement_dominates(parent, spec.at, spec.context.parents)
    )


def _is_plain_right_strip_call(expr: ast.expr) -> bool:
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr in _RIGHT_STRIP_METHODS
        and not expr.args
        and not expr.keywords
    )


def _positive_compare_guard(left: ast.expr, op: ast.cmpop, right: ast.expr, spec: _GuardSpec) -> bool:
    if (
        isinstance(op, ast.In)
        and spec.sep is not None
        and spec.min_parts == _TWO_PARTS
        and _matches_expr_key(left, spec.sep.key)
        and _matches_receiver(right, spec, allow_strip=True, allow_case=_sep_case_invariant(spec))
    ):
        return True
    if (norm := _normalize_compare(left, op, right)) is None:
        return False
    lhs, op_type, num = norm
    if _is_matching_count_call(lhs, spec):
        return _proves_at_least(op_type, num, spec.min_parts - 1, min_possible=0)
    if _is_matching_len_split(lhs, spec):
        min_possible = _split_min_len(spec)
        return _proves_at_least(op_type, num, spec.min_parts, min_possible=min_possible)
    if spec.min_parts == _TWO_PARTS and _is_matching_find_call(lhs, spec):
        return _proves_at_least(op_type, num, 0, min_possible=-1)
    return False


def _negative_compare_guard(left: ast.expr, op: ast.cmpop, right: ast.expr, spec: _GuardSpec) -> bool:
    if (
        isinstance(op, ast.NotIn)
        and spec.sep is not None
        and spec.min_parts == _TWO_PARTS
        and _matches_expr_key(left, spec.sep.key)
        and _matches_receiver(right, spec, allow_strip=True, allow_case=_sep_case_invariant(spec))
    ):
        return True
    if (norm := _normalize_compare(left, op, right)) is None:
        return False
    lhs, op_type, num = norm
    if _is_matching_count_call(lhs, spec):
        return _proves_below(op_type, num, spec.min_parts - 1, min_possible=0)
    if _is_matching_len_split(lhs, spec):
        min_possible = _split_min_len(spec)
        return _proves_below(op_type, num, spec.min_parts, min_possible=min_possible)
    if spec.min_parts == _TWO_PARTS and _is_matching_find_call(lhs, spec):
        return _proves_below(op_type, num, 0, min_possible=-1)
    return False


def _split_min_len(spec: _GuardSpec) -> int:
    return 1 if spec.method != "splitlines" and spec.sep is not None and bool(spec.sep.value) else 0


def _is_matching_len_split(expr: ast.expr, spec: _GuardSpec) -> bool:
    if not (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id == "len"
        and len(expr.args) == 1
        and not expr.keywords
    ):
        return False
    inner = expr.args[0]
    if not isinstance(inner, ast.Call) or not isinstance(inner.func, ast.Attribute):
        return False
    attr = inner.func.attr
    if spec.method == "splitlines":
        return attr == "splitlines" and _matches_receiver(
            inner.func.value, spec, allow_strip=spec.min_parts == 1, allow_case=True
        )
    if attr not in {"split", "rsplit"}:
        return False
    if not _matches_receiver(inner.func.value, spec, allow_strip=True, allow_case=_sep_case_invariant(spec)):
        return False
    inner_sep = _separator_arg(inner, attr)
    if spec.sep is None:
        return inner_sep is None
    return inner_sep is not None and _matches_expr_key(inner_sep, spec.sep.key)


def _is_matching_find_call(expr: ast.expr, spec: _GuardSpec) -> bool:
    if spec.sep is None or not isinstance(expr, ast.Call) or not isinstance(expr.func, ast.Attribute):
        return False
    return (
        expr.func.attr in _FIND_METHODS
        and len(expr.args) >= 1
        and not expr.keywords
        and _matches_receiver(expr.func.value, spec, allow_strip=True, allow_case=_sep_case_invariant(spec))
        and _matches_expr_key(expr.args[0], spec.sep.key)
    )


def _is_matching_count_call(expr: ast.expr, spec: _GuardSpec) -> bool:
    if spec.sep is None or not isinstance(expr, ast.Call) or not isinstance(expr.func, ast.Attribute):
        return False
    return (
        expr.func.attr == "count"
        and len(expr.args) >= 1
        and not expr.keywords
        and _matches_receiver(expr.func.value, spec, allow_strip=True, allow_case=_sep_case_invariant(spec))
        and _matches_expr_key(expr.args[0], spec.sep.key)
    )


def _resolve_flag_expr(name_node: ast.Name, spec: _GuardSpec) -> ast.expr | None:
    if (binding := spec.context.static_resource_provenance.binding(name_node.id, spec.at)) is None:
        return None
    scope = spec.context.static_resource_provenance.scope(binding)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    bindings = spec.context.runtime_bindings.lookup(scope, name_node.id)
    if not bindings or len(bindings) != 1 or bindings[0] is not binding:
        return None
    parent = spec.context.parents.get(binding)
    value = assigned_value(parent, binding)
    if value is None or not isinstance(parent, ast.stmt):
        return None
    if not statement_dominates(parent, spec.at, spec.context.parents) or _rebound_between(parent, spec):
        return None
    return value


def _rebound_between(flag_stmt: ast.stmt, spec: _GuardSpec) -> bool:
    parents = spec.context.parents
    if (owner := parents.get(flag_stmt)) is None:
        return True
    current: ast.AST = spec.at
    while (parent := parents.get(current)) is not None:
        if isinstance(current, ast.stmt):
            prev = previous_statements(current, parent)
            if parent is owner:
                return flag_stmt not in prev or _any_rebound(prev[prev.index(flag_stmt) + 1 :], spec)
            if _any_rebound(prev, spec):
                return True
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return True
        current = parent
    return True


def _any_rebound(statements: tuple[ast.stmt, ...], spec: _GuardSpec) -> bool:
    return any(_spec_rebound_by(stmt, spec) for stmt in statements)


def _spec_rebound_by(statement: ast.stmt, spec: _GuardSpec) -> bool:
    if _statement_rebinds(statement, spec.recv_key):
        return True
    return spec.sep is not None and not spec.sep.key.is_const and _statement_rebinds(statement, spec.sep.key)


def _statement_rebinds(statement: ast.stmt, key: _ExprKey) -> bool:
    if key.is_const:
        return False
    stack: list[ast.AST] = [statement]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        if _node_rebinds(node, key):
            return True
        stack.extend(child_nodes(node))
    return False


def _node_rebinds(node: ast.AST, key: _ExprKey) -> bool:
    match node:
        case ast.Assign(targets=targets):
            return any(_target_rebinds(lhs, key) for lhs in targets)
        case ast.AnnAssign(target=lhs, value=value) if value is not None:
            return _target_rebinds(lhs, key)
        case ast.AugAssign(target=lhs):
            return _target_rebinds(lhs, key)
        case ast.Delete(targets=targets):
            return any(_target_rebinds(lhs, key) for lhs in targets)
        case ast.NamedExpr(target=lhs) | ast.For(target=lhs) | ast.AsyncFor(target=lhs):
            return _target_rebinds(lhs, key)
        case ast.withitem(optional_vars=lhs) if lhs is not None:
            return _target_rebinds(lhs, key)
        case ast.ExceptHandler(name=exc_name) if exc_name is not None:
            return exc_name == key.name or exc_name in key.prefix_names
        case _:
            return False


def _target_rebinds(lhs: ast.expr, key: _ExprKey) -> bool:
    match lhs:
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            return any(_target_rebinds(elt, key) for elt in elts)
        case ast.Starred(value=inner):
            return _target_rebinds(inner, key)
        case _:
            return _matches_or_prefix(lhs, key)


def _matches_or_prefix(node: ast.expr, key: _ExprKey) -> bool:
    if _matches_expr_key(node, key):
        return True
    if isinstance(node, ast.Name):
        return node.id in key.prefix_names
    return bool(key.prefix_dumps) and ast.dump(node) in key.prefix_dumps


def _format_message(
    *,
    kind: str,
    method: str,
    index: int,
    min_parts: int,
    sep_node: ast.expr | None,
    bounded_out: bool,
) -> str:
    preferred = "rpartition" if method == "rsplit" else "partition"
    if kind == "silent_whole":
        return (
            f"`.{method}(sep)[-1]` silently returns the whole string when the delimiter is absent; "
            f"prefer `{preferred}()` and check the separator."
        )
    if method == "splitlines":
        if min_parts == 1:
            return (
                f"Unguarded `.splitlines()[{index}]` raises `IndexError` on empty input; "
                "guard non-emptiness (`if s:`) or check `len(lines)` before indexing."
            )
        return (
            f"Unguarded `.splitlines()[{index}]` raises `IndexError` when fewer than {min_parts} lines exist; "
            "check `len(lines)` before indexing."
        )
    if sep_node is None:
        return (
            f"Unguarded `.{method}()[{index}]` raises `IndexError` when fewer than {min_parts} parts exist; "
            "check `len(parts)` before indexing."
        )
    suggestion = (
        f"use `{preferred}()` and check the separator"
        if min_parts == _TWO_PARTS and not bounded_out
        else "check `len(parts)` or guard with `s.count(sep)`"
    )
    return (
        f"Unguarded `.{method}()[{index}]` raises `IndexError` when fewer than {min_parts} parts exist; {suggestion}."
    )


def _make_expr_key(expr: ast.expr) -> _ExprKey:
    match expr:
        case ast.Name(id=name):
            return _ExprKey(
                name=name,
                const_value=None,
                is_const=False,
                node_type=ast.Name,
                dump=None,
                prefix_names=frozenset(),
                prefix_dumps=frozenset(),
            )
        case ast.Constant(value=value):
            return _ExprKey(
                name=None,
                const_value=value,
                is_const=True,
                node_type=ast.Constant,
                dump=None,
                prefix_names=frozenset(),
                prefix_dumps=frozenset(),
            )
        case _:
            pass
    prefix_names: set[str] = set()
    prefix_dumps: set[str] = set()
    current: ast.expr = expr
    while True:
        match current:
            case ast.Attribute(value=inner) | ast.Subscript(value=inner):
                current = inner
            case ast.Call(func=inner):
                current = inner
            case _:
                break
        if isinstance(current, ast.Name):
            prefix_names.add(current.id)
        else:
            prefix_dumps.add(ast.dump(current))
    return _ExprKey(
        name=None,
        const_value=None,
        is_const=False,
        node_type=type(expr),
        dump=ast.dump(expr),
        prefix_names=frozenset(prefix_names),
        prefix_dumps=frozenset(prefix_dumps),
    )


def _matches_expr_key(node: ast.expr, key: _ExprKey) -> bool:
    if key.name is not None:
        return isinstance(node, ast.Name) and node.id == key.name
    if key.is_const:
        return (
            isinstance(node, ast.Constant)
            and type(node.value) is type(key.const_value)
            and node.value == key.const_value
        )
    return type(node) is key.node_type and ast.dump(node) == key.dump


def _matches_receiver(expr: ast.expr, spec: _GuardSpec, *, allow_strip: bool, allow_case: bool) -> bool:
    if _matches_expr_key(expr, spec.recv_key):
        return True
    unwrapped = _unwrap_receiver_expr(expr, allow_strip=allow_strip, allow_case=allow_case)
    return unwrapped is not expr and _matches_expr_key(unwrapped, spec.recv_key)


def _unwrap_receiver_expr(expr: ast.expr, *, allow_strip: bool, allow_case: bool) -> ast.expr:
    current = expr
    while (
        isinstance(current, ast.Call)
        and isinstance(current.func, ast.Attribute)
        and not current.args
        and not current.keywords
    ):
        attr = current.func.attr
        if (allow_strip and attr in _STRIP_METHODS) or (allow_case and attr in _CASE_METHODS):
            current = current.func.value
        else:
            break
    return current


def _sep_case_invariant(spec: _GuardSpec) -> bool:
    if spec.sep is None:
        return True
    sep_val = spec.sep.value
    if sep_val is None:
        return False
    if isinstance(sep_val, str):
        return sep_val.lower() == sep_val and sep_val.upper() == sep_val and sep_val.casefold() == sep_val
    return sep_val.lower() == sep_val and sep_val.upper() == sep_val


def _is_len_of_receiver(expr: ast.expr, spec: _GuardSpec) -> bool:
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id == "len"
        and len(expr.args) == 1
        and not expr.keywords
        and _matches_receiver(expr.args[0], spec, allow_strip=True, allow_case=True)
    )


def _is_empty_literal(expr: ast.expr) -> bool:
    return isinstance(expr, ast.Constant) and isinstance(expr.value, str | bytes) and not expr.value


def _normalize_compare(left: ast.expr, op: ast.cmpop, right: ast.expr) -> tuple[ast.expr, type[ast.cmpop], int] | None:
    if (num := _int_literal(right)) is not None:
        return (left, type(op), num)
    if (num := _int_literal(left)) is not None and (flipped := _FLIP_OP.get(type(op))) is not None:
        return (right, flipped, num)
    return None


def _proves_at_least(op_type: type[ast.cmpop], num: int, threshold: int, *, min_possible: int) -> bool:
    return (
        (op_type is ast.GtE and num >= threshold)
        or (op_type is ast.Gt and num >= threshold - 1)
        or (op_type is ast.Eq and num >= threshold)
        or (op_type is ast.NotEq and num == min_possible and threshold == min_possible + 1)
    )


def _proves_below(op_type: type[ast.cmpop], num: int, threshold: int, *, min_possible: int) -> bool:
    return (
        (op_type is ast.Lt and num >= threshold)
        or (op_type is ast.LtE and num >= threshold - 1)
        or (op_type is ast.Eq and num == min_possible and threshold == min_possible + 1)
        or (op_type is ast.NotEq and num >= threshold)
    )


def _is_single_constant_binding(name: str, binding: ast.AST, context: PythonFileContext) -> bool:
    scope = context.static_resource_provenance.scope(binding)
    if scope is context.tree:
        return name not in context.static_resource_provenance.mutated
    if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        bindings = context.runtime_bindings.lookup(scope, name)
        return bool(bindings) and len(bindings) == 1 and bindings[0] is binding
    return False


def _separator_arg(call: ast.Call, method: str) -> ast.expr | None:
    if method == "splitlines":
        return None
    if call.args:
        arg = call.args[0]
        return None if isinstance(arg, ast.Constant) and arg.value is None else arg
    for kw in call.keywords:
        if kw.arg == "sep":
            return None if isinstance(kw.value, ast.Constant) and kw.value.value is None else kw.value
    return None


def _str_or_bytes_literal(expr: ast.expr) -> str | bytes | None:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str | bytes):
        return expr.value
    return None


def _int_literal(expr: ast.expr) -> int | None:
    match expr:
        case ast.Constant(value=int() as value) if not isinstance(value, bool):
            return value
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() as value)) if not isinstance(value, bool):
            return -value
        case _:
            return None


def _literal_has_min_parts(
    val: object, method: str, sep: str | bytes | None, maxsplit: int | None, min_parts: int
) -> bool:
    if isinstance(val, str):
        if method == "splitlines":
            return len(val.splitlines()) >= min_parts
        if sep is None or (isinstance(sep, str) and bool(sep)):
            parts = _split_str(val, method, sep, maxsplit)
            return len(parts) >= min_parts
    if isinstance(val, bytes):
        if method == "splitlines":
            return len(val.splitlines()) >= min_parts
        if sep is None or (isinstance(sep, bytes) and bool(sep)):
            parts = _split_bytes(val, method, sep, maxsplit)
            return len(parts) >= min_parts
    return False


def _split_str(val: str, method: str, sep: str | None, maxsplit: int | None) -> list[str]:
    if method == "rsplit":
        return val.rsplit(sep) if maxsplit is None else val.rsplit(sep, maxsplit)
    return val.split(sep) if maxsplit is None else val.split(sep, maxsplit)


def _split_bytes(val: bytes, method: str, sep: bytes | None, maxsplit: int | None) -> list[bytes]:
    if method == "rsplit":
        return val.rsplit(sep) if maxsplit is None else val.rsplit(sep, maxsplit)
    return val.split(sep) if maxsplit is None else val.split(sep, maxsplit)
