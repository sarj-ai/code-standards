import ast
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint._fixes import python_source_hash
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
from sarj_python_lint.rules._ast_index import children, walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_name, expression_root, terminal_name, unqualified_name
from sarj_python_lint.rules._awaited_failures import attempt_blocks, awaited_blocks, is_inside
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._namespace_access import dynamic_namespace_access
from sarj_python_lint.rules._one_line import on_one_line
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import NonNegativeInt

    from sarj_python_lint._file_context import PythonFileContext


_MINIMUM_READS: Final = 2
_PARAMETRIZE_ARGS: Final = 2
_EQUALITY_HOOKS: Final = frozenset(
    {"assertEqual", "_getAssertEqualityFunc", "_baseAssertEqual", "failureException", "__getattribute__"}
)
_CHECK_HOOKS: Final = _EQUALITY_HOOKS | {"len"}
_SIZE_HOOKS: Final = frozenset({"__len__", "__getitem__", "__iter__"})
_FAILURE_FILTERS: Final = frozenset({"only_rerun", "rerun_except", "raises"})
_PATH: Final = "tests/test_search.py"
_HEAD: Final = """\
from app.search import search


def test_search_scores_the_match() -> None:
    found = search("tea", titles=["Green tea", "Coffee"])
"""
_INDEXED: Final = _HEAD + "    assert len(found) == 1\n    match = found[0]\n    assert match.score == 0.5\n"
_UNPACKED: Final = _HEAD + "    [match] = found\n    assert match.score == 0.5\n"
_COUNTED: Final = (
    _HEAD + "    assert len(found) == 2\n    first, second = found\n    assert first.score > second.score\n"
)
_NAMED: Final = _HEAD + "    first, second = found\n    assert first.score > second.score\n"
_READ_IN_PLACE: Final = _HEAD + "    assert len(found) == 1\n    assert found[0].score == 0.5\n"
_REPEATED_INDEX: Final = (
    _HEAD + '    assert len(found) == 1\n    assert found[0].title == "Green tea"\n    assert found[0].score == 0.5\n'
)
_MAPPING_TYPES: Final = frozenset(
    {
        "dict",
        "Dict",
        "defaultdict",
        "DefaultDict",
        "OrderedDict",
        "Mapping",
        "MutableMapping",
        "MappingProxyType",
        "Counter",
        "ChainMap",
        "UserDict",
    }
)
_MUTATING_METHODS: Final = frozenset(
    {
        "append",
        "clear",
        "extend",
        "insert",
        "pop",
        "popitem",
        "remove",
        "reverse",
        "setdefault",
        "sort",
        "update",
    }
)
_UNWRAP_GENERICS: Final = frozenset({"Optional", "Union", "Final", "ClassVar"})
_YIELD_GENERICS: Final = frozenset(
    {"Iterator", "Generator", "AsyncIterator", "AsyncGenerator", "Iterable", "AsyncIterable"}
)


class _Length(NamedTuple):
    counted: ast.expr
    size: NonNegativeInt


@dataclass(frozen=True, slots=True)
class _SingletonCheck:
    target: ast.Name
    counted: ast.Name


class _ListGuard(NamedTuple):
    predicate: ast.Name
    value: ast.Name
    kind: ast.Name


@dataclass(frozen=True, slots=True)
class _ScopeFrame:
    function: ast.FunctionDef | ast.AsyncFunctionDef
    current_class: str | None


@dataclass(frozen=True, slots=True)
class _ScopedBlock:
    statements: Sequence[ast.stmt]
    enclosing: tuple[_ScopeFrame, ...]


@dataclass(frozen=True, slots=True)
class _RawUnpacking:
    check: ast.Assert | ast.Expr
    assignment: ast.Assign
    replacement: str
    counted: ast.expr
    enclosing: tuple[_ScopeFrame, ...]


class _RepeatedRead(NamedTuple):
    target: ast.Name | None
    expr_text: str
    check: ast.Assert | ast.Expr
    reads: tuple[ast.Subscript, ...]
    end_line: int
    list_guarded: bool = False
    projected: bool = False


@dataclass(frozen=True, slots=True)
class _MatchedRead:
    match: _RepeatedRead
    counted: ast.expr


@dataclass(frozen=True, slots=True)
class _LocalMatchedRead:
    result: _MatchedRead
    excluded: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ClassAssertionErrorGuards:
    skip_class: bool
    fixtures: frozenset[str]


@dataclass(frozen=True, slots=True)
class _RawRepeatedRead:
    match: _RepeatedRead
    counted: ast.expr
    frame: _ScopeFrame


class _IndexedReads(NamedTuple):
    reads: tuple[ast.Subscript, ...]
    end_line: int
    statement_count: NonNegativeInt
    projected: bool


@dataclass(frozen=True, slots=True)
class _AssertionErrorGuards:
    active: bool
    skip_module: bool
    referenced_names: frozenset[str]
    module_fixtures: frozenset[str]
    class_fixtures: Mapping[str, frozenset[str]]
    skip_classes: frozenset[str]


_EMPTY_AE_GUARDS: Final = _AssertionErrorGuards(
    active=False,
    skip_module=False,
    referenced_names=frozenset(),
    module_fixtures=frozenset(),
    class_fixtures={},
    skip_classes=frozenset(),
)


@dataclass(slots=True)
class _MappingTables:
    mapping_types: frozenset[str]
    local_classes: frozenset[str]
    mapping_funcs: set[str]
    func_return_classes: dict[str, set[str]]
    class_mapping_attrs: dict[str, set[str]]
    class_mapping_methods: dict[str, set[str]]
    class_attr_classes: dict[str, dict[str, set[str]]]
    class_method_return_classes: dict[str, dict[str, set[str]]]
    fixture_mappings: set[str]
    fixture_classes: dict[str, set[str]]
    fixture_mapping_attrs: dict[str, set[str]]
    class_fixture_mappings: dict[str, set[str]]
    class_fixture_classes: dict[str, dict[str, set[str]]]
    class_fixture_mapping_attrs: dict[str, dict[str, set[str]]]
    legacy_dotted_mappings: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ScopeBindings:
    mappings: frozenset[str]
    var_classes: Mapping[str, frozenset[str]]


@dataclass(frozen=True, slots=True)
class _ModuleMappingInfo:
    tables: _MappingTables
    module_scope: _ScopeBindings


@final
class NoLengthAssertBeforeUnpacking(Rule):
    id = "no-length-assert-before-unpacking"
    code = "SARJ815"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Unpack a result in a test instead of asserting its length first.",
        rationale=(
            "Unpacking already fails when the number of elements is wrong, so `assert len(found) == 1` in front of "
            "`match = found[0]`, or `assert len(found) == 2` in front of `first, second = found`, checks the same "
            "thing twice. `[match] = found` states the size and names the element in one line."
        ),
        remediation="Write `[match] = found`, or delete the length assertion in front of `first, second = found`.",
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Blocks when unpacking checks the same thing. Stays a warning where the advice depends on something "
                "the code does not show: unittest checks, a `list` guard before repeated reads, a field assigned next "
                "to an indexed assertion, and a block that an awaiting caller, or a context manager in a module that "
                "defines one which handles failures, may keep from failing."
            ),
            (
                "Also warns without an edit when the module shows that unpacking may differ: a dictionary with the "
                "key `0`, a type such as `dict[int, str]`, an assignment to `x[0]`, a use of `__len__`, "
                "`__getitem__` or `__iter__`, or a failure filter (`only_rerun`, `rerun_except` or `raises`). An "
                "imported container or context manager is not resolved, so it still blocks."
            ),
            (
                "Reports `assert len(x) == n` with a literal `n` when the next statement unpacks `x` into `n` "
                "plain targets, or when `n` is 1 and the next statement is `name = x[0]`. `x` must be a name, an "
                "attribute or a literal subscript, so evaluating it once instead of twice changes nothing."
            ),
            (
                "In an undecorated test method, also checks a list comprehension followed immediately by "
                "`self.assertEqual(len(rows), 1)` and `row = rows[0]` in the method body. "
                "The same check on a local list literal or comprehension also applies when two adjacent "
                "`self.assertEqual` calls each compare a field of `rows[0]` against a constant or a name, "
                "possibly with attributes or literal keys. The method must have no other uses of `rows`. "
                "Skips field checks with potentially mangled list names, `nonlocal self`, visible namespace access "
                "such as `locals()` or `self.__dict__`, or the built-in `dir` without a definite object argument. "
                "Keep both comparisons and use a fresh name for the item. Neither case offers an edit. "
                "Imported bases and dynamic patches can customize assertion behavior. Unpack only if the list "
                "stays stable, `len` and `assertEqual` behave normally without side effects on lookup or call, "
                "and a wrong size may raise `ValueError`."
            ),
            (
                "Also reports a local assignment `x = ...` followed by `assert len(x) == 1` and two or more "
                "consecutive `assert` statements reading `x[0]` in a `test_` function when `x` is only used there and "
                "is not a recognised mapping (its edit is a suggestion, `[only_match] = ...`, so you can choose a name), "
                "as well as `assert len(obj.attr) == 1` on pure attribute-chain containers followed by two or more "
                "consecutive `assert` statements reading `obj.attr[0]` when `obj.attr` is not mutated, rebound, "
                "deleted, indexed by another key or slice, or a recognised mapping (reported without an autofix)."
            ),
            (
                "One of the consecutive assertions may instead assign a field of `x[0]` to a name through attributes "
                "or literal keys. This requires an immediately assigned list literal, list comprehension or call "
                "to a name or dotted name, optionally awaited. Calls may return custom containers even when their "
                "types are unknown. This warning offers no edit. Unpack only "
                "if the sequence stays stable, indexing and iteration agree, and a wrong size may raise `ValueError` "
                "instead of `AssertionError`. The restrictions below on local classes and calls apply here too."
            ),
            (
                "A plain `assert isinstance(x, list)` between the assignment and length check is also recognised. "
                "Keep that assertion and unpack after it only if the list stays stable and length, iteration and "
                "indexing behave normally, and a wrong size may raise `ValueError` instead of `AssertionError`. "
                "This warning has no edit because subclasses can override those operations "
                "and item methods can mutate the list. It skips known local class instances and calls in the indexed "
                "assertions except `isinstance` and the item's `startswith` and `endswith` methods. Only this warning "
                "permits `AssertionError(...)` as a direct argument to a call assigned to a local variable."
            ),
            (
                "Skips length assertions with messages, functions that name `AssertionError` (and classes or modules "
                "whose headers do), tests using a local fixture that names `AssertionError`, non-`test_` helpers and "
                "referenced `test_` functions in modules naming `AssertionError`, and assertions inside `try` and "
                "`with pytest.raises(...)` or `suppress(...)`: a wrong size raises `ValueError` after the change. "
                "Only `test_*.py` and `*_test.py` modules are read, because a shared helper can be tested with "
                "`pytest.raises(AssertionError)` in another module."
            ),
            (
                "The type of `x` is not resolved. A mapping whose key is `0` would be unpacked into its key, and a "
                "class with `__getitem__` whose `__iter__` gives other values would change meaning. An `x` that the "
                "module builds as a dictionary, `Counter`, `defaultdict`, `UserDict`, or local mapping subclass, "
                "annotates as a mapping (including local `type` aliases, `Final`, and `ClassVar`), copies or aliases "
                "from a mapping, receives from a local mapping fixture or `@pytest.mark.parametrize`, or obtains from "
                "a local mapping-returning function or class-scoped mapping attribute, property, or method, in the "
                "usual forms, is skipped."
            ),
            (
                "A type checker that narrows a union of tuples by the length assertion loses that narrowing. A "
                "`pytest.raises(...)` that is kept in a variable and entered later is not recognised."
            ),
            (
                "Diagnostics are skipped inside retry-attempt blocks (`for attempt in eventually(): with attempt:`). "
                "The safe autofix is withheld when a comment is on or between the two statements, and where code "
                "outside the module may wait for `AssertionError`: in a function that is passed on (also through a "
                "lambda or another such function), is a `__call__` or has a decorator other than pytest's, also on its "
                "class. Keep the assertion there if the caller retries on `AssertionError`. A method of an object that "
                "is handed over is not seen."
            ),
        ),
        examples={
            "single-element": RuleExample(
                title="The only element is read by index",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _INDEXED},
                fixed_files={_PATH: _UNPACKED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "counted-unpacking": RuleExample(
                title="The unpacking already checks the size",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _COUNTED},
                fixed_files={_PATH: _NAMED},
                focus_path=_PATH,
                expected_count=1,
                public=False,
            ),
            "read-in-place": RuleExample(
                title="The element gets no name",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _READ_IN_PLACE},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "repeated-index-read": RuleExample(
                title="Repeated reads of element zero after a length-one check",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _REPEATED_INDEX},
                focus_path=_PATH,
                expected_count=1,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or "len" not in context.symbol_source
            or not _is_test_module(context.path)
        ):
            return []
        ae_guards = (
            _collect_assertion_error_guards(context.tree)
            if "AssertionError" in context.symbol_source
            else _EMPTY_AE_GUARDS
        )
        if ae_guards.skip_module:
            return []
        raw_found = list(_raw_unpackings(context.tree, context.source, ae_guards))
        raw_repeated = _collect_raw_repeated_reads(context, context.tree, ae_guards)
        if "assertEqual" in context.symbol_source:
            _collect_unittest_unpackings(context.tree, context, ae_guards, raw_found, raw_repeated)
        if not raw_found and not raw_repeated:
            return []
        info = _build_module_mapping_info(context.tree)
        scope_cache: dict[int, _ScopeBindings] = {}
        found = [
            item
            for item in raw_found
            if not _is_mapping(item.counted, info, _resolve_chain_scope(item.enclosing, info, scope_cache))
        ]
        repeated = [
            item.match
            for item in raw_repeated
            if not _is_mapping(item.counted, info, scope := _resolve_chain_scope((item.frame,), info, scope_cache))
            and not ((item.match.list_guarded or item.match.projected) and item.match.expr_text in scope.var_classes)
        ]
        if not found and not repeated:
            return []
        return _build_diagnostics(self.code, context, found, repeated)


