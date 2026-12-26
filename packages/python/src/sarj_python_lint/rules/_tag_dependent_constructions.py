import ast
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rule_base import DiagnosticSeverity, Severity
from sarj_python_lint.rules._annotation_semantics import union_members
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import enclosing_scope, is_none
from sarj_python_lint.rules._docstrings import without_docstring


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_MIN_CONSTRUCTIONS: Final = 2
_MIN_MEMBERS: Final = 2
_MIN_BOOL_PAYLOADS: Final = 2
_RECORD_BASES: Final = frozenset({"BaseModel", "NamedTuple"})
_EMPTY_FACTORIES: Final = frozenset({"dict", "list", "tuple", "set", "frozenset"})


@dataclass(frozen=True, slots=True)
class _Field:
    name: str
    annotation: ast.expr
    default: ast.expr | None


@dataclass(frozen=True, slots=True)
class _Dependent:
    field: str
    members: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Finding:
    tag: str
    dependents: tuple[_Dependent, ...]


@dataclass(frozen=True, slots=True)
class TagDependentRecord:
    cls: ast.ClassDef
    message: str
    severity: DiagnosticSeverity


def tag_dependent_records(tree: ast.Module, context: PythonFileContext) -> Iterator[TagDependentRecord]:
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
    for node in walk_ast(tree):
        if not isinstance(node, ast.ClassDef) or (fields := _record_fields(node)) is None:
            continue
        calls = _constructions(tree, node)
        if len(calls) < _MIN_CONSTRUCTIONS or not any(enclosing_scope(context.parents, call, scopes) for call in calls):
            continue
        if (record := _record_diagnostic(node, fields, calls, context)) is not None:
            yield record


def _record_diagnostic(
    node: ast.ClassDef, fields: Sequence[_Field], calls: Sequence[ast.Call], context: PythonFileContext
) -> TagDependentRecord | None:
    bound = _bind(calls, [field.name for field in fields], positional=_binds_positionally(node))
    if bound is None:
        return None
    forwarded = {
        field
        for call, arguments in zip(calls, bound, strict=True)
        for field in _forwarded_fields(call, arguments, context)
    }
    if (finding := _finding(fields, bound, forwarded)) is not None:
        return TagDependentRecord(node, _message(node, finding), Severity.ERROR)
    candidates = [field for field in fields if field.name not in forwarded]
    if not any(call.args for call in calls) and (finding := _bool_finding(candidates, bound)) is not None:
        return TagDependentRecord(node, _message(node, finding), Severity.WARNING)
    return None


def _message(cls: ast.ClassDef, finding: _Finding) -> str:
    parts = ", ".join(f"`{dep.field}` only for {' or '.join(dep.members)}" for dep in finding.dependents)
    return (
        f"The constructions of `{cls.name}` in this module set {parts} "
        f"(tag `{finding.tag}`), so the other tag/field combinations stay representable. Split it into one "
        "frozen record per tag value with that state's fields required, joined by a union."
    )


def _forwarded_fields(call: ast.Call, arguments: Mapping[str, ast.expr], context: PythonFileContext) -> Iterator[str]:
    returned = context.parents.get(call)
    if not isinstance(returned, ast.Return):
        return
    factory = context.parents.get(returned)
    if not isinstance(factory, ast.FunctionDef | ast.AsyncFunctionDef) or len(without_docstring(factory.body)) != 1:
        return
    args = factory.args
    nullable = {
        arg.arg
        for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)
        if arg.annotation is not None
        and (members := union_members(arg.annotation, context.imports)) is not None
        and any(map(is_none, members))
        and not all(map(is_none, members))
    }
    uses = Counter(node.id for node in walk_ast(call) if isinstance(node, ast.Name))
    for field, value in arguments.items():
        if isinstance(value, ast.Name) and value.id in nullable and uses[value.id] == 1:
            yield field


def _last_name(node: ast.expr) -> str | None:
    while isinstance(node, ast.Call):
        node = node.func
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case _:
            return None


