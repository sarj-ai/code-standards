from __future__ import annotations

import ast
from dataclasses import dataclass
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Literal, override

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
from sarj_python_lint.rules._ast_index import children, nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import root_name as _root_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._regex_constant_fix import RegexConstantFixer


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path

    from pydantic import NonNegativeInt

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex
    from sarj_python_lint.rules._imports import ImportIndex


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_MIN_ELEMENTS = 8
_MIN_LOOP_ELEMENTS = 3

_COMPILE_MAX_ARGS = 2

_REGEX_KIND = "regex"
_REGEX_METHOD_KIND = "regex-method"
_FROZENSET_KIND = "frozenset"

_RE_SOURCES = frozenset({"re"})

_SAFE_BUILTIN_CALLEES = frozenset(
    {
        "all",
        "any",
        "dict",
        "len",
        "list",
        "max",
        "min",
        "set",
        "sorted",
        "sum",
    }
)
_SET_SAFE_BUILTIN_CALLEES = frozenset({"all", "any", "len", "max", "min", "set", "sorted", "sum"})
_RE_DEBUG_FLAG = int(re.DEBUG)

_SAFE_COLLECTION_METHODS = MappingProxyType(
    {
        "dict": frozenset({"get", "items", "keys", "values"}),
        "list": frozenset({"count", "index"}),
        "set": frozenset(),
        _FROZENSET_KIND: frozenset(),
    }
)

_SAFE_REGEX_METHODS = frozenset(
    {
        "findall",
        "finditer",
        "fullmatch",
        "match",
        "search",
        "split",
        "sub",
        "subn",
    }
)

_RE_FLAGS_INDEX = MappingProxyType(
    {
        "findall": 2,
        "finditer": 2,
        "fullmatch": 2,
        "match": 2,
        "search": 2,
        "split": 3,
        "sub": 4,
        "subn": 4,
    }
)

_COMPREHENSION_NODES = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)

_FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)

_INNER_SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_LOOP_REGEX = (
    "import re\n\n\n"
    "def are_digests(digests):\n"
    '    return all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in digests)\n'
)
_HOISTED_REGEX = (
    "import re\n\n\n"
    '_DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}")\n\n\n'
    "def are_digests(digests):\n"
    "    return all(_DIGEST_PATTERN.fullmatch(digest) for digest in digests)\n"
)


