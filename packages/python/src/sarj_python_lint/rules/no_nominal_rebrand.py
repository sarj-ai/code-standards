from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
import sys
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import import_statements
from sarj_python_lint.rules._ast_names import root_name as _root_name
from sarj_python_lint.rules._domain_boundaries import NEW_TYPE_ORIGINS
from sarj_python_lint.rules._nominal_project import NominalScope, nominal_constructor_names, nominal_factory_call
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules._suppression_comments import scan_comments


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rules._nominal_project import NominalSource
    from sarj_python_lint.rules.no_optional_nominal_rewrap import (
        _AnnotatedSources,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party source resolver.
    )


_CARRIERS = frozenset({"int", "str", "bytes", "float", "complex", "object"})
_QUALIFIED_CARRIERS = frozenset({"uuid.UUID", *(f"builtins.{name}" for name in _CARRIERS)})
_SAFE_INSTANCE_DECORATORS = frozenset(
    {
        "functools.cached_property",
        "pydantic.computed_field",
        "pydantic.fields.computed_field",
        "typing.final",
        "typing.override",
        "typing_extensions.final",
        "typing_extensions.override",
    }
)
_EXAMPLE = (
    'from typing import NewType\n\nUserId = NewType("UserId", str)\nOrgId = NewType("OrgId", str)\n\n'
    "def user_key(organization: OrgId) -> UserId:\n    return UserId(organization)\n"
)
_REWRAP_EXAMPLE = (
    'from typing import NewType\n\nUserId = NewType("UserId", str)\n\n'
    "def user_key(user: UserId) -> UserId:\n    return UserId(user)\n"
)


@final
class NoNominalRebrand(ProjectRule):
    id = "no-nominal-rebrand"
    code = "SARJ608"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Preserve NewType identity across constructor calls.",
        rationale=(
            "NewType returns its argument unchanged at runtime. Converting directly between nominal types "
            "with a shared carrier can pass type checking and cross a domain boundary without validation."
        ),
        remediation="Keep the declared nominal type, or validate and translate the value at the domain boundary.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Checks direct declarations using typing.NewType or typing_extensions.NewType with supported builtin carriers, uuid.UUID or a same-module class. Both declarations must resolve in current or accessible first-party source.",
            "Reads the source type from first-party parameter, local, field and return annotations, including optional ones, or from a nested NewType call. A builtin conversion to the shared carrier, such as `str(value)`, does not hide the source type of a relabelled value. Unannotated third-party values, a NewType built on another NewType, unknown carriers and ambiguous bindings are skipped.",
            "Outside tests, also reports wrapping a value whose first-party parameter, field, local or call annotation already declares the same NewType, including through `Annotated` aliases; optional sources are left to SARJ782. The fix removes the wrap when the declaring annotation is in the same file, the call holds no comment, and it is not inside an f-string field.",
        ),
        examples={
            "organization-key-is-used-as-user-key": RuleExample(
                title="Keep organization and user keys distinct",
                outcome=ExampleOutcome.MATCH,
                files={"app/identities.py": _EXAMPLE},
                focus_path="app/identities.py",
                expected_count=1,
                public=True,
            ),
            "user-key-is-wrapped-again": RuleExample(
                title="Pass an existing user key unchanged",
                outcome=ExampleOutcome.MATCH,
                files={"app/identities.py": _REWRAP_EXAMPLE},
                focus_path="app/identities.py",
                expected_count=1,
                public=True,
                fixed_files={"app/identities.py": _REWRAP_EXAMPLE.replace("UserId(user)", "user")},
                scenario="redundant-wrap",
            ),
            "existing-user-key-is-passed-through": RuleExample(
                title="Return the user key that the caller already holds",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/identities.py": _REWRAP_EXAMPLE.replace("UserId(user)", "user")},
                focus_path="app/identities.py",
                expected_count=0,
                public=True,
                scenario="redundant-wrap",
            ),
            "user-key-is-created-from-raw-input": RuleExample(
                title="Introduce a user key from its raw carrier",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/identities.py": _EXAMPLE.replace("organization: OrgId", "organization: str")},
                focus_path="app/identities.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or (tree := context.tree) is None:
            return []
        bindings = _NominalBindings(context, tree)
        if not bindings.might_call_constructor():
            return []
        if "NewType" not in context.symbol_source and not bindings.imports_nominal_source():
            return []
        findings: list[Diagnostic] = []
        for call in context.nodes(ast.Call):
            if len(call.args) != 1 or call.keywords or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            [value] = call.args
            if not isinstance(value, ast.Name | ast.Attribute | ast.Call | ast.Await):
                continue
            message = bindings.rebrand_message(call.func, value)
            fixes: tuple[Fix, ...] = ()
            if message is None and not is_test_path(context.path):
                message = bindings.rewrap_message(call.func, value)
                if message is not None:
                    fixes = _unwrap_fix(context, call, value)
            if message is None:
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    call.lineno,
                    call.col_offset + 1,
                    self.code,
                    message,
                    severity=Severity.ERROR,
                    fixes=fixes,
                )
            )
        return findings


