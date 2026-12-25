import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, Self, final, override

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
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path
    from types import UnionType

    from sarj_python_lint._file_context import PythonFileContext


_PATH = "app/evidence.py"
_IMPORTS = "from app.models import Evidence, TaskStatus\n\n\n"
_BAD = _IMPORTS + (
    "def with_status(evidence: Evidence, status: TaskStatus) -> Evidence:\n"
    "    return Evidence.model_validate({**evidence.model_dump(), 'status': status})\n"
)
_GOOD = _IMPORTS + (
    "def with_status(evidence: Evidence, status: TaskStatus) -> Evidence:\n"
    "    return evidence.model_copy(update={'status': status})\n"
)
_JSON = (
    "from app.models import JsonObject, Proof\n\n\n"
    "def projection(proof: Proof) -> JsonObject:\n"
    "    return JsonObject.model_validate(proof.model_dump(mode='json'))\n"
)
type _Dump = Literal["model_dump", "model_dump_json"]
type _Validate = Literal["model_validate", "model_validate_json"]

_DUMPS: Final[Mapping[_Validate, _Dump]] = {"model_validate": "model_dump", "model_validate_json": "model_dump_json"}
_PAYLOAD_KEYWORDS: Final[Mapping[_Validate, str]] = {"model_validate": "obj", "model_validate_json": "json_data"}
_SERIALIZER_OPTIONS: Final = frozenset(
    {"by_alias", "exclude_unset", "exclude_defaults", "exclude_none", "round_trip", "context", "serialize_as_any"}
)
_VALIDATION_ERRORS: Final = frozenset({"pydantic", "pydantic_core"})
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