def _binds_positionally(cls: ast.ClassDef) -> bool:
    return not cls.bases or all(_last_name(base) == "NamedTuple" for base in cls.bases)


def _record_fields(cls: ast.ClassDef) -> list[_Field] | None:
    if not _is_record(cls):
        return None
    fields: list[_Field] = []
    for statement in cls.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation, value=value) if (
                not _is_class_var(annotation) and name != "model_config"
            ):
                fields.append(_Field(name, annotation, value))
            case _:
                pass
    return fields or None


def _is_record(cls: ast.ClassDef) -> bool:
    if any(_last_name(decorator) == "dataclass" for decorator in cls.decorator_list):
        return True
    return any(_last_name(base) in _RECORD_BASES for base in cls.bases)


def _is_class_var(annotation: ast.expr) -> bool:
    target = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    return _last_name(target) == "ClassVar"


def _admits_none(annotation: ast.expr) -> bool:
    pending = [annotation]
    while pending:
        match pending.pop():
            case ast.Constant(value=None):
                return True
            case ast.BinOp(op=ast.BitOr(), left=left, right=right):
                pending.extend((left, right))
            case ast.Subscript(value=value) if _last_name(value) == "Optional":
                return True
            case ast.Subscript(value=value, slice=ast.Tuple(elts=elts)) if _last_name(value) == "Union":
                pending.extend(elts)
            case ast.Subscript(value=value, slice=ast.Tuple(elts=[first, *_])) if _last_name(value) == "Annotated":
                pending.append(first)
            case _:
                pass
    return False


def _is_placeholder(value: ast.expr) -> bool:
    match value:
        case (
            ast.Constant(value=None | "")
            | ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=1))
            | ast.List(elts=[])
            | ast.Tuple(elts=[])
            | ast.Set(elts=[])
            | ast.Dict(keys=[])
        ):
            return True
        case ast.Constant(value=int() as number):
            return not isinstance(number, bool) and number == 0
        case ast.Call(func=ast.Name(id=name), args=[], keywords=[]):
            return name in _EMPTY_FACTORIES
        case _:
            return False


def _constructions(tree: ast.Module, cls: ast.ClassDef) -> list[ast.Call]:
    own = {id(node) for statement in cls.body for node in walk_ast(statement)}
    calls: list[ast.Call] = []
    for node in walk_ast(tree):
        match node:
            case ast.Call(func=ast.Name(id=name)) if name == cls.name or (name == "cls" and id(node) in own):
                calls.append(node)
            case _:
                pass
    return calls


def _bind(calls: Sequence[ast.Call], names: Sequence[str], *, positional: bool) -> list[dict[str, ast.expr]] | None:
    bound: list[dict[str, ast.expr]] = []
    for call in calls:
        if (
            any(isinstance(arg, ast.Starred) for arg in call.args)
            or any(kw.arg is None for kw in call.keywords)
            or (call.args and (not positional or len(call.args) > len(names)))
        ):
            return None
        arguments = dict(zip(names, call.args, strict=False))
        arguments.update({kw.arg: kw.value for kw in call.keywords if kw.arg is not None})
        bound.append(arguments)
    return bound


def _finding(
    fields: Sequence[_Field], bound: Sequence[Mapping[str, ast.expr]], forwarded: AbstractSet[str]
) -> _Finding | None:
    for tag in fields:
        members = [_member(arguments.get(tag.name)) for arguments in bound]
        labels = [member for member in members if member is not None]
        enums = {label.partition(".")[0] for label in labels}
        if len(labels) != len(members) or len(enums) != 1 or len(set(labels)) < _MIN_MEMBERS:
            continue
        dependents = tuple(dep for dep in _dependents(fields, tag.name, labels, bound) if dep.field not in forwarded)
        if dependents:
            return _Finding(tag=tag.name, dependents=dependents)
    return None


