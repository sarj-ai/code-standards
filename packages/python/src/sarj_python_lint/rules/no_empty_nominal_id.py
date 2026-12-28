import ast
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._annotation_semantics import bit_or_members
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PATH = "app/funding.py"
_BAD = (
    'from typing import NewType\n\nAccountId = NewType("AccountId", str)\n\n\n'
    "def destination(chosen: str | None) -> AccountId:\n"
    "    if chosen is None:\n"
    '        return AccountId("")\n'
    "    return AccountId(chosen)\n"
)
_GOOD = _BAD.replace("-> AccountId:", "-> AccountId | None:").replace('return AccountId("")', "return None")


@final
class NoEmptyNominalId(Rule):
    id = "no-empty-nominal-id"
    code = "SARJ706"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="A nominal id must not be built from an empty string or display text.",
        rationale=(
            "An empty string or a label with spaces is never a valid id, but wrapping it in a NewType makes it "
            "type as one, so the missing or display value reaches lookups, requests and stored rows as an id."
        ),
        remediation=(
            "Return or pass `Id | None` and branch on None, or fail before the id is needed; "
            "carry a display label in its own `str` field."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a call of a first-party `NewType` over `str` whose only argument is the `''` literal or an "
                "`or` expression ending in `''`, or a string literal containing whitespace when the NewType's name "
                "ends in `Id`. The constructor must resolve to its declaration in available first-party source."
            ),
            "Also reports a union written with `|` that joins such a `NewType` with a `Literal` containing an empty string.",
            "Empty strings passed to an id-typed parameter or field without the constructor are not reported.",
            "Tests and generated files are excluded.",
        ),
        examples={
            "empty-account-id": RuleExample(
                title="A missing account is returned as an empty account id",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "optional-account-id": RuleExample(
                title="A missing account is returned as None",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "display-label-account-id": RuleExample(
                title="A display label is branded as an account id",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD.replace('AccountId("")', 'AccountId("Savings Account")')},
                focus_path=_PATH,
                expected_count=1,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (tree := context.tree) is None or context.generated or is_test_path(context.path):
            return []
        bindings = _NominalBindings(context, tree)
        if not bindings.might_call_constructor():
            return []
        findings = self._empty_literal_unions(context, bindings)
        for call in context.nodes(ast.Call):
            match call:
                case ast.Call(args=[value], keywords=[]):
                    empty = _empty(value, context)
                case _:
                    continue
            if not (empty or _display_text(value)):
                continue
            brand = bindings.brand(call.func, call.func, runtime=True)
            if (
                brand is None
                or brand.carrier != "builtins.str"
                or context.suppressions.is_suppressed(call.lineno, self.code)
            ):
                continue
            name = brand.declaration.id
            if not (empty or name.endswith("Id")):
                continue
            message = (
                f"`{ast.unparse(call)}` builds an empty `{name}`; pass `{name} | None` and branch on None instead."
                if empty
                else f"`{ast.unparse(call)}` brands display text as a `{name}`; carry the label in its own `str` field."
            )
            findings.append(
                Diagnostic(
                    context.path,
                    call.lineno,
                    call.col_offset + 1,
                    self.code,
                    message,
                    severity=Severity.ERROR,
                )
            )
        return findings

    def _empty_literal_unions(self, context: PythonFileContext, bindings: _NominalBindings) -> list[Diagnostic]:
        findings: dict[tuple[int, int], Diagnostic] = {}
        for union in context.nodes(ast.BinOp):
            if not isinstance(union.op, ast.BitOr):
                continue
            members = bit_or_members(union)
            literal = next((member for member in members if _is_empty_literal_type(member, context)), None)
            if literal is None or context.suppressions.is_suppressed(literal.lineno, self.code):
                continue
            for member in members:
                brand = bindings.brand(member, member, runtime=False) if member is not literal else None
                if brand is None or brand.carrier != "builtins.str":
                    continue
                name = brand.declaration.id
                findings[literal.lineno, literal.col_offset] = Diagnostic(
                    context.path,
                    literal.lineno,
                    literal.col_offset + 1,
                    self.code,
                    f"`{ast.unparse(union)}` types a missing `{name}` as an empty string; use `{name} | None` and "
                    "convert only where an external format needs the empty string.",
                    severity=Severity.ERROR,
                )
                break
        return list(findings.values())


_LITERAL_SOURCES = frozenset({"typing", "typing_extensions"})


def _is_empty_literal_type(annotation: ast.expr, context: PythonFileContext) -> bool:
    match annotation:
        case ast.Subscript(value=target, slice=ast.Tuple(elts=[*values]) | values):
            choices = values if isinstance(values, list) else [values]
            return context.annotation_imports.resolves(target, sources=_LITERAL_SOURCES, symbol="Literal") and any(
                isinstance(choice, ast.Constant) and isinstance(choice.value, str) and not choice.value.strip()
                for choice in choices
            )
        case _:
            return False


_MAPPING_DEFAULT_METHODS = frozenset({"get", "pop", "setdefault"})
_STRIP_METHODS = frozenset({"strip", "lstrip", "rstrip"})
_BUILTINS_SOURCES = frozenset({"builtins"})
_OS_SOURCES = frozenset({"os"})


def _display_text(value: ast.expr) -> bool:
    match value:
        case ast.Constant(value=str(text)):
            return any(character.isspace() for character in text)
        case ast.JoinedStr(values=parts):
            return any(
                isinstance(part, ast.Constant)
                and isinstance(part.value, str)
                and any(character.isspace() for character in part.value)
                for part in parts
            )
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            return _display_text(left) or _display_text(right)
        case ast.BoolOp(op=ast.Or(), values=[*_, fallback]):
            return _display_text(fallback)
        case ast.IfExp(body=body, orelse=orelse):
            return _display_text(body) or _display_text(orelse)
        case _:
            return False


def _empty(value: ast.expr, context: PythonFileContext) -> bool:
    match value:
        case ast.Constant(value=str(text)):
            return not text.strip()
        case ast.JoinedStr(values=parts):
            return all(
                isinstance(part, ast.Constant) and isinstance(part.value, str) and not part.value.strip()
                for part in parts
            )
        case ast.BinOp(op=ast.Add(), left=left, right=right):
            return _empty(left, context) and _empty(right, context)
        case ast.BoolOp(op=ast.Or(), values=[*_, fallback]):
            return _empty(fallback, context)
        case ast.IfExp(body=body, orelse=orelse):
            return _empty(body, context) or _empty(orelse, context)
        case ast.Call() as call:
            return _empty_call(call, context)
        case _:
            return False


def _empty_call(call: ast.Call, context: PythonFileContext) -> bool:
    if not call.args and not call.keywords and _is_empty_str_constructor(call.func, context):
        return True
    if (default := _call_default_argument(call, context)) is not None:
        return _empty(default, context)
    match call:
        case ast.Call(func=ast.Attribute(value=inner, attr=method), args=args, keywords=[]) if (
            method in _STRIP_METHODS and len(args) <= 1
        ):
            return _empty(inner, context)
        case _:
            return False


def _is_empty_str_constructor(func: ast.expr, context: PythonFileContext) -> bool:
    match func:
        case ast.Name(id="str"):
            return context.imports.builtin_is_unshadowed("str")
        case ast.Attribute():
            return context.imports.resolves(func, sources=_BUILTINS_SOURCES, symbol="str")
        case _:
            return False


def _call_default_argument(call: ast.Call, context: PythonFileContext) -> ast.expr | None:
    if _is_default_lookup_callee(call.func, context):
        match call:
            case ast.Call(args=[_, default], keywords=[]):
                return default
            case ast.Call(args=[_], keywords=[ast.keyword(arg="default", value=default)]):
                return default
            case _:
                return None
    match call:
        case ast.Call(func=ast.Name(id="getattr"), args=[_, _, default], keywords=[]) if (
            context.imports.builtin_is_unshadowed("getattr")
        ):
            return default
        case _:
            return None


def _is_default_lookup_callee(func: ast.expr, context: PythonFileContext) -> bool:
    if isinstance(func, ast.Attribute) and func.attr in _MAPPING_DEFAULT_METHODS:
        return True
    return context.imports.resolves(func, sources=_OS_SOURCES, symbol="getenv")