def _unwrap_fix(context: PythonFileContext, call: ast.Call, value: ast.expr) -> tuple[Fix, ...]:
    text = ast.get_source_segment(context.source, value)
    end_line, end_col = call.end_lineno, call.end_col_offset
    if text is None or end_line is None or end_col is None or value.lineno != value.end_lineno:
        return ()
    preceding = context.source_lines[call.lineno - 1].encode()[: call.col_offset].decode()
    following = context.source_lines[end_line - 1].encode()[end_col:].decode()
    if (
        _joins_a_word(preceding[-1:])
        or _joins_a_word(following[:1])
        or _in_formatted_field(context, call)
        or (
            end_line > call.lineno
            and any(call.lineno <= comment.line < end_line for comment in scan_comments(context.source))
        )
    ):
        return ()
    return (
        Fix(
            "Pass the value unchanged",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (
                TextEdit(
                    call.lineno,
                    call.col_offset + 1,
                    end_line,
                    end_col + 1,
                    f"({text})" if isinstance(value, ast.Await) else text,
                ),
            ),
        ),
    )


def _in_formatted_field(context: PythonFileContext, node: ast.AST) -> bool:
    while (parent := context.parents.get(node)) is not None and not isinstance(parent, ast.stmt):
        if isinstance(parent, ast.FormattedValue | ast.Interpolation):
            return True
        node = parent
    return False


def _joins_a_word(character: str) -> bool:
    return character == "_" or character.isalnum()


@dataclass(frozen=True, slots=True)
class _Brand:
    declaration: ast.Name
    carrier: str | ast.ClassDef
    declaration_path: Path


