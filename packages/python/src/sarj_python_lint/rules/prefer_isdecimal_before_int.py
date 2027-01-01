import ast
from dataclasses import dataclass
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
from sarj_python_lint.rules._ast_index import comprehension_results, walk
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._declared_types import DeclaredTypes
from sarj_python_lint.rules._runtime_names import RuntimeNames
from sarj_python_lint.rules._suite_flow import following_statements


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_WIDE_CHECKS: Final = frozenset({"isdigit", "isnumeric"})
_NARROW_CHECKS: Final = frozenset({"isascii", "isdecimal"})
_REPEATABLE_METHODS: Final = frozenset(
    {"get", "group", "lstrip", "removeprefix", "removesuffix", "replace", "rstrip", "strip"}
)
_BYTES_METHODS: Final = frozenset({"encode", "read_bytes"})
_PROCESSES: Final = frozenset({"subprocess.Popen", "subprocess.check_output", "subprocess.run"})
_TEXT_OPTIONS: Final = frozenset({"encoding", "errors", "text", "universal_newlines"})
_CONVERSION_ERRORS: Final = frozenset(
    {"ArithmeticError", "BaseException", "DecimalException", "Exception", "InvalidOperation", "ValueError"}
)
_ALWAYS_EVALUATED: Final = (
    *(ast.Assign, ast.Expr, ast.Return),
    *(ast.Attribute, ast.BinOp, ast.Call, ast.Dict, ast.Subscript, ast.Tuple, ast.keyword),
)
_MAY_LEAVE: Final = (ast.Call, ast.Await, ast.Yield, ast.YieldFrom)


class _Guarded(NamedTuple):
    conversion: ast.AST
    is_certain: bool


@dataclass(frozen=True, slots=True)
class _Check:
    call: ast.Call
    method: ast.Attribute
    receiver: ast.expr
    key: str


