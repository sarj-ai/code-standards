from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._checker_only_names import is_unshadowed
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._literal_alias_suggestion import suggest_literal_aliases
from sarj_python_lint.rules._literal_domains import (
    InlineLiteral,
    LiteralAlias,
    LiteralDomainIndex,
    inline_literals,
    literal_aliases,
    string_literal_members,
)
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules.no_discarded_tagged_outcome import (
    _Function,  # pyright: ignore[reportPrivateUsage] -- reuse the shared function AST alias.
)
from sarj_python_lint.rules.prefer_read_only_container_parameter import (
    _has_future_annotations,  # pyright: ignore[reportPrivateUsage] -- reuse future-annotations detector.
    _HeadImport,  # pyright: ignore[reportPrivateUsage] -- reuse retained-import record.
    _retained_import_use,  # pyright: ignore[reportPrivateUsage] -- reuse retained-import guard.
    _top_level_statement,  # pyright: ignore[reportPrivateUsage] -- reuse enclosing top-level statement lookup.
)
from sarj_python_lint.rules.prefer_read_only_mapping_constant import (
    _comment_inside_head,  # pyright: ignore[reportPrivateUsage] -- reuse AST-span comment guard.
    _comment_positions,  # pyright: ignore[reportPrivateUsage] -- reuse physical-line comment tokenizer.
    _has_bom_on_head_line,  # pyright: ignore[reportPrivateUsage] -- reuse line-1 UTF-8 BOM guard.
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_rule_contracts import DiagnosticSeverity

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._literal_domains import DomainDeclaration
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance
    from sarj_python_lint.rules.prefer_read_only_mapping_constant import (
        _CommentPosition,  # pyright: ignore[reportPrivateUsage] -- reuse physical-line comment coordinate record.
    )


_INLINE_MESSAGE = "Name this Literal domain with a `type` alias and reuse it instead of inlining it."
_MIN_LITERAL_MEMBERS: Final = 2
_MIN_MEMBERS_FOR_DIFFERENT_NAMES = 3
_ANNOTATION_INTROSPECTION_NAMES: Final = frozenset(
    {
        "__annotations__",
        "__annotate__",
        "__annotate_func__",
        "get_type_hints",
        "get_annotations",
        "annotationlib",
    }
)
_RUNTIME_SCHEMA_PARAM_MARKERS: Final = frozenset(
    {"Body", "Cookie", "Depends", "Field", "File", "Form", "Header", "Path", "Query", "Security"}
)
_EXISTING_ALIAS_BAD: Final = """\
from typing import Literal

type DeliveryMode = Literal["express", "standard"]


def format_delivery(mode: Literal["express", "standard"]) -> str:
    selected: Literal["standard", "express"] = mode
    return selected
"""
_EXISTING_ALIAS_GOOD: Final = """\
from typing import Literal

type DeliveryMode = Literal["express", "standard"]


def format_delivery(mode: DeliveryMode) -> str:
    selected: DeliveryMode = mode
    return selected
"""


@dataclass(frozen=True, slots=True)
class _LiteralMember:
    kind: type
    value: str | bytes | bool | int | None


@dataclass(frozen=True, slots=True)
class _InlineFinding:
    literal: InlineLiteral
    message: str


@dataclass(frozen=True, slots=True)
class _ModuleAlias:
    name: str
    target: ast.Name
    value: ast.Subscript
    members: frozenset[_LiteralMember]
    end_line: int


@dataclass(frozen=True, slots=True)
class _AliasDeclaration:
    name: str
    target: ast.Name
    value: ast.expr
    end_line: int
    is_generic: bool
    requires_runtime_literal: bool


@dataclass(frozen=True, slots=True)
class _EligibleFix:
    node: ast.Subscript
    alias_name: str
    head_import: _HeadImport


@dataclass(frozen=True, slots=True)
class _FixEnvironment:
    context: PythonFileContext
    tree: ast.Module
    provenance: ResourceProvenance
    unique_aliases: Mapping[frozenset[_LiteralMember], _ModuleAlias]
    comments: tuple[_CommentPosition, ...]
    handed_out: frozenset[str]
    has_future: bool


@dataclass(frozen=True, slots=True)
class _ProjectDomains:
    local: LiteralDomainIndex | None = None
    dependencies: LiteralDomainIndex | None = None


_NO_PROJECT_DOMAINS = _ProjectDomains()


@dataclass(frozen=True, slots=True)
class _ImportReach:
    modules: frozenset[str]
    symbols: frozenset[tuple[str, str]]

    def reaches(self, declaration: DomainDeclaration) -> bool:
        owner = declaration.name.partition(".")[0]
        return declaration.module in self.modules or (declaration.module, owner) in self.symbols


def _import_reach(context: PythonFileContext) -> _ImportReach:
    targets = [target for target in context.module_imports.bindings.values() if target.symbol is not None]
    modules = frozenset(target.module for target in targets)
    session = context.session
    scope = session.nominal_project.scope(context.path, session.first_party, project=session.project)
    symbols = {(target.module, target.symbol) for target in targets if target.symbol is not None}
    for module in modules:
        if (source := scope.get(module)) is not None and source.tree is not None:
            symbols.update(
                (target.module, target.symbol)
                for target in source.imports.bindings.values()
                if target.symbol is not None
            )
    return _ImportReach(modules, frozenset(symbols))


def _project_domains(
    context: PythonFileContext,
    member_sets: frozenset[frozenset[str]],
    *,
    include_tests: bool,
) -> _ProjectDomains:
    session = context.session
    owner = distribution_root(context.path, facts=session.first_party)
    root = session.first_party.project_root(context.path)
    if owner is None or root is None:
        return _NO_PROJECT_DOMAINS
    if session.project is None:
        return _ProjectDomains(
            local=session.nominal_project.literal_domains_for_members(owner, member_sets, include_tests=include_tests),
            dependencies=session.nominal_project.literal_dependency_domains_for_members(
                owner, root, member_sets, include_tests=include_tests
            ),
        )
    return _ProjectDomains(
        local=session.nominal_project.literal_domains_for_members(
            owner, member_sets, include_tests=include_tests, unit_lookup=session.project.unit
        ),
        dependencies=session.nominal_project.literal_dependency_domains_for_members(
            owner, root, member_sets, include_tests=include_tests, unit_lookup=session.project.unit
        ),
    )


def _inline_advice(
    literals: Sequence[InlineLiteral], aliases: Sequence[LiteralAlias], domains: _ProjectDomains, module_path: Path
) -> Iterator[_InlineFinding]:
    inline_sets = [(item, _literal_set(item.node)) for item in literals]
    counts = Counter(members for _, members in inline_sets if len(members) > 1)
    local_aliases = {alias.members for alias in aliases}
    for item, members in inline_sets:
        strings = string_literal_members(item.node)
        if strings is not None and (
            message := _inline_message(strings, module_path, domains.local, domains.dependencies)
        ):
            yield _InlineFinding(item, message)
        elif counts[members] > 1 or strings in local_aliases or _repeated_in_project(strings, domains):
            yield _InlineFinding(item, _INLINE_MESSAGE)


def _repeated_in_project(members: frozenset[str] | None, domains: _ProjectDomains) -> bool:
    if members is None:
        return False
    return sum(index.inline.get(members, 0) for index in (domains.local, domains.dependencies) if index is not None) > 1


def _inline_message(members: frozenset[str], path: Path, *indexes: LiteralDomainIndex | None) -> str | None:
    for domains in indexes:
        if domains is None:
            continue
        aliases = [
            alias
            for alias in domains.aliases.get(members, [])
            if alias.path == path or (not alias.name.startswith("_") and not is_test_path(alias.path))
        ]
        if len(aliases) == 1:
            alias = aliases[0]
            return f"Reuse the existing Literal alias `{alias.name}` from `{alias.module}` instead of inlining this domain."
    return None


def _literal_set(node: ast.Subscript) -> frozenset[str]:
    if not isinstance(node.slice, ast.Tuple):
        return frozenset()
    members = node.slice.elts
    if not all(
        (isinstance(member, ast.Constant) and type(member.value) in {str, bytes, bool, int, type(None)})
        or (
            isinstance(member, ast.UnaryOp)
            and isinstance(member.op, ast.USub)
            and isinstance(member.operand, ast.Constant)
            and type(member.operand.value) is int
        )
        for member in members
    ):
        return frozenset()
    return frozenset(ast.unparse(member) for member in members)


def _alias_message(
    alias: LiteralAlias, path: Path, domains: LiteralDomainIndex | None, *, dependency: bool = False
) -> str | None:
    if domains is None:
        return None
    peers = [
        peer
        for peer in domains.aliases.get(alias.members, [])
        if (peer.path != path or peer.name != alias.name)
        and (len(alias.members) >= _MIN_MEMBERS_FOR_DIFFERENT_NAMES or peer.name == alias.name)
    ]
    if len(peers) == 1 and (dependency or peers[0].path < path):
        peer = peers[0]
        return f"This Literal alias repeats `{peer.name}` from `{peer.module}`. Reuse one shared alias."
    if not peers and len(enums := domains.enums.get(alias.members, [])) == 1 and enums[0].name == alias.name:
        enum = enums[0]
        return f"This Literal alias mirrors `{enum.name}` from `{enum.module}`. Share one declaration of the domain."
    return None


def _repeats_project_domain(alias: LiteralAlias, path: Path, reach: _ImportReach, domains: _ProjectDomains) -> bool:
    return any(
        len(alias.members) >= _MIN_MEMBERS_FOR_DIFFERENT_NAMES or peer.name == alias.name
        for index in (domains.local, domains.dependencies)
        if index is not None
        for peer in index.aliases.get(alias.members, [])
    ) or bool(
        _alias_message(alias, path, domains.local)
        or _alias_message(alias, path, domains.dependencies, dependency=True)
        or _imported_copy(alias, path, reach, domains.local, domains.dependencies)
    )


def _imported_copy(
    alias: LiteralAlias, path: Path, reach: _ImportReach, *indexes: LiteralDomainIndex | None
) -> str | None:
    for domains in indexes:
        if domains is None:
            continue
        if message := (
            _reached_alias(alias, path, reach, domains)
            or _reached_enum(alias, reach, domains)
            or _reached_field(alias, path, reach, domains)
        ):
            return message
    return None


def _reached_alias(alias: LiteralAlias, path: Path, reach: _ImportReach, domains: LiteralDomainIndex) -> str | None:
    for peer in domains.aliases.get(alias.members, []):
        if (peer.path != path or peer.name != alias.name) and reach.reaches(peer):
            return f"This Literal alias repeats `{peer.name}` from `{peer.module}`. Reuse one shared alias."
    return None


def _reached_enum(alias: LiteralAlias, reach: _ImportReach, domains: LiteralDomainIndex) -> str | None:
    for enum in domains.enums.get(alias.members, []):
        if reach.reaches(enum):
            return (
                f"This Literal alias mirrors `{enum.name}` from `{enum.module}`. Share one declaration of the domain."
            )
    return None


def _reached_field(alias: LiteralAlias, path: Path, reach: _ImportReach, domains: LiteralDomainIndex) -> str | None:
    for field in domains.fields.get(alias.members, []):
        if field.path != path and reach.reaches(field):
            return (
                f"This Literal alias repeats the Literal of `{field.name}` from `{field.module}`. "
                "Name that domain once beside the field and reuse it."
            )
    return None


@final
class PreferNamedLiteralAlias(Rule):
    id = "prefer-named-literal-alias"
    code = "SARJ586"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Name repeated multi-member Literal sets with a reusable type alias.",
        rationale=(
            "An inline multi-member Literal is an anonymous domain. Each copy drifts independently, "
            "and readers cannot tell which annotations share one closed set of values. The same drift "
            "can happen when separate aliases or an Enum describe the same domain."
        ),
        remediation=(
            "Reuse the existing declaration when it expresses the same domain. Otherwise declare "
            '`type Reason = Literal["a", "b"]` once and annotate with `Reason` everywhere the domain is used.'
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Parameter, return and variable annotations are checked; casts and other runtime expressions are not.",
            "Inline advice requires another use of the same constant set in the module, another inline use of the same string set in a production module of the distribution or its declared dependencies (nested in unions, Annotated and container arguments included), or a matching Literal alias. Single-use and single-member Literals are accepted inline. Inline domains are errors; aliases that duplicate another alias or an enum are warnings.",
            "Project matches require explicit string members and omit generated sources.",
            "Across distributions, only public declarations in unambiguous, declared runtime dependencies are suggested.",
            "Private and test-only aliases are suggested only within their defining module.",
            "HTTP method vocabularies are excluded from cross-distribution matches.",
            (
                "Aliases in different modules must share a name or at least three members, unless the alias's module "
                "imports from the other declaration's module or imports a module that imports that declaration. "
                "Ambiguous matches are omitted."
            ),
            (
                "An enum and an alias must share a name as well as their full value set, unless the alias's module "
                "reaches the enum through its imports in the same way."
            ),
            (
                "An alias that repeats the Literal annotation of a class field is reported only when its module "
                "imports from the field's module or imports the class."
            ),
            (
                "Safe autofix replaces an unquoted inline `Literal[...]` subscript with a unique, non-generic "
                "`Literal` alias already declared in the same module with the exact same constant member set. "
                "It applies only to parameter, return, and local variable annotations inside plain undecorated "
                "functions (outside classes, Pydantic models/dataclasses, FastAPI routes/dependencies, `TypedDict`, "
                "and stdlib `@dataclass`), when the alias is declared earlier in the module or "
                "`from __future__ import annotations` is active and is unshadowed (including PEP 695 type "
                "parameters). A parameter or return of a function that the file passes on, for example as an agent tool, "
                "keeps its `Literal` when the alias is a `type` statement, is declared below the function or lists the members in another order, "
                "because a framework that reads the signature would fail or write another JSON schema. Duplicate-alias warnings, inline domains without a matching same-module alias, "
                "single-use `Literal` imports that would become unused, comments inside the `Literal[...]` span, "
                "wildcard or dynamic namespaces, and modules inspecting `__annotations__`, `get_type_hints`, "
                "`get_annotations`, or `inspect.signature` remain manual."
            ),
            (
                "A suggestion, never applied by a bulk fix, declares one new alias above the first use when a module "
                "repeats an identical unquoted `Literal[...]` that none of its assignments or `type` statements names, "
                "and uses it in every repeated annotation. Every repeat must annotate the same parameter, field, "
                "variable or function name, ignoring outer underscores. A vague name such as `mode` is prefixed with "
                "the leading words its classes or functions share. The author confirms the name, that the repeats "
                "share one meaning, and that the new module name does not clash with a wildcard importer or a submodule; "
                "only the edited file is checked for a clash. The alias is a plain assignment because Pydantic writes a `type` alias to `$defs` "
                "and so changes the JSON schema."
            ),
        ),
        examples={
            "inline-literal-domain": RuleExample(
                title="A parameter repeats an anonymous Literal domain",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/errors.py": "from typing import Literal\n\n\n"
                    "class FallbackError(RuntimeError):\n"
                    '    def __init__(self, reason: Literal["unavailable", "failed"]) -> None:\n'
                    "        super().__init__(reason)\n"
                    '        self.reason: Literal["unavailable", "failed"] = reason\n'
                },
                focus_path="app/errors.py",
                expected_count=2,
                public=True,
            ),
            "named-literal-domain": RuleExample(
                title="Annotations share one named Literal alias",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/errors.py": "from typing import Literal\n\n"
                    'type FallbackReason = Literal["unavailable", "failed"]\n\n\n'
                    "class FallbackError(RuntimeError):\n"
                    "    def __init__(self, reason: FallbackReason) -> None:\n"
                    "        super().__init__(reason)\n"
                    "        self.reason: FallbackReason = reason\n"
                },
                focus_path="app/errors.py",
                expected_count=0,
                public=True,
            ),
            "existing-literal-alias": RuleExample(
                scenario="existing-literal-alias",
                title="A plain function repeats a Literal domain that already has a module alias",
                outcome=ExampleOutcome.MATCH,
                files={"app/delivery.py": _EXISTING_ALIAS_BAD},
                focus_path="app/delivery.py",
                expected_count=2,
                public=True,
                fixed_files={"app/delivery.py": _EXISTING_ALIAS_GOOD},
            ),
            "existing-literal-alias-reused": RuleExample(
                scenario="existing-literal-alias",
                title="The function reuses the existing module Literal alias",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/delivery.py": _EXISTING_ALIAS_GOOD},
                focus_path="app/delivery.py",
                expected_count=0,
                public=True,
            ),
            "duplicate-literal-domain": RuleExample(
                title="Separate modules declare the same Literal domain",
                outcome=ExampleOutcome.MATCH,
                files={
                    "pyproject.toml": '[project]\nname = "example"\n',
                    "app/cards.py": 'from typing import Literal\ntype CardKind = Literal["charge", "debit", "prepaid"]\n',
                    "app/config.py": 'from typing import Literal\ntype CardKindName = Literal["prepaid", "charge", "debit"]\n',
                },
                focus_path="app/config.py",
                expected_count=1,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if "Literal" not in context.source or context.generated or context.tree is None:
            return []
        imports = context.module_imports
        aliases = literal_aliases(context.tree, imports)
        inline = list(inline_literals(context.tree, imports))
        needed_members = _needed_literal_members(aliases, inline)
        domains = (
            _project_domains(context, needed_members, include_tests=bool(aliases) or is_test_path(context.path))
            if needed_members
            else _NO_PROJECT_DOMAINS
        )
        module_path = context.path.resolve().with_suffix(".py")
        visible_inline = [
            finding
            for finding in _inline_advice(inline, aliases, domains, module_path)
            if not context.suppressions.is_suppressed(finding.literal.location.lineno, self.code)
        ]
        planned = {
            **self._plan_new_aliases(visible_inline, inline, context),
            **_plan_fixes(visible_inline, context, context.tree),
        }
        diagnostics = [
            self._diagnostic(
                context,
                finding.literal.location,
                finding.message,
                Severity.ERROR,
                fixes=planned.get(id(finding.literal.node), ())
                if finding.literal.location is finding.literal.node
                else (),
            )
            for finding in visible_inline
        ]
        if domains.local is not None and aliases:
            reach = _import_reach(context)
            diagnostics.extend(
                self._diagnostic(context, alias.node, message, Severity.WARNING)
                for alias in aliases
                if not context.suppressions.is_suppressed(alias.node.lineno, self.code)
                and (
                    message := _alias_message(alias, module_path, domains.local)
                    or _alias_message(alias, module_path, domains.dependencies, dependency=True)
                    or _imported_copy(alias, module_path, reach, domains.local, domains.dependencies)
                )
                is not None
            )
        return diagnostics

    def _plan_new_aliases(
        self,
        findings: Sequence[_InlineFinding],
        inline: Sequence[InlineLiteral],
        context: PythonFileContext,
    ) -> Mapping[int, tuple[Fix, ...]]:
        if context.tree is None or not _module_supports_autofix(findings, context):
            return {}
        comments = _comment_positions(context.source)
        if comments is None:
            return {}
        declared = _declared_literal_sets(context)
        fixable = frozenset(
            id(finding.literal.node)
            for finding in findings
            if finding.message == _INLINE_MESSAGE
            and _literal_members(finding.literal.node) not in declared
            and not _comment_inside_head(finding.literal.node, comments)
        )
        if not fixable:
            return {}
        suggestions = suggest_literal_aliases(context, context.tree, _grouped_by_members(inline), fixable=fixable)
        new_aliases = {
            key: LiteralAlias(suggestion.name, suggestion.anchor, members)
            for key, suggestion in suggestions.items()
            if (members := string_literal_members(suggestion.anchor)) is not None
        }
        if not new_aliases:
            return {key: (suggestion.fix,) for key, suggestion in suggestions.items()}
        domains = _project_domains(
            context, frozenset(alias.members for alias in new_aliases.values()), include_tests=True
        )
        module_path = context.path.resolve().with_suffix(".py")
        reach = _import_reach(context)
        return {
            key: (suggestion.fix,)
            for key, suggestion in suggestions.items()
            if (alias := new_aliases.get(key)) is None
            or not _repeats_project_domain(alias, module_path, reach, domains)
        }

    def _diagnostic(
        self,
        context: PythonFileContext,
        node: ast.expr,
        message: str,
        severity: DiagnosticSeverity,
        *,
        fixes: tuple[Fix, ...] = (),
    ) -> Diagnostic:
        return Diagnostic(
            path=context.path,
            line=node.lineno,
            col=node.col_offset + 1,
            code=self.code,
            message=message,
            severity=severity,
            fixes=fixes,
        )


def _needed_literal_members(
    aliases: Sequence[LiteralAlias], inline: Sequence[InlineLiteral]
) -> frozenset[frozenset[str]]:
    members = {alias.members for alias in aliases}
    for item in inline:
        if (strings := string_literal_members(item.node)) is not None:
            members.add(strings)
    return frozenset(members)


def _plan_fixes(
    findings: Sequence[_InlineFinding], context: PythonFileContext, tree: ast.Module
) -> Mapping[int, tuple[Fix, ...]]:
    if (env := _build_fix_environment(findings, context, tree)) is None:
        return {}
    eligible = [
        candidate
        for finding in findings
        if finding.literal.location is finding.literal.node
        and (candidate := _eligible_fix(finding.literal.node, env)) is not None
    ]
    if not eligible:
        return {}
    rewritten_roots = frozenset(
        id(candidate.head_import.root) for candidate in eligible if candidate.head_import.root is not None
    )
    digest = python_source_hash(context.source)
    planned: dict[int, tuple[Fix, ...]] = {}
    for candidate in eligible:
        if not _retained_import_use(candidate.head_import, context, env.provenance, rewritten_roots):
            continue
        node = candidate.node
        if node.end_lineno is None or node.end_col_offset is None:
            continue
        edit = TextEdit(
            node.lineno, node.col_offset + 1, node.end_lineno, node.end_col_offset + 1, candidate.alias_name
        )
        planned[id(node)] = (Fix(f"Use `{candidate.alias_name}`", AutofixPolicy.SAFE, digest, (edit,)),)
    return planned


def _build_fix_environment(
    findings: Sequence[_InlineFinding], context: PythonFileContext, tree: ast.Module
) -> _FixEnvironment | None:
    if (
        not _module_supports_autofix(findings, context)
        or (comments := _comment_positions(context.source)) is None
        or not (unique_aliases := _unique_module_aliases(tree, context))
    ):
        return None
    return _FixEnvironment(
        context=context,
        tree=tree,
        provenance=context.resource_provenance,
        unique_aliases=unique_aliases,
        comments=comments,
        handed_out=_handed_out_names(context),
        has_future=_has_future_annotations(tree),
    )


def _module_supports_autofix(findings: Sequence[_InlineFinding], context: PythonFileContext) -> bool:
    return (
        bool(findings)
        and not context.has_wildcard_import
        and not context.dynamic_namespace
        and not _has_annotation_introspection(context)
    )


def _eligible_fix(node: ast.Subscript, env: _FixEnvironment) -> _EligibleFix | None:
    if not _has_fixable_span(node, env):
        return None
    alias = _matching_alias(node, env)
    function = _enclosing_plain_function(node, env.context, env.tree) if alias is not None else None
    if (
        alias is None
        or function is None
        or not _alias_usable_at(alias, function, env)
        or not _keeps_json_schema(node, alias, function, env)
        or (head_import := _literal_head_import(node, function, env)) is None
    ):
        return None
    return _EligibleFix(node, alias.name, head_import)


def _keeps_json_schema(node: ast.Subscript, alias: _ModuleAlias, function: _Function, env: _FixEnvironment) -> bool:
    if function.name not in env.handed_out or isinstance(
        _verified_annotation_owner(node, env.context.parents), ast.AnnAssign
    ):
        return True
    return (
        alias.end_line < function.lineno
        and not isinstance(env.context.parents.get(alias.target), ast.TypeAlias)
        and ast.compare(node.slice, alias.value.slice)
    )


def _alias_usable_at(alias: _ModuleAlias, function: _Function, env: _FixEnvironment) -> bool:
    return _alias_declared_in_time(alias, function, env) and is_unshadowed(alias.name, function, env.context, env.tree)


def _has_fixable_span(node: ast.Subscript, env: _FixEnvironment) -> bool:
    return (
        node.end_lineno is not None
        and node.end_col_offset is not None
        and not _has_bom_on_head_line(node, env.context.source)
        and not _comment_inside_head(node, env.comments)
    )


def _matching_alias(node: ast.Subscript, env: _FixEnvironment) -> _ModuleAlias | None:
    members = _literal_members(node)
    return env.unique_aliases.get(members) if members is not None else None


def _alias_declared_in_time(alias: _ModuleAlias, function: _Function, env: _FixEnvironment) -> bool:
    if env.has_future:
        return True
    top_level = _top_level_statement(function, env.context, env.tree)
    return top_level is not None and alias.end_line < top_level.lineno


def _literal_members(node: ast.Subscript) -> frozenset[_LiteralMember] | None:
    if not isinstance(node.slice, ast.Tuple) or len(node.slice.elts) < _MIN_LITERAL_MEMBERS:
        return None
    members: set[_LiteralMember] = set()
    for element in node.slice.elts:
        if (member := _literal_member(element)) is None:
            return None
        members.add(member)
    return frozenset(members) if len(members) >= _MIN_LITERAL_MEMBERS else None


def _literal_member(element: ast.expr) -> _LiteralMember | None:
    match element:
        case ast.Constant(value=value) if isinstance(value, str | bytes | bool | int) or value is None:
            return _LiteralMember(type(value), value)
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() as value)) if not isinstance(value, bool):
            return _LiteralMember(int, -value)
        case _:
            return None


