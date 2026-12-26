import ast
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
from sarj_python_lint.rules._awaited_failures import awaited_blocks, is_inside
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._one_line import on_one_line


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from pydantic import NonNegativeInt

    from sarj_python_lint._file_context import PythonFileContext


_MINIMUM_READS: Final = 2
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
    }
)


class _Length(NamedTuple):
    counted: ast.expr
    size: NonNegativeInt


class _Unpacking(NamedTuple):
    check: ast.Assert
    assignment: ast.Assign
    replacement: str


@final
class NoLengthAssertBeforeUnpacking(Rule):
    id = "no-length-assert-before-unpacking"
    code = "SARJ815"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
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
                "Reports `assert len(x) == n` with a literal `n` when the next statement unpacks `x` into `n` "
                "plain targets, or when `n` is 1 and the next statement is `name = x[0]`. `x` must be a name, an "
                "attribute or a literal subscript, so evaluating it once instead of twice changes nothing."
            ),
            (
                "Also reports a local assignment `x = ...` followed by `assert len(x) == 1` and two or more "
                "consecutive `assert` statements reading `x[0]` in a `test_` function when `x` is only used there and "
                "is not a recognised mapping. Its edit is a suggestion (`[only_match] = ...`) so you can choose a name."
            ),
            (
                "Skips length assertions with messages, files naming `AssertionError`, and assertions inside "
                "`try` and `with pytest.raises(...)` or `suppress(...)`: a wrong size raises `ValueError` after the "
                "change. Only `test_*.py` modules are read, because a shared helper can be tested with "
                "`pytest.raises(AssertionError)` in another module."
            ),
            (
                "The type of `x` is not resolved. A mapping whose key is `0` would be unpacked into its key, and a "
                "class with `__getitem__` whose `__iter__` gives other values would change meaning. An `x` that the "
                "module builds as a dictionary, `Counter` or `defaultdict`, or annotates as a mapping, in the usual forms, is skipped."
            ),
            (
                "A type checker that narrows a union of tuples by the length assertion loses that narrowing. A "
                "`pytest.raises(...)` that is kept in a variable and entered later is not recognised."
            ),
            (
                "The safe autofix is withheld when a comment is on or between the two statements, and where code outside "
                "the module may wait for the `AssertionError`: in a function that is passed on (also through a lambda "
                "or another such function), is a `__call__` or has a decorator other than pytest's, also on its class, and in "
                "`for attempt in eventually(): with attempt:`. Keep the assertion there if the caller retries on "
                "`AssertionError`. A method of an object that is handed over is not seen."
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
            or "AssertionError" in context.symbol_source
            or not context.path.stem.startswith("test_")
        ):
            return []
        mappings = _mapping_names(context.tree)
        found = list(_unpackings(context.tree, context.source, mappings))
        repeated = list(_repeated_reads(context, mappings))
        if not found and not repeated:
            return []
        comments = comment_line_numbers(context.source)
        awaited = awaited_blocks(context)
        diagnostics = [
            Diagnostic(
                path=context.path,
                line=check.lineno,
                col=check.col_offset + 1,
                code=self.code,
                message=f"unpacking already checks the length; write `{replacement}` without the assertion",
                severity=Severity.WARNING,
                fixes=(
                    ()
                    if assignment.end_lineno is None
                    or assignment.end_col_offset is None
                    or not comments.isdisjoint(range(check.lineno, assignment.end_lineno + 1))
                    or is_inside(check, awaited, context)
                    else _build_fix(check, assignment, replacement, context.source)
                ),
            )
            for check, assignment, replacement in found
        ]
        diagnostics.extend(
            Diagnostic(
                path=context.path,
                line=match.check.lineno,
                col=match.check.col_offset + 1,
                code=self.code,
                message=f"unpack the one match instead of repeatedly reading `{match.target.id}[0]`",
                severity=Severity.WARNING,
                fixes=_suggest_unpacking(match, context, comments),
            )
            for match in repeated
        )
        return diagnostics


class _RepeatedRead(NamedTuple):
    target: ast.Name
    check: ast.Assert
    reads: tuple[ast.Subscript, ...]
    end_line: int


class _IndexedAssertions(NamedTuple):
    reads: tuple[ast.Subscript, ...]
    end_line: int