def _is_test_module(path: Path) -> bool:
    return path.stem.startswith("test_") or path.stem.endswith("_test")


def _build_diagnostics(
    code: str,
    context: PythonFileContext,
    found: Sequence[_RawUnpacking],
    repeated: Sequence[_RepeatedRead],
) -> list[Diagnostic]:
    comments = comment_line_numbers(context.source)
    attempts = attempt_blocks(context)
    awaited = awaited_blocks(context)
    managers = _exception_managers(context)
    diagnostics = [
        _unpacking_diagnostic(code, context, item, comments, awaited, managers=managers)
        for item in found
        if not is_inside(item.check, attempts, context)
    ]
    diagnostics.extend(
        _repeated_diagnostic(code, context, match, comments, awaited, managers=managers)
        for match in repeated
        if not is_inside(match.check, attempts, context)
    )
    return diagnostics


def _exception_managers(context: PythonFileContext) -> frozenset[ast.With | ast.AsyncWith]:
    managers = frozenset(context.nodes(ast.With, ast.AsyncWith))
    if not managers or any(
        fn.name in {"__exit__", "__aexit__"} for fn in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
    ):
        return managers
    handlers: set[ast.AST] = {node for node in context.nodes(ast.Try, ast.TryStar) if node.handlers}
    handlers.update(block for block in managers if any(_expects_failure(item.context_expr) for item in block.items))
    if any(is_inside(node, handlers, context) for node in context.nodes(ast.Yield, ast.YieldFrom)):
        return managers
    return frozenset()


@final
class _UncertainDiagnostic(Diagnostic):
    @override
    def format(self) -> str:
        return f"{super().format()} (no fix because this module has integer keys, its own sizes or a failure filter)"


@final
class _ManagerDiagnostic(Diagnostic):
    @override
    def format(self) -> str:
        return (
            f"{super().format()} (no fix because a local context manager may handle "
            "AssertionError and ValueError differently)"
        )


def _unpacking_diagnostic(
    code: str,
    context: PythonFileContext,
    item: _RawUnpacking,
    comments: frozenset[int],
    awaited: frozenset[ast.AST],
    *,
    managers: frozenset[ast.With | ast.AsyncWith],
) -> Diagnostic:
    if isinstance(item.check, ast.Expr):
        return Diagnostic(
            path=context.path,
            line=item.check.lineno,
            col=item.check.col_offset + 1,
            code=code,
            message=(
                f"write `{item.replacement}` if len and assertEqual behave normally without side effects "
                "on lookup or call, and a wrong size may raise ValueError"
            ),
            severity=Severity.WARNING,
        )
    protected = is_inside(item.check, managers, context)
    uncertain = _may_change_meaning(context)
    is_certain = not (protected or is_inside(item.check, awaited, context) or uncertain)
    can_fix = (
        is_certain
        and item.assignment.end_lineno is not None
        and item.assignment.end_col_offset is not None
        and comments.isdisjoint(range(item.check.lineno, item.assignment.end_lineno + 1))
    )
    diagnostic = _ManagerDiagnostic if protected else _UncertainDiagnostic if uncertain else Diagnostic
    return diagnostic(
        path=context.path,
        line=item.check.lineno,
        col=item.check.col_offset + 1,
        code=code,
        message=f"unpacking already checks the length; write `{item.replacement}` without the assertion",
        severity=Severity.ERROR if is_certain else Severity.WARNING,
        fixes=_build_fix(item.check, item.assignment, item.replacement, context.source) if can_fix else (),
    )


def _may_change_meaning(context: PythonFileContext) -> bool:
    return (
        any(key is not None and _is_literal_zero(key) for mapping in context.nodes(ast.Dict) for key in mapping.keys)
        or any(_shows_integer_keys(subscript) for subscript in context.nodes(ast.Subscript))
        or any(method.name in _SIZE_HOOKS for method in context.nodes(ast.FunctionDef))
        or any(name.id in _SIZE_HOOKS for name in context.nodes(ast.Name))
        or any(attribute.attr in _SIZE_HOOKS for attribute in context.nodes(ast.Attribute))
        or any(keyword.arg in _FAILURE_FILTERS for keyword in context.nodes(ast.keyword))
    )


def _shows_integer_keys(subscript: ast.Subscript) -> bool:
    match subscript.slice:
        case ast.Tuple(elts=[ast.Name(id="int"), _]):
            return (terminal_name(subscript.value) or "").lower().endswith(("dict", "mapping"))
        case index:
            return isinstance(subscript.ctx, ast.Store) and _is_literal_zero(index)


def _build_fix(check: ast.Assert, assignment: ast.Assign, replacement: str, source: str) -> tuple[Fix, ...]:
    return (
        Fix(
            "Unpack without the length assertion",
            AutofixPolicy.SAFE,
            python_source_hash(source),
            (
                TextEdit(
                    check.lineno,
                    check.col_offset + 1,
                    assignment.end_lineno or assignment.lineno,
                    (assignment.end_col_offset or 0) + 1,
                    replacement,
                ),
            ),
        ),
    )


def _repeated_diagnostic(
    code: str,
    context: PythonFileContext,
    match: _RepeatedRead,
    comments: frozenset[int],
    awaited: frozenset[ast.AST],
    *,
    managers: frozenset[ast.With | ast.AsyncWith],
) -> Diagnostic:
    protected = is_inside(match.check, managers, context)
    uncertain = _may_change_meaning(context)
    is_certain = not (protected or is_inside(match.check, awaited, context) or uncertain)
    fixes = _suggest_unpacking(match, context, comments) if is_certain else ()
    severity = Severity.ERROR if is_certain else Severity.WARNING
    diagnostic = _ManagerDiagnostic if protected else _UncertainDiagnostic if uncertain else Diagnostic
    message = f"unpack the one match instead of repeatedly reading `{match.expr_text}[0]`"
    if isinstance(match.check, ast.Expr):
        severity = Severity.WARNING
        message = (
            f"keep both field checks. Unpack `{match.expr_text}` into a fresh name only if the list stays stable, "
            "nothing observes the new local, len and assertEqual behave normally without side effects "
            "on lookup or call, and a wrong size may raise ValueError instead of AssertionError"
        )
    elif match.list_guarded:
        severity = Severity.WARNING
        message = (
            f"keep the list check and unpack `{match.expr_text}` only if the list stays stable, length, iteration "
            "and indexing behave normally, and a wrong size may raise ValueError instead of AssertionError"
        )
    elif match.projected:
        severity = Severity.WARNING
        message = (
            f"unpack `{match.expr_text}` only if it is a stable sequence, length, iteration and indexing behave "
            "normally, and a wrong size may raise ValueError instead of AssertionError"
        )
    return diagnostic(
        path=context.path,
        line=match.check.lineno,
        col=match.check.col_offset + 1,
        code=code,
        message=message,
        severity=severity,
        fixes=fixes,
    )


def _suggest_unpacking(match: _RepeatedRead, context: PythonFileContext, comments: frozenset[int]) -> tuple[Fix, ...]:
    if match.target is None or _cannot_suggest_unpacking(match, match.target, context, comments):
        return ()
    edits = [TextEdit(match.check.lineno, 1, match.check.lineno + 1, 1, "")]
    for node in (match.target, *match.reads):
        if node.end_lineno is None or node.end_col_offset is None:
            return ()
        replacement = "[only_match]" if node is match.target else "only_match"
        edits.append(TextEdit(node.lineno, node.col_offset + 1, node.end_lineno, node.end_col_offset + 1, replacement))
    return (Fix("Name the single match", AutofixPolicy.SUGGESTION, python_source_hash(context.source), tuple(edits)),)


