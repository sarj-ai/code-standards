import ast
from collections import Counter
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
from sarj_python_lint.rules._ast_names import is_none
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._suite_flow import following_statements


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_ITERABLES: Final = frozenset({"collections.abc.Iterable", "typing.Iterable"})
_READING_BUILTINS: Final = frozenset(
    {
        "all",
        "any",
        "dict",
        "enumerate",
        "filter",
        "frozenset",
        "list",
        "map",
        "set",
        "sorted",
        "sum",
        "tuple",
        "zip",
    }
)
_COMPARING_BUILTINS: Final = frozenset({"max", "min"})
_INSPECTING_BUILTINS: Final = frozenset({"hasattr", "isinstance", "len", "type"})
_FIRST_ARGUMENT_METHODS: Final = frozenset({"from_iterable", "fromkeys"})
_READING_METHODS: Final = frozenset(
    {
        "difference",
        "difference_update",
        "extend",
        "intersection",
        "intersection_update",
        "isdisjoint",
        "issubset",
        "issuperset",
        "symmetric_difference",
        "writelines",
    }
)
_READING_IMPORTS: Final = frozenset(
    {
        "collections.Counter",
        "collections.OrderedDict",
        "collections.deque",
        "itertools.accumulate",
        "itertools.batched",
        "itertools.chain",
        "itertools.combinations",
        "itertools.compress",
        "itertools.dropwhile",
        "itertools.filterfalse",
        "itertools.groupby",
        "itertools.islice",
        "itertools.pairwise",
        "itertools.permutations",
        "itertools.product",
        "itertools.starmap",
        "itertools.takewhile",
        "itertools.tee",
        "itertools.zip_longest",
    }
)
_EXITS: Final = (ast.Return, ast.Raise, ast.Break, ast.Continue)
_MESSAGE: Final = (
    "`{name}` is an Iterable, so a caller may pass a generator, and that is already empty at this second read. "
    "Annotate `{name}` as Collection or Sequence, or copy it once with `tuple({name})`."
)

_TWICE: Final = """\
from collections.abc import Iterable


def unknown_ids(ids: Iterable[str], known: set[str]) -> list[str]:
    if any(not id_ for id_ in ids):
        raise ValueError("an id is empty")
    return [id_ for id_ in ids if id_ not in known]
"""


