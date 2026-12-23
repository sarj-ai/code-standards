import ast
from collections import Counter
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
from sarj_python_lint.rules._ast_index import walk as walk_ast


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PROVIDERS: Final = frozenset(
    {
        "pydantic.Field",
        "pydantic.fields.Field",
        "pydantic.StringConstraints",
        "pydantic.types.StringConstraints",
        "pydantic.constr",
        "pydantic.types.constr",
        "fastapi.Body",
        "fastapi.Cookie",
        "fastapi.Form",
        "fastapi.Header",
        "fastapi.Path",
        "fastapi.Query",
        "fastapi.params.Body",
        "fastapi.params.Cookie",
        "fastapi.params.Form",
        "fastapi.params.Header",
        "fastapi.params.Path",
        "fastapi.params.Query",
    }
)
_PATTERN_KEYWORDS: Final = frozenset({"pattern", "regex"})
_TOKEN: Final = re.compile(r"[A-Za-z0-9_-]+")
_CHOICE_PATTERN: Final = re.compile(r"(?:\^|\\A)\((?:\?:)?(?P<body>[^()]*)\)(?:\$|\\[zZ])")
_OPEN: Final = re.compile(r"(?:\^|\\A)\((?:\?:)?")
_CLOSE: Final = re.compile(r"\)(?:\$|\\[zZ])")
_SET_CONSTRUCTORS: Final = frozenset({"frozenset", "set"})
_MIN_CHOICES: Final = 2
_SHOWN_CHOICES: Final = 4

_BAD = """\
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints


def _one_of(*codes: str) -> StringConstraints:
    return StringConstraints(pattern=f"^({'|'.join(codes)})$")


type HoldOutcome = Annotated[str, _one_of("released", "dropped", "kept")]


class TrunkSettings(BaseModel):
    transport: str = Field(default="udp", pattern=r"^(udp|tcp|tls)$")
    outcome: HoldOutcome
"""

_GOOD = """\
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

type HoldOutcome = Literal["released", "dropped", "kept"]
type Clock = Annotated[str, StringConstraints(pattern=r"^([01]\\d|2[0-3]):([0-5]\\d)$")]


class TrunkSettings(BaseModel):
    transport: Literal["udp", "tcp", "tls"] = "udp"
    outcome: HoldOutcome
    opens_at: Clock
"""


@final
class PreferLiteralOverChoicePattern(Rule):
    id = "prefer-literal-over-choice-pattern"
    code = "SARJ791"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare a `Literal` or `StrEnum` instead of a regex pattern that only admits a fixed list of words.",
        rationale=(
            "A `str` constrained by `pattern=r'^(a|b|c)$'` is a closed set the type checker cannot see: the static type "
            "stays `str`, so producers pass any string until validation fails at runtime, readers compare against "
            "respelled literals with no exhaustiveness check, and the JSON schema shows a regex instead of an enum."
        ),
        remediation=(
            'Annotate the slot with `Literal["a", "b", "c"]` (or a `StrEnum` shared with its producers). Pydantic '
            "validates a `Literal` the same way, and the type checker then rejects unknown values at the call site."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks the `pattern=` (or legacy `regex=`) keyword of Pydantic `Field`, `StringConstraints` and `constr` and FastAPI parameter declarations, resolved through imports.",
            "Reports a pattern anchored at both ends (`^`/`\\A` and `$`/`\\z`/`\\Z`) around one group whose alternatives are two or more plain words (letters, digits, `_`, `-`). The group may be a constant, an f-string over a module constant word list or a module constant `'a|b'` string, or a module function that joins its `*args` into such a group, in which case each call with only plain-word arguments is reported.",
            "Patterns with character classes, quantifiers, a prefix or suffix outside the group, inline flags or a single alternative are left alone; so are `re.compile` patterns and values built at runtime.",
        ),
        examples={
            "choice-patterns": RuleExample(
                title="A field and a helper-built alias spell closed sets as regex alternations",
                outcome=ExampleOutcome.MATCH,
                files={"app/models.py": _BAD},
                focus_path="app/models.py",
                expected_count=2,
                public=True,
            ),
            "literal-choices": RuleExample(
                title="The closed sets are Literal types; a structured clock pattern stays a pattern",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/models.py": _GOOD},
                focus_path="app/models.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated or ("pattern" not in context.source and "regex" not in context.source):
            return []
        facts = AnnotationOrigins(context)
        constants = _module_constants(tree)
        helpers = _choice_helpers(tree, facts, constants)
        findings: list[Diagnostic] = []
        for node in walk_ast(tree):
            if not isinstance(node, ast.Call):
                continue
            match node.func:
                case ast.Name(id=name) if name in helpers:
                    choices = _helper_call_choices(node, helpers)
                case _:
                    choices = _provider_choices(node, facts, constants, vararg=None)
            if choices is not None and not context.suppressions.is_suppressed(node.lineno, self.code):
                findings.append(
                    Diagnostic(
                        context.path,
                        node.lineno,
                        node.col_offset + 1,
                        self.code,
                        _message(choices),
                        severity=Severity.ERROR,
                    )
                )
        return findings


def _message(choices: tuple[str, ...]) -> str:
    shown = ", ".join(f'"{choice}"' for choice in choices[:_SHOWN_CHOICES])
    more = ", ..." if len(choices) > _SHOWN_CHOICES else ""
    return (
        f"This pattern only admits {len(choices)} fixed words; annotate `Literal[{shown}{more}]` "
        "or a `StrEnum` so the type checker sees the closed set."
    )


def _module_constants(tree: ast.Module) -> dict[str, ast.expr]:
    bindings = Counter(
        target.id
        for node in walk_ast(tree)
        if isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign)
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Name)
    )
    constants: dict[str, ast.expr] = {}
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ) if bindings[name] == 1:
                constants[name] = value
            case _:
                pass
    return constants


