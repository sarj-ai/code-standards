import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_names import enclosing_scope
from sarj_python_lint.rules.no_nominal_rebrand import (
    _carrier_identity,  # pyright: ignore[reportPrivateUsage] -- share the NewType carrier identity.
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- reuse the scoped NewType resolver.
)
from sarj_python_lint.rules.no_optional_nominal_rewrap import (
    _AnnotatedSources,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party field resolver.
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins


_MAPPINGS: Final = frozenset(
    {
        "builtins.dict",
        "typing.Dict",
        "typing.Mapping",
        "typing.MutableMapping",
        "collections.abc.Mapping",
        "collections.abc.MutableMapping",
        "collections.OrderedDict",
        "collections.defaultdict",
        "typing.DefaultDict",
        "typing.OrderedDict",
    }
)
_GROUPS: Final = frozenset(
    {
        "typing.List",
        "typing.MutableSequence",
        "typing.MutableSet",
        "typing.Set",
        "collections.abc.MutableSequence",
        "collections.abc.MutableSet",
        "collections.deque",
        "typing.Deque",
    }
)
_GROUP_WRITES: Final = frozenset({"add", "append", "appendleft"})
_MAPPING_WORDS: Final = ("dict", "Dict", "Mapping")
_MAX_PATH: Final = 4
_PATH = "app/jobs.py"
_BAD = """\
from typing import NewType
from uuid import UUID

from pydantic import BaseModel

JobId = NewType("JobId", UUID)


class Job(BaseModel):
    id: JobId
    name: str


def index(jobs: list[Job]) -> dict[UUID, Job]:
    return {job.id: job for job in jobs}
"""


@final
class PreferNominalIndexKey(ProjectRule):
    id = "prefer-nominal-index-key"
    code = "SARJ603"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Key an index by the nominal type of the stored value's own identifier field.",
        rationale=(
            "A mapping declared `dict[UUID, Job]` whose keys are each stored job's `JobId` field erases the "
            "identifier's domain at the index: lookups then accept any UUID, and the raw key type spreads to every "
            "parameter that reads from the index, so another identifier of the same carrier passes unnoticed."
        ),
        remediation=(
            "Declare the key with the field's nominal type, for example `dict[JobId, Job]`, and carry that type "
            "through the parameters that look entries up."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks annotated variables and attributes and function return annotations declared as `dict`, "
                "`Dict`, `defaultdict`, `OrderedDict`, `Mapping` or `MutableMapping` with a bare `str`, `int` or "
                "`uuid.UUID` key and, as the value, one first-party class or a list, set or deque of it."
            ),
            (
                "Reports only when an entry is stored under an attribute path of the stored value itself, through a "
                "dictionary comprehension (`{job.id: job for job in jobs}`), a subscript assignment "
                "(`index[job.id] = job`), `setdefault(job.id, job)` or a write to its group "
                "(`groups[job.owner_id].append(job)`), and that path resolves through first-party class fields to a "
                "`NewType` over the same carrier. Optional, union and unresolved fields abstain."
            ),
            "Keys derived by a call, such as `str(job.id)`, and collections other than mappings are not checked.",
        ),
        examples={
            "index-erases-key": RuleExample(
                title="An index of jobs keys each job by its JobId but declares a UUID key",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "index-keeps-key": RuleExample(
                title="The index keeps the JobId key",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _BAD.replace("dict[UUID, Job]", "dict[JobId, Job]")},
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
            (tree := context.tree) is None
            or context.generated
            or not any(word in context.symbol_source for word in _MAPPING_WORDS)
        ):
            return []
        bindings = _NominalBindings(context, tree)
        sources = _AnnotatedSources(context, bindings)
        findings: list[Diagnostic] = []
        for declaration in _declarations(context):
            annotation = declaration.annotation
            mapping = _mapping(annotation, bindings.origins, context)
            if mapping is None or context.suppressions.is_suppressed(declaration.anchor.lineno, self.code):
                continue
            carrier = _carrier_identity(mapping.key, bindings.origins, annotation)
            element = _group_element(mapping.value, annotation, bindings.origins)
            paths = (
                _stored_key_paths(declaration, bindings.origins, context)
                if element is None
                else _grouped_key_paths(declaration)
            )
            for path in paths:
                brand = sources.field_brand(mapping.value if element is None else element, path, annotation)
                if brand is None or brand.carrier != carrier:
                    continue
                nominal = brand.declaration.id
                findings.append(
                    Diagnostic(
                        context.path,
                        annotation.lineno,
                        annotation.col_offset + 1,
                        self.code,
                        f"Entries are keyed by `{'.'.join(path)}`, a `{nominal}`; declare the key as `{nominal}` "
                        f"instead of `{ast.unparse(mapping.key)}`.",
                        severity=Severity.ERROR,
                    )
                )
                break
        return findings


@dataclass(frozen=True, slots=True)
class _Attribute:
    receiver: str
    name: str


@dataclass(frozen=True, slots=True)
class _Declaration:
    anchor: ast.stmt
    annotation: ast.expr
    scope: ast.AST
    target: str | _Attribute | None


@dataclass(frozen=True, slots=True)
class _Mapping:
    key: ast.expr
    value: ast.expr


def _declarations(context: PythonFileContext) -> Iterator[_Declaration]:
    for node in context.nodes(ast.AnnAssign):
        scope = _scope(node, context)
        match node.target:
            case ast.Name(id=name):
                yield _Declaration(node, node.annotation, scope, name)
            case ast.Attribute(value=ast.Name(id=receiver), attr=attribute):
                yield _Declaration(node, node.annotation, scope, _Attribute(receiver, attribute))
            case _:
                pass
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if function.returns is not None:
            yield _Declaration(function, function.returns, function, None)


def _scope(node: ast.AST, context: PythonFileContext) -> ast.AST:
    scope = enclosing_scope(context.parents, node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module))
    return scope if scope is not None else node