@final
class PreferIsdecimalBeforeInt(Rule):
    id = "prefer-isdecimal-before-int"
    code = "SARJ874"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Check text with isdecimal, not isdigit or isnumeric, before converting it to a number.",
        rationale=(
            'isdigit and isnumeric also accept characters that are not decimal digits: `"²".isdigit()` is True, but '
            '`int("²")` raises ValueError. The check lets through exactly the text it should stop. isdecimal accepts '
            "only the digits that int, float and Decimal can read."
        ),
        remediation="Write `if text.isdecimal():` before `int(text)`, `float(text)` or `Decimal(text)`.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "The check must decide whether the conversion of the same text, or of a slice of it, runs: in an if, while, conditional expression, comprehension, match guard or `and`/`or` chain, or in a guard that leaves the block. Checks stored in a variable, hidden in a helper, asserted, or made for each character with all, `filter(str.isdigit, text)`, and checks on a changed copy such as `text.lstrip('-').isdigit()` are not reported.",
            "Not reported when isascii or isdecimal also guards the conversion, or when its error is caught in the same function. Text known to be ASCII for another reason, such as a [0-9] pattern or decode('ascii'), is still reported; isdecimal changes nothing there.",
            "bytes has no isdecimal, and its isdigit accepts only ASCII digits. Values are not reported when an annotation, a bytes literal, encode, read_bytes or a subprocess without text=True shows that they are bytes. If another value is bytes, keep isdigit.",
            "The fix needs a declared or inferred str and a conversion of the whole text that always runs after the check. Then only text that failed in the conversion is treated differently.",
            "Like int, isdecimal accepts decimal digits of every script, for example Arabic-Indic digits. Add isascii when only 0 to 9 are allowed.",
            "Generated files are not checked.",
        ),
        examples={
            "digit-check": RuleExample(
                title="The check accepts text that int rejects",
                outcome=ExampleOutcome.MATCH,
                files={
                    "slots.py": (
                        "def slot_index(name: str) -> int | None:\n    return int(name) if name.isdigit() else None\n"
                    )
                },
                fixed_files={
                    "slots.py": (
                        "def slot_index(name: str) -> int | None:\n    return int(name) if name.isdecimal() else None\n"
                    )
                },
                focus_path="slots.py",
                expected_count=1,
                public=True,
            ),
            "ascii-digits": RuleExample(
                title="isascii leaves only the digits 0 to 9",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "slots.py": (
                        "def slot_index(name: str) -> int | None:\n"
                        "    return int(name) if name.isascii() and name.isdigit() else None\n"
                    )
                },
                focus_path="slots.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated:
            return []
        checks = [check for node in context.nodes(ast.Call) if (check := _check(node)) is not None]
        if not any(check.method.attr in _WIDE_CHECKS for check in checks):
            return []
        conversions = _Conversions(context)
        proven = {
            guarded.conversion
            for check in checks
            if check.method.attr in _NARROW_CHECKS
            for guarded in conversions.guarded_by(check)
        }
        findings = (_diagnostic(check, conversions, proven) for check in checks if check.method.attr in _WIDE_CHECKS)
        return [
            finding
            for finding in findings
            if finding is not None and not context.suppressions.is_suppressed(finding.line, self.code)
        ]


def _diagnostic(check: _Check, conversions: _Conversions, proven: Collection[ast.AST]) -> Diagnostic | None:
    guarded = [
        item
        for item in conversions.guarded_by(check)
        if item.conversion not in proven and not conversions.handles_error(item.conversion)
    ]
    if not guarded or conversions.may_lack_isdecimal(check.receiver):
        return None
    name = check.method.attr
    line = check.method.end_lineno or check.method.lineno
    end = (check.method.end_col_offset or 0) + 1
    context = conversions.context
    fix = Fix(
        "Check for decimal digits with isdecimal",
        AutofixPolicy.SAFE,
        python_source_hash(context.source),
        (TextEdit(line, end - len(name), line, end, "isdecimal"),),
    )
    is_safe = any(item.is_certain for item in guarded) and (name == "isnumeric" or conversions.is_text(check.receiver))
    return Diagnostic(
        path=context.path,
        line=line,
        col=end - len(name),
        code=PreferIsdecimalBeforeInt.code,
        message=(
            f'`{name}()` accepts characters such as "²" that `{ast.unparse(guarded[0].conversion)}` rejects with an '
            f"error; use `{ast.unparse(check.receiver)}.isdecimal()`."
        ),
        severity=Severity.WARNING,
        fixes=(fix,) if is_safe else (),
    )


def _check(call: ast.Call) -> _Check | None:
    match call:
        case ast.Call(func=ast.Attribute(value=receiver, attr=name) as method, args=[], keywords=[]) if (
            name in _WIDE_CHECKS or name in _NARROW_CHECKS
        ):
            value = receiver.target if isinstance(receiver, ast.NamedExpr) else receiver
            return _Check(call, method, receiver, _text_key(value)) if _is_repeatable(value) else None
        case _:
            return None


def _text_key(node: ast.expr) -> str:
    match node:
        case ast.Call(func=ast.Attribute(value=value, attr="strip" | "lstrip" | "rstrip"), args=[]):
            return _text_key(value)
        case _:
            return ast.unparse(node)


def _is_repeatable(node: ast.expr) -> bool:
    return all(
        isinstance(part.func, ast.Attribute)
        and part.func.attr in _REPEATABLE_METHODS
        and (part.func.attr != "get" or bool(part.args))
        for part in walk(node)
        if isinstance(part, ast.Call)
    )


@final
class _Conversions:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self._names = RuntimeNames(context)
        self._types = DeclaredTypes(context)

    def is_text(self, node: ast.expr) -> bool:
        known = self._types.of(node)
        return known is not None and known.without_none.head == "str"

    def may_lack_isdecimal(self, node: ast.expr) -> bool:
        known = self._types.of(node)
        members = () if known is None else known.members
        return any(member.head == "bytes" or self._types.class_of(member) is not None for member in members) or any(
            self._makes_bytes(part) for origin in self._origins(node) for part in walk(origin)
        )

    def _origins(self, node: ast.expr) -> Iterator[ast.AST]:
        pending: list[ast.AST] = [node]
        seen: set[ast.AST] = set()
        while pending:
            origin = pending.pop()
            if origin in seen or "decode" in _names_in(origin):
                continue
            seen.add(origin)
            yield origin
            names = [part for part in walk(origin) if isinstance(part, ast.Name)]
            sources = [self._source(site) for name in names for site in self._names.declarations(name)]
            pending.extend(source for source in sources if source is not None)

    def _makes_bytes(self, node: ast.AST) -> bool:
        match node:
            case ast.Constant(value=bytes()) | ast.Name(id="bytes" | "bytearray"):
                return True
            case ast.Attribute(attr=name):
                return name in _BYTES_METHODS
            case ast.Call(func=function, keywords=options):
                return self._names.imported_qualified(function) in _PROCESSES and _TEXT_OPTIONS.isdisjoint(
                    option.arg for option in options
                )
            case _:
                return False

    def _source(self, site: ast.AST) -> ast.AST | None:
        if isinstance(site, ast.arg):
            return site.annotation
        parent = self.context.parents.get(site)
        while isinstance(parent, ast.Tuple):
            parent = self.context.parents.get(parent)
        match parent:
            case ast.Assign(value=source) | ast.NamedExpr(value=source) | ast.AnnAssign(annotation=source):
                return source
            case ast.For(iter=source) | ast.comprehension(iter=source):
                return source
            case _:
                return None

    def guarded_by(self, check: _Check) -> list[_Guarded]:
        parts = frozenset(
            ast.unparse(part)
            for part in walk(check.receiver)
            if isinstance(part, ast.Name | ast.Attribute | ast.Subscript)
        )
        found: list[_Guarded] = []
        is_reached = True
        for step in self._guarded_steps(check.call):
            evaluated = step.value if isinstance(step, ast.Assign) else step
            if any(_changes(node, parts, check.key) for node in walk(evaluated)):
                break
            found.extend(self._converted_in(step, check.key, is_reached=is_reached))
            if any(_changes(node, parts, check.key) for node in walk(step)):
                break
            is_reached &= isinstance(step, ast.Assign | ast.Compare) and not any(
                isinstance(node, _MAY_LEAVE) for node in walk(step)
            )
        return found

    def _converted_in(self, step: ast.AST, key: str, *, is_reached: bool) -> Iterator[_Guarded]:
        for call in walk(step):
            match self._converted_text(call):
                case ast.expr() as text if _text_key(text) == key:
                    yield _Guarded(call, is_reached and self._always_runs(call, step))
                case ast.Subscript(value=text) if _text_key(text) == key:
                    yield _Guarded(call, is_certain=False)
                case _:
                    pass

    def _always_runs(self, conversion: ast.AST, step: ast.AST) -> bool:
        involved = set(walk(conversion))
        node = conversion
        while node is not step:
            part, node = node, self.context.parents[node]
            is_compared = isinstance(node, ast.Compare) and part in {node.left, node.comparators[0]}
            if not is_compared and not isinstance(node, _ALWAYS_EVALUATED):
                return False
            involved.add(node)
        return not any(isinstance(other, _MAY_LEAVE) and other not in involved for other in walk(step))

    def handles_error(self, conversion: ast.AST) -> bool:
        node = conversion
        while (parent := self.context.parents.get(node)) is not None:
            if any(
                error is None or not _CONVERSION_ERRORS.isdisjoint(_names_in(error)) for error in _caught(parent, node)
            ):
                return True
            node = parent
        return False

    def _converted_text(self, call: ast.AST) -> ast.expr | None:
        match call:
            case ast.Call(func=ast.Name(id="int" | "float") as function, args=[value, *_]):
                return value if self._names.builtin(function) else None
            case ast.Call(func=function, args=[value]):
                return value if self._names.imported_qualified(function) == "decimal.Decimal" else None
            case _:
                return None

    def _guarded_steps(self, check: ast.Call) -> Iterator[ast.AST]:
        node: ast.expr = check
        outcome = True
        while isinstance(parent := self.context.parents.get(node), ast.BoolOp | ast.UnaryOp):
            if isinstance(parent, ast.UnaryOp):
                outcome = not outcome
            elif outcome is isinstance(parent.op, ast.And):
                yield from parent.values[parent.values.index(node) + 1 :]
            else:
                return
            node = parent
        match parent:
            case ast.IfExp(test=test, body=body, orelse=orelse) if node is test:
                yield body if outcome else orelse
            case ast.comprehension() if outcome and node in parent.ifs:
                owner = self.context.parents.get(parent)
                if isinstance(owner, ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp):
                    yield from comprehension_results(owner)
            case ast.match_case(body=body) if outcome:
                yield from body
            case ast.While(body=body) if outcome:
                yield from body
            case ast.If():
                yield from self._guarded_statements(parent, outcome=outcome)
            case _:
                return

    def _guarded_statements(self, branch: ast.If, *, outcome: bool) -> Iterator[ast.stmt]:
        accepted, rejected = (branch.body, branch.orelse) if outcome else (branch.orelse, branch.body)
        yield from accepted
        owner = self.context.parents.get(branch)
        if owner is not None and self._leaves(rejected):
            yield from following_statements(branch, owner)

    def _leaves(self, block: Sequence[ast.stmt]) -> bool:
        match block:
            case [*_, ast.Return() | ast.Raise() | ast.Break() | ast.Continue()]:
                return True
            case [*_, ast.Expr(value=ast.Call(func=function))]:
                return self._names.imported_qualified(function) == "sys.exit"
            case _:
                return False


def _caught(owner: ast.AST, node: ast.AST) -> Iterator[ast.expr | None]:
    match owner:
        case ast.Try(body=body, handlers=handlers) if node in body:
            yield from (handler.type for handler in handlers)
        case ast.With(items=items):
            yield from (item.context_expr for item in items if "suppress" in _names_in(item.context_expr))
        case _:
            return


def _names_in(node: ast.AST) -> set[str | None]:
    return {terminal_name(part) for part in walk(node) if isinstance(part, ast.Name | ast.Attribute)}


def _changes(node: ast.AST, parts: frozenset[str], key: str) -> bool:
    match node:
        case ast.Attribute(ctx=ast.Store()):
            return ast.unparse(node) in parts
        case ast.Subscript(value=value, ctx=ast.Store()):
            return ast.unparse(value) in parts
        case ast.Call(func=ast.Attribute(value=value, attr=name)) if name not in _REPEATABLE_METHODS:
            return ast.unparse(value) in parts - {key}
        case _:
            return not parts.isdisjoint(binding_names(node))
