from __future__ import annotations

import ast
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._fixture_contracts import abstract_ancestors, abstract_contract
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest_contract_parameters import FixtureContractParameters
from sarj_python_lint.rules.pytest_fixture_returns_bare_tuple import fixture_declarations, fixture_yields


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_YIELD_WRAPPERS = frozenset(
    {
        f"{module}.{name}"
        for module in ("typing", "collections.abc")
        for name in ("Iterator", "AsyncIterator", "Generator", "AsyncGenerator")
    }
)
_SOURCE = "import pytest\nfrom abc import ABC, abstractmethod\nclass Store(ABC):\n    @abstractmethod\n    def read(self) -> int: ...\nclass SqlStore(Store):\n    def read(self) -> int: return 1\n@pytest.fixture\ndef store() -> SqlStore:\n    return SqlStore()\n"
_PARAMETER_SOURCE = "import pytest\nfrom abc import ABC, abstractmethod\nclass Store(ABC):\n    @abstractmethod\n    def read(self) -> int: ...\nclass SqlStore(Store):\n    def read(self) -> int: return 1\nclass Router:\n    def __init__(self, store: Store) -> None:\n        self.store = store\n@pytest.fixture\ndef router(store: SqlStore) -> Router:\n    return Router(store=store)\n"


@final
class PreferPytestFixtureContract(ProjectRule):
    id = "prefer-pytest-fixture-contract"
    code = "SARJ550"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Expose existing abstract contracts from pytest fixtures and injected parameters.",
        rationale="Concrete fixture exports and injected parameter annotations couple consumers to an implementation even when an existing ABC or Protocol supports the consumed operations.",
        remediation="Keep concrete construction in the fixture and annotate supplied instances and injected parameters with their existing ABC or Protocol. Retain a reviewed concrete annotation for implementation-specific behavior or stronger concrete guarantees.",
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Proven injected-parameter matches are blocking errors. Fixture export suggestions remain advisory warnings because cross-module consumers are unknown.",
            "Only proven pytest/pytest-asyncio fixtures and source-visible concrete subclasses of an ABC with declared abstract members or a Protocol are checked. No interface is invented or inferred from a class name.",
            "Single-instance annotations and Iterator/AsyncIterator/Generator/AsyncGenerator fixture annotations are supported; factory, union and collection contracts are excluded.",
            "Required fixture and ordinary pytest test parameters support single-instance annotations, compatible direct method calls and source-resolved forwarding to existing contract-typed parameters. Defaults, positional-only arguments, receivers and parametrized values are excluded.",
            "Operation signatures may name imported classes, NewTypes, `type` or `TypeAlias` aliases and assigned unions when every name they reach is bound once and ends at a class, a builtin or a standard-library type. Self, type variables, quoted names, third-party types inside an alias and other assigned aliases are not compared.",
            "Implementation-only operations, variant operation signatures, owner-relative Self, runtime identity checks, unknown escapes and nested captures retain their concrete annotation. Cross-module fixture consumers remain unknown; exported fixture findings require review.",
            "Generated files, unresolved or opaque decorated classes/functions, generic and ambiguous contracts, dynamic collection and inheritance beyond eight levels are excluded.",
            "Safe autofix rewrites only blocking injected-parameter findings whose annotation is a single-line name or attribute with no comments, when the unique abstract contract is already bound and unshadowed in scope (declared or imported at runtime before the function, or imported under TYPE_CHECKING with postponed annotations), no replaced import becomes unused, and the module does not inspect __annotations__ or get_type_hints. Advisory fixture return-annotation warnings remain manual.",
            "Autofix reads one file at a time, so it applies only when that file declares both the contract and the implementation. Findings on imported classes are reported without a fix.",
        ),
        examples={
            "concrete-store-fixture": RuleExample(
                title="The fixture exposes its storage implementation",
                outcome=ExampleOutcome.MATCH,
                files={"tests/conftest.py": _SOURCE},
                focus_path="tests/conftest.py",
                expected_count=1,
                public=False,
            ),
            "abstract-store-fixture": RuleExample(
                title="The fixture constructs SQL storage and exposes its contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={"tests/conftest.py": _SOURCE.replace("store() -> SqlStore", "store() -> Store")},
                focus_path="tests/conftest.py",
                expected_count=0,
                public=False,
            ),
            "concrete-injected-collaborator": RuleExample(
                scenario="injected-collaborator",
                title="A composition fixture exposes a concrete collaborator parameter",
                outcome=ExampleOutcome.MATCH,
                files={"tests/conftest.py": _PARAMETER_SOURCE},
                focus_path="tests/conftest.py",
                expected_count=1,
                public=True,
                fixed_files={
                    "tests/conftest.py": _PARAMETER_SOURCE.replace("router(store: SqlStore)", "router(store: Store)")
                },
            ),
            "abstract-injected-collaborator": RuleExample(
                scenario="injected-collaborator",
                title="The composition fixture accepts the existing collaborator contract",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "tests/conftest.py": _PARAMETER_SOURCE.replace("router(store: SqlStore)", "router(store: Store)")
                },
                focus_path="tests/conftest.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or not is_test_path(context.path):
            return []
        fixtures = tuple(fixture_declarations(context.tree))
        if not fixtures and not _has_parameter_annotations(context):
            return []
        contracts = DeclaredContracts(context)
        parameters = FixtureContractParameters(context, contracts, fixtures)
        hits = parameters.findings(self.code)
        for fixture in fixtures:
            if not parameters.supported_fixture(fixture):
                continue
            function, name = fixture.node, fixture.name
            annotation = _instance_annotation(function.returns, context, has_yield=fixture_yields(function))
            model = contracts.annotation(annotation) if annotation is not None else None
            if (
                model is None
                or model.declaration.type_params
                or any(isinstance(base, ast.Subscript) for base in model.declaration.bases)
                or abstract_contract(model, contracts)
                or context.suppressions.is_suppressed(function.lineno, self.code)
            ):
                continue
            candidates = abstract_ancestors(model, contracts)
            if len(candidates) != 1 or parameters.implementation_consumer(name, model, candidates[0]):
                continue
            location = function.returns if function.returns is not None else function
            hits.append(
                Diagnostic(
                    context.path,
                    location.lineno,
                    location.col_offset + 1,
                    self.code,
                    f"Fixture `{name}` exposes `{model.declaration.name}`; annotate its supplied instance with the existing `{candidates[0].declaration.name}` contract, or retain a reviewed implementation-specific contract.",
                    severity=Severity.WARNING,
                )
            )
        return sorted(hits, key=lambda finding: (finding.line, finding.col))


def _has_parameter_annotations(context: PythonFileContext) -> bool:
    return any(
        argument.annotation is not None
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        for argument in (*function.args.args, *function.args.kwonlyargs)
    )


def _instance_annotation(
    annotation: ast.expr | None, context: PythonFileContext, *, has_yield: bool
) -> ast.expr | None:
    node = context.annotation_semantics.resolve_alias(annotation)
    if isinstance(node, ast.Subscript):
        if not has_yield or context.module_imports.resolved_qualified_name(node.value) not in _YIELD_WRAPPERS:
            return None
        node = node.slice.elts[0] if isinstance(node.slice, ast.Tuple) and node.slice.elts else node.slice
    return node if isinstance(node, ast.Name | ast.Attribute) else None