def _member(value: ast.expr | None) -> str | None:
    match value:
        case ast.Attribute(value=ast.Name(id=enum_name), attr=member) if enum_name[:1].isupper() and member.isupper():
            return f"{enum_name}.{member}"
        case _:
            return None


def _bool_finding(fields: Sequence[_Field], bound: Sequence[Mapping[str, ast.expr]]) -> _Finding | None:
    nullable = [field for field in fields if _admits_none(field.annotation) and not is_none(field.annotation)]
    if len(nullable) < _MIN_BOOL_PAYLOADS:
        return None
    for tag in fields:
        if not isinstance(tag.annotation, ast.Name) or tag.annotation.id != "bool":
            continue
        labels = [
            str(value.value)
            for arguments in bound
            if isinstance(value := arguments.get(tag.name), ast.Constant) and isinstance(value.value, bool)
        ]
        if len(labels) != len(bound) or set(labels) != {"False", "True"}:
            continue
        if dependents := _bool_group(nullable, labels, bound):
            return _Finding(tag.name, dependents)
    return None


def _bool_group(
    nullable: Sequence[_Field], labels: Sequence[str], bound: Sequence[Mapping[str, ast.expr]]
) -> tuple[_Dependent, ...]:
    for active, inactive in (("True", "False"), ("False", "True")):
        group = tuple(
            _Dependent(field.name, (active,))
            for field in nullable
            if {
                (label, _bool_payload_presence(field, arguments.get(field.name)))
                for label, arguments in zip(labels, bound, strict=True)
            }
            == {(active, True), (inactive, False)}
        )
        if len(group) >= _MIN_BOOL_PAYLOADS:
            return group
    return ()


def _bool_payload_presence(field: _Field, value: ast.expr | None) -> bool | None:
    if value is None:
        return False if is_none(field.default) else None
    if isinstance(value, ast.BoolOp | ast.IfExp | ast.NamedExpr):
        return None
    return not is_none(value)


def _dependents(
    fields: Sequence[_Field], tag: str, labels: Sequence[str], bound: Sequence[Mapping[str, ast.expr]]
) -> Iterator[_Dependent]:
    for field in fields:
        if field.name == tag or not (
            _admits_none(field.annotation) or (field.default is not None and _is_placeholder_default(field.default))
        ):
            continue
        supplied: set[str] = set()
        absent: set[str] = set()
        for label, arguments in zip(labels, bound, strict=True):
            value = arguments.get(field.name)
            (absent if value is None or _is_placeholder(value) else supplied).add(label)
        if (
            supplied
            and absent
            and not supplied & absent
            and not _keyed_by_constant(fields, {tag, field.name}, labels, bound)
        ):
            yield _Dependent(field.name, tuple(sorted(supplied)))


def _keyed_by_constant(
    fields: Sequence[_Field], skipped: AbstractSet[str], labels: Sequence[str], bound: Sequence[Mapping[str, ast.expr]]
) -> bool:
    for key in fields:
        if key.name in skipped:
            continue
        constants = [_constant(arguments.get(key.name)) for arguments in bound]
        tags: dict[str, str] = {}
        if all(
            constant is not None and tags.setdefault(constant, label) == label
            for constant, label in zip(constants, labels, strict=True)
        ):
            return True
    return False


def _constant(value: ast.expr | None) -> str | None:
    match value:
        case ast.Constant(value=str() | int()) if not isinstance(value.value, bool):
            return repr(value.value)
        case ast.Name(id=name) if name.lstrip("_").isupper():
            return name
        case ast.Attribute() if (member := _member(value)) is not None:
            return member
        case _:
            return None


def _is_placeholder_default(value: ast.expr) -> bool:
    if _is_placeholder(value):
        return True
    match value:
        case ast.Call(func=func, keywords=keywords) if _last_name(func) in {"field", "Field"}:
            return any(
                (keyword.arg == "default" and _is_placeholder(keyword.value))
                or (keyword.arg == "default_factory" and _last_name(keyword.value) in _EMPTY_FACTORIES)
                for keyword in keywords
            )
        case _:
            return False