def _mapping(annotation: ast.expr, origins: AnnotationOrigins, context: PythonFileContext) -> _Mapping | None:
    match context.annotation_semantics.parse(annotation):
        case ast.Subscript(value=head, slice=ast.Tuple(elts=[key, value])) if (
            origins.builtin(head, "dict", annotation) or origins.qualified(head, annotation) in _MAPPINGS
        ):
            return _Mapping(key, value)
        case _:
            return None


def _group_element(value: ast.expr, annotation: ast.expr, origins: AnnotationOrigins) -> ast.expr | None:
    match value:
        case ast.Subscript(value=head, slice=ast.Name() | ast.Attribute() | ast.Constant() as element) if (
            origins.builtin(head, "list", annotation)
            or origins.builtin(head, "set", annotation)
            or origins.qualified(head, annotation) in _GROUPS
        ):
            return element
        case _:
            return None


def _stored_key_paths(
    declaration: _Declaration, origins: AnnotationOrigins, context: PythonFileContext
) -> Iterator[tuple[str, ...]]:
    if declaration.target is None:
        yield from _returned_mapping_paths(declaration.scope, origins, context)
        return
    if isinstance(declaration.anchor, ast.AnnAssign) and declaration.anchor.value is not None:
        yield from _mapping_expression_paths(declaration.anchor.value, origins)
    yield from _target_write_paths(declaration.scope, declaration.target, origins)


def _returned_mapping_paths(
    scope: ast.AST, origins: AnnotationOrigins, context: PythonFileContext
) -> Iterator[tuple[str, ...]]:
    for node in ast.walk(scope):
        if isinstance(node, ast.Return) and node.value is not None and _scope(node, context) is scope:
            yield from _mapping_expression_paths(node.value, origins)


def _target_write_paths(
    scope: ast.AST, target: str | _Attribute, origins: AnnotationOrigins
) -> Iterator[tuple[str, ...]]:
    for node in ast.walk(scope):
        match node:
            case ast.Assign(targets=[ast.Subscript(value=mapping, slice=key)], value=ast.Name(id=stored)) if _is_target(
                mapping, target
            ):
                yield from _own_path(key, stored)
            case ast.AugAssign(target=mapping, op=ast.BitOr(), value=value) if _is_target(mapping, target):
                yield from _mapping_expression_paths(value, origins)
            case ast.Call(
                func=ast.Attribute(value=mapping, attr="setdefault"), args=[key, ast.Name(id=stored)], keywords=[]
            ) if _is_target(mapping, target):
                yield from _own_path(key, stored)
            case ast.Call(func=ast.Attribute(value=mapping, attr="update"), args=[value], keywords=[]) if _is_target(
                mapping, target
            ):
                yield from _mapping_expression_paths(value, origins)
            case _:
                pass


def _grouped_key_paths(declaration: _Declaration) -> Iterator[tuple[str, ...]]:
    if (target := declaration.target) is None:
        return
    for node in ast.walk(declaration.scope):
        match node:
            case ast.Call(func=ast.Attribute(value=group, attr=method), args=[ast.Name(id=stored)], keywords=[]) if (
                method in _GROUP_WRITES
            ):
                pass
            case _:
                continue
        match group:
            case (
                ast.Subscript(value=mapping, slice=key)
                | ast.Call(func=ast.Attribute(value=mapping, attr="setdefault"), args=[key, _], keywords=[])
            ) if _is_target(mapping, target):
                yield from _own_path(key, stored)
            case _:
                pass


def _is_target(expression: ast.expr, target: str | _Attribute) -> bool:
    match expression, target:
        case ast.Name(id=name), str():
            return name == target
        case ast.Attribute(value=ast.Name(id=receiver), attr=attribute), _Attribute():
            return _Attribute(receiver, attribute) == target
        case _:
            return False


def _mapping_expression_paths(expression: ast.expr, origins: AnnotationOrigins) -> Iterator[tuple[str, ...]]:
    match expression:
        case ast.DictComp():
            yield from _comprehension_path(expression)
        case ast.Call(
            func=constructor,
            args=[ast.GeneratorExp(elt=ast.Tuple(elts=[key, ast.Name(id=stored)]), generators=generators)],
            keywords=[],
        ) if (
            origins.builtin(constructor, "dict", expression)
            or origins.qualified(constructor, expression) == "builtins.dict"
        ):
            if stored in _generator_targets(generators):
                yield from _own_path(key, stored)
        case _:
            pass


def _comprehension_path(comprehension: ast.DictComp) -> Iterator[tuple[str, ...]]:
    match comprehension:
        case ast.DictComp(value=ast.Name(id=stored), generators=generators) if stored in _generator_targets(generators):
            yield from _own_path(comprehension.key, stored)
        case _:
            pass


def _generator_targets(generators: Sequence[ast.comprehension]) -> set[str]:
    return {
        node.id
        for generator in generators
        for node in ast.walk(generator.target)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    }


def _own_path(key: ast.expr, stored: str) -> Iterator[tuple[str, ...]]:
    path: list[str] = []
    current = key
    while len(path) < _MAX_PATH:
        match current:
            case ast.Attribute(value=receiver, attr=name):
                path.append(name)
                current = receiver
            case ast.Name(id=root) if path and root == stored:
                yield tuple(reversed(path))
                return
            case _:
                return