def _cannot_suggest_unpacking(
    match: _RepeatedRead, target: ast.Name, context: PythonFileContext, comments: frozenset[int]
) -> bool:
    if (
        "only_match" in context.symbol_source
        or match.check.end_lineno != match.check.lineno
        or match.check.end_col_offset is None
        or not comments.isdisjoint(range(target.lineno, match.end_line + 1))
        or any(_would_join_tokens(read, context.source_lines) for read in match.reads)
    ):
        return True
    line_bytes = context.source_lines[match.check.lineno - 1].encode("utf-8")
    return bool(line_bytes[: match.check.col_offset].strip() or line_bytes[match.check.end_col_offset :].strip())


def _would_join_tokens(node: ast.Subscript, lines: Sequence[str]) -> bool:
    if node.end_lineno is None or node.end_col_offset is None:
        return True
    before = lines[node.lineno - 1].encode("utf-8")[: node.col_offset]
    after = lines[node.end_lineno - 1].encode("utf-8")[node.end_col_offset :]
    return before[-1:].isalnum() or after[:1].isalnum()


def _collect_assertion_error_guards(tree: ast.Module) -> _AssertionErrorGuards:
    if _module_header_mentions_assertion_error(tree):
        return _AssertionErrorGuards(
            active=True,
            skip_module=True,
            referenced_names=frozenset(),
            module_fixtures=frozenset(),
            class_fixtures={},
            skip_classes=frozenset(),
        )
    module_fixtures: set[str] = set()
    class_fixtures: dict[str, frozenset[str]] = {}
    skip_classes: set[str] = set()
    skip_module = False
    for stmt in tree.body:
        match stmt:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if (fname := _fixture_name(stmt)) is not None and _mentions_assertion_error(stmt):
                    if _is_autouse_fixture(stmt):
                        skip_module = True
                    else:
                        module_fixtures.add(fname)
            case ast.ClassDef(name=cls_name):
                cls_guards = _collect_class_ae_guards(stmt)
                if cls_guards.skip_class:
                    skip_classes.add(cls_name)
                elif cls_guards.fixtures:
                    class_fixtures[cls_name] = cls_guards.fixtures
            case _:
                pass
    return _AssertionErrorGuards(
        active=True,
        skip_module=skip_module,
        referenced_names=_referenced_names(tree),
        module_fixtures=frozenset(module_fixtures),
        class_fixtures=class_fixtures,
        skip_classes=frozenset(skip_classes),
    )


def _module_header_mentions_assertion_error(tree: ast.Module) -> bool:
    return any(
        _mentions_assertion_error(stmt)
        for stmt in tree.body
        if not isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    )


def _collect_class_ae_guards(cls: ast.ClassDef) -> _ClassAssertionErrorGuards:
    if _class_header_mentions_assertion_error(cls):
        return _ClassAssertionErrorGuards(skip_class=True, fixtures=frozenset())
    fixtures: set[str] = set()
    for member in cls.body:
        if (
            isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)
            and (fname := _fixture_name(member)) is not None
            and _mentions_assertion_error(member)
        ):
            if _is_autouse_fixture(member):
                return _ClassAssertionErrorGuards(skip_class=True, fixtures=frozenset())
            fixtures.add(fname)
    return _ClassAssertionErrorGuards(skip_class=False, fixtures=frozenset(fixtures))


def _is_autouse_fixture(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for decorator in func.decorator_list:
        if unqualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator) != "fixture":
            continue
        if isinstance(decorator, ast.Call) and any(
            kw.arg == "autouse" and isinstance(kw.value, ast.Constant) and kw.value.value is True
            for kw in decorator.keywords
        ):
            return True
    return False


def _referenced_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case ast.Name(id=name, ctx=ast.Load()) | ast.Attribute(attr=name, ctx=ast.Load()):
                names.add(name)
            case _:
                pass
    return frozenset(names)


def _raw_unpackings(tree: ast.Module, source: str, ae_guards: _AssertionErrorGuards) -> Iterator[_RawUnpacking]:
    for scoped in _blocks(tree, ae_guards=ae_guards, enclosing_class=None, enclosing=(), in_test_function=False):
        for check, assignment in pairwise(scoped.statements):
            if (
                not isinstance(check, ast.Assert)
                or not isinstance(assignment, ast.Assign)
                or (length := _asserted_length(check)) is None
            ):
                continue
            targets = _unpacked_targets(assignment, length, source)
            if targets is not None:
                yield _RawUnpacking(
                    check=check,
                    assignment=assignment,
                    replacement=f"{targets} = {on_one_line(length.counted, source)}",
                    counted=length.counted,
                    enclosing=scoped.enclosing,
                )


def _collect_unittest_unpackings(
    tree: ast.Module,
    context: PythonFileContext,
    ae_guards: _AssertionErrorGuards,
    found: list[_RawUnpacking],
    repeated: list[_RawRepeatedRead],
) -> None:
    for candidate in _unittest_unpackings(tree, context, ae_guards):
        if isinstance(candidate, _RawRepeatedRead):
            repeated.append(candidate)
        else:
            found.append(candidate)


def _unittest_unpackings(
    tree: ast.Module, context: PythonFileContext, ae_guards: _AssertionErrorGuards
) -> Iterator[_RawUnpacking | _RawRepeatedRead]:
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef) or cls.decorator_list or not cls.name.startswith("Test"):
            continue
        for frame in _class_test_methods(cls, ae_guards):
            method = frame.function
            if method.decorator_list or (ae_guards.active and _mentions_assertion_error(method)):
                continue
            for candidate in _method_unpackings(cls, frame, context):
                if isinstance(candidate, _RawRepeatedRead) and _dynamic_checks(tree, cls, context):
                    continue
                yield candidate


def _dynamic_checks(tree: ast.Module, cls: ast.ClassDef, context: PythonFileContext) -> bool:
    nodes = (
        node
        for statement in tree.body
        if statement is cls or not isinstance(statement, ast.ClassDef)
        for node in walk_ast(statement)
    )
    if dynamic_namespace_access(nodes, context.imports, context.parents):
        return True
    owners = {cls.name, dotted_name(cls.bases[0])}
    return any(
        dotted_name(call.args[0]) in owners and _custom_comparison(call)
        for call in context.nodes(ast.Call)
        if call.args
    ) or any(
        attribute.attr in _EQUALITY_HOOKS
        and not isinstance(attribute.ctx, ast.Load)
        and dotted_name(attribute.value) in owners
        for attribute in context.nodes(ast.Attribute)
    )


def _method_unpackings(
    cls: ast.ClassDef, frame: _ScopeFrame, context: PythonFileContext
) -> Iterator[_RawUnpacking | _RawRepeatedRead]:
    method = frame.function
    for index, (setup, check) in enumerate(pairwise(method.body), start=1):
        if (
            not isinstance(check, ast.Expr)
            or not isinstance(setup, ast.Assign)
            or not isinstance(setup.value, ast.ListComp | ast.List)
        ):
            continue
        singleton = _singleton_check(setup, check, context)
        if singleton is None or not _ordinary_assertion(cls, method, context):
            continue
        counted = singleton.counted
        match method.body[index + 1 : index + 1 + _MINIMUM_READS]:
            case [ast.Assign(targets=[ast.Name() as item], value=ast.Subscript() as read) as assignment, *_] if (
                isinstance(setup.value, ast.ListComp) and _is_index_zero_read(read, counted.id)
            ):
                replacement = f"[{on_one_line(item, context.source)}] = {on_one_line(counted, context.source)}"
                yield _RawUnpacking(check, assignment, replacement, counted, (frame,))
            case [first, second] if reads := _field_checks(first, second, singleton, method, context):
                spelling = on_one_line(counted, context.source)
                match = _RepeatedRead(None, spelling, check, reads, second.end_lineno or second.lineno)
                yield _RawRepeatedRead(match, counted, frame)
            case _:
                pass


def _field_checks(
    first: ast.stmt,
    second: ast.stmt,
    singleton: _SingletonCheck,
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
) -> tuple[ast.Subscript, ...]:
    name = singleton.counted.id
    left = _field_check(first, name)
    right = _field_check(second, name)
    if left is None or right is None:
        return ()
    reads = (left, right)
    if (
        _ambiguous_local_binding(singleton.target, method, context)
        or not _uses_only_indexed_reads(method, singleton.target, singleton.counted, reads, None)
        or _exposes_locals(method, context)
    ):
        return ()
    return reads


