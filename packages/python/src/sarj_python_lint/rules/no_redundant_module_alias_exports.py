from __future__ import annotations

import ast
from collections.abc import Sequence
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


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_SYS_SOURCES = frozenset({"sys"})


@dataclass(frozen=True, slots=True)
class _PublicAlias:
    target: ast.Name
    source: ast.Name


@final
class NoRedundantModuleAliasExports(Rule):
    id: str = "no-redundant-module-alias-exports"
    code: str = "SARJ440"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not manufacture public APIs from private names or replace the current module.",
        rationale=(
            "Binding a public name to a private implementation creates two names for one API and disguises the "
            "intended visibility boundary. Replacing the current module similarly mutates import identity at runtime "
            "in a way static tools cannot model. Both forms make navigation, introspection, and compatibility ownership "
            "surprising."
        ),
        remediation=(
            "Define maintained APIs under their public names and update local callers directly. Import the canonical "
            "path inside maintained code. If a compatibility module is still required, expose its supported names with "
            "explicit same-name imports grouped by source module. Preserve a required compatibility or module-identity "
            "contract with a reasoned exact suppression rather than renaming automatically."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Public-to-private name aliases are checked only as direct module-body assignments and `type` statements; assignments "
                "through an unconditional, unshadowed stdlib `sys` import include module-level control flow."
            ),
            "Aliases inside module control flow, functions, classes, and `TYPE_CHECKING` branches are excluded.",
            (
                "Private targets, dunder sources, attribute values, destructuring, imports, and same-visibility aliases "
                "are excluded."
            ),
            "Literal-key registrations, child-module registrations, method calls, reads, and arbitrary registries are excluded.",
            "Generated source, malformed source, and stub files (`.pyi`) are outside this rule's scope.",
            "No autofix is offered because the intended compatibility surface and identity requirements need review.",
        ),
        examples={
            "public-alias-for-private-helper": RuleExample(
                title="Define a public helper under its public name",
                outcome=ExampleOutcome.MATCH,
                files={
                    "pagination.py": "def _encode_cursor(value: str) -> str:\n"
                    "    return value\n\n\n"
                    "encode_phone_number_cursor = _encode_cursor\n"
                },
                focus_path="pagination.py",
                expected_count=1,
                public=True,
                scenario="public-private-alias",
            ),
            "public-helper-definition": RuleExample(
                title="Give the implementation its intended public name",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pagination.py": "def encode_phone_number_cursor(value: str) -> str:\n    return value\n"},
                focus_path="pagination.py",
                expected_count=0,
                public=True,
                scenario="public-private-alias",
            ),
            "current-module-replacement": RuleExample(
                title="Do not replace a compatibility module at runtime",
                outcome=ExampleOutcome.MATCH,
                files={
                    "legacy/settings.py": "import sys\n\n"
                    "from canonical import settings as _canonical\n\n\n"
                    "sys.modules[__name__] = _canonical\n"
                },
                focus_path="legacy/settings.py",
                expected_count=1,
                public=True,
                scenario="module-replacement",
            ),
            "explicit-compatibility-exports": RuleExample(
                title="Expose the supported compatibility surface explicitly",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "legacy/settings.py": "from canonical.settings import (\n    Settings as Settings,\n    load as load,\n)\n"
                },
                focus_path="legacy/settings.py",
                expected_count=0,
                public=True,
                scenario="module-replacement",
            ),
            "public-reexport-through-private-import-alias": RuleExample(
                title="Do not re-export an imported name through a private alias",
                outcome=ExampleOutcome.MATCH,
                files={
                    "flows/world.py": "from bank.sentinels import WRONG_OTP as _WRONG_OTP\n\n\nWRONG_OTP = _WRONG_OTP\n"
                },
                focus_path="flows/world.py",
                expected_count=1,
                public=True,
                scenario="private-import-alias",
            ),
            "direct-import-from-defining-module": RuleExample(
                title="Import the name from its defining module where it is used",
                outcome=ExampleOutcome.NO_MATCH,
                files={"flows/transfers.py": "from bank.sentinels import WRONG_OTP\n\n\nPROMPT = f'Say {WRONG_OTP}'\n"},
                focus_path="flows/transfers.py",
                expected_count=0,
                public=True,
                scenario="private-import-alias",
            ),
            "native-parenthesized-alias-matching": RuleExample(
                title="Native syntax preserves the existing ownership contract",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/pagination.py": "def _encode_cursor(value: str) -> str:\n    return value\n\n\nencode_phone_number_cursor = (_encode_cursor)\n"
                },
                focus_path="app/pagination.py",
                expected_count=1,
                public=True,
                scenario="native-parenthesized-alias",
            ),
            "native-parenthesized-alias-nonmatching": RuleExample(
                title="Existing semantic ownership exclusions remain valid",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/pagination.py": '__version__ = "value"\npublic_version = (__version__)\n'},
                focus_path="app/pagination.py",
                expected_count=0,
                public=True,
                scenario="native-parenthesized-alias",
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        signals = context.symbol_source
        if path.suffix != ".py" or "=" not in context.source or "_" not in signals or context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        imports = context.module_imports
        direct_sys_bindings = _direct_sys_bindings(tree)
        findings = [
            Diagnostic(
                path=path,
                line=alias.target.lineno,
                col=alias.target.col_offset + 1,
                code=self.code,
                message=_alias_message(alias, imports),
            )
            for statement in tree.body
            for alias in _public_private_aliases(statement)
        ]
        if imports.builtin_is_unshadowed("__name__"):
            findings.extend(
                Diagnostic(
                    path=path,
                    line=target.lineno,
                    col=target.col_offset + 1,
                    code=self.code,
                    message=(
                        "Do not replace the current module through `sys.modules[__name__]`; expose compatibility names "
                        "with explicit imports and update maintained callers to the canonical module."
                    ),
                )
                for statement in _module_statements(tree.body)
                for target in _assignment_targets(statement)
                if _is_current_module_target(target, imports, direct_sys_bindings)
            )
        return sorted(findings, key=lambda finding: (finding.line, finding.col, finding.code))


def _alias_message(alias: _PublicAlias, imports: ImportIndex) -> str:
    qualified_name = imports.resolved_qualified_name(alias.source)
    if qualified_name is None or qualified_name.rpartition(".")[2].startswith("_"):
        return (
            f"Do not expose private `{alias.source.id}` as public `{alias.target.id}`; define the implementation under "
            "its public name and update local callers directly."
        )
    return (
        f"Do not re-export `{qualified_name}` as `{alias.target.id}` through the private import alias `{alias.source.id}`; "
        "import it from its defining module in each caller."
    )


def _public_private_aliases(statement: ast.stmt) -> list[_PublicAlias]:
    match statement:
        case ast.Assign(targets=targets, value=ast.Name() as source):
            pass
        case ast.AnnAssign(target=target, value=ast.Name() as source):
            targets = [target]
        case ast.TypeAlias(name=target, type_params=parameters, value=ast.Name() as source) if all(
            isinstance(parameter, (ast.TypeVar, ast.TypeVarTuple, ast.ParamSpec)) and parameter.name != source.id
            for parameter in parameters
        ):
            targets = [target]
        case _:
            return []
    if not _is_private_name(source.id):
        return []
    return [
        _PublicAlias(target, source)
        for target in targets
        if isinstance(target, ast.Name) and not target.id.startswith("_")
    ]


def _is_private_name(name: str) -> bool:
    return len(name) > 1 and name.startswith("_") and not name.startswith("__")


def _direct_sys_bindings(tree: ast.Module) -> frozenset[str]:
    bindings: set[str] = set()
    for statement in tree.body:
        match statement:
            case ast.Import(names=names):
                bindings.update(alias.asname or "sys" for alias in names if alias.name == "sys")
            case ast.ImportFrom(module="sys", level=0, names=names):
                bindings.update(alias.asname or "modules" for alias in names if alias.name == "modules")
            case _:
                pass
    return frozenset(bindings)


def _module_statements(statements: Sequence[ast.stmt]) -> list[ast.stmt]:
    result: list[ast.stmt] = []
    pending = list(reversed(statements))
    while pending:
        statement = pending.pop()
        result.append(statement)
        pending.extend(reversed(_module_control_flow_bodies(statement)))
    return result


def _module_control_flow_bodies(statement: ast.stmt) -> list[ast.stmt]:
    match statement:
        case ast.If() if _is_type_checking_guard(statement.test):
            return list(statement.orelse)
        case ast.If() | ast.For() | ast.AsyncFor() | ast.While():
            return [*statement.body, *statement.orelse]
        case ast.With() | ast.AsyncWith():
            return list(statement.body)
        case ast.Try() | ast.TryStar():
            return [
                *statement.body,
                *(nested for handler in statement.handlers for nested in handler.body),
                *statement.orelse,
                *statement.finalbody,
            ]
        case ast.Match():
            return [nested for match_case in statement.cases for nested in match_case.body]
        case _:
            return []


def _assignment_targets(statement: ast.stmt) -> list[ast.expr]:
    match statement:
        case ast.Assign(targets=targets):
            return [nested for target in targets for nested in _nested_targets(target)]
        case ast.AnnAssign(target=target):
            return _nested_targets(target)
        case _:
            return []


def _nested_targets(target: ast.expr) -> list[ast.expr]:
    if isinstance(target, (ast.Tuple, ast.List)):
        return [nested for element in target.elts for nested in _nested_targets(element)]
    return [target]


def _is_current_module_target(
    target: ast.expr,
    imports: ImportIndex,
    direct_sys_bindings: frozenset[str],
) -> bool:
    match target:
        case ast.Subscript(
            value=value,
            slice=ast.Name(id="__name__", ctx=ast.Load()),
            ctx=ast.Store(),
        ):
            root = value.value if isinstance(value, ast.Attribute) else value
            return (
                isinstance(root, ast.Name)
                and root.id in direct_sys_bindings
                and imports.resolves(value, sources=_SYS_SOURCES, symbol="modules")
            )
        case _:
            return False


def _is_type_checking_guard(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "TYPE_CHECKING") or (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id in {"typing", "typing_extensions"}
        and node.attr == "TYPE_CHECKING"
    )