class PreferModuleLevelConstant(Rule):
    id: str = "prefer-module-level-constant"
    code: str = "SARJ039"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Hoist repeatedly read static values when a module constant preserves behavior.",
        rationale=(
            "Rebuilding a substantial static collection repeats allocation, while calling `re.compile` with a "
            "constant pattern repeats a regex-cache lookup. Native immutable collections or Final dictionary bindings "
            "make the static lifetime explicit for proven read-only use."
        ),
        remediation=(
            "Define the value once at module scope as a tuple, frozenset, Final[dict[K, V]], or compiled pattern, "
            "then reference it from the function. Final prevents reassignment in type-checked code but does not freeze "
            "dictionary contents; use MappingProxyType when runtime write protection is required. Preserve ordering "
            "and concrete-type behavior used by callers."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Test, test-support, and generated files are excluded.",
            "Collections require at least eight deeply immutable elements, or three when allocated inside a loop; only representation-insensitive reads are accepted.",
            "Final dictionaries retain mutable contents at runtime; unknown calls, mutation, and escaping references are excluded from hoisting candidates.",
            "Visible frame or dynamic-namespace observation retains WARNING because moving a local binding can change observed caller state.",
            "Regex findings require a proven stdlib `re.compile` binding and exclude `re.DEBUG`; regex cache lookup findings remain warnings because invocation frequency and initialization timing are unproved. Immutable literal collection tables enforce the explicit static-lifetime policy at error severity; preserve any intentional per-call ownership with an exact-code exception.",
            (
                "The fix covers `re` functions called with a literal pattern in a loop. It adds a private module constant "
                "after the leading imports, or reuses a constant that already compiles the same pattern, and passes the "
                "other arguments unchanged. The pattern then compiles at import time, and code that replaces `re` in the module no longer affects the call."
            ),
            (
                "The fix refuses a call inside an f-string or t-string or with a comment on its lines or directly above its statement, a comment attached to the leading imports, a pattern that does not compile cleanly, "
                "locale-dependent matching, flags that are not `re` members or not the last argument, `re` imported "
                "outside the leading imports, a call that yields no unused constant name, and a new constant after 64 compiled patterns already follow the imports."
            ),
        ),
        examples={
            "static-membership-built-per-call": RuleExample(
                title="Substantial static membership table rebuilt per call",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": 'def handle(value):\n    allowed = ["a", "b", "c", "d", "e", "f", "g", "h"]\n    return value in allowed\n'
                },
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "immutable-module-membership": RuleExample(
                title="Immutable membership table defined once",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": 'ALLOWED = ("a", "b", "c", "d", "e", "f", "g", "h")\n\ndef handle(value):\n    return value in ALLOWED\n'
                },
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
            "static-lookup-built-per-call": RuleExample(
                scenario="keyed-values",
                title="Static lookup dictionary rebuilt per call",
                outcome=ExampleOutcome.MATCH,
                files={
                    "service.py": "def handle(key):\n    labels = {'a': 1, 'b': 2, 'c': 3, 'd': 4, 'e': 5, 'f': 6, 'g': 7, 'h': 8}\n    return labels.get(key)\n"
                },
                focus_path="service.py",
                expected_count=1,
                public=True,
            ),
            "final-module-lookup": RuleExample(
                scenario="keyed-values",
                title="Final lookup dictionary defined once",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "service.py": "from typing import Final\n\nLABELS: Final[dict[str, int]] = {'a': 1, 'b': 2, 'c': 3, 'd': 4, 'e': 5, 'f': 6, 'g': 7, 'h': 8}\n\ndef handle(key):\n    return LABELS.get(key)\n"
                },
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
            "pattern-looked-up-in-loop": RuleExample(
                scenario="regex",
                title="Literal pattern looked up on every iteration",
                outcome=ExampleOutcome.MATCH,
                files={"service.py": _LOOP_REGEX},
                focus_path="service.py",
                expected_count=1,
                fixed_files={"service.py": _HOISTED_REGEX},
                public=True,
            ),
            "pattern-compiled-once": RuleExample(
                scenario="regex",
                title="Pattern compiled once at module scope",
                outcome=ExampleOutcome.NO_MATCH,
                files={"service.py": _HOISTED_REGEX},
                focus_path="service.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if _is_excluded_test_path(path) or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        imports = context.imports
        unsafe_bindings = _unsafe_bindings(tree, node_index=context.node_index)
        re_attribute_mutated = _has_re_attribute_mutation(tree, node_index=context.node_index)
        if "*" in unsafe_bindings:
            return []
        fixer = RegexConstantFixer(context)
        diags: list[Diagnostic] = []
        for func in _iter_functions(tree, node_index=context.node_index):
            scope = _scope_of(func)
            skipped_expr_ids: set[int] = set()
            for found in _hoistable_bindings(
                func,
                scope,
                imports,
                unsafe_bindings,
                re_attribute_mutated=re_attribute_mutated,
            ):
                skipped_expr_ids.add(id(found.expr))
                if isinstance(found.expr, ast.Attribute):
                    skipped_expr_ids.add(id(found.expr.value))
                diags.append(
                    Diagnostic(
                        path=path,
                        line=found.stmt.lineno,
                        col=found.stmt.col_offset + 1,
                        code=self.code,
                        message=_message(found.name, found.candidate),
                        severity=Severity.WARNING
                        if found.candidate.kind in {_REGEX_KIND, _REGEX_METHOD_KIND} or context.dynamic_namespace
                        else Severity.ERROR,
                    )
                )
            diags.extend(
                Diagnostic(
                    path=path,
                    line=inline.call.lineno,
                    col=inline.call.col_offset + 1,
                    code=self.code,
                    message=f"`{inline.op_name}(...)` repeats a regex-cache lookup on every loop iteration — precompile the pattern at module scope.",
                    severity=Severity.WARNING,
                    fixes=fixer.fixes(inline.call, func),
                )
                for inline in _inline_loop_regex_calls(
                    scope,
                    imports,
                    unsafe_bindings,
                    re_attribute_mutated=re_attribute_mutated,
                    skipped_expr_ids=frozenset(skipped_expr_ids),
                )
            )
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


@dataclass(frozen=True, slots=True)
class _Candidate:
    kind: str
    size: NonNegativeInt


@dataclass(frozen=True, slots=True)
class _Scope:
    nodes: tuple[ast.AST, ...]
    parents: Mapping[int, ast.AST]
    nested: frozenset[int]


@dataclass(frozen=True, slots=True)
class _BindingCandidate:
    target: ast.Name
    value: ast.expr


@dataclass(frozen=True, slots=True)
class _HoistableBinding:
    stmt: ast.stmt
    name: str
    candidate: _Candidate
    expr: ast.expr


@dataclass(frozen=True, slots=True)
class _InlineRegexCall:
    call: ast.Call
    op_name: str


def _iter_functions(tree: ast.Module, *, node_index: NodeIndex | None = None) -> Iterator[_Function]:
    yield from nodes(tree, *_FUNCTION_NODES, index=node_index)


def _hoistable_bindings(
    func: _Function,
    scope: _Scope,
    imports: ImportIndex,
    unsafe_bindings: frozenset[str],
    *,
    re_attribute_mutated: bool,
) -> Iterator[_HoistableBinding]:
    if _reads_frame_locals(scope):
        return
    for node in scope.nodes:
        if id(node) in scope.nested or not isinstance(node, ast.stmt):
            continue
        binding = _candidate_binding(node)
        if binding is None:
            continue
        candidate = _classify(
            binding.value,
            imports,
            unsafe_bindings,
            re_attribute_mutated=re_attribute_mutated,
        )
        if candidate is None or not _is_large_enough(candidate, node, scope.parents):
            continue
        if _is_safely_hoistable(
            scope,
            func,
            binding.target,
            candidate,
            imports=imports,
            unsafe_bindings=unsafe_bindings,
        ):
            yield _HoistableBinding(node, binding.target.id, candidate, binding.value)


def _inline_loop_regex_calls(
    scope: _Scope,
    imports: ImportIndex,
    unsafe_bindings: frozenset[str],
    *,
    re_attribute_mutated: bool,
    skipped_expr_ids: frozenset[int],
) -> Iterator[_InlineRegexCall]:
    if re_attribute_mutated:
        return
    for node in scope.nodes:
        if (
            id(node) in scope.nested
            or not isinstance(node, ast.Call)
            or id(node) in skipped_expr_ids
            or not _in_repeated_loop_body(node, scope.parents)
        ):
            continue
        if (op_name := _inline_regex_op_name(node, imports, unsafe_bindings)) is not None:
            yield _InlineRegexCall(node, op_name)


def _in_repeated_loop_body(node: ast.AST, parents: Mapping[int, ast.AST]) -> bool:
    child: ast.AST = node
    while (parent := parents.get(id(child))) is not None:
        if _is_repeated_child(parent, child, parents):
            return True
        child = parent
    return False


def _is_repeated_child(parent: ast.AST, child: ast.AST, parents: Mapping[int, ast.AST]) -> bool:
    match parent:
        case ast.While():
            return True
        case ast.For() | ast.AsyncFor():
            return child is not parent.iter
        case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() | ast.DictComp():
            return not (parent.generators and child is parent.generators[0])
        case ast.comprehension():
            comp = parents.get(id(parent))
            is_outer = isinstance(comp, _COMPREHENSION_NODES) and bool(comp.generators) and parent is comp.generators[0]
            return not is_outer or child is not parent.iter
        case _:
            return False


def _inline_regex_op_name(
    call: ast.Call,
    imports: ImportIndex,
    unsafe_bindings: frozenset[str],
) -> str | None:
    if _root_name(call.func) in unsafe_bindings:
        return None
    symbol = imports.resolved_symbol(call.func, sources=_RE_SOURCES)
    if symbol == "compile":
        return "re.compile" if not call.keywords and _is_constant_pattern(call, imports) else None
    if (
        symbol is not None
        and (flags_index := _RE_FLAGS_INDEX.get(symbol)) is not None
        and _is_constant_re_op_call(call, flags_index, imports)
    ):
        return f"re.{symbol}"
    return None


def _is_constant_re_op_call(call: ast.Call, flags_index: int, imports: ImportIndex) -> bool:
    if any(isinstance(arg, ast.Starred) for arg in call.args) or any(kw.arg is None for kw in call.keywords):
        return False
    kw_map = {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}
    pattern = call.args[0] if call.args else kw_map.get("pattern")
    if not isinstance(pattern, ast.Constant) or not isinstance(pattern.value, (str, bytes)):
        return False
    flags = kw_map["flags"] if "flags" in kw_map else (call.args[flags_index] if len(call.args) > flags_index else None)
    return flags is None or _is_constant_flags(flags, imports)


def _scope_of(func: _Function) -> _Scope:
    nodes: list[ast.AST] = []
    parents: dict[int, ast.AST] = {}
    nested: set[int] = set()
    stack: list[tuple[ast.AST, ast.AST, bool]] = [(child, func, False) for child in func.body]
    while stack:
        node, parent, is_nested = stack.pop()
        nodes.append(node)
        parents[id(node)] = parent
        if is_nested:
            nested.add(id(node))
        child_nested = is_nested or isinstance(node, _INNER_SCOPE_NODES)
        stack.extend((child, node, child_nested) for child in children(node))
    return _Scope(nodes=tuple(nodes), parents=parents, nested=frozenset(nested))


def _reads_frame_locals(scope: _Scope) -> bool:
    for node in scope.nodes:
        match node:
            case ast.Call(func=ast.Name(id="locals" | "vars"), args=[], keywords=[]):
                return True
            case _:
                continue
    return False


def _candidate_binding(node: ast.stmt) -> _BindingCandidate | None:
    match node:
        case (
            ast.Assign(targets=[ast.Name() as target], value=value)
            | ast.AnnAssign(target=ast.Name() as target, value=ast.expr() as value)
        ):
            return _BindingCandidate(target, value)
        case _:
            return None


def _classify(
    value: ast.expr,
    imports: ImportIndex,
    unsafe_bindings: frozenset[str],
    *,
    re_attribute_mutated: bool,
) -> _Candidate | None:
    match value:
        case ast.List(elts=elts):
            return _display_candidate("list", value, len(elts))
        case ast.Set(elts=elts):
            return _display_candidate("set", value, len(elts))
        case ast.Tuple():
            return None
        case ast.Dict(keys=keys):
            return _display_candidate("dict", value, len(keys))
        case ast.Call():
            return _call_candidate(
                value,
                imports,
                unsafe_bindings,
                re_attribute_mutated=re_attribute_mutated,
            )
        case ast.Attribute(value=ast.Call() as call, attr=attr) if attr in _SAFE_REGEX_METHODS:
            candidate = _call_candidate(call, imports, unsafe_bindings, re_attribute_mutated=re_attribute_mutated)
            return (
                _Candidate(kind=_REGEX_METHOD_KIND, size=1)
                if candidate is not None and candidate.kind == _REGEX_KIND
                else None
            )
        case _:
            return None


def _is_large_enough(candidate: _Candidate, node: ast.AST, parents: Mapping[int, ast.AST]) -> bool:
    if candidate.kind in {_REGEX_KIND, _REGEX_METHOD_KIND}:
        return True
    minimum = _MIN_LOOP_ELEMENTS if _has_loop_ancestor(node, parents) else _MIN_ELEMENTS
    return candidate.size >= minimum


def _has_loop_ancestor(node: ast.AST, parents: Mapping[int, ast.AST]) -> bool:
    current: ast.AST | None = node
    while (current := parents.get(id(current))) is not None:
        if isinstance(current, (ast.For, ast.AsyncFor, ast.While, ast.comprehension)):
            return True
    return False


type _DisplayKind = Literal["dict", "list", "set"]


def _display_candidate(kind: _DisplayKind, node: ast.expr, size: int) -> _Candidate | None:
    match node:
        case ast.List(elts=elts) | ast.Set(elts=elts):
            entries: list[ast.expr | None] = [*elts]
        case ast.Dict(keys=keys, values=values):
            entries = [*keys, *values]
        case _:
            return None
    return (
        _Candidate(kind=kind, size=size)
        if all(entry is not None and _is_immutable_literal(entry) for entry in entries)
        else None
    )


def _call_candidate(
    call: ast.Call,
    imports: ImportIndex,
    unsafe_bindings: frozenset[str],
    *,
    re_attribute_mutated: bool,
) -> _Candidate | None:
    if call.keywords:
        return None
    if (
        isinstance(call.func, ast.Name)
        and call.func.id == "frozenset"
        and "frozenset" not in unsafe_bindings
        and imports.builtin_is_unshadowed("frozenset")
    ):
        return _frozenset_candidate(call)
    if (
        not re_attribute_mutated
        and _root_name(call.func) not in unsafe_bindings
        and imports.resolves(call.func, sources=_RE_SOURCES, symbol="compile")
        and _is_constant_pattern(call, imports)
    ):
        return _Candidate(kind=_REGEX_KIND, size=1)
    return None


def _frozenset_candidate(call: ast.Call) -> _Candidate | None:
    match call.args:
        case [ast.List(elts=elts) | ast.Set(elts=elts) | ast.Tuple(elts=elts)] if all(
            _is_immutable_literal(element) for element in elts
        ):
            return _Candidate(kind=_FROZENSET_KIND, size=len(elts))
        case _:
            return None


def _is_constant_pattern(call: ast.Call, imports: ImportIndex) -> bool:
    if not call.args or len(call.args) > _COMPILE_MAX_ARGS:
        return False
    match call.args[0]:
        case ast.Constant(value=str() | bytes()):
            pass
        case _:
            return False
    return len(call.args) < _COMPILE_MAX_ARGS or _is_constant_flags(call.args[1], imports)


def _is_constant_flags(node: ast.expr, imports: ImportIndex) -> bool:
    match node:
        case ast.Constant(value=int() as value):
            return value & _RE_DEBUG_FLAG == 0
        case ast.Name() | ast.Attribute():
            symbol = imports.resolved_symbol(node, sources=_RE_SOURCES)
            return symbol is not None and symbol != "DEBUG"
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return _is_constant_flags(left, imports) and _is_constant_flags(right, imports)
        case _:
            return False


def _is_immutable_literal(node: ast.expr) -> bool:
    match node:
        case (
            ast.Constant()
            | ast.UnaryOp(op=ast.USub() | ast.UAdd(), operand=ast.Constant(value=int() | float() | complex()))
        ):
            return True
        case ast.Tuple(elts=elts):
            return all(_is_immutable_literal(element) for element in elts)
        case _:
            return False


def _is_safely_hoistable(
    scope: _Scope,
    func: _Function,
    target: ast.Name,
    candidate: _Candidate,
    *,
    imports: ImportIndex,
    unsafe_bindings: frozenset[str],
) -> bool:
    name = target.id
    if name in _parameter_names(func):
        return False
    reads = 0
    for node in scope.nodes:
        if id(node) in scope.nested:
            if _mentions_name(node, name):
                return False
            continue
        if _rebinds_name(node, name):
            return False
        if not (isinstance(node, ast.Name) and node.id == name):
            continue
        if not isinstance(node.ctx, ast.Load):
            if node is not target:
                return False
        elif _is_safe_read(node, scope.parents, candidate, imports, unsafe_bindings):
            reads += 1
        else:
            return False
    return reads > 0


def _parameter_names(func: _Function) -> frozenset[str]:
    args = func.args
    params = [*args.posonlyargs, *args.args, *args.kwonlyargs]
    params.extend(arg for arg in (args.vararg, args.kwarg) if arg is not None)
    return frozenset(param.arg for param in params)


def _mentions_name(node: ast.AST, name: str) -> bool:
    match node:
        case ast.Name(id=ident) | ast.arg(arg=ident):
            return ident == name
        case ast.Global() | ast.Nonlocal():
            return name in node.names
        case _:
            return False


def _rebinds_name(node: ast.AST, name: str) -> bool:
    match node:
        case ast.Global() | ast.Nonlocal():
            return name in node.names
        case ast.ExceptHandler() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            return node.name == name
        case ast.alias(asname=None, name=module):
            return module.split(".")[0] == name
        case ast.alias(asname=str()) | ast.MatchAs(name=str()) | ast.MatchStar(name=str()):
            return node.name == name
        case ast.MatchMapping(rest=rest):
            return rest == name
        case _:
            return False


def _is_safe_read(
    node: ast.Name,
    parents: Mapping[int, ast.AST],
    candidate: _Candidate,
    imports: ImportIndex,
    unsafe_bindings: frozenset[str],
) -> bool:
    parent = parents.get(id(node))
    if candidate.kind == _REGEX_METHOD_KIND:
        match parent:
            case ast.Call(func=callee):
                return callee is node
            case _:
                return False
    match parent:
        case ast.Attribute():
            return _is_safe_method_call(parent, parents, _safe_methods_for(candidate))
        case ast.Subscript(value=value, slice=index, ctx=ctx):
            return (
                candidate.kind in {"dict", "list"}
                and value is node
                and isinstance(ctx, ast.Load)
                and not isinstance(index, ast.Slice)
            )
        case ast.Call(args=args, func=callee):
            return any(arg is node for arg in args) and _is_safe_callee(
                callee,
                candidate,
                imports,
                unsafe_bindings,
            )
        case ast.Compare(left=left, ops=ops, comparators=comparators):
            return (
                len(ops) == 1
                and isinstance(ops[0], (ast.In, ast.NotIn))
                and left is not node
                and len(comparators) == 1
                and comparators[0] is node
            )
        case ast.For() | ast.AsyncFor() | ast.comprehension():
            return candidate.kind != "set" and parent.iter is node
        case _:
            return False


def _safe_methods_for(candidate: _Candidate) -> frozenset[str]:
    if candidate.kind == _REGEX_KIND:
        return _SAFE_REGEX_METHODS
    return _SAFE_COLLECTION_METHODS[candidate.kind]


def _is_safe_method_call(
    attribute: ast.Attribute,
    parents: Mapping[int, ast.AST],
    safe_methods: frozenset[str],
) -> bool:
    if not isinstance(attribute.ctx, ast.Load) or attribute.attr not in safe_methods:
        return False
    parent = parents.get(id(attribute))
    return isinstance(parent, ast.Call) and parent.func is attribute


def _is_safe_callee(
    func: ast.expr,
    candidate: _Candidate,
    imports: ImportIndex,
    unsafe_bindings: frozenset[str],
) -> bool:
    safe_callees = _SET_SAFE_BUILTIN_CALLEES if candidate.kind == "set" else _SAFE_BUILTIN_CALLEES
    return (
        isinstance(func, ast.Name)
        and func.id in safe_callees
        and func.id not in unsafe_bindings
        and imports.builtin_is_unshadowed(func.id)
    )


def _unsafe_bindings(tree: ast.Module, *, node_index: NodeIndex | None = None) -> frozenset[str]:
    module_imports = {id(statement) for statement in tree.body if isinstance(statement, (ast.Import, ast.ImportFrom))}
    names = {
        alias.asname or alias.name.partition(".")[0]
        for statement in walk_ast(tree, index=node_index)
        if isinstance(statement, (ast.Import, ast.ImportFrom)) and id(statement) not in module_imports
        for alias in statement.names
    }
    if any(
        isinstance(statement, ast.ImportFrom) and any(alias.name == "*" for alias in statement.names)
        for statement in walk_ast(tree, index=node_index)
    ):
        names.add("*")
    _collect_pattern_bindings(tree, names, node_index=node_index)
    return frozenset(names)


def _has_re_attribute_mutation(tree: ast.Module, *, node_index: NodeIndex | None = None) -> bool:
    module_names = {
        alias.asname or "re"
        for statement in tree.body
        if isinstance(statement, ast.Import)
        for alias in statement.names
        if alias.name == "re"
    }
    return any(
        isinstance(node, ast.Attribute)
        and isinstance(node.ctx, (ast.Store, ast.Del))
        and _root_name(node) in module_names
        for node in walk_ast(tree, index=node_index)
    )


def _is_excluded_test_path(path: Path) -> bool:
    return (
        is_test_path(path)
        or is_test_support_path(path)
        or any(part.lower() in {"test", "tests"} for part in path.parts)
    )


def _message(name: str, candidate: _Candidate) -> str:
    if candidate.kind in {_REGEX_KIND, _REGEX_METHOD_KIND}:
        return f"`{name}` repeats a regex-cache lookup on every call — hoist it to module scope."
    if candidate.kind == "dict":
        return (
            f"`{name}` is a constant-only dictionary rebuilt on every call — hoist it to module scope as "
            "Final[dict[K, V]] for read-only lookup use. Final prevents reassignment in type-checked code but does not "
            "freeze dictionary contents; use MappingProxyType when runtime write protection is required."
        )
    return (
        f"`{name}` is a constant-only {candidate.kind} rebuilt on every call — hoist it "
        "to module scope in immutable form (tuple, frozenset, or an immutable mapping) "
        "so it is built once without exposing mutable shared state."
    )


def _collect_pattern_bindings(tree: ast.Module, names: set[str], *, node_index: NodeIndex | None = None) -> None:
    names.update(
        candidate.name
        for candidate in walk_ast(tree, index=node_index)
        if isinstance(candidate, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and candidate.name is not None
    )
    names.update(
        candidate.rest
        for candidate in walk_ast(tree, index=node_index)
        if isinstance(candidate, ast.MatchMapping) and candidate.rest is not None
    )