def _ambiguous_local_binding(
    target: ast.Name, method: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> bool:
    name = target.id
    if name.startswith("_") and "__" in name and not name.endswith("__"):
        return True
    return context.binding_inventory.bindings.get(method, {}).get(name) != (target,) or name in _excluded_names(method)


def _exposes_locals(method: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    names = RuntimeNames(context)
    for node in walk_ast(method):
        if isinstance(node, ast.Nonlocal) and "self" in node.names:
            return True
        if not _builtin_dir(node, names):
            continue
        parent = context.parents.get(node)
        if (
            not isinstance(parent, ast.Call)
            or parent.func is not node
            or all(isinstance(arg, ast.Starred) for arg in parent.args)
        ):
            return True
    return False


def _builtin_dir(node: ast.AST, names: RuntimeNames) -> bool:
    if not isinstance(node, ast.Name | ast.Attribute) or not isinstance(node.ctx, ast.Load):
        return False
    return (isinstance(node, ast.Name) and node.id == "dir" and names.builtin(node)) or names.qualified(
        node
    ) == "builtins.dir"


def _field_check(statement: ast.stmt, name: str) -> ast.Subscript | None:
    match statement:
        case ast.Expr(
            value=ast.Call(
                func=ast.Attribute(value=ast.Name(id="self"), attr="assertEqual"),
                args=[left, right],
                keywords=[],
            )
        ):
            for field, expected in ((left, right), (right, left)):
                if not isinstance(expected, ast.Constant) and not _is_plain(expected):
                    continue
                if (read := _field_read(field, name)) is not None:
                    return read
        case _:
            pass
    return None


def _singleton_check(setup: ast.Assign, check: ast.Expr, context: PythonFileContext) -> _SingletonCheck | None:
    match setup.targets, check.value:
        case (
            [ast.Name(id=name) as target],
            ast.Call(
                func=ast.Attribute(value=ast.Name(id="self"), attr="assertEqual"),
                args=[
                    ast.Call(func=ast.Name(id="len") as predicate, args=[ast.Name() as counted], keywords=[]),
                    ast.Constant(value=int(size)),
                ],
                keywords=[],
            ),
        ) if counted.id == name and size == 1 and not isinstance(size, bool):
            if "len" not in context.binding_inventory.external_bindings and RuntimeNames(context).builtin(predicate):
                return _SingletonCheck(target, counted)
        case _:
            pass
    return None


def _ordinary_assertion(
    cls: ast.ClassDef, method: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> bool:
    bindings = context.binding_inventory.bindings
    match method.args:
        case ast.arguments(posonlyargs=[], args=[ast.arg(arg="self") as receiver], defaults=[]):
            if bindings.get(method, {}).get("self") != (receiver,):
                return False
        case _:
            return False
    names = RuntimeNames(context)
    match cls.bases:
        case [ast.Name() as base]:
            declarations = names.declarations(base)
            if len(declarations) != 1 or not isinstance(declarations[0], ast.alias):
                return False
        case [ast.Attribute() as qualified] if names.imported_qualified(qualified) == "unittest.TestCase":
            pass
        case _:
            return False
    custom = _EQUALITY_HOOKS | {"__init__", "__test__"}
    if not custom.isdisjoint(bindings.get(cls, {})) or any(
        isinstance(node.value, ast.Name)
        and node.value.id == cls.name
        and node.attr in _EQUALITY_HOOKS
        and not isinstance(node.ctx, ast.Load)
        for node in context.nodes(ast.Attribute)
    ):
        return False
    return not any(_custom_comparison(node) for node in walk_ast(cls))


def _custom_comparison(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr in {"addTypeEqualityFunc", "_type_equality_funcs", "failureException"} or (
            node.attr in _CHECK_HOOKS and not isinstance(node.ctx, ast.Load)
        )
    if (
        not isinstance(node, ast.Call)
        or terminal_name(node.func) not in {"patch", "object", "multiple", "dict", "setattr", "setitem", "spy"}
        or (isinstance(node.func, ast.Name) and node.func.id == "dict")
    ):
        return False
    if any(option.arg in _CHECK_HOOKS for option in node.keywords):
        return True
    return any(
        isinstance(part, ast.Constant) and isinstance(part.value, str) and part.value.rsplit(".", 1)[-1] in _CHECK_HOOKS
        for part in walk_ast(node)
    )


def _blocks(
    node: ast.AST,
    *,
    ae_guards: _AssertionErrorGuards,
    enclosing_class: ast.ClassDef | None,
    enclosing: tuple[_ScopeFrame, ...],
    in_test_function: bool,
) -> Iterator[_ScopedBlock]:
    next_in_test = in_test_function
    next_class = enclosing_class
    next_enclosing = enclosing
    match node:
        case ast.Try() | ast.TryStar():
            return
        case ast.With(items=items) | ast.AsyncWith(items=items) if any(
            _expects_failure(item.context_expr) for item in items
        ):
            return
        case ast.ClassDef(name=class_name):
            if ae_guards.active and (
                class_name in ae_guards.skip_classes or _class_header_mentions_assertion_error(node)
            ):
                return
            next_class = node
            blocks: list[list[ast.stmt]] = []
        case ast.FunctionDef(name=name, body=body) | ast.AsyncFunctionDef(name=name, body=body):
            if _scope_skipped_by_assertion_error(
                node, ae_guards, enclosing_class=enclosing_class, in_test_function=in_test_function
            ) or (ae_guards.active and _mentions_assertion_error(node)):
                return
            cls_name = enclosing_class.name if enclosing_class is not None else None
            next_enclosing = (*enclosing, _ScopeFrame(node, cls_name))
            next_in_test = in_test_function or name.startswith("test_")
            next_class = None
            blocks = [body]
        case ast.With(body=body) | ast.AsyncWith(body=body) | ast.match_case(body=body):
            blocks = [body]
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            blocks = [body, orelse]
        case _:
            blocks = []
    for block in blocks:
        yield _ScopedBlock(block, next_enclosing)
    for child in children(node):
        if isinstance(child, ast.stmt | ast.match_case):
            yield from _blocks(
                child,
                ae_guards=ae_guards,
                enclosing_class=next_class,
                enclosing=next_enclosing,
                in_test_function=next_in_test,
            )


def _unpacked_targets(assignment: ast.Assign, length: _Length, source: str) -> str | None:
    wanted = ast.dump(length.counted)
    match assignment:
        case ast.Assign(
            targets=[ast.Name(id=name)], value=ast.Subscript(value=container, slice=ast.Constant(value=int(index)))
        ) if length.size == 1 and index == 0 and not isinstance(index, bool) and ast.dump(container) == wanted:
            return f"[{name}]"
        case ast.Assign(targets=[ast.Tuple(elts=elements) | ast.List(elts=elements) as target], value=value) if (
            len(elements) == length.size
            and not any(isinstance(element, ast.Starred) for element in elements)
            and ast.dump(value) == wanted
        ):
            return on_one_line(target, source)
        case _:
            return None


def _collect_raw_repeated_reads(
    context: PythonFileContext, tree: ast.Module, ae_guards: _AssertionErrorGuards
) -> list[_RawRepeatedRead]:
    raw_repeated = list(_raw_repeated_reads(context, tree, ae_guards))
    if raw_repeated and (not context.imports.builtin_is_unshadowed("len") or _imports_name(context, "len")):
        return []
    return raw_repeated


def _imports_name(context: PythonFileContext, name: str) -> bool:
    return any(
        (alias.asname or alias.name.partition(".")[0]) == name
        for node in context.nodes(ast.Import, ast.ImportFrom)
        for alias in node.names
    )


def _raw_repeated_reads(
    context: PythonFileContext, tree: ast.Module, ae_guards: _AssertionErrorGuards
) -> Iterator[_RawRepeatedRead]:
    for frame in _test_functions(tree, ae_guards):
        guarded_only = ae_guards.active and _mentions_assertion_error(frame.function)
        matches = _frame_repeated_reads(context, frame, guarded_only=guarded_only)
        if not guarded_only:
            yield from matches
            continue
        if (first := next(matches, None)) is None:
            continue
        setup_errors = frozenset(
            name
            for name in walk_ast(frame.function)
            if isinstance(name, ast.Name) and name.id == "AssertionError" and _setup_error_argument(name, context)
        )
        if not _mentions_assertion_error(frame.function, allowed=setup_errors):
            yield first
            yield from matches


def _frame_repeated_reads(
    context: PythonFileContext, frame: _ScopeFrame, *, guarded_only: bool
) -> Iterator[_RawRepeatedRead]:
    excluded: frozenset[str] | None = None
    for block in _function_blocks(frame.function):
        for index, check in enumerate(block):
            if not isinstance(check, ast.Assert) or not _candidate_assertion(check, guarded_only=guarded_only):
                continue
            following = block[index + 1 :]
            if (
                index > 0
                and (
                    matched := _match_repeated_read(
                        block[index - 1],
                        check,
                        following,
                        function=frame.function,
                        excluded=excluded,
                        context=context,
                    )
                )
                is not None
            ):
                excluded = matched.excluded
                yield _RawRepeatedRead(matched.result.match, matched.result.counted, frame)
            elif (
                not guarded_only
                and (attr_matched := _match_repeated_attribute_read(check, following, function=frame.function))
                is not None
            ):
                yield _RawRepeatedRead(attr_matched.match, attr_matched.counted, frame)


def _candidate_assertion(check: ast.Assert, *, guarded_only: bool) -> bool:
    if check.msg is not None:
        return False
    if isinstance(check.test, ast.Compare):
        return not guarded_only
    return (
        isinstance(check.test, ast.Call)
        and isinstance(check.test.func, ast.Name)
        and check.test.func.id == "isinstance"
    )


def _test_functions(tree: ast.Module, ae_guards: _AssertionErrorGuards) -> Iterator[_ScopeFrame]:
    for statement in tree.body:
        match statement:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if name.startswith("test_"):
                if not _scope_skipped_by_assertion_error(
                    statement, ae_guards, enclosing_class=None, in_test_function=False
                ):
                    yield _ScopeFrame(statement, None)
            case ast.ClassDef():
                yield from _class_test_methods(statement, ae_guards)
            case _:
                pass


def _class_test_methods(cls: ast.ClassDef, ae_guards: _AssertionErrorGuards) -> Iterator[_ScopeFrame]:
    if ae_guards.active and cls.name in ae_guards.skip_classes:
        return
    for member in cls.body:
        if (
            isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)
            and member.name.startswith("test_")
            and not _scope_skipped_by_assertion_error(member, ae_guards, enclosing_class=cls, in_test_function=False)
        ):
            yield _ScopeFrame(member, cls.name)


def _class_header_mentions_assertion_error(cls: ast.ClassDef) -> bool:
    if any(_mentions_assertion_error(node) for node in (*cls.decorator_list, *cls.bases, *cls.keywords)):
        return True
    return any(
        _mentions_assertion_error(stmt)
        for stmt in cls.body
        if not isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    )


def _scope_skipped_by_assertion_error(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    ae_guards: _AssertionErrorGuards,
    *,
    enclosing_class: ast.ClassDef | None,
    in_test_function: bool,
) -> bool:
    if not ae_guards.active:
        return False
    if not in_test_function and (not func.name.startswith("test_") or func.name in ae_guards.referenced_names):
        return True
    empty: frozenset[str] = frozenset()
    bad_fixtures = ae_guards.module_fixtures | (
        ae_guards.class_fixtures.get(enclosing_class.name, empty) if enclosing_class is not None else empty
    )
    return bool(bad_fixtures) and not _used_fixture_names(func, enclosing_class).isdisjoint(bad_fixtures)


def _mentions_assertion_error(node: ast.AST, *, allowed: Collection[ast.Name] = ()) -> bool:
    return any(
        (isinstance(child, ast.Name) and child.id == "AssertionError" and child not in allowed)
        or (isinstance(child, ast.Attribute) and child.attr == "AssertionError")
        or (isinstance(child, ast.alias) and (child.name == "AssertionError" or child.asname == "AssertionError"))
        for child in walk_ast(node)
    )


def _setup_error_argument(name: ast.Name, context: PythonFileContext) -> bool:
    constructor = context.parents.get(name)
    if not isinstance(constructor, ast.Call) or constructor.func is not name:
        return False
    caller = context.parents.get(constructor)
    if isinstance(caller, ast.keyword):
        caller = context.parents.get(caller)
    if not isinstance(caller, ast.Call) or caller.func is constructor:
        return False
    match context.parents.get(caller):
        case ast.Assign(targets=[ast.Name()]):
            return True
        case _:
            return False


def _used_fixture_names(func: ast.FunctionDef | ast.AsyncFunctionDef, cls: ast.ClassDef | None) -> frozenset[str]:
    names = {arg.arg for arg in (*func.args.posonlyargs, *func.args.args, *func.args.kwonlyargs)}
    for decorator in [*func.decorator_list, *(cls.decorator_list if cls is not None else ())]:
        if isinstance(decorator, ast.Call) and unqualified_name(decorator.func) == "usefixtures":
            names.update(
                arg.value for arg in decorator.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
            )
    return frozenset(names)


def _function_blocks(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[list[ast.stmt]]:
    yield function.body
    for statement in function.body:
        yield from _nested_blocks(statement)


def _nested_blocks(node: ast.AST) -> Iterator[list[ast.stmt]]:
    match node:
        case ast.Try() | ast.TryStar() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
            return
        case ast.With(items=items) | ast.AsyncWith(items=items) if any(
            _expects_failure(item.context_expr) for item in items
        ):
            return
        case ast.With(body=body) | ast.AsyncWith(body=body) | ast.match_case(body=body):
            blocks = [body]
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            blocks = [body, orelse]
        case _:
            blocks = []
    yield from blocks
    for child in children(node):
        if isinstance(child, ast.stmt | ast.match_case):
            yield from _nested_blocks(child)


def _expects_failure(manager: ast.expr) -> bool:
    match manager:
        case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)):
            return name in {"raises", "RaisesGroup", "suppress", "assertRaises", "assertRaisesRegex"}
        case _:
            return False


def _match_repeated_read(
    assignment: ast.stmt,
    check: ast.Assert,
    following: Sequence[ast.stmt],
    *,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    excluded: frozenset[str] | None,
    context: PythonFileContext,
) -> _LocalMatchedRead | None:
    match assignment:
        case ast.Assign(targets=[ast.Name() as target]):
            pass
        case _:
            return None
    guard = _list_guard(check)
    if guard is not None:
        if not following or not isinstance(following[0], ast.Assert):
            return None
        check, following = following[0], following[1:]
    if (counted := _single_item_name(check, target.id)) is None:
        return None
    allow_projection = guard is None and _projection_source(assignment.value)
    if (indexed := _indexed_reads(following, target.id, allow_projection=allow_projection)) is None:
        return None
    warning_only = guard is not None or indexed.projected
    if warning_only and _may_change_list(following[: indexed.statement_count], indexed.reads):
        return None
    resolved_excluded = _excluded_names(function) if excluded is None else excluded
    if (
        target.id in resolved_excluded
        or not _uses_only_indexed_reads(function, target, counted, indexed.reads, guard)
        or (guard is not None and not _uses_builtin_guard(guard, context))
    ):
        return None
    read = _RepeatedRead(
        None if warning_only else target,
        target.id,
        check,
        indexed.reads,
        indexed.end_line,
        list_guarded=guard is not None,
        projected=indexed.projected,
    )
    return _LocalMatchedRead(_MatchedRead(read, target), resolved_excluded)


def _projection_source(value: ast.expr) -> bool:
    if isinstance(value, ast.List | ast.ListComp):
        return True
    call = value.value if isinstance(value, ast.Await) else value
    return isinstance(call, ast.Call) and dotted_name(call.func) is not None


def _uses_only_indexed_reads(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    target: ast.Name,
    counted: ast.Name,
    reads: tuple[ast.Subscript, ...],
    guard: _ListGuard | None,
) -> bool:
    expected = {target, counted} | {read.value for read in reads}
    if guard is not None:
        expected.add(guard.value)
    return expected == {node for node in walk_ast(function) if isinstance(node, ast.Name) and node.id == target.id}


def _uses_builtin_guard(guard: _ListGuard, context: PythonFileContext) -> bool:
    names = RuntimeNames(context)
    return (
        context.binding_inventory.external_bindings.isdisjoint({"isinstance", "list"})
        and names.builtin(guard.predicate)
        and names.builtin(guard.kind)
    )


def _may_change_list(assertions: Sequence[ast.stmt], reads: tuple[ast.Subscript, ...]) -> bool:
    for statement in assertions:
        for node in walk_ast(statement):
            match node:
                case ast.Call(func=ast.Name(id="isinstance")):
                    continue
                case ast.Call(func=ast.Attribute(value=owner, attr="startswith" | "endswith")) if owner in reads:
                    continue
                case ast.Call() | ast.Await() | ast.Yield() | ast.YieldFrom() | ast.comprehension() | ast.Lambda():
                    return True
                case _:
                    pass
    return False


def _list_guard(check: ast.Assert) -> _ListGuard | None:
    match check:
        case ast.Assert(
            test=ast.Call(
                func=ast.Name(id="isinstance") as predicate,
                args=[ast.Name() as value, ast.Name(id="list") as kind],
                keywords=[],
            ),
            msg=None,
        ):
            return _ListGuard(predicate, value, kind)
        case _:
            return None


def _single_item_name(check: ast.Assert, name: str) -> ast.Name | None:
    if (
        (length := _asserted_length(check)) is not None
        and length.size == 1
        and isinstance(length.counted, ast.Name)
        and length.counted.id == name
    ):
        return length.counted
    return None


def _excluded_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(function):
        match node:
            case ast.arg(arg=name):
                names.add(name)
            case ast.Global(names=bound) | ast.Nonlocal(names=bound):
                names.update(bound)
            case (
                ast.ExceptHandler(name=str(name))
                | ast.MatchAs(name=str(name))
                | ast.MatchStar(name=str(name))
                | ast.MatchMapping(rest=str(name))
            ):
                names.add(name)
            case _:
                pass
    return frozenset(names)


def _match_repeated_attribute_read(
    check: ast.Assert,
    following: Sequence[ast.stmt],
    *,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> _MatchedRead | None:
    if (
        (counted := _single_item_attribute(check)) is None
        or (chain := dotted_name(counted)) is None
        or (indexed := _indexed_reads(following, chain)) is None
        or not _attribute_chain_is_safe(function, chain, check, following[: indexed.statement_count])
    ):
        return None
    return _MatchedRead(_RepeatedRead(None, chain, check, indexed.reads, indexed.end_line), counted)


def _single_item_attribute(check: ast.Assert) -> ast.Attribute | None:
    if (
        (length := _asserted_length(check)) is not None
        and length.size == 1
        and isinstance(length.counted, ast.Attribute)
    ):
        return length.counted
    return None


def _asserted_length(check: ast.Assert) -> _Length | None:
    match check:
        case ast.Assert(
            test=ast.Compare(
                left=ast.Call(func=ast.Name(id="len"), args=[counted], keywords=[]),
                ops=[ast.Eq()],
                comparators=[ast.Constant(value=int(size))],
            ),
            msg=None,
        ) if not isinstance(size, bool) and _is_plain(counted):
            return _Length(counted, size)
        case _:
            return None


def _is_plain(expression: ast.expr) -> bool:
    match expression:
        case ast.Name():
            return True
        case ast.Attribute(value=value) | ast.Subscript(value=value, slice=ast.Constant()):
            return _is_plain(value)
        case _:
            return False


def _indexed_reads(
    body: Sequence[ast.stmt], target_chain: str, *, allow_projection: bool = False
) -> _IndexedReads | None:
    reads: list[ast.Subscript] = []
    count = 0
    end_line = 0
    projected = False
    for statement in body:
        if isinstance(statement, ast.Assert):
            test_reads = _index_zero_reads(statement.test, target_chain)
            if not test_reads:
                break
            reads.extend(test_reads)
            if statement.msg is not None:
                reads.extend(_index_zero_reads(statement.msg, target_chain))
        elif allow_projection and not projected and (read := _projected_read(statement, target_chain)) is not None:
            reads.append(read)
            projected = True
        else:
            break
        count += 1
        end_line = statement.end_lineno or statement.lineno
    if count < _MINIMUM_READS:
        return None
    reads.sort(key=lambda node: (node.lineno, node.col_offset))
    return _IndexedReads(tuple(reads), end_line, count, projected)


def _projected_read(statement: ast.stmt, target_chain: str) -> ast.Subscript | None:
    match statement:
        case ast.Assign(targets=[ast.Name()], value=value):
            return _field_read(value, target_chain)
        case _:
            return None


def _field_read(value: ast.expr, target_chain: str) -> ast.Subscript | None:
    if _is_plain(value):
        while isinstance(value, ast.Attribute | ast.Subscript):
            value = value.value
            if isinstance(value, ast.Subscript) and _is_index_zero_read(value, target_chain):
                return value
    return None


def _index_zero_reads(node: ast.AST, target_chain: str) -> list[ast.Subscript]:
    reads: list[ast.Subscript] = []
    for child in walk_ast(node):
        if _exposes_expression_text(child):
            return []
        if isinstance(child, ast.Subscript) and _is_index_zero_read(child, target_chain):
            reads.append(child)
    return reads


def _exposes_expression_text(node: ast.AST) -> bool:
    if isinstance(node, ast.TemplateStr):
        return True
    return isinstance(node, ast.JoinedStr) and any(
        isinstance(part, ast.Constant) and isinstance(part.value, str) and part.value.rstrip().endswith("=")
        for part in node.values
    )


def _is_index_zero_read(node: ast.Subscript, target_chain: str) -> bool:
    match node:
        case ast.Subscript(value=value, slice=slice_expr, ctx=ast.Load()):
            return _is_literal_zero(slice_expr) and dotted_name(value) == target_chain
        case _:
            return False


def _attribute_chain_is_safe(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    chain: str,
    check: ast.Assert,
    assertions: Sequence[ast.stmt],
) -> bool:
    parts = chain.split(".")
    root = parts[0]
    prefixes = frozenset(".".join(parts[: i + 1]) for i in range(len(parts)))
    mutating_closures = _collect_mutating_closures_if_chain_unmutated(function, chain, prefixes)
    if mutating_closures is None:
        return False
    length_call = check.test.left if isinstance(check.test, ast.Compare) else None
    return not any(
        _statement_uses_chain_unsafely(statement, root, prefixes, length_call, mutating_closures)
        for statement in (check, *assertions)
    )


def _collect_mutating_closures_if_chain_unmutated(
    function: ast.FunctionDef | ast.AsyncFunctionDef, chain: str, prefixes: frozenset[str]
) -> set[str] | None:
    mutating_closures: set[str] = set()
    for node in walk_ast(function):
        if _node_mutates_chain(node, chain):
            return None
        if (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and node is not function
            and _closure_mutates_prefix(node, prefixes)
        ):
            mutating_closures.add(node.name)
    return mutating_closures


def _node_mutates_chain(node: ast.AST, chain: str) -> bool:
    match node:
        case ast.Attribute(ctx=ast.Store() | ast.Del()) if dotted_name(node) == chain:
            return True
        case ast.Subscript(value=value, slice=slice_expr, ctx=ctx) if dotted_name(value) == chain:
            return not (isinstance(ctx, ast.Load) and _is_literal_zero(slice_expr))
        case ast.Call(func=ast.Attribute(value=owner, attr=method)) if (
            method in _MUTATING_METHODS and dotted_name(owner) == chain
        ):
            return True
        case _:
            return False


def _is_literal_zero(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=int(index)):
            return index == 0 and not isinstance(index, bool)
        case _:
            return False


def _closure_mutates_prefix(closure: ast.FunctionDef | ast.AsyncFunctionDef, prefixes: frozenset[str]) -> bool:
    return any(
        (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del) and node.id in prefixes)
        or (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store | ast.Del)
            and dotted_name(node) in prefixes
        )
        for node in walk_ast(closure)
    )


def _statement_uses_chain_unsafely(
    statement: ast.stmt,
    root: str,
    prefixes: frozenset[str],
    length_call: ast.expr | None,
    mutating_closures: Collection[str],
) -> bool:
    for node in walk_ast(statement):
        match node:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()) if name == root:
                return True
            case ast.Attribute(ctx=ast.Store() | ast.Del()) if dotted_name(node) in prefixes:
                return True
            case ast.arg(arg=name) if name == root:
                return True
            case ast.Call() if node is not length_call and _call_uses_prefix(node, prefixes, mutating_closures):
                return True
            case _:
                pass
    return False