def _repeated_reads(context: PythonFileContext, mappings: frozenset[str]) -> Iterator[_RepeatedRead]:
    if context.tree is None or not context.imports.builtin_is_unshadowed("len") or _imports_name(context, "len"):
        return
    for function in _test_functions(context.tree):
        excluded = _excluded_names(function)
        for block in _function_blocks(function):
            for index, (assignment, check) in enumerate(pairwise(block)):
                if (
                    found := _match_repeated_read(
                        assignment,
                        check,
                        block[index + 2 :],
                        function=function,
                        excluded=excluded,
                        mappings=mappings,
                    )
                ) is not None:
                    yield found


def _imports_name(context: PythonFileContext, name: str) -> bool:
    return any(
        (alias.asname or alias.name.partition(".")[0]) == name
        for node in context.nodes(ast.Import, ast.ImportFrom)
        for alias in node.names
    )


def _test_functions(tree: ast.Module) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    for statement in tree.body:
        match statement:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if name.startswith("test_"):
                yield statement
            case ast.ClassDef(body=class_body):
                for member in class_body:
                    if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name.startswith("test_"):
                        yield member
            case _:
                pass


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


def _match_repeated_read(
    assignment: ast.stmt,
    check: ast.stmt,
    following: Sequence[ast.stmt],
    *,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    excluded: frozenset[str],
    mappings: frozenset[str],
) -> _RepeatedRead | None:
    match assignment:
        case ast.Assign(targets=[ast.Name() as target]):
            pass
        case _:
            return None
    if (
        not isinstance(check, ast.Assert)
        or target.id in excluded
        or _is_mapping(target, mappings)
        or (counted := _single_item_name(check, target.id)) is None
        or (indexed := _indexed_assertions(following, target.id)) is None
    ):
        return None
    uses = {node for node in walk_ast(function) if isinstance(node, ast.Name) and node.id == target.id}
    if uses != {target, counted} | {read.value for read in indexed.reads}:
        return None
    return _RepeatedRead(target, check, indexed.reads, indexed.end_line)


def _single_item_name(check: ast.Assert, name: str) -> ast.Name | None:
    if (
        (length := _asserted_length(check)) is not None
        and length.size == 1
        and isinstance(length.counted, ast.Name)
        and length.counted.id == name
    ):
        return length.counted
    return None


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


def _indexed_assertions(body: Sequence[ast.stmt], name: str) -> _IndexedAssertions | None:
    reads: list[ast.Subscript] = []
    count = 0
    end_line = 0
    for statement in body:
        if not isinstance(statement, ast.Assert):
            break
        test_reads = _index_zero_reads(statement.test, name)
        if not test_reads:
            break
        reads.extend(test_reads)
        if statement.msg is not None:
            reads.extend(_index_zero_reads(statement.msg, name))
        count += 1
        end_line = statement.end_lineno or statement.lineno
    if count < _MINIMUM_READS:
        return None
    reads.sort(key=lambda node: (node.lineno, node.col_offset))
    return _IndexedAssertions(tuple(reads), end_line)


def _index_zero_reads(node: ast.AST, name: str) -> list[ast.Subscript]:
    reads: list[ast.Subscript] = []
    for child in walk_ast(node):
        if _exposes_expression_text(child):
            return []
        if isinstance(child, ast.Subscript) and _is_index_zero_read(child, name):
            reads.append(child)
    return reads


def _exposes_expression_text(node: ast.AST) -> bool:
    if isinstance(node, ast.TemplateStr):
        return True
    return isinstance(node, ast.JoinedStr) and any(
        isinstance(part, ast.Constant) and isinstance(part.value, str) and part.value.rstrip().endswith("=")
        for part in node.values
    )


def _is_index_zero_read(node: ast.Subscript, name: str) -> bool:
    match node:
        case ast.Subscript(value=ast.Name(id=owner), slice=ast.Constant(value=int(index)), ctx=ast.Load()):
            return owner == name and index == 0 and not isinstance(index, bool)
        case _:
            return False