def _choice_helpers(tree: ast.Module, facts: AnnotationOrigins, constants: Mapping[str, ast.expr]) -> frozenset[str]:
    helpers: set[str] = set()
    for statement in tree.body:
        if not isinstance(statement, ast.FunctionDef) or (vararg := statement.args.vararg) is None:
            continue
        match statement.body:
            case [ast.Return(value=ast.Call() as call)] if (
                _provider_choices(call, facts, constants, vararg=vararg.arg) == ()
            ):
                helpers.add(statement.name)
            case _:
                pass
    return frozenset(helpers)


def _helper_call_choices(call: ast.Call, helpers: frozenset[str]) -> tuple[str, ...] | None:
    if call.keywords or not isinstance(call.func, ast.Name) or call.func.id not in helpers:
        return None
    words = [_word(argument) for argument in call.args]
    return _closed(words)


def _provider_choices(
    call: ast.Call, facts: AnnotationOrigins, constants: Mapping[str, ast.expr], *, vararg: str | None
) -> tuple[str, ...] | None:
    if facts.qualified(call.func, call) not in _PROVIDERS:
        return None
    patterns = [keyword.value for keyword in call.keywords if keyword.arg in _PATTERN_KEYWORDS]
    if len(patterns) != 1:
        return None
    return _pattern_choices(patterns[0], constants, vararg=vararg)


def _pattern_choices(
    pattern: ast.expr, constants: Mapping[str, ast.expr], *, vararg: str | None, resolve_name: bool = True
) -> tuple[str, ...] | None:
    match pattern:
        case ast.Constant(value=str() as text) if vararg is None:
            return _text_choices(text)
        case ast.Name(id=name) if vararg is None and resolve_name and (target := constants.get(name)) is not None:
            return _pattern_choices(target, constants, vararg=None, resolve_name=False)
        case ast.JoinedStr(
            values=[
                ast.Constant(value=str() as head),
                ast.FormattedValue() as middle,
                ast.Constant(value=str() as tail),
            ]
        ) if (
            middle.conversion == -1 and middle.format_spec is None and _OPEN.fullmatch(head) and _CLOSE.fullmatch(tail)
        ):
            return _joined_choices(middle.value, constants, vararg=vararg)
        case _:
            return None


def _text_choices(text: str) -> tuple[str, ...] | None:
    if (match := _CHOICE_PATTERN.fullmatch(text)) is None:
        return None
    return _closed(match["body"].split("|"))


def _joined_choices(
    value: ast.expr, constants: Mapping[str, ast.expr], *, vararg: str | None
) -> tuple[str, ...] | None:
    match value:
        case ast.Call(func=ast.Attribute(value=ast.Constant(value="|"), attr="join"), args=[arg], keywords=[]) if (
            name := _joined_collection_name(arg)
        ) is not None:
            if vararg is not None:
                return () if name == vararg else None
            elements = _constant_collection_elements(constants.get(name))
            if elements is None:
                return None
            return _closed([_word(element) for element in elements])
        case ast.Name(id=name) if vararg is None:
            match constants.get(name):
                case ast.Constant(value=str() as text):
                    return _closed(text.split("|"))
                case _:
                    return None
        case _:
            return None


def _joined_collection_name(node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name):
            return name
        case ast.Call(func=ast.Name(id="sorted"), args=[ast.Name(id=name)], keywords=[]):
            return name
        case _:
            return None


def _constant_collection_elements(source: ast.expr | None) -> Sequence[ast.expr] | None:
    match source:
        case ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts):
            return elts
        case ast.Call(
            func=ast.Name(id=ctor),
            args=[ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts)],
            keywords=[],
        ) if ctor in _SET_CONSTRUCTORS:
            return elts
        case _:
            return None


def _word(node: ast.expr) -> str | None:
    match node:
        case ast.Constant(value=str() as text):
            return text
        case _:
            return None


def _closed(words: Sequence[str | None]) -> tuple[str, ...] | None:
    if any(word is None or _TOKEN.fullmatch(word) is None for word in words):
        return None
    choices = tuple(dict.fromkeys(word for word in words if word is not None))
    return choices if len(choices) >= _MIN_CHOICES else None