def _call_uses_prefix(call: ast.Call, prefixes: frozenset[str], mutating_closures: Collection[str]) -> bool:
    match call.func:
        case ast.Name(id=name) if name in mutating_closures or name in prefixes:
            return True
        case ast.Attribute(value=receiver) if dotted_name(receiver) in prefixes or dotted_name(call.func) in prefixes:
            return True
        case _:
            pass
    if any(dotted_name(arg.value if isinstance(arg, ast.Starred) else arg) in prefixes for arg in call.args):
        return True
    return any(dotted_name(keyword.value) in prefixes for keyword in call.keywords)


def _resolve_chain_scope(
    enclosing: tuple[_ScopeFrame, ...], info: _ModuleMappingInfo, cache: dict[int, _ScopeBindings]
) -> _ScopeBindings:
    current = info.module_scope
    for frame in enclosing:
        key = id(frame.function)
        if (cached := cache.get(key)) is not None:
            current = cached
        else:
            current = _collect_function_bindings(
                frame.function, info.tables, current, current_class=frame.current_class
            )
            cache[key] = current
    return current


def _is_mapping(counted: ast.expr, info: _ModuleMappingInfo, scope: _ScopeBindings) -> bool:
    if isinstance(counted, ast.Attribute) and ast.unparse(counted) in info.tables.legacy_dotted_mappings:
        return True
    return _expr_is_mapping(counted, info.tables, scope.mappings, scope.var_classes)