def _suggest_unpacking(match: _RepeatedRead, context: PythonFileContext, comments: frozenset[int]) -> tuple[Fix, ...]:
    target, check, reads, end_line = match
    if (
        "only_match" in context.symbol_source
        or check.end_lineno != check.lineno
        or check.end_col_offset is None
        or not comments.isdisjoint(range(target.lineno, end_line + 1))
        or any(_would_join_tokens(read, context.source_lines) for read in reads)
    ):
        return ()
    line_bytes = context.source_lines[check.lineno - 1].encode("utf-8")
    if line_bytes[: check.col_offset].strip() or line_bytes[check.end_col_offset :].strip():
        return ()
    edits = [TextEdit(check.lineno, 1, check.lineno + 1, 1, "")]
    for node in (target, *reads):
        if node.end_lineno is None or node.end_col_offset is None:
            return ()
        replacement = "[only_match]" if node is target else "only_match"
        edits.append(TextEdit(node.lineno, node.col_offset + 1, node.end_lineno, node.end_col_offset + 1, replacement))
    return (Fix("Name the single match", AutofixPolicy.SUGGESTION, python_source_hash(context.source), tuple(edits)),)


def _would_join_tokens(node: ast.Subscript, lines: Sequence[str]) -> bool:
    if node.end_lineno is None or node.end_col_offset is None:
        return True
    before = lines[node.lineno - 1].encode("utf-8")[: node.col_offset]
    after = lines[node.end_lineno - 1].encode("utf-8")[node.end_col_offset :]
    return before[-1:].isalnum() or after[:1].isalnum()


def _unpackings(tree: ast.Module, source: str, mappings: frozenset[str]) -> Iterator[_Unpacking]:
    for block in _blocks(tree):
        for check, assignment in pairwise(block):
            if (
                not isinstance(check, ast.Assert)
                or not isinstance(assignment, ast.Assign)
                or (length := _asserted_length(check)) is None
                or _is_mapping(length.counted, mappings)
            ):
                continue
            targets = _unpacked_targets(assignment, length, source)
            if targets is not None:
                yield _Unpacking(check, assignment, f"{targets} = {on_one_line(length.counted, source)}")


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


def _is_mapping(counted: ast.expr, mappings: frozenset[str]) -> bool:
    return ast.unparse(counted) in mappings


def _blocks(node: ast.AST) -> Iterator[list[ast.stmt]]:
    match node:
        case ast.Try() | ast.TryStar():
            return
        case ast.With(items=items) | ast.AsyncWith(items=items) if any(
            _expects_failure(item.context_expr) for item in items
        ):
            return
        case ast.Module(body=body) | ast.ClassDef(body=body):
            blocks = []
        case (
            ast.FunctionDef(body=body)
            | ast.AsyncFunctionDef(body=body)
            | ast.With(body=body)
            | ast.AsyncWith(body=body)
            | ast.match_case(body=body)
        ):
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
            yield from _blocks(child)


def _expects_failure(manager: ast.expr) -> bool:
    match manager:
        case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)):
            return name in {"raises", "RaisesGroup", "suppress", "assertRaises", "assertRaisesRegex"}
        case _:
            return False


def _is_plain(expression: ast.expr) -> bool:
    match expression:
        case ast.Name():
            return True
        case ast.Attribute(value=value) | ast.Subscript(value=value, slice=ast.Constant()):
            return _is_plain(value)
        case _:
            return False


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


def _mapping_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case ast.Assign(targets=targets, value=value) if _builds_mapping(value):
                names.update(map(ast.unparse, targets))
            case ast.NamedExpr(target=target, value=value) if _builds_mapping(value):
                names.add(target.id)
            case ast.AnnAssign(target=target, annotation=annotation) if _is_mapping_type(annotation):
                names.add(ast.unparse(target))
            case ast.arg(arg=name, annotation=ast.expr() as annotation) if _is_mapping_type(annotation):
                names.add(name)
            case _:
                pass
    return frozenset(names)


def _builds_mapping(value: ast.expr) -> bool:
    match value:
        case ast.Dict() | ast.DictComp():
            return True
        case ast.Call(func=ast.Attribute(value=owner, attr="fromkeys")):
            return _is_mapping_type(owner)
        case ast.Call(func=built):
            return _is_mapping_type(built)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _builds_mapping(left) or _builds_mapping(right)
        case ast.NamedExpr(value=named):
            return _builds_mapping(named)
        case _:
            return False


def _is_mapping_type(annotation: ast.expr) -> bool:
    match annotation:
        case ast.Name(id=name) | ast.Attribute(attr=name) | ast.Constant(value=str(name)):
            return name.partition("[")[0].rpartition(".")[2] in _MAPPING_TYPES
        case ast.Subscript(value=generic):
            return _is_mapping_type(generic)
        case ast.BinOp(left=left, right=right):
            return _is_mapping_type(left) or _is_mapping_type(right)
        case _:
            return False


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