def _grouped_by_members(literals: Sequence[InlineLiteral]) -> tuple[Sequence[InlineLiteral], ...]:
    groups: defaultdict[frozenset[_LiteralMember], list[InlineLiteral]] = defaultdict(list)
    for literal in literals:
        if (members := _literal_members(literal.node)) is not None:
            groups[members].append(literal)
    return tuple(groups.values())


def _declared_literal_sets(context: PythonFileContext) -> frozenset[frozenset[_LiteralMember]]:
    declared: set[frozenset[_LiteralMember]] = set()
    for statement in context.nodes(ast.TypeAlias, ast.Assign, ast.AnnAssign):
        value = statement.value
        if isinstance(value, ast.Subscript) and (members := _literal_members(value)) is not None:
            declared.add(members)
    return frozenset(declared)


def _unique_module_aliases(
    tree: ast.Module, context: PythonFileContext
) -> Mapping[frozenset[_LiteralMember], _ModuleAlias]:
    counts: Counter[frozenset[_LiteralMember]] = Counter()
    candidates: dict[frozenset[_LiteralMember], _ModuleAlias] = {}
    inventory = context.binding_inventory
    module_bindings = inventory.bindings.get(tree, {})
    for statement in tree.body:
        declaration = _alias_declaration(statement, context)
        if declaration is None:
            _count_nested_module_aliases(statement, context, counts)
            continue
        import_index = context.imports if declaration.requires_runtime_literal else context.annotation_imports
        if (
            not isinstance(declaration.value, ast.Subscript)
            or not import_index.resolves(declaration.value.value, sources=TYPING_SOURCES, symbol="Literal")
            or (members := _literal_members(declaration.value)) is None
        ):
            continue
        counts[members] += 1
        if declaration.is_generic:
            continue
        bindings = module_bindings.get(declaration.name, ())
        if (
            len(bindings) != 1
            or bindings[0] is not declaration.target
            or declaration.name in inventory.external_bindings
            or declaration.name in inventory.mutated
        ):
            continue
        candidates[members] = _ModuleAlias(
            declaration.name, declaration.target, declaration.value, members, declaration.end_line
        )
    return {members: alias for members, alias in candidates.items() if counts[members] == 1}