def _build_module_mapping_info(tree: ast.Module) -> _ModuleMappingInfo:
    mapping_types = _mapping_type_names(tree)
    classes = [node for node in walk_ast(tree) if isinstance(node, ast.ClassDef)]
    local_classes = frozenset(cls.name for cls in classes)
    class_bases = {
        cls.name: [base.id for base in cls.bases if isinstance(base, ast.Name) and base.id in local_classes]
        for cls in classes
    }
    functions = [func for func in _collect_non_method_functions(tree) if _may_produce_value(func)]
    tables = _empty_mapping_tables(tree, classes, mapping_types, local_classes)
    _run_mapping_fixed_point(classes, class_bases, functions, tables)
    module_scope = _collect_scope_bindings(
        _direct_nodes(tree),
        tables=tables,
        seed_mappings=frozenset(),
        seed_var_classes={},
    )
    return _ModuleMappingInfo(tables=tables, module_scope=module_scope)


def _mapping_type_names(tree: ast.Module) -> frozenset[str]:
    types = set(_MAPPING_TYPES)
    changed = True
    while changed:
        changed = False
        for node in walk_ast(tree):
            if (found := _new_mapping_type_name(node, types)) is not None:
                types.add(found)
                changed = True
    return frozenset(types)


def _new_mapping_type_name(node: ast.AST, types: set[str]) -> str | None:
    match node:
        case ast.TypeAlias(name=ast.Name(id=alias_name), value=value) if alias_name not in types and _is_mapping_type(
            value, types
        ):
            return alias_name
        case ast.AnnAssign(target=ast.Name(id=alias_name), annotation=ann, value=ast.expr() as value) if (
            unqualified_name(ann) == "TypeAlias" and alias_name not in types and _is_mapping_type(value, types)
        ):
            return alias_name
        case ast.ClassDef(name=cls_name, bases=bases) if cls_name not in types and any(
            _is_mapping_type(base, types) for base in bases
        ):
            return cls_name
        case _:
            return None


def _collect_non_method_functions(
    node: ast.AST, *, in_class: bool = False
) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    for child in children(node):
        match child:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if not in_class:
                    yield child
                yield from _collect_non_method_functions(child, in_class=False)
            case ast.ClassDef():
                yield from _collect_non_method_functions(child, in_class=True)
            case _:
                yield from _collect_non_method_functions(child, in_class=in_class)


def _may_produce_value(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if _fixture_name(func) is not None or (
        func.returns is not None and not (isinstance(func.returns, ast.Constant) and func.returns.value is None)
    ):
        return True
    return any(_direct_return_values(func))


def _empty_mapping_tables(
    tree: ast.Module,
    classes: Sequence[ast.ClassDef],
    mapping_types: frozenset[str],
    local_classes: frozenset[str],
) -> _MappingTables:
    return _MappingTables(
        mapping_types=mapping_types,
        local_classes=local_classes,
        mapping_funcs=set(),
        func_return_classes={},
        class_mapping_attrs={cls.name: set() for cls in classes},
        class_mapping_methods={cls.name: set() for cls in classes},
        class_attr_classes={cls.name: {} for cls in classes},
        class_method_return_classes={cls.name: {} for cls in classes},
        fixture_mappings=set(),
        fixture_classes={},
        fixture_mapping_attrs={},
        class_fixture_mappings={cls.name: set() for cls in classes},
        class_fixture_classes={cls.name: {} for cls in classes},
        class_fixture_mapping_attrs={cls.name: {} for cls in classes},
        legacy_dotted_mappings=_legacy_dotted_mapping_targets(tree, mapping_types),
    )


def _legacy_dotted_mapping_targets(tree: ast.Module, mapping_types: frozenset[str]) -> frozenset[str]:
    targets: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case ast.Assign(targets=assigned, value=value) if _is_direct_mapping_literal(value, mapping_types):
                targets.update(
                    ast.unparse(target)
                    for target in assigned
                    if isinstance(target, ast.Attribute) and not _is_self_or_cls_chain(target)
                )
            case ast.AnnAssign(target=ast.Attribute() as target, annotation=annotation, value=value) if (
                not _is_self_or_cls_chain(target)
                and (
                    _is_mapping_type(annotation, mapping_types)
                    or (value is not None and _is_direct_mapping_literal(value, mapping_types))
                )
            ):
                targets.add(ast.unparse(target))
            case _:
                pass
    return frozenset(targets)


def _is_self_or_cls_chain(node: ast.Attribute) -> bool:
    return expression_root(node) in {"self", "cls"}


def _is_direct_mapping_literal(value: ast.expr, mapping_types: frozenset[str]) -> bool:
    match value:
        case ast.Dict() | ast.DictComp():
            return True
        case ast.Call(func=ast.Attribute(value=owner, attr="fromkeys")):
            return _is_mapping_type(owner, mapping_types)
        case ast.Call(func=built):
            return _is_mapping_type(built, mapping_types)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _is_direct_mapping_literal(left, mapping_types) or _is_direct_mapping_literal(right, mapping_types)
        case ast.NamedExpr(value=named):
            return _is_direct_mapping_literal(named, mapping_types)
        case _:
            return False


def _run_mapping_fixed_point(
    classes: Sequence[ast.ClassDef],
    class_bases: Mapping[str, list[str]],
    functions: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
    tables: _MappingTables,
) -> None:
    changed = True
    while changed:
        changed = _propagate_class_inheritance(class_bases, tables)
        for cls in classes:
            if _update_class_mappings(cls, tables):
                changed = True
        for func in functions:
            if _update_function_and_fixture_mappings(func, tables):
                changed = True


def _propagate_class_inheritance(class_bases: Mapping[str, list[str]], tables: _MappingTables) -> bool:
    changed = False
    for cls_name, bases in class_bases.items():
        for base in bases:
            if _inherit_base_sets(cls_name, base, tables) or _inherit_base_nested_sets(cls_name, base, tables):
                changed = True
    return changed


def _inherit_base_sets(cls_name: str, base: str, tables: _MappingTables) -> bool:
    changed = False
    for table in (tables.class_mapping_attrs, tables.class_mapping_methods, tables.class_fixture_mappings):
        if _merge_into_set(table[cls_name], table[base]):
            changed = True
    return changed


def _inherit_base_nested_sets(cls_name: str, base: str, tables: _MappingTables) -> bool:
    changed = False
    for nested_table in (
        tables.class_attr_classes,
        tables.class_method_return_classes,
        tables.class_fixture_classes,
        tables.class_fixture_mapping_attrs,
    ):
        for key, base_targets in nested_table[base].items():
            if _merge_into_set(nested_table[cls_name].setdefault(key, set()), base_targets):
                changed = True
    return changed


def _update_class_mappings(cls: ast.ClassDef, tables: _MappingTables) -> bool:
    changed = False
    attrs = tables.class_mapping_attrs[cls.name]
    attr_classes = tables.class_attr_classes[cls.name]
    class_scope = _collect_scope_bindings(
        _direct_nodes(cls),
        tables=tables,
        seed_mappings=frozenset(),
        seed_var_classes={},
    )
    for stmt in cls.body:
        match stmt:
            case ast.AnnAssign(target=ast.Name(id=attr)):
                if _record_class_body_attr(attr, class_scope, attrs, attr_classes):
                    changed = True
            case ast.Assign(targets=targets):
                for target in targets:
                    if isinstance(target, ast.Name) and _record_class_body_attr(
                        target.id, class_scope, attrs, attr_classes
                    ):
                        changed = True
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if _update_class_method_mappings(stmt, cls.name, tables):
                    changed = True
            case _:
                pass
    return changed


def _record_class_body_attr(
    attr: str,
    class_scope: _ScopeBindings,
    attrs: set[str],
    attr_classes: dict[str, set[str]],
) -> bool:
    changed = False
    if attr in class_scope.mappings and attr not in attrs:
        attrs.add(attr)
        changed = True
    if (targets := class_scope.var_classes.get(attr)) and _merge_into_set(
        attr_classes.setdefault(attr, set()), targets
    ):
        changed = True
    return changed


def _update_class_method_mappings(
    stmt: ast.FunctionDef | ast.AsyncFunctionDef, cls_name: str, tables: _MappingTables
) -> bool:
    method_scope = _collect_function_bindings(stmt, tables, _ScopeBindings(frozenset(), {}), current_class=cls_name)
    changed = _harvest_self_or_cls_attrs(
        method_scope,
        tables.class_mapping_attrs[cls_name],
        tables.class_attr_classes[cls_name],
    )
    if _record_method_return_mappings(stmt, cls_name, tables, method_scope):
        changed = True
    if (fname := _fixture_name(stmt)) is not None and _record_fixture_mappings(
        stmt,
        fname=fname,
        tables=tables,
        scope=method_scope,
        fixture_mappings=tables.class_fixture_mappings[cls_name],
        fixture_classes=tables.class_fixture_classes[cls_name],
        fixture_mapping_attrs=tables.class_fixture_mapping_attrs[cls_name],
    ):
        changed = True
    return changed


def _harvest_self_or_cls_attrs(
    method_scope: _ScopeBindings, attrs: set[str], attr_classes: dict[str, set[str]]
) -> bool:
    changed = False
    for key in method_scope.mappings:
        if (attr := _self_or_cls_attr(key)) is not None and attr not in attrs:
            attrs.add(attr)
            changed = True
    for key, target_classes in method_scope.var_classes.items():
        if (attr := _self_or_cls_attr(key)) is not None and _merge_into_set(
            attr_classes.setdefault(attr, set()), target_classes
        ):
            changed = True
    return changed


def _self_or_cls_attr(key: str) -> str | None:
    for prefix in ("self.", "cls."):
        if key.startswith(prefix) and "." not in key[len(prefix) :]:
            return key[len(prefix) :]
    return None


def _record_method_return_mappings(
    stmt: ast.FunctionDef | ast.AsyncFunctionDef,
    cls_name: str,
    tables: _MappingTables,
    method_scope: _ScopeBindings,
) -> bool:
    changed = False
    methods = tables.class_mapping_methods[cls_name]
    attrs = tables.class_mapping_attrs[cls_name]
    is_prop = any(_is_property_decorator(dec) for dec in stmt.decorator_list)
    if stmt.name in methods or _function_returns_mapping(stmt, tables, method_scope):
        if stmt.name not in methods:
            methods.add(stmt.name)
            changed = True
        if is_prop and stmt.name not in attrs:
            attrs.add(stmt.name)
            changed = True
    if returned_classes := _function_returned_classes(stmt, tables, method_scope):
        if _merge_into_set(tables.class_method_return_classes[cls_name].setdefault(stmt.name, set()), returned_classes):
            changed = True
        if is_prop and _merge_into_set(
            tables.class_attr_classes[cls_name].setdefault(stmt.name, set()), returned_classes
        ):
            changed = True
    return changed


def _is_property_decorator(decorator: ast.expr) -> bool:
    return unqualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator) in {
        "property",
        "cached_property",
    }