class _NominalBindings:
    def __init__(self, context: PythonFileContext, tree: ast.Module) -> None:
        self.context = context
        self._tree = tree
        self._modules: dict[Path, AnnotationOrigins] = {}

    @cached_property
    def origins(self) -> AnnotationOrigins:
        return AnnotationOrigins(self.context)

    @cached_property
    def _scope(self) -> NominalScope:
        context = self.context
        if not context.path.is_file():
            return NominalScope(())
        session = context.session
        return session.nominal_project.scope(context.path, session.first_party, project=session.project)

    @cached_property
    def _local_constructors(self) -> frozenset[str]:
        return nominal_constructor_names(self._tree)

    @cached_property
    def _absolute_path(self) -> Path:
        return self.context.path.resolve()

    @cached_property
    def _import_bindings(self) -> dict[str, list[tuple[ast.Import | ast.ImportFrom, ast.alias]]]:
        imports: dict[str, list[tuple[ast.Import | ast.ImportFrom, ast.alias]]] = defaultdict(list)
        for statement in import_statements(self._tree):
            for binding in statement.names:
                imports[binding.asname or binding.name.partition(".")[0]].append((statement, binding))
        return imports

    def might_call_constructor(self) -> bool:
        if self._local_constructors:
            return True
        if self.context.has_wildcard_import or self.context.dynamic_namespace or not self._import_bindings:
            return False
        source_text = self.context.symbol_source
        nominal_cache: dict[str, NominalSource | None] = {}
        checked_submodules: set[str] = set()
        return any(
            self._statement_matches_constructor(statement, source_text, checked_submodules, nominal_cache)
            for statement in import_statements(self._tree)
        )

    def _statement_matches_constructor(
        self,
        statement: ast.Import | ast.ImportFrom,
        source_text: str,
        checked_submodules: set[str],
        nominal_cache: dict[str, NominalSource | None],
    ) -> bool:
        if isinstance(statement, ast.ImportFrom):
            return self._import_from_matches_constructor(statement, source_text, checked_submodules, nominal_cache)
        return any(
            alias.name.partition(".")[0] not in sys.stdlib_module_names
            and self._module_or_submodule_matches(alias.name, source_text, checked_submodules, nominal_cache)
            for alias in statement.names
        )

    def _import_from_matches_constructor(
        self,
        statement: ast.ImportFrom,
        source_text: str,
        checked_submodules: set[str],
        nominal_cache: dict[str, NominalSource | None],
    ) -> bool:
        base = self._import_from_module(statement)
        if not base or base.partition(".")[0] in sys.stdlib_module_names:
            return False
        nominal = self._cached_nominal_source(base, nominal_cache)
        if nominal is not None and any(
            (alias.asname or alias.name) in source_text and alias.name in nominal.constructor_names
            for alias in statement.names
        ):
            return True
        return any(
            self._module_or_submodule_matches(f"{base}.{alias.name}", source_text, checked_submodules, nominal_cache)
            for alias in statement.names
        )

    def _cached_nominal_source(
        self, module: str, nominal_cache: dict[str, NominalSource | None]
    ) -> NominalSource | None:
        if module not in nominal_cache:
            nominal_cache[module] = self._nominal_source(module)
        return nominal_cache[module]

    def _import_from_module(self, statement: ast.ImportFrom) -> str | None:
        if not statement.level:
            return statement.module
        path = self._absolute_path
        if (module := self._scope.module_for(path)) is None:
            return None
        parts = module.split(".")
        if path.name != "__init__.py":
            parts.pop()
        if statement.level > len(parts):
            return None
        return ".".join((*parts[: len(parts) - statement.level + 1], statement.module or "")).rstrip(".")

    def _module_or_submodule_matches(
        self,
        prefix: str,
        source_text: str,
        checked_submodules: set[str],
        nominal_cache: dict[str, NominalSource | None],
    ) -> bool:
        for candidate in self._scope.modules_with_prefix(prefix):
            if candidate in checked_submodules:
                continue
            checked_submodules.add(candidate)
            if candidate != prefix and candidate.rpartition(".")[2] not in source_text:
                continue
            nominal = self._cached_nominal_source(candidate, nominal_cache)
            if nominal is not None and any(name in source_text for name in nominal.constructor_names):
                return True
        return False

    def imports_nominal_source(self) -> bool:
        for statement in import_statements(self._tree):
            for binding in statement.names:
                reference = ast.Name(id=binding.asname or binding.name, ctx=ast.Load())
                target = (
                    binding.name
                    if isinstance(statement, ast.Import)
                    else self._import_name(reference, binding, statement)
                )
                if target and (self._nominal_source(target) or self._nominal_source(target.rpartition(".")[0])):
                    return True
        return False

    def rebrand_message(self, constructor: ast.expr, value: ast.expr) -> str | None:
        if (target := self._constructor_brand(constructor)) is None:
            return None
        match value:
            case ast.Call(func=ast.Name(id=name) as cast, args=[inner], keywords=[]) if (
                target.carrier == f"builtins.{name}" and self.origins.builtin(cast, name, cast)
            ):
                source = self._source_brand(inner)
            case _:
                source = self._source_brand(value)
        if source is None or source.carrier != target.carrier or _same_declaration(source, target):
            return None
        return (
            f"`{target.declaration.id}` would relabel a `{source.declaration.id}` value. "
            "Validate and translate it at the domain boundary."
        )

    def _source_brand(self, value: ast.expr) -> _Brand | None:
        declared = (
            self.annotation_brand(value)
            if isinstance(value, ast.Name | ast.Attribute)
            else self._constructed_brand(value)
        )
        return declared or self._sources.possible_brand(value)

    def _constructed_brand(self, value: ast.expr) -> _Brand | None:
        return self._constructor_brand(value.func) if isinstance(value, ast.Call) else None

    def _constructor_brand(self, constructor: ast.expr) -> _Brand | None:
        if not self._possible_constructor(constructor):
            return None
        return self.brand(constructor, constructor, runtime=True)

    def rewrap_message(self, constructor: ast.expr, value: ast.expr) -> str | None:
        if (target := self._constructor_brand(constructor)) is None:
            return None
        constructed = self._constructed_brand(value)
        if not (constructed is not None and _same_declaration(constructed, target)) and not self._sources.carries(
            value, target.declaration
        ):
            return None
        return f"`{ast.unparse(value)}` is already a `{target.declaration.id}`; pass it unchanged."

    @cached_property
    def _sources(self) -> _AnnotatedSources:
        from sarj_python_lint.rules.no_optional_nominal_rewrap import (  # ruff: ignore[import-outside-top-level] -- that module imports this one.
            _AnnotatedSources,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party source resolver.
        )

        return _AnnotatedSources(self.context, self)

    def _possible_constructor(self, expression: ast.expr) -> bool:
        if isinstance(expression, ast.Name) and expression.id in self._local_constructors:
            return True
        root = _root_name(expression)
        if root is None:
            return False
        for statement, binding in self._import_bindings.get(root, ()):
            qualified = self._import_name(expression, binding, statement)
            if qualified is None:
                continue
            module, _, name = qualified.rpartition(".")
            source = self._nominal_source(module)
            if source is None:
                continue
            names = self._local_constructors if source.path == self._absolute_path else source.constructor_names
            if name in names:
                return True
        return False

    def annotation_brand(self, value: ast.Name | ast.Attribute) -> _Brand | None:
        annotation = self._value_annotation(value)
        if annotation is None:
            return None
        parsed = self.context.annotation_semantics.parse(annotation)
        return self.brand(parsed, annotation) if parsed is not None else None

    def brand(self, expression: ast.expr, at: ast.expr, *, runtime: bool = False) -> _Brand | None:
        root = _root_name(expression)
        provenance = self.origins.provenance
        if (
            root is None
            or provenance.wildcard
            or provenance.dynamic_namespace
            or root in provenance.external_bindings | provenance.mutated
            or self.origins.shadowed(root, at)
        ):
            return None
        binding = provenance.runtime_binding(root, at) if runtime else self.origins.binding(root, at)
        if isinstance(expression, ast.Name) and isinstance(binding, ast.Name):
            return _declared_brand(self.origins, binding, self._absolute_path)
        if isinstance(binding, ast.alias):
            return self._imported_brand(expression, binding)
        return None

    def _imported_brand(self, expression: ast.expr, binding: ast.alias) -> _Brand | None:
        qualified = self._import_name(expression, binding, self.context.parents.get(binding))
        if qualified is None:
            return None
        module, _, name = qualified.rpartition(".")
        context = self.context
        source = self._nominal_source(module)
        if source is None or source.tree is None:
            return None
        if source.path == self._absolute_path:
            origins = self.origins
        else:
            if name not in source.constructor_names:
                return None
            if source.path not in self._modules:
                self._modules[source.path] = AnnotationOrigins(
                    PythonFileContext(source.path, source.text, context.session)
                )
            origins = self._modules[source.path]
        declarations = origins.provenance.bindings.get(origins.context.tree, {}).get(name, ())
        if len(declarations) == 1 and isinstance(declarations[0], ast.Name):
            return _declared_brand(origins, declarations[0], source.path)
        return None

    def _nominal_source(self, module: str) -> NominalSource | None:
        if not module or module.partition(".")[0] in sys.stdlib_module_names:
            return None
        source = self._scope.get(module)
        return source if source is not None and "NewType" in source.text else None

    def _import_name(self, expression: ast.expr, binding: ast.alias, parent: ast.AST | None) -> str | None:
        if isinstance(parent, ast.ImportFrom) and parent.level:
            return self._relative_name(expression, parent, binding)
        return import_name_for_binding(expression, binding, parent)

    def _relative_name(self, expression: ast.expr, parent: ast.ImportFrom, binding: ast.alias) -> str | None:
        path = self._absolute_path
        if (module := self._scope.module_for(path)) is None:
            return None
        parts = module.split(".")
        if path.name != "__init__.py":
            parts.pop()
        if parent.level > len(parts):
            return None
        prefix = ".".join((*parts[: len(parts) - parent.level + 1], parent.module or "")).rstrip(".")
        return import_name_for_binding(expression, binding, ast.ImportFrom(module=prefix, names=[binding], level=0))

    def _value_annotation(self, value: ast.Name | ast.Attribute) -> ast.expr | None:
        if isinstance(value, ast.Name):
            binding = self.origins.provenance.runtime_binding(value.id, value)
            if isinstance(binding, ast.arg):
                arguments = self.context.parents.get(binding)
                unpacked = isinstance(arguments, ast.arguments) and binding in {arguments.vararg, arguments.kwarg}
                return None if unpacked else binding.annotation
            declaration = self.context.parents.get(binding) if binding is not None else None
            return declaration.annotation if isinstance(declaration, ast.AnnAssign) else None
        if not isinstance(value.value, ast.Name):
            return None
        owner = self._record_owner(value.value)
        if not isinstance(owner, ast.ClassDef):
            return None
        fields = self.origins.provenance.bindings.get(owner, {}).get(value.attr, ())
        if len(fields) != 1:
            return None
        field = self.context.parents.get(fields[0])
        return field.annotation if isinstance(field, ast.AnnAssign) else None

    def _record_owner(self, receiver: ast.Name) -> ast.AST | None:
        if (annotation := self._value_annotation(receiver)) is not None:
            members = [
                member
                for member in self.context.annotation_semantics.transparent_members(annotation)
                if not (isinstance(member, ast.Constant) and member.value is None)
            ]
            if len(members) == 1 and isinstance(members[0], ast.Name):
                return self.origins.binding(members[0].id, annotation)
            return None
        argument = self.origins.provenance.runtime_binding(receiver.id, receiver)
        arguments = self.context.parents.get(argument) if isinstance(argument, ast.arg) else None
        if not isinstance(arguments, ast.arguments):
            return None
        positional = [*arguments.posonlyargs, *arguments.args]
        method = self.context.parents.get(arguments)
        if (
            positional
            and positional[0] is argument
            and isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
            and all(self._is_safe_instance_decorator(decorator) for decorator in method.decorator_list)
        ):
            return self.context.parents.get(method)
        return None

    def _is_safe_instance_decorator(self, decorator: ast.expr) -> bool:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if (
            isinstance(target, ast.Name)
            and target.id == "property"
            and self.origins.builtin(target, "property", target)
        ):
            return True
        return self.origins.qualified(target, target) in _SAFE_INSTANCE_DECORATORS