@final
class NoModelDumpRevalidate(Rule):
    id = "no-model-dump-revalidate"
    code = "SARJ771"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Copy or project a Pydantic model instead of re-validating its model_dump().",
        rationale=(
            "Dumping a validated model to a dict and validating the dict again throws away the types: merged keys "
            "are strings, so a renamed field fails only at runtime, and every field is parsed again although it "
            "was already valid."
        ),
        remediation=(
            "Use `source.model_copy(update=...)` when the result has the source's type and the added values are "
            "already typed, `Target.model_validate(source, from_attributes=True)` to project one model onto another, "
            "or embed the source model in the target instead of copying its fields."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a `.model_validate(...)` call whose argument is a `.model_dump(...)` call, and a "
                "`.model_validate_json(...)` call whose argument is a `.model_dump_json(...)` call. A dict display or "
                "`|` merge that adds literal keys to one dump is reported only when the target is the source's own "
                "class: `type(source)`, `self` inside that class, or a local annotated or constructed as it."
            ),
            (
                "Skipped, because neither remedy is equivalent: dumps with serializer options (`by_alias`, "
                "`exclude_unset`, `exclude_defaults`, `exclude_none`, `round_trip`, `context`, `serialize_as_any`, "
                "`mode='json'`), a dump of a `model_copy(...)`, a merge with another non-literal mapping or an "
                "`include` dump, a same-type copy inside a `try` that catches Pydantic's `ValidationError`, and a "
                "projection whose `.root` is read at once: a `RootModel` over a mapping cannot read attributes."
            ),
            (
                "`from_attributes` reads attributes, not serialized values. It differs from a dump when the source has a "
                "serializer, `exclude` or `exclude_if`, or a nested model where the target declares a dict, and when the "
                "target forbids extra fields, because extra attributes are ignored. Align the field types or keep one named conversion function. A source that is already the target's class is "
                "returned without validation, so to run validators again after an update, validate the dump of the "
                "`model_copy(...)` itself."
            ),
            "A dump assigned to a variable first, or nested as one field's value, is not reported. Calls are matched by method name; the receiver's type is not resolved.",
            "Tests and test support are skipped: a serialization round trip is what many tests assert. There is no automatic fix: whether the result keeps the source's type decides between model_copy and from_attributes.",
        ),
        examples={
            "typed-update-merged-through-dict": RuleExample(
                title="A typed update is merged through model_dump() and validated again",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "model-copy-update": RuleExample(
                title="The model is copied with an update",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "json-container": RuleExample(
                title="A JSON-mode dump is wrapped in a JSON container",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/proofs.py": _JSON},
                focus_path="app/proofs.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or "model_dump" not in context.source or not _production(context.path, context.source):
            return []
        findings: list[Diagnostic] = []
        for node in context.nodes(ast.Call):
            match node.func:
                case ast.Attribute(value=receiver, attr="model_validate" | "model_validate_json" as method):
                    if (payload := _payload_argument(node, method)) is None:
                        continue
                    trip = _round_trip(payload, _DUMPS[method])
                case _:
                    continue
            if trip is None or context.suppressions.is_suppressed(node.lineno, self.code):
                continue
            head = f"`{ast.unparse(receiver)}.{method}` re-validates `{ast.unparse(trip.source)}.{_DUMPS[method]}()`"
            message = _message(node, receiver, trip, head, context)
            if message is not None:
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=node.lineno,
                        col=node.col_offset + 1,
                        code=self.code,
                        severity=Severity.ERROR,
                        message=message,
                    )
                )
        return findings


@dataclass(frozen=True, slots=True)
class _RoundTrip:
    source: ast.expr
    merged: bool


def _payload_argument(call: ast.Call, method: _Validate) -> ast.expr | None:
    if call.args:
        return call.args[0]
    expected = _PAYLOAD_KEYWORDS[method]
    return next((keyword.value for keyword in call.keywords if keyword.arg == expected), None)


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _message(call: ast.Call, receiver: ast.expr, trip: _RoundTrip, head: str, context: PythonFileContext) -> str | None:
    target, origin = ast.unparse(receiver), ast.unparse(trip.source)
    if not _same_type(receiver, trip.source, call, context):
        if trip.merged or _reads_root(call, context):
            return None
        return (
            f"{head}; use `{target}.model_validate({origin}, from_attributes=True)`. That skips the source's "
            "serializers and excludes, and a source that is already the target's class is returned without validation."
        )
    if _guards_validation(call, context):
        return None
    if trip.merged:
        return (
            f"{head} with added keys; use `{origin}.model_copy(update=...)`, which skips validation, "
            "so validate any value that is not already typed first."
        )
    return f"{head}; use `{origin}.model_copy(deep=True)`."


def _round_trip(expression: ast.expr, dump: _Dump) -> _RoundTrip | None:
    match expression:
        case ast.Call(func=ast.Attribute(value=source, attr=attr), keywords=keywords) if attr == dump:
            return None if _serializes(source, keywords) else _RoundTrip(source, merged=False)
        case ast.Dict() | ast.BinOp(op=ast.BitOr()) if dump == "model_dump":
            return _merge(expression)
        case _:
            return None


def _serializes(source: ast.expr, keywords: Sequence[ast.keyword]) -> bool:
    match source:
        case ast.Call(func=ast.Attribute(attr="model_copy")):
            return True
        case _:
            return any(
                keyword.arg is None or keyword.arg in _SERIALIZER_OPTIONS or _json_mode(keyword) for keyword in keywords
            )


def _merge(expression: ast.expr) -> _RoundTrip | None:
    parts = list(_parts(expression))
    match [part for part in parts if part is not None]:
        case [ast.Call(keywords=keywords) as dump]:
            trip = _round_trip(dump, "model_dump")
        case _:
            return None
    if trip is None or len(parts) == 1:
        return trip
    return None if any(keyword.arg == "include" for keyword in keywords) else _RoundTrip(trip.source, merged=True)


def _parts(expression: ast.expr) -> Iterator[ast.expr | None]:
    match expression:
        case ast.Dict(keys=keys, values=values):
            for key, value in zip(keys, values, strict=True):
                yield from (None,) if key is not None else _parts(value)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            yield from _parts(left)
            yield from _parts(right)
        case _:
            yield expression


def _same_type(receiver: ast.expr, source: ast.expr, call: ast.Call, context: PythonFileContext) -> bool:
    match receiver, source:
        case ast.Call(func=ast.Name(id="type"), args=[subject]) | ast.Attribute(value=subject, attr="__class__"), _:
            return ast.dump(subject) == ast.dump(source)
        case ast.Name(id="cls"), ast.Name(id=name):
            match _enclosing(call, context, ast.ClassDef):
                case ast.ClassDef(name=owner):
                    scope = _enclosing(call, context, ast.FunctionDef | ast.AsyncFunctionDef)
                    producers = _Producers.of(context, owner, aliases=frozenset({owner, "Self"}))
                    return scope is not None and any(producers.declares(node, name, call) for node in walk_ast(scope))
                case _:
                    return False
        case ast.Name(id=target), ast.Name(id="self"):
            match _enclosing(call, context, ast.ClassDef):
                case ast.ClassDef(name=owner):
                    return owner == target
                case _:
                    return False
        case ast.Name(id=target), ast.Name(id=name):
            scope = _enclosing(call, context, ast.FunctionDef | ast.AsyncFunctionDef) or context.tree
            producers = _Producers.of(context, target)
            return scope is not None and any(producers.declares(node, name, call) for node in walk_ast(scope))
        case ast.Name(id=target), ast.Attribute(attr=field):
            return field in _Producers.of(context, target).fields
        case _:
            return False


@dataclass(frozen=True, slots=True)
class _Producers:
    target: str
    aliases: frozenset[str]
    factories: frozenset[str]
    fields: frozenset[str]

    @classmethod
    def of(cls, context: PythonFileContext, target: str, *, aliases: frozenset[str] | None = None) -> Self:
        accepted = aliases if aliases is not None else frozenset({target})
        functions = context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        annotations: dict[str, set[str]] = {}
        for owner in context.nodes(ast.ClassDef):
            for statement in owner.body:
                match statement:
                    case ast.AnnAssign(target=ast.Name(id=field), annotation=annotation):
                        if (resolved := _annotation_target_name(annotation)) is not None:
                            annotations.setdefault(field, set()).add(resolved)
                    case _:
                        pass
        return cls(
            target,
            accepted,
            frozenset(
                function.name
                for function in functions
                if function.returns and _annotation_target_name(function.returns) in accepted
            ),
            frozenset(field for field, declared in annotations.items() if declared == {target}),
        )

    def declares(self, node: ast.AST, name: str, call: ast.Call) -> bool:
        match node:
            case (
                ast.arg(arg=bound, annotation=annotation)
                | ast.AnnAssign(target=ast.Name(id=bound), annotation=annotation)
            ) if annotation is not None and bound == name:
                return _annotation_target_name(annotation) in self.aliases
            case ast.Assign(targets=[ast.Name(id=bound)], value=value) if value is not call and bound == name:
                return self._makes(value)
            case _:
                return False

    def _makes(self, value: ast.expr) -> bool:
        match value:
            case ast.Call(func=ast.Name(id=maker)):
                return maker == self.target or maker in self.factories
            case ast.Call(func=ast.Attribute(value=ast.Name(id=owner), attr=maker)):
                return owner == self.target or (owner in {"self", "cls"} and maker in self.factories)
            case ast.Attribute(attr=field):
                return field in self.fields
            case _:
                return False


def _annotation_target_name(annotation: ast.expr) -> str | None:
    match annotation:
        case ast.Name(id=name):
            return name
        case ast.Constant(value=str() as name) if name.isidentifier():
            return name
        case ast.BinOp(op=ast.BitOr()):
            non_none = _non_none_union_arms(annotation)
            return _annotation_target_name(non_none[0]) if len(non_none) == 1 else None
        case ast.Subscript(value=ast.Name(id="Optional") | ast.Attribute(attr="Optional"), slice=inner):
            return _annotation_target_name(inner)
        case ast.Subscript(
            value=ast.Name(id="Annotated") | ast.Attribute(attr="Annotated"), slice=ast.Tuple(elts=[inner, *_])
        ):
            return _annotation_target_name(inner)
        case ast.Subscript(value=ast.Name(id="Union") | ast.Attribute(attr="Union"), slice=ast.Tuple(elts=elts)):
            non_none = [item for item in elts if not isinstance(item, ast.Constant) or item.value is not None]
            return _annotation_target_name(non_none[0]) if len(non_none) == 1 else None
        case _:
            return None


def _non_none_union_arms(node: ast.expr) -> list[ast.expr]:
    match node:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return [*_non_none_union_arms(left), *_non_none_union_arms(right)]
        case ast.Constant(value=None):
            return []
        case _:
            return [node]


def _enclosing(node: ast.AST, context: PythonFileContext, kind: type[ast.AST] | UnionType) -> ast.AST | None:
    current = context.parents.get(node)
    while current is not None and not isinstance(current, kind):
        current = context.parents.get(current)
    return current


def _reads_root(call: ast.Call, context: PythonFileContext) -> bool:
    match context.parents.get(call):
        case ast.Attribute(attr="root"):
            return True
        case _:
            return False


def _guards_validation(call: ast.Call, context: PythonFileContext) -> bool:
    child: ast.AST = call
    while (parent := context.parents.get(child)) is not None and not isinstance(parent, _SCOPES):
        match parent:
            case ast.Try(body=body, handlers=handlers) | ast.TryStar(body=body, handlers=handlers) if (
                child in body and any(_catches_validation_error(handler, context) for handler in handlers)
            ):
                return True
            case _:
                child = parent
    return False


def _catches_validation_error(handler: ast.ExceptHandler, context: PythonFileContext) -> bool:
    match handler.type:
        case ast.Tuple(elts=caught):
            pass
        case None:
            return False
        case single:
            caught = [single]
    return any(context.imports.resolves(node, sources=_VALIDATION_ERRORS, symbol="ValidationError") for node in caught)


def _json_mode(keyword: ast.keyword) -> bool:
    match keyword:
        case ast.keyword(arg="mode", value=ast.Constant(value="json")):
            return True
        case _:
            return False
