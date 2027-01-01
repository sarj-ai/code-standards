import ast
from collections import defaultdict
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
from sarj_python_lint.rules._ast_names import enclosing_scope, unqualified_name
from sarj_python_lint.rules._declared_types import DeclaredTypes
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_LOOPS: Final = (ast.For, ast.AsyncFor, ast.While)
_MAX_STEPS: Final = 6
_PARSERS: Final = frozenset({"json.loads", "orjson.loads", "pydantic_core.from_json"})
_RESPONSES: Final = frozenset({"httpx.Response", "httpx2.Response"})
_TRIMS: Final = frozenset({"lstrip", "removeprefix", "removesuffix", "rstrip", "strip"})
_UTF8: Final = frozenset({"utf-8", "utf-8-sig", "utf8"})
_SPLITLINES: Final = (
    "`splitlines()` also cuts at U+2028, U+2029 and U+0085, which JSON allows inside a string, so one such character "
    'breaks the record. Loop over the open text file, or use `split("\\n")` for text in memory. Skip blank lines with '
    "`if line.strip()`, and expect a `\\r` at the end if the text has `\\r\\n`."
)
_ITER_LINES: Final = (
    "httpx also cuts these lines at U+2028, U+2029 and U+0085, which JSON allows inside a string, so one such character "
    'breaks the record. Read `iter_bytes()` or `aiter_bytes()`, cut at `b"\\n"`, keep the unfinished last part for the '
    "next chunk, and parse what is left when the stream ends. Expect a `\\r` at the end if the server sends `\\r\\n`."
)
_PATH: Final = "app/corpus.py"
_HEADER: Final = """\
import json
from pathlib import Path


def read_rows(path: Path) -> list[object]:
"""