def _same_declaration(source: _Brand, target: _Brand) -> bool:
    return (source.declaration_path, source.declaration.id, source.declaration.lineno) == (
        target.declaration_path,
        target.declaration.id,
        target.declaration.lineno,
    )


def _declared_brand(origins: AnnotationOrigins, binding: ast.Name, declaration_path: Path) -> _Brand | None:
    provenance = origins.provenance
    if provenance.wildcard or provenance.dynamic_namespace or binding.id in provenance.external_bindings:
        return None
    declaration = origins.context.parents.get(binding)
    if declaration is None or origins.context.parents.get(declaration) is not origins.context.tree:
        return None
    factory_call = nominal_factory_call(declaration)
    if factory_call is None:
        return None
    target, factory, carrier = factory_call
    if target is not binding or origins.qualified(factory, factory) not in NEW_TYPE_ORIGINS:
        return None
    resolved = _carrier_identity(carrier, origins)
    return _Brand(binding, resolved, declaration_path) if resolved is not None else None


def _carrier_identity(
    carrier: ast.expr, origins: AnnotationOrigins, at: ast.expr | None = None
) -> str | ast.ClassDef | None:
    at = at or carrier
    qualified = origins.qualified(carrier, at)
    if qualified is not None and qualified in _QUALIFIED_CARRIERS:
        return qualified
    match carrier:
        case ast.Name(id=name) if name in _CARRIERS and origins.builtin(carrier, name, at):
            return f"builtins.{name}"
        case ast.Name(id=name) if isinstance(owner := origins.binding(name, at), ast.ClassDef):
            return owner if origins.context.parents.get(owner) is origins.context.tree else None
        case _:
            return None
