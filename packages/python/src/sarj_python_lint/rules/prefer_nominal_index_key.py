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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import enclosing_scope, root_name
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
    from sarj_python_lint.rules.no_nominal_rebrand import (
        _Brand,  # pyright: ignore[reportPrivateUsage] -- share the resolved NewType record.
    )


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
_GROUP_ADDS: Final = frozenset({"add", "append", "appendleft"})
_GROUP_MERGES: Final = frozenset({"extend", "extendleft", "insert", "update"})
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
                "`NewType` over the same carrier. Optional, union and unresolved fields abstain, and so does a mapping "
                "with any visible write whose key is not proven to be that same `NewType`."
            ),
            (
                "A function return annotation is checked only when the function returns the comprehension itself, and "
                "never for groups. Writes through another name for the mapping or group, and writes to an attribute from "
                "outside the class that declares it, are not seen. Names declared `global` or `nonlocal` are skipped."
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
            writes = list(_Writes(context, bindings.origins, declaration, grouped=element is not None).keys())
            stored = element if element is not None else mapping.value
            if (proof := _proven_key(writes, stored, annotation, sources)) is None or proof.brand.carrier != carrier:
                continue
            nominal = proof.brand.declaration.id
            findings.append(
                Diagnostic(
                    context.path,
                    annotation.lineno,
                    annotation.col_offset + 1,
                    self.code,
                    f"Entries are keyed by `{'.'.join(proof.path)}`, a `{nominal}`; declare the key as `{nominal}` "
                    f"instead of `{ast.unparse(mapping.key)}`.",
                    severity=Severity.ERROR,
                )
            )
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


@dataclass(frozen=True, slots=True)
class _Write:
    scope: ast.AST | None
    text: str
    path: tuple[str, ...]
    stable: bool


@dataclass(frozen=True, slots=True)
class _Proof:
    path: tuple[str, ...]
    brand: _Brand


def _proven_key(
    writes: Sequence[_Write], stored: ast.expr, annotation: ast.expr, sources: _AnnotatedSources
) -> _Proof | None:
    proofs: dict[tuple[ast.AST | None, str], _Proof] = {}
    for write in writes:
        if write.path and (brand := sources.field_brand(stored, write.path, annotation)) is not None:
            proofs[write.scope, write.text] = _Proof(write.path, brand)
    nominals = {(proof.brand.declaration_path, proof.brand.declaration.id) for proof in proofs.values()}
    if len(nominals) != 1 or any(
        (write.scope, write.text) not in proofs or not (write.path or write.stable) for write in writes
    ):
        return None
    return next(iter(proofs.values()), None)


@dataclass(frozen=True, slots=True)
class _Writes:
    context: PythonFileContext
    origins: AnnotationOrigins
    declaration: _Declaration
    grouped: bool

    def keys(self) -> Iterator[_Write]:
        declaration = self.declaration
        if declaration.target is None:
            for node in walk_ast(declaration.scope):
                if (
                    isinstance(node, ast.Return)
                    and node.value is not None
                    and _scope(node, self.context) is declaration.scope
                ):
                    yield from self._expression(node.value)
            return
        name = declaration.target.receiver if isinstance(declaration.target, _Attribute) else declaration.target
        if name in self.context.static_resource_provenance.external_bindings:
            return
        for node in walk_ast(self._region()):
            yield from self._node(node)

    def _region(self) -> ast.AST:
        scope = self.declaration.scope
        parent = self.context.parents.get(scope)
        return parent if isinstance(self.declaration.target, _Attribute) and isinstance(parent, ast.ClassDef) else scope

    def _node(self, node: ast.AST) -> Iterator[_Write]:
        match node:
            case ast.Assign(targets=targets, value=value):
                for target in targets:
                    yield from self._assigned(target, value)
            case ast.AnnAssign(target=target, value=ast.expr() as value) | ast.NamedExpr(target=target, value=value):
                yield from self._assigned(target, value)
            case (
                ast.AugAssign(target=ast.Subscript() as target)
                | ast.For(target=target)
                | ast.AsyncFor(target=target)
                | ast.withitem(optional_vars=ast.expr() as target)
            ):
                yield from self._assigned(target, None)
            case ast.AugAssign(target=mapping, value=value) if self._is_target(mapping):
                yield from self._expression(value)
            case ast.Call(func=ast.Attribute(value=receiver, attr=method), args=values, keywords=keywords):
                if self._is_target(receiver):
                    yield from self._mapping_call(method, [*values, *(keyword.value for keyword in keywords)])
                elif self.grouped and method in _GROUP_ADDS | _GROUP_MERGES:
                    single = len(values) == 1 and method in _GROUP_ADDS
                    yield from self._group_write(receiver, values[0] if single else None)
            case _:
                pass

    def _assigned(self, target: ast.expr, value: ast.expr | None) -> Iterator[_Write]:
        match target:
            case ast.Subscript(value=mapping, slice=key) if self._is_target(mapping):
                yield self._write(key, None if self.grouped else value)
            case ast.Tuple(elts=elements) | ast.List(elts=elements):
                for element in elements:
                    yield from self._assigned(element, None)
            case ast.Starred(value=element):
                yield from self._assigned(element, None)
            case _ if self._is_target(target):
                yield from self._expression(value if value is not None else target)
            case _:
                pass

    def _mapping_call(self, method: str, values: Sequence[ast.expr]) -> Iterator[_Write]:
        match method, values:
            case "setdefault", [key, *stored]:
                yield self._write(key, stored[0] if stored and not self.grouped else None)
            case "update", _:
                for value in values:
                    yield from self._expression(value)
            case _:
                pass

    def _group_write(self, group: ast.expr, stored: ast.expr | None) -> Iterator[_Write]:
        match group:
            case (
                ast.Subscript(value=mapping, slice=key)
                | ast.Call(func=ast.Attribute(value=mapping, attr="setdefault"), args=[key, *_])
            ) if self._is_target(mapping):
                yield self._write(key, stored)
            case _:
                pass

    def _expression(self, expression: ast.expr) -> Iterator[_Write]:
        match expression:
            case ast.DictComp(key=key, value=value, generators=generators):
                yield self._generated(key, value, generators)
            case ast.Call(
                func=constructor,
                args=[ast.GeneratorExp(elt=ast.Tuple(elts=[key, value]), generators=generators)],
                keywords=[],
            ) if (
                self.origins.builtin(constructor, "dict", expression)
                or self.origins.qualified(constructor, expression) == "builtins.dict"
            ):
                yield self._generated(key, value, generators)
            case ast.Dict(keys=keys, values=values):
                for key, value in zip(keys, values, strict=True):
                    yield self._write(key if key is not None else expression, None if self.grouped else value)
            case ast.Call(func=constructor, args=[], keywords=[]) if (
                self.origins.builtin(constructor, "dict", expression)
                or self.origins.qualified(constructor, expression) in _MAPPINGS
            ):
                pass
            case ast.Call(func=constructor, args=[_], keywords=[]) if (
                self.origins.qualified(constructor, expression) == "collections.defaultdict"
            ):
                pass
            case _:
                yield self._write(expression, None)

    def _generated(self, key: ast.expr, value: ast.expr, generators: Sequence[ast.comprehension]) -> _Write:
        stored = isinstance(value, ast.Name) and value.id in _generator_targets(generators)
        return self._write(key, value if stored and not self.grouped else None)

    def _write(self, key: ast.expr, stored: ast.expr | None) -> _Write:
        path = _own_path(key, stored.id) if isinstance(stored, ast.Name) else ()
        provenance = self.context.static_resource_provenance
        root = root_name(key)
        stable = root is not None and provenance.binding(root, key) is not None
        return _Write(provenance.scope(key), ast.unparse(key), path, stable)

    def _is_target(self, expression: ast.expr) -> bool:
        declaration = self.declaration
        match expression, declaration.target:
            case ast.Name(id=name), str() as target:
                return name == target and self._owner(name, expression) is self._owner(name, declaration.annotation)
            case ast.Attribute(value=ast.Name(id=receiver), attr=attribute), _Attribute() as target:
                if attribute != target.name:
                    return False
                owner = self._owner(receiver, expression)
                declared = self._owner(target.receiver, declaration.annotation)
                return (receiver == target.receiver and owner is declared) or (
                    (parent := self._instance_class(owner, receiver)) is not None
                    and parent is self._instance_class(declared, target.receiver)
                )
            case _:
                return False

    def _owner(self, name: str, at: ast.AST) -> ast.AST | None:
        provenance = self.context.static_resource_provenance
        first = scope = provenance.scope(at)
        while scope is not None:
            if name in provenance.bindings.get(scope, {}) and (scope is first or not isinstance(scope, ast.ClassDef)):
                return scope
            scope = provenance.scope(scope)
        return None

    def _instance_class(self, method: ast.AST | None, receiver: str) -> ast.ClassDef | None:
        match method:
            case ast.FunctionDef(args=arguments) | ast.AsyncFunctionDef(args=arguments):
                parent = self.context.parents.get(method)
                first = next(iter((*arguments.posonlyargs, *arguments.args)), None)
                static = any(isinstance(node, ast.Name) and node.id == "staticmethod" for node in method.decorator_list)
                return (
                    parent
                    if isinstance(parent, ast.ClassDef) and first is not None and first.arg == receiver and not static
                    else None
                )
            case _:
                return None


def _generator_targets(generators: Sequence[ast.comprehension]) -> set[str]:
    return {
        node.id
        for generator in generators
        for node in walk_ast(generator.target)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    }


def _own_path(key: ast.expr, stored: str) -> tuple[str, ...]:
    path: list[str] = []
    current = key
    while isinstance(current, ast.Attribute) and len(path) < _MAX_PATH:
        path.append(current.attr)
        current = current.value
    return tuple(reversed(path)) if isinstance(current, ast.Name) and current.id == stored else ()