def _update_function_and_fixture_mappings(func: ast.FunctionDef | ast.AsyncFunctionDef, tables: _MappingTables) -> bool:
    changed = False
    scope = _collect_function_bindings(func, tables, _ScopeBindings(frozenset(), {}), current_class=None)
    if func.name not in tables.mapping_funcs and _function_returns_mapping(func, tables, scope):
        tables.mapping_funcs.add(func.name)
        changed = True
    if (returned_classes := _function_returned_classes(func, tables, scope)) and _merge_into_set(
        tables.func_return_classes.setdefault(func.name, set()), returned_classes
    ):
        changed = True
    if (fname := _fixture_name(func)) is not None and _record_fixture_mappings(
        func,
        fname=fname,
        tables=tables,
        scope=scope,
        fixture_mappings=tables.fixture_mappings,
        fixture_classes=tables.fixture_classes,
        fixture_mapping_attrs=tables.fixture_mapping_attrs,
    ):
        changed = True
    return changed


def _record_fixture_mappings(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    fname: str,
    tables: _MappingTables,
    scope: _ScopeBindings,
    fixture_mappings: set[str],
    fixture_classes: dict[str, set[str]],
    fixture_mapping_attrs: dict[str, set[str]],
) -> bool:
    changed = False
    if fname not in fixture_mappings and _fixture_returns_mapping(func, tables, scope):
        fixture_mappings.add(fname)
        changed = True
    if (produced := _fixture_produced_classes(func, tables, scope)) and _merge_into_set(
        fixture_classes.setdefault(fname, set()), produced
    ):
        changed = True
    if _record_fixture_attr_mappings(func, fname, scope, fixture_mapping_attrs):
        changed = True
    return changed


def _record_fixture_attr_mappings(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    fname: str,
    scope: _ScopeBindings,
    fixture_mapping_attrs: dict[str, set[str]],
) -> bool:
    changed = False
    for value in _direct_fixture_values(func):
        if not isinstance(value, ast.Name):
            continue
        prefix = f"{value.id}."
        attrs = {
            key[len(prefix) :] for key in scope.mappings if key.startswith(prefix) and "." not in key[len(prefix) :]
        }
        if attrs and _merge_into_set(fixture_mapping_attrs.setdefault(fname, set()), attrs):
            changed = True
    return changed


def _function_returned_classes(
    func: ast.FunctionDef | ast.AsyncFunctionDef, tables: _MappingTables, scope: _ScopeBindings
) -> frozenset[str]:
    found: set[str] = set()
    if func.returns is not None:
        found.update(_class_names_from_annotation(func.returns, tables.local_classes))
    for value in _direct_return_values(func):
        found.update(_expr_classes(value, tables, scope.var_classes))
    return frozenset(found)


def _fixture_produced_classes(
    func: ast.FunctionDef | ast.AsyncFunctionDef, tables: _MappingTables, scope: _ScopeBindings
) -> frozenset[str]:
    found: set[str] = set()
    if func.returns is not None:
        found.update(_class_names_from_annotation(func.returns, tables.local_classes))
        if (yielded := _yielded_type(func.returns)) is not None:
            found.update(_class_names_from_annotation(yielded, tables.local_classes))
    for value in _direct_fixture_values(func):
        found.update(_expr_classes(value, tables, scope.var_classes))
    return frozenset(found)


def _function_returns_mapping(
    func: ast.FunctionDef | ast.AsyncFunctionDef, tables: _MappingTables, scope: _ScopeBindings
) -> bool:
    if func.returns is not None and _is_mapping_type(func.returns, tables.mapping_types):
        return True
    return any(
        _expr_is_mapping(value, tables, scope.mappings, scope.var_classes) for value in _direct_return_values(func)
    )


def _fixture_returns_mapping(
    func: ast.FunctionDef | ast.AsyncFunctionDef, tables: _MappingTables, scope: _ScopeBindings
) -> bool:
    if func.returns is not None and (
        _is_mapping_type(func.returns, tables.mapping_types)
        or ((yielded := _yielded_type(func.returns)) is not None and _is_mapping_type(yielded, tables.mapping_types))
    ):
        return True
    return any(
        _expr_is_mapping(value, tables, scope.mappings, scope.var_classes) for value in _direct_fixture_values(func)
    )


def _yielded_type(annotation: ast.expr) -> ast.expr | None:
    match annotation:
        case ast.Subscript(value=generic, slice=inner) if unqualified_name(generic) in _YIELD_GENERICS:
            return inner.elts[0] if isinstance(inner, ast.Tuple) and inner.elts else inner
        case _:
            return None


def _fixture_name(func: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    for decorator in func.decorator_list:
        if unqualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator) != "fixture":
            continue
        if isinstance(decorator, ast.Call):
            for kw in decorator.keywords:
                if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    return kw.value.value
        return func.name
    return None


def _collect_function_bindings(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    tables: _MappingTables,
    outer_scope: _ScopeBindings,
    *,
    current_class: str | None,
) -> _ScopeBindings:
    seed_mappings = set(outer_scope.mappings)
    seed_var_classes = {key: set(values) for key, values in outer_scope.var_classes.items()}
    _seed_function_header(
        func,
        tables=tables,
        current_class=current_class,
        mappings=seed_mappings,
        var_classes=seed_var_classes,
    )
    return _collect_scope_bindings(
        _direct_nodes(func),
        tables=tables,
        seed_mappings=frozenset(seed_mappings),
        seed_var_classes={key: frozenset(values) for key, values in seed_var_classes.items()},
    )


def _seed_function_header(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    tables: _MappingTables,
    current_class: str | None,
    mappings: set[str],
    var_classes: dict[str, set[str]],
) -> None:
    if current_class is not None:
        var_classes.setdefault("self", set()).add(current_class)
        var_classes.setdefault("cls", set()).add(current_class)
    for arg in _all_function_args(func):
        if arg.annotation is None:
            _seed_unannotated_arg(arg.arg, tables, current_class, mappings, var_classes)
        else:
            _seed_annotated_arg(arg.arg, arg.annotation, tables, mappings, var_classes)
    _seed_parametrized_mappings(func, tables, mappings, var_classes)


def _all_function_args(func: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[ast.arg, ...]:
    extras = tuple(item for item in (func.args.vararg, func.args.kwarg) if item is not None)
    return (*func.args.posonlyargs, *func.args.args, *func.args.kwonlyargs, *extras)


def _seed_unannotated_arg(
    name: str,
    tables: _MappingTables,
    current_class: str | None,
    mappings: set[str],
    var_classes: dict[str, set[str]],
) -> None:
    class_fix_maps = tables.class_fixture_mappings.get(current_class, ()) if current_class is not None else ()
    class_fix_cls = tables.class_fixture_classes.get(current_class, {}) if current_class is not None else {}
    class_fix_attrs = tables.class_fixture_mapping_attrs.get(current_class, {}) if current_class is not None else {}
    if name in tables.fixture_mappings or name in class_fix_maps:
        mappings.add(name)
    injected = (*tables.fixture_classes.get(name, ()), *class_fix_cls.get(name, ()))
    if injected:
        var_classes.setdefault(name, set()).update(injected)
    mappings.update(
        f"{name}.{attr}" for attr in (*tables.fixture_mapping_attrs.get(name, ()), *class_fix_attrs.get(name, ()))
    )


def _seed_annotated_arg(
    name: str,
    annotation: ast.expr,
    tables: _MappingTables,
    mappings: set[str],
    var_classes: dict[str, set[str]],
) -> None:
    if _is_mapping_type(annotation, tables.mapping_types):
        mappings.add(name)
    else:
        mappings.discard(name)
    if annotated_classes := _class_names_from_annotation(annotation, tables.local_classes):
        var_classes[name] = set(annotated_classes)
    else:
        var_classes.pop(name, None)


def _seed_parametrized_mappings(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    tables: _MappingTables,
    mappings: set[str],
    var_classes: Mapping[str, frozenset[str] | set[str]],
) -> None:
    for decorator in func.decorator_list:
        _seed_parametrize_decorator(decorator, tables, mappings, var_classes)


def _seed_parametrize_decorator(
    decorator: ast.expr,
    tables: _MappingTables,
    mappings: set[str],
    var_classes: Mapping[str, frozenset[str] | set[str]],
) -> None:
    if (
        not isinstance(decorator, ast.Call)
        or unqualified_name(decorator.func) != "parametrize"
        or len(decorator.args) < _PARAMETRIZE_ARGS
    ):
        return
    param_names = _parametrize_argnames(decorator.args[0])
    values_node = decorator.args[1]
    if not param_names or not isinstance(values_node, ast.List | ast.Tuple):
        return
    for entry in values_node.elts:
        _seed_parametrize_entry(param_names, _unwrap_pytest_param(entry), tables, mappings, var_classes)


def _seed_parametrize_entry(
    param_names: tuple[str, ...],
    unwrapped: ast.expr,
    tables: _MappingTables,
    mappings: set[str],
    var_classes: Mapping[str, frozenset[str] | set[str]],
) -> None:
    if len(param_names) == 1:
        if _expr_is_mapping(unwrapped, tables, mappings, var_classes):
            mappings.add(param_names[0])
        return
    if isinstance(unwrapped, ast.Tuple | ast.List):
        for param_name, item in zip(param_names, unwrapped.elts, strict=False):
            if _expr_is_mapping(item, tables, mappings, var_classes):
                mappings.add(param_name)


def _parametrize_argnames(node: ast.expr) -> tuple[str, ...]:
    match node:
        case ast.Constant(value=str(text)):
            return tuple(stripped for part in text.split(",") if (stripped := part.strip()))
        case ast.List(elts=elts) | ast.Tuple(elts=elts):
            return tuple(elt.value for elt in elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str))
        case _:
            return ()


