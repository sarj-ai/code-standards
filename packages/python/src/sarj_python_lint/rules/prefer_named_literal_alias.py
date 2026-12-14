from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, final, override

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
from sarj_python_lint.rules._first_party import distribution_root
from sarj_python_lint.rules._literal_domains import (
    InlineLiteral,
    LiteralDomainIndex,
    inline_literals,
    literal_aliases,
    string_literal_members,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from sarj_rule_contracts import DiagnosticSeverity

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._literal_domains import DomainDeclaration, LiteralAlias


_INLINE_MESSAGE = "Name this Literal domain with a `type` alias and reuse it instead of inlining it."
_MIN_MEMBERS_FOR_DIFFERENT_NAMES = 3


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


def _project_domains(context: PythonFileContext) -> _ProjectDomains:
    session = context.session
    owner = distribution_root(context.path, facts=session.first_party)
    root = session.first_party.project_root(context.path)
    if owner is None or root is None:
        return _NO_PROJECT_DOMAINS
    return _ProjectDomains(
        local=session.nominal_project.literal_domains(owner, project=session.project),
        dependencies=session.nominal_project.literal_dependency_domains(owner, root, project=session.project),
    )


def _inline_advice(
    literals: Sequence[InlineLiteral], aliases: Sequence[LiteralAlias], domains: _ProjectDomains, module_path: Path
) -> Iterator[tuple[ast.expr, str]]:
    inline_sets = [(item, _literal_set(item.node)) for item in literals]
    counts = Counter(members for _, members in inline_sets if len(members) > 1)
    local_aliases = {alias.members for alias in aliases}
    for item, members in inline_sets:
        strings = string_literal_members(item.node)
        if strings is not None and (
            message := _inline_message(strings, module_path, domains.local, domains.dependencies)
        ):
            yield item.location, message
        elif counts[members] > 1 or strings in local_aliases or _repeated_in_project(strings, domains):
            yield item.location, _INLINE_MESSAGE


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
        autofix=AutofixPolicy.NONE,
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
        domains = (
            _project_domains(context)
            if aliases or any(string_literal_members(item.node) is not None for item in inline)
            else _NO_PROJECT_DOMAINS
        )
        module_path = context.path.resolve().with_suffix(".py")
        diagnostics = [
            self._diagnostic(context, location, message, Severity.ERROR)
            for location, message in _inline_advice(inline, aliases, domains, module_path)
        ]
        if domains.local is not None and aliases:
            reach = _import_reach(context)
            diagnostics.extend(
                self._diagnostic(context, alias.node, message, Severity.WARNING)
                for alias in aliases
                if (
                    message := _alias_message(alias, module_path, domains.local)
                    or _alias_message(alias, module_path, domains.dependencies, dependency=True)
                    or _imported_copy(alias, module_path, reach, domains.local, domains.dependencies)
                )
                is not None
            )
        return [item for item in diagnostics if not context.suppressions.is_suppressed(item.line, self.code)]

    def _diagnostic(
        self, context: PythonFileContext, node: ast.expr, message: str, severity: DiagnosticSeverity
    ) -> Diagnostic:
        return Diagnostic(
            path=context.path,
            line=node.lineno,
            col=node.col_offset + 1,
            code=self.code,
            message=message,
            severity=severity,
        )