@final
class NoReusedIterableParameter(Rule):
    id = "no-reused-iterable-parameter"
    code = "SARJ899"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not read an Iterable parameter twice.",
        rationale=(
            "`Iterable` also accepts a generator, which can be read only once. The second read finds nothing, without an "
            "error: a check passes on an empty list, rows are not written, or a filter lets everything through. The type "
            "checker accepts both the function and the caller."
        ),
        remediation=(
            "Annotate the parameter as `Collection`, or as `Sequence` when order matters: the type checker then rejects a "
            "generator. Where a base class fixes the type, or callers should be free to pass a generator, assign "
            "`tuple(...)` of the parameter to a name once and read that."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks parameters annotated as `Iterable`, or `Iterable | None`, from typing or collections.abc. Iterator, Generator and AsyncIterable are skipped: reading on where the last loop stopped is often intended.",
            "A read is a loop, a comprehension, `*` unpacking, `in`, `str.join` on a literal, a builtin, itertools or collections call that reads its argument, a method such as `extend` or `isdisjoint`, or a call of a function in the same file that reads its own Iterable parameter. Passing the parameter to any other function is not counted.",
            "A single read counts twice when it stands in the body of a loop or comprehension that goes on afterwards, unless a nested `if`, `match`, `except` or function decides whether it runs; `and`, `or` and the `if` of a comprehension make no difference. Two reads in different branches, a read whose branch then always leaves the function or loop, and two reads that each depend on their own condition are not reported.",
            "Parameters that the function assigns again or inspects with `isinstance`, `type`, `hasattr`, `len` or `match` are skipped. Tests and generated files are excluded.",
        ),
        examples={
            "iterable-read-twice": RuleExample(
                title="A generator is empty after the first check, so no id is reported",
                outcome=ExampleOutcome.MATCH,
                files={"app/ids.py": _TWICE},
                focus_path="app/ids.py",
                expected_count=1,
                public=True,
            ),
            "collection-read-twice": RuleExample(
                title="The type checker rejects a generator for a Collection",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/ids.py": _TWICE.replace("Iterable", "Collection")},
                focus_path="app/ids.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "Iterable" not in context.symbol_source or context.generated or is_test_path(context.path):
            return []
        reads = _Reads(context)
        return [
            Diagnostic(
                path=context.path,
                line=second.lineno,
                col=second.col_offset + 1,
                code=self.code,
                message=_MESSAGE.format(name=second.id),
                severity=Severity.WARNING,
            )
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            for parameter in _parameters(function)
            if reads.is_iterable(parameter)
            and (second := reads.second(function, parameter)) is not None
            and not context.suppressions.is_suppressed(second.lineno, self.code)
        ]


class _Nesting(NamedTuple):
    parent: ast.AST
    child: ast.AST


@final
class _Reads:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        inventory = context.binding_inventory
        bound = Counter(name for names in inventory.bindings.values() for name, places in names.items() for _ in places)
        self._functions: Mapping[str, _Function] = {
            function.name: function
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if isinstance(context.parents.get(function), ast.Module)
            and bound[function.name] == 1
            and not inventory.wildcard
        }
        self._known: dict[ast.arg, Sequence[ast.Name]] = {}

    def is_iterable(self, parameter: ast.arg) -> bool:
        match parameter.annotation:
            case ast.BinOp(op=ast.BitOr(), left=annotation, right=empty) if is_none(empty):
                return self._names_iterable(annotation)
            case ast.BinOp(op=ast.BitOr(), left=empty, right=annotation) if is_none(empty):
                return self._names_iterable(annotation)
            case ast.expr() as annotation:
                return self._names_iterable(annotation)
            case None:
                return False

    def second(self, function: _Function, parameter: ast.arg) -> ast.Name | None:
        reads = self._of(function, parameter)
        ways = [tuple(self._steps(read, function)) for read in reads]
        return next(
            (
                read
                for position, (read, way) in enumerate(zip(reads, ways, strict=True))
                if _is_repeated(way) or any(_runs_after(first, way) for first in ways[:position])
            ),
            None,
        )

    def _names_iterable(self, annotation: ast.expr) -> bool:
        named = annotation.value if isinstance(annotation, ast.Subscript) else annotation
        return self._context.annotation_imports.resolved_qualified_name(named) in _ITERABLES

    def _of(self, function: _Function, parameter: ast.arg) -> Sequence[ast.Name]:
        name = parameter.arg
        if parameter not in self._known:
            self._known[parameter] = ()
            mentions = [
                node
                for statement in function.body
                for node in walk_ast(statement)
                if isinstance(node, ast.Name) and node.id == name
            ]
            if not self._is_narrowed(function, name, mentions):
                self._known[parameter] = sorted(
                    (mention for mention in mentions if self._is_read(mention)),
                    key=lambda read: (read.lineno, read.col_offset),
                )
        return self._known[parameter]

    def _is_narrowed(self, function: _Function, name: str, mentions: Sequence[ast.Name]) -> bool:
        declared = [node for node in walk_ast(function) if isinstance(node, ast.arg) and node.arg == name]
        return len(declared) > 1 or any(
            not isinstance(mention.ctx, ast.Load) or self._is_inspected(mention) for mention in mentions
        )

    def _is_inspected(self, mention: ast.Name) -> bool:
        match self._context.parents.get(mention):
            case ast.Call(func=ast.Name(id=name)):
                return name in _INSPECTING_BUILTINS
            case ast.Match():
                return True
            case _:
                return False

    def _is_read(self, mention: ast.Name) -> bool:
        parent = self._context.parents.get(mention)
        match parent:
            case ast.For(iter=source) | ast.comprehension(iter=source, is_async=0):
                return source is mention
            case ast.Starred() | ast.YieldFrom() | ast.Assign(targets=[ast.Tuple() | ast.List()]):
                return True
            case ast.Compare(ops=[ast.In() | ast.NotIn()], comparators=[container]):
                return container is mention
            case ast.Call(args=arguments) if mention in arguments:
                return self._call_reads(parent, mention)
            case ast.keyword(arg=str() as keyword):
                call = self._context.parents.get(parent)
                return isinstance(call, ast.Call) and self._function_reads(call, keyword)
            case _:
                return False

    def _call_reads(self, call: ast.Call, argument: ast.Name) -> bool:
        match call.func:
            case ast.Name(id=name) if name in _READING_BUILTINS and self._context.imports.builtin_is_unshadowed(name):
                return True
            case ast.Name(id=name) if name in _COMPARING_BUILTINS and self._context.imports.builtin_is_unshadowed(name):
                return len(call.args) == 1
            case ast.Attribute(attr=method) if method in _READING_METHODS:
                return True
            case ast.Attribute(attr=method) if method in _FIRST_ARGUMENT_METHODS:
                return argument is call.args[0]
            case ast.Attribute(value=ast.Constant(value=str()), attr="join"):
                return True
            case function if self._context.imports.resolved_qualified_name(function) in _READING_IMPORTS:
                return True
            case _:
                return self._function_reads(call, call.args.index(argument))

    def _function_reads(self, call: ast.Call, slot: int | str) -> bool:
        called = self._functions.get(call.func.id) if isinstance(call.func, ast.Name) else None
        if called is None or any(isinstance(argument, ast.Starred) for argument in call.args):
            return False
        positional = [*called.args.posonlyargs, *called.args.args]
        match slot:
            case int():
                taken = positional[slot] if slot < len(positional) else None
            case str():
                taken = next((parameter for parameter in _parameters(called) if parameter.arg == slot), None)
        return taken is not None and self.is_iterable(taken) and bool(self._of(called, taken))

    def _steps(self, read: ast.Name, function: _Function) -> Iterator[_Nesting]:
        child: ast.AST = read
        while child is not function and (parent := self._context.parents.get(child)) is not None:
            yield _Nesting(parent, child)
            child = parent


def _parameters(function: _Function) -> Sequence[ast.arg]:
    return [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]


def _is_repeated(way: Sequence[_Nesting]) -> bool:
    for step in way:
        if _leaves(step, (ast.Return, ast.Raise, ast.Break)):
            return False
        if _repeats(step):
            return True
        if _is_conditional(step) and not isinstance(step.parent, ast.BoolOp):
            return False
    return False


def _runs_after(first: Sequence[_Nesting], later: Sequence[_Nesting]) -> bool:
    shared = {step.parent: position for position, step in enumerate(later)}
    meeting = next((position for position, step in enumerate(first) if step.parent in shared), None)
    if meeting is None:
        return False
    inner_first, inner_later = first[:meeting], later[: shared[first[meeting].parent]]
    if isinstance(first[meeting].child, _EXITS) or any(_leaves(step, _EXITS) for step in inner_first):
        return False
    meets_in_operands = isinstance(first[meeting].parent, ast.BoolOp)
    return _both_run(first[meeting], later[len(inner_later)].child) and not (
        any(map(_is_conditional, inner_first)) and (meets_in_operands or any(map(_is_conditional, inner_later)))
    )


def _both_run(first: _Nesting, later: ast.AST) -> bool:
    match first:
        case (ast.If() | ast.IfExp() as branch, child):
            return branch.test in {child, later} or (_in_body(branch, child) is _in_body(branch, later))
        case (ast.Try() | ast.TryStar() as attempt, child):
            return later in attempt.finalbody or not (child in attempt.handlers or later in attempt.handlers)
        case (ast.Match() as choice, child):
            return child is choice.subject
        case (ast.comprehension() | ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp(), _):
            return False
        case _:
            return True


def _in_body(branch: ast.If | ast.IfExp, child: ast.AST) -> bool:
    return child in branch.body if isinstance(branch, ast.If) else child is branch.body


def _repeats(step: _Nesting) -> bool:
    match step:
        case (ast.While(test=test, body=body), child):
            return child is test or child in body
        case (ast.For(body=body) | ast.AsyncFor(body=body), child):
            return child in body
        case (ast.comprehension(iter=source), child):
            return child is not source
        case (
            ast.ListComp(generators=[outer, *_])
            | ast.SetComp(generators=[outer, *_])
            | ast.DictComp(generators=[outer, *_])
            | ast.GeneratorExp(generators=[outer, *_]),
            child,
        ):
            return child is not outer
        case _:
            return False


def _is_conditional(step: _Nesting) -> bool:
    if _repeats(step):
        return True
    match step:
        case (ast.If(test=test) | ast.IfExp(test=test), child):
            return child is not test
        case (ast.BoolOp(values=[first, *_]), child):
            return child is not first
        case (ast.match_case() | ast.ExceptHandler() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda(), _):
            return True
        case _:
            return False


def _leaves(step: _Nesting, exits: tuple[type[ast.stmt], ...]) -> bool:
    if not isinstance(step.child, ast.stmt):
        return False
    following = following_statements(step.child, step.parent)
    if isinstance(step.parent, ast.Try | ast.TryStar) and step.child in step.parent.body:
        following = (*following, *step.parent.orelse)
    return isinstance(step.child, exits) or _always_leaves(following, exits)


def _always_leaves(block: Sequence[ast.stmt], exits: tuple[type[ast.stmt], ...]) -> bool:
    return any(isinstance(statement, exits) or _branches_leave(statement, exits) for statement in block)


def _branches_leave(statement: ast.stmt, exits: tuple[type[ast.stmt], ...]) -> bool:
    match statement:
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id="sys"), attr="exit"))):
            return True
        case ast.If(body=body, orelse=orelse):
            return _always_leaves(body, exits) and _always_leaves(orelse, exits)
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return _always_leaves(body, exits)
        case ast.Try() | ast.TryStar():
            return _always_leaves(statement.finalbody, exits) or (
                _always_leaves([*statement.body, *statement.orelse], exits)
                and all(_always_leaves(handler.body, exits) for handler in statement.handlers)
            )
        case ast.Match(cases=cases):
            return all(_always_leaves(case.body, exits) for case in cases)
        case _:
            return False