def _alias_declaration(statement: ast.stmt, context: PythonFileContext) -> _AliasDeclaration | None:
    end_line = statement.end_lineno or statement.lineno
    match statement:
        case ast.TypeAlias(name=ast.Name(id=name) as target, value=value, type_params=type_params):
            return _AliasDeclaration(name, target, value, end_line, bool(type_params), requires_runtime_literal=False)
        case ast.Assign(targets=[ast.Name(id=name) as target], value=value):
            return _AliasDeclaration(name, target, value, end_line, is_generic=False, requires_runtime_literal=True)
        case ast.AnnAssign(target=ast.Name(id=name) as target, annotation=annotation, value=ast.expr() as value) if (
            context.annotation_imports.resolves(annotation, sources=TYPING_SOURCES, symbol="TypeAlias")
        ):
            return _AliasDeclaration(name, target, value, end_line, is_generic=False, requires_runtime_literal=True)
        case _:
            return None


def _count_nested_module_aliases(
    statement: ast.stmt, context: PythonFileContext, counts: Counter[frozenset[_LiteralMember]]
) -> None:
    if isinstance(statement, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
        return
    pending: list[ast.AST] = list(child_nodes(statement))
    while pending:
        node = pending.pop()
        match node:
            case ast.ClassDef() | ast.FunctionDef() | ast.AsyncFunctionDef():
                continue
            case ast.stmt() if (declaration := _alias_declaration(node, context)) is not None:
                if (
                    isinstance(declaration.value, ast.Subscript)
                    and context.module_imports.resolves(
                        declaration.value.value, sources=TYPING_SOURCES, symbol="Literal"
                    )
                    and (members := _literal_members(declaration.value)) is not None
                ):
                    counts[members] += 1
            case _:
                pending.extend(child_nodes(node))


def _enclosing_plain_function(
    node: ast.Subscript,
    context: PythonFileContext,
    tree: ast.Module,
) -> _Function | None:
    parents = context.parents
    current = _verified_annotation_owner(node, parents)
    innermost_function: _Function | None = None
    while current is not None:
        match current:
            case ast.ClassDef():
                return None
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if not _is_plain_function(current):
                    return None
                innermost_function = innermost_function or current
            case _ if current is tree:
                return innermost_function
            case _:
                pass
        current = parents.get(current)
    return None


def _verified_annotation_owner(node: ast.Subscript, parents: Mapping[ast.AST, ast.AST]) -> ast.AST | None:
    child: ast.AST = node
    while (parent := parents.get(child)) is not None:
        match parent:
            case ast.arg(annotation=annotation) if child is annotation:
                return parent
            case ast.FunctionDef(returns=returns) | ast.AsyncFunctionDef(returns=returns) if child is returns:
                return parent
            case ast.AnnAssign(target=target, annotation=annotation) if child is annotation:
                return parent if isinstance(target, ast.Name) else None
            case ast.ClassDef() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Module():
                return None
            case _:
                child = parent
    return None


def _is_plain_function(function: _Function) -> bool:
    return not function.decorator_list and not _has_runtime_schema_markers(function)


def _has_runtime_schema_markers(function: _Function) -> bool:
    arguments = function.args
    nodes: list[ast.AST] = [
        *arguments.defaults,
        *(default for default in arguments.kw_defaults if default is not None),
        *(
            arg.annotation
            for arg in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
            if arg.annotation is not None
        ),
    ]
    if arguments.vararg is not None and arguments.vararg.annotation is not None:
        nodes.append(arguments.vararg.annotation)
    if arguments.kwarg is not None and arguments.kwarg.annotation is not None:
        nodes.append(arguments.kwarg.annotation)
    if function.returns is not None:
        nodes.append(function.returns)
    for root in nodes:
        for child in walk_ast(root):
            if isinstance(child, ast.Call) and _call_terminal_name(child.func) in _RUNTIME_SCHEMA_PARAM_MARKERS:
                return True
    return False


def _handed_out_names(context: PythonFileContext) -> frozenset[str]:
    return frozenset(
        node.id
        for node in context.nodes(ast.Name)
        if isinstance(node.ctx, ast.Load)
        and not (isinstance(parent := context.parents.get(node), ast.Call) and parent.func is node)
    )


def _call_terminal_name(func: ast.expr) -> str | None:
    match func:
        case ast.Name(id=name):
            return name
        case ast.Attribute(attr=attr):
            return attr
        case _:
            return None


def _literal_head_import(node: ast.Subscript, function: _Function, env: _FixEnvironment) -> _HeadImport | None:
    context = env.context
    if not context.annotation_imports.resolves(node.value, sources=TYPING_SOURCES, symbol="Literal"):
        return None
    root: ast.expr = node.value
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or not is_unshadowed(root.id, function, context, env.tree):
        return None
    binding = env.provenance.binding(root.id, node)
    if not isinstance(binding, ast.alias) or not isinstance(context.parents.get(binding), ast.Import | ast.ImportFrom):
        return None
    return _HeadImport(root=root, alias=binding)


def _has_annotation_introspection(context: PythonFileContext) -> bool:
    return any(
        _node_references_annotation_introspection(node)
        for node in context.nodes(ast.Name, ast.Attribute, ast.Import, ast.ImportFrom, ast.Constant)
    )


def _node_references_annotation_introspection(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name):
            return name in _ANNOTATION_INTROSPECTION_NAMES
        case ast.Attribute(attr=attr):
            if attr in _ANNOTATION_INTROSPECTION_NAMES:
                return True
            return attr == "signature" and isinstance(node.value, ast.Name) and node.value.id == "inspect"
        case ast.Import(names=aliases):
            return _aliases_reference_introspection(aliases)
        case ast.ImportFrom(module=module, names=aliases):
            return (
                (module is not None and module.partition(".")[0] in _ANNOTATION_INTROSPECTION_NAMES)
                or _aliases_reference_introspection(aliases)
                or (module == "inspect" and any(alias.name == "signature" for alias in aliases))
            )
        case ast.Constant(value=str() as text):
            return text in _ANNOTATION_INTROSPECTION_NAMES
        case _:
            return False


def _aliases_reference_introspection(aliases: Sequence[ast.alias]) -> bool:
    return any(
        alias.name.partition(".")[0] in _ANNOTATION_INTROSPECTION_NAMES
        or alias.name in _ANNOTATION_INTROSPECTION_NAMES
        or alias.asname in _ANNOTATION_INTROSPECTION_NAMES
        for alias in aliases
    )