def _unwrap_pytest_param(node: ast.expr) -> ast.expr:
    if isinstance(node, ast.Call) and unqualified_name(node.func) == "param" and node.args:
        return node.args[0] if len(node.args) == 1 else ast.Tuple(elts=node.args, ctx=ast.Load())
    return node


def _collect_scope_bindings(
    nodes: Iterator[ast.AST],
    *,
    tables: _MappingTables,
    seed_mappings: frozenset[str],
    seed_var_classes: Mapping[str, frozenset[str]],
) -> _ScopeBindings:
    collected = [node for node in nodes if isinstance(node, ast.Assign | ast.NamedExpr | ast.AnnAssign)]
    mappings = set(seed_mappings)
    var_classes = {key: set(values) for key, values in seed_var_classes.items()}
    changed = True
    while changed:
        changed = False
        for node in collected:
            if _apply_scope_binding(node, tables, mappings, var_classes):
                changed = True
    return _ScopeBindings(
        mappings=frozenset(mappings),
        var_classes={key: frozenset(values) for key, values in var_classes.items()},
    )


def _apply_scope_binding(
    node: ast.Assign | ast.NamedExpr | ast.AnnAssign,
    tables: _MappingTables,
    mappings: set[str],
    var_classes: dict[str, set[str]],
) -> bool:
    match node:
        case ast.Assign():
            return _apply_assign_binding(node, tables, mappings, var_classes)
        case ast.NamedExpr():
            return _apply_named_expr_binding(node, tables, mappings, var_classes)
        case ast.AnnAssign():
            return _apply_ann_assign_binding(node, tables, mappings, var_classes)


def _apply_assign_binding(
    node: ast.Assign,
    tables: _MappingTables,
    mappings: set[str],
    var_classes: dict[str, set[str]],
) -> bool:
    changed = False
    is_map = _expr_is_mapping(node.value, tables, mappings, var_classes)
    classes = _expr_classes(node.value, tables, var_classes)
    for target in node.targets:
        key = ast.unparse(target)
        if is_map and key not in mappings:
            mappings.add(key)
            changed = True
        if classes and _merge_into_set(var_classes.setdefault(key, set()), classes):
            changed = True
    return changed


def _apply_named_expr_binding(
    node: ast.NamedExpr,
    tables: _MappingTables,
    mappings: set[str],
    var_classes: dict[str, set[str]],
) -> bool:
    changed = False
    if node.target.id not in mappings and _expr_is_mapping(node.value, tables, mappings, var_classes):
        mappings.add(node.target.id)
        changed = True
    classes = _expr_classes(node.value, tables, var_classes)
    if classes and _merge_into_set(var_classes.setdefault(node.target.id, set()), classes):
        changed = True
    return changed


def _apply_ann_assign_binding(
    node: ast.AnnAssign,
    tables: _MappingTables,
    mappings: set[str],
    var_classes: dict[str, set[str]],
) -> bool:
    changed = False
    key = ast.unparse(node.target)
    if key not in mappings and (
        _is_mapping_type(node.annotation, tables.mapping_types)
        or (node.value is not None and _expr_is_mapping(node.value, tables, mappings, var_classes))
    ):
        mappings.add(key)
        changed = True
    annotated_classes = _class_names_from_annotation(node.annotation, tables.local_classes)
    if annotated_classes and _merge_into_set(var_classes.setdefault(key, set()), annotated_classes):
        changed = True
    if node.value is not None:
        value_classes = _expr_classes(node.value, tables, var_classes)
        if value_classes and _merge_into_set(var_classes.setdefault(key, set()), value_classes):
            changed = True
    return changed


def _merge_into_set(dest: set[str], items: frozenset[str] | set[str]) -> bool:
    if items.issubset(dest):
        return False
    dest.update(items)
    return True


def _direct_return_values(node: ast.AST) -> Iterator[ast.expr]:
    for child in _direct_nodes(node):
        if isinstance(child, ast.Return) and child.value is not None:
            yield child.value


def _direct_fixture_values(node: ast.AST) -> Iterator[ast.expr]:
    for child in _direct_nodes(node):
        match child:
            case ast.Return(value=ast.expr() as value) | ast.Yield(value=ast.expr() as value):
                yield value
            case _:
                pass


def _direct_nodes(node: ast.AST) -> Iterator[ast.AST]:
    for child in children(node):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        yield child
        yield from _direct_nodes(child)


def _expr_is_mapping(
    value: ast.expr,
    tables: _MappingTables,
    mappings: frozenset[str] | set[str],
    var_classes: Mapping[str, frozenset[str] | set[str]],
) -> bool:
    match value:
        case ast.Dict() | ast.DictComp():
            return True
        case ast.Await(value=inner) | ast.NamedExpr(value=inner):
            return _expr_is_mapping(inner, tables, mappings, var_classes)
        case ast.Call(func=ast.Attribute(value=owner, attr="fromkeys")):
            return _is_mapping_type(owner, tables.mapping_types)
        case ast.Call(func=ast.Attribute(value=owner, attr="copy")):
            return _expr_is_mapping(owner, tables, mappings, var_classes)
        case ast.Call(func=ast.Name(id=name) as built):
            return _is_mapping_type(built, tables.mapping_types) or name in tables.mapping_funcs
        case ast.Call(func=ast.Attribute(value=receiver, attr=method) as built):
            if _is_mapping_type(built, tables.mapping_types):
                return True
            return any(
                method in tables.class_mapping_methods.get(cls_name, ())
                for cls_name in _expr_classes(receiver, tables, var_classes)
            )
        case ast.Call(func=built):
            return _is_mapping_type(built, tables.mapping_types)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _expr_is_mapping(left, tables, mappings, var_classes) or _expr_is_mapping(
                right, tables, mappings, var_classes
            )
        case ast.IfExp(body=body, orelse=orelse):
            return _expr_is_mapping(body, tables, mappings, var_classes) or _expr_is_mapping(
                orelse, tables, mappings, var_classes
            )
        case ast.Attribute(value=owner, attr=attr):
            if ast.unparse(value) in mappings:
                return True
            return any(
                attr in tables.class_mapping_attrs.get(cls_name, ())
                for cls_name in _expr_classes(owner, tables, var_classes)
            )
        case ast.Name(id=name):
            return name in mappings
        case ast.Subscript():
            return ast.unparse(value) in mappings
        case _:
            return False


def _expr_classes(
    value: ast.expr,
    tables: _MappingTables,
    var_classes: Mapping[str, frozenset[str] | set[str]],
) -> frozenset[str]:
    match value:
        case ast.Name(id=name):
            found = set(var_classes.get(name, ()))
            if name in tables.local_classes:
                found.add(name)
            return frozenset(found)
        case ast.Attribute(value=owner, attr=attr):
            found = set(var_classes.get(ast.unparse(value), ()))
            for cls_name in _expr_classes(owner, tables, var_classes):
                found.update(tables.class_attr_classes.get(cls_name, {}).get(attr, ()))
            return frozenset(found)
        case ast.Call(func=ast.Name(id=name)):
            if name in tables.local_classes:
                return frozenset({name})
            return frozenset(tables.func_return_classes.get(name, ()))
        case ast.Call(func=ast.Attribute(value=receiver, attr=method)):
            method_classes: set[str] = set()
            for cls_name in _expr_classes(receiver, tables, var_classes):
                method_classes.update(tables.class_method_return_classes.get(cls_name, {}).get(method, ()))
            return frozenset(method_classes)
        case ast.Await(value=inner) | ast.NamedExpr(value=inner):
            return _expr_classes(inner, tables, var_classes)
        case _:
            return frozenset()


def _class_names_from_annotation(annotation: ast.expr, local_classes: frozenset[str]) -> frozenset[str]:
    match annotation:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return frozenset({name}) if name in local_classes else frozenset()
        case ast.Constant(value=str(text)):
            parsed = _parse_annotation_string(text)
            return _class_names_from_annotation(parsed, local_classes) if parsed is not None else frozenset()
        case ast.Subscript(value=generic, slice=inner):
            generic_name = unqualified_name(generic)
            if generic_name in _UNWRAP_GENERICS:
                elements = inner.elts if isinstance(inner, ast.Tuple) else (inner,)
                found: set[str] = set()
                for element in elements:
                    found.update(_class_names_from_annotation(element, local_classes))
                return frozenset(found)
            if generic_name == "Annotated":
                first = inner.elts[0] if isinstance(inner, ast.Tuple) and inner.elts else inner
                return _class_names_from_annotation(first, local_classes)
            return _class_names_from_annotation(generic, local_classes)
        case ast.BinOp(left=left, right=right):
            return _class_names_from_annotation(left, local_classes) | _class_names_from_annotation(
                right, local_classes
            )
        case _:
            return frozenset()


def _is_mapping_type(annotation: ast.expr, mapping_types: frozenset[str] | set[str]) -> bool:
    match annotation:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in mapping_types
        case ast.Constant(value=str(text)):
            parsed = _parse_annotation_string(text)
            return _is_mapping_type(parsed, mapping_types) if parsed is not None else False
        case ast.Subscript(value=generic, slice=inner):
            generic_name = unqualified_name(generic)
            if generic_name in _UNWRAP_GENERICS:
                elements = inner.elts if isinstance(inner, ast.Tuple) else (inner,)
                return any(_is_mapping_type(element, mapping_types) for element in elements)
            if generic_name == "Annotated":
                first = inner.elts[0] if isinstance(inner, ast.Tuple) and inner.elts else inner
                return _is_mapping_type(first, mapping_types)
            return _is_mapping_type(generic, mapping_types)
        case ast.BinOp(left=left, right=right):
            return _is_mapping_type(left, mapping_types) or _is_mapping_type(right, mapping_types)
        case _:
            return False


def _parse_annotation_string(text: str) -> ast.expr | None:
    try:
        parsed = ast.parse(text, mode="eval").body
    except SyntaxError:
        return None
    return None if isinstance(parsed, ast.Constant) else parsed