@final
class NoSplitlinesForJsonLines(Rule):
    id = "no-splitlines-for-json-lines"
    code = "SARJ884"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not cut JSON lines with `str.splitlines()` or httpx's `iter_lines()`.",
        rationale=(
            "`str.splitlines()` also cuts at U+2028, U+2029 and U+0085. JSON allows these characters inside a string, "
            "and `json.dumps(..., ensure_ascii=False)` and Pydantic's `model_dump_json()` write them as they are. One "
            "of them in a text, often pasted from a web page, cuts its record in two: the parser fails, or the record "
            "is lost. httpx's `iter_lines()` and `aiter_lines()` cut in the same places."
        ),
        remediation=(
            'Loop over the open file: `with path.open(encoding="utf-8") as lines:`. For text in memory, use '
            '`text.split("\\n")`. Skip blank lines with `if line.strip()`: a blank line is `\\n` in a file and can be '
            "`\\r` after `split`. The `\\r` of `\\r\\n` stays on each line, which JSON parsers accept but a comparison "
            'such as `line == "[DONE]"` does not. For an httpx stream, read `iter_bytes()` or `aiter_bytes()`, cut at '
            '`b"\\n"`, keep the unfinished last part for the next chunk, and parse what is left when the stream ends.'
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a line that a loop, a comprehension, `map` or an index such as `[-1]` takes from the cut text "
                "and gives to `json.loads`, `orjson.loads`, `pydantic_core.from_json`, `.model_validate_json` or "
                "`.validate_json`, also through a new name, a trim, a slice or one helper in the same file."
            ),
            (
                "`splitlines()` counts only on `read_text()` or `decode()` with UTF-8, a parameter declared `str`, or a "
                "call of a function declared `-> str`. Bytes and unknown values are silent."
            ),
            (
                '`iter_lines()` and `aiter_lines()` count only on `with client.stream("GET", url)`, with the method '
                "written as a string, or on a parameter declared `httpx.Response`."
            ),
            "A name assigned twice is not followed, unless the second assignment only trims it.",
            "`enumerate`, `filter`, `partition()` and generator functions are not followed.",
            "A name assigned with `:=` is not followed.",
            "A line passed as a keyword argument is not followed.",
            "A response from `client.send(request, stream=True)` is not recognized.",
            "`file.read().splitlines()` is not recognized as text.",
            (
                "Text is also reported when other code already removes, escapes or refuses the three characters, as "
                "`json.dumps` does by default. Only `isascii()` in the same function silences it."
            ),
            "Tests, test support code and generated files are excluded.",
        ),
        examples={
            "splitlines": RuleExample(
                title="A U+2028 inside a text cuts its record in two",
                outcome=ExampleOutcome.MATCH,
                files={
                    _PATH: _HEADER
                    + '    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]\n'
                },
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "open-file": RuleExample(
                title="An open file ends a line only at a line break",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    _PATH: _HEADER
                    + '    with path.open(encoding="utf-8") as lines:\n        return [json.loads(line) for line in lines]\n'
                },
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not ("splitlines" in context.source or "iter_lines" in context.source)
            or context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        return [
            Diagnostic(
                context.path,
                cut.lineno,
                cut.col_offset + 1,
                self.code,
                _SPLITLINES if unqualified_name(cut) == "splitlines" else _ITER_LINES,
                severity=Severity.WARNING,
            )
            for cut in dict.fromkeys(filter(None, _JsonLines(context).cuts()))
        ]


@final
class _JsonLines:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._parents = context.parents
        self._types = DeclaredTypes(context)
        self._bound: dict[ast.AST, Mapping[ast.AST | None, Sequence[ast.AST]]] = {}
        self._calls: dict[str, list[ast.Call]] = defaultdict(list)
        for call in context.nodes(ast.Call):
            self._calls[unqualified_name(call.func)].append(call)

    def cuts(self) -> Iterator[ast.expr | None]:
        for call in self._calls["map"]:
            match call.args:
                case [parser, lines] if self._parses_json(parser):
                    yield self._cut_of(lines)
                case _:
                    pass
        for call in self._context.nodes(ast.Call):
            if call.args and self._parses_json(call.func):
                payload = self._traced(call.args[0])
                parameter = self._binding(payload)
                yield from map(self._cut, self._passed(parameter) if isinstance(parameter, ast.arg) else [payload])

    def _parses_json(self, function: ast.expr) -> bool:
        match function:
            case ast.Attribute(attr="model_validate_json" | "validate_json"):
                return True
            case _:
                return self._types.origin(function, self._context) in _PARSERS

    def _passed(self, parameter: ast.arg) -> Iterator[ast.expr]:
        function = self._parents[self._parents[parameter]]
        if not isinstance(function, _FUNCTIONS) or function.decorator_list or parameter not in function.args.args:
            return
        place = function.args.args.index(parameter)
        for call in self._calls[function.name]:
            match call.func:
                case ast.Name() as callee if self._binding(callee) is function:
                    given = call.args[place:]
                case ast.Attribute(value=ast.Name(id="self")) if place and (
                    enclosing_scope(self._parents, call, (ast.ClassDef,)) is self._parents[function]
                ):
                    given = call.args[place - 1 :]
                case _:
                    continue
            if given and not any(isinstance(item, ast.Starred) for item in call.args):
                yield given[0]

    def _cut(self, line: ast.expr) -> ast.expr | None:
        node = self._traced(line)
        binding = self._binding(node)
        match node if binding is None else self._parents[binding]:
            case ast.For(iter=lines) | ast.AsyncFor(iter=lines) | ast.comprehension(iter=lines):
                return self._cut_of(lines)
            case ast.Subscript(value=lines):
                return self._cut_of(lines)
            case _:
                return None

    def _cut_of(self, lines: ast.expr) -> ast.expr | None:
        match self._traced(lines):
            case ast.Call(func=ast.Name(id="reversed"), args=[inner]):
                lines = self._traced(inner)
            case traced:
                lines = traced
        match lines:
            case ast.Call(func=ast.Attribute(value=text, attr="splitlines") as cut) if self._is_text(text):
                return cut
            case ast.Call(func=ast.Attribute(value=response, attr="iter_lines" | "aiter_lines") as cut) if (
                self._is_httpx(response)
            ):
                return cut
            case _:
                return None

    def _is_text(self, text: ast.expr) -> bool:
        function = enclosing_scope(self._parents, text, _FUNCTIONS)
        if any(enclosing_scope(self._parents, call, _FUNCTIONS) is function for call in self._calls["isascii"]):
            return False
        match node := self._traced(text):
            case ast.Call(func=ast.Attribute(attr="read_text" | "decode")):
                encodings = [*node.args[:1], *(item.value for item in node.keywords if item.arg == "encoding")]
                return all(isinstance(item, ast.Constant) and str(item.value).lower() in _UTF8 for item in encodings)
            case ast.Call(func=ast.Name() | ast.Attribute(value=ast.Name(id="self"))):
                pass
            case _ if isinstance(self._binding(node), ast.arg):
                pass
            case _:
                return False
        known = self._types.of(node)
        return known is not None and known.without_none.head == "str"

    def _is_httpx(self, response: ast.expr) -> bool:
        binding = self._binding(response)
        if isinstance(binding, ast.arg):
            return binding.annotation is not None and (
                self._types.origin(binding.annotation, self._context) in _RESPONSES
            )
        match None if binding is None else self._parents[binding]:
            case ast.withitem(
                context_expr=ast.Call(func=ast.Attribute(attr="stream"), args=[ast.Constant(value=str()), _, *_])
            ):
                return "httpx" in self._context.source
            case _:
                return False

    def _traced(self, node: ast.expr) -> ast.expr:
        for _ in range(_MAX_STEPS):
            binding = self._binding(node)
            match node if binding is None else self._parents[binding]:
                case (
                    ast.Assign(value=value)
                    | ast.AnnAssign(value=ast.expr() as value)
                    | ast.Subscript(value=value, slice=ast.Slice())
                ):
                    node = value
                case (
                    ast.ListComp(elt=ast.Name(id=item), generators=[ast.comprehension(target=target, iter=value)])
                    | ast.GeneratorExp(elt=ast.Name(id=item), generators=[ast.comprehension(target=target, iter=value)])
                ) if unqualified_name(target) == item:
                    node = value
                case ast.Call(func=ast.Attribute(value=value, attr=name)) if name in _TRIMS:
                    node = value
                case _:
                    break
        return node

    def _binding(self, name: ast.expr) -> ast.AST | None:
        inventory = self._context.binding_inventory
        if not isinstance(name, ast.Name) or name.id in inventory.external_bindings:
            return None
        scope = inventory.scope(name)
        while not (found := inventory.bindings.get(scope, {}).get(name.id, ())) and scope is not None:
            scope = inventory.scope(scope)
        if not found:
            return None
        if found[0] not in self._bound:
            self._bound[found[0]] = self._by_loop(name.id, found)
        by_loop = self._bound[found[0]]
        loop = enclosing_scope(self._parents, name, _LOOPS)
        while loop is not None and loop not in by_loop:
            loop = enclosing_scope(self._parents, loop, _LOOPS)
        match by_loop[loop]:
            case [binding]:
                return binding
            case _:
                return None

    def _by_loop(self, name: str, bindings: Sequence[ast.AST]) -> Mapping[ast.AST | None, Sequence[ast.AST]]:
        by_loop: dict[ast.AST | None, list[ast.AST]] = {None: []}
        for binding in bindings:
            if self._only_trims(binding, name):
                continue
            by_loop[None].append(binding)
            loop = enclosing_scope(self._parents, binding, _LOOPS)
            while loop is not None:
                by_loop.setdefault(loop, []).append(binding)
                loop = enclosing_scope(self._parents, loop, _LOOPS)
        return by_loop

    def _only_trims(self, binding: ast.AST, name: str) -> bool:
        match self._parents[binding]:
            case ast.Assign(value=ast.Call(func=ast.Attribute(value=ast.Name(id=trimmed), attr=method))) if (
                trimmed == name
            ):
                return method in _TRIMS
            case _:
                return False
