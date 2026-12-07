from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_names import empty_literal_iterable
from sarj_python_lint.rules._declared_contracts import (
    MODEL_BASES,
    SETTINGS_BASES,
    DeclaredClass,
    DeclaredContracts,
    ordinary_pytest_test,
    written_attribute_roots,
)
from sarj_python_lint.rules._fixture_contracts import (
    CONSTRUCTION_HOOKS,
    PORT_BASES,
    direct_method_definition,
    has_class_hook,
    method_definition,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._pytest import collected_tests
from sarj_python_lint.rules._pytest_contract_parameters import FixtureContractParameters
from sarj_python_lint.rules._test_composition import bindings, call_arguments, constructor, direct_nodes, unalias
from sarj_python_lint.rules.pytest_fixture_returns_bare_tuple import fixture_declarations


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping

    from sarj_python_lint.rules._project_index import SourceUnit, SymbolRef
    from sarj_python_lint.rules.pytest_fixture_returns_bare_tuple import FixtureDeclaration


_NATIVE_HTTP_CLIENTS = frozenset({"httpx.Client", "httpx.AsyncClient"})


_EXAMPLE = "from typing import Protocol\nclass Port(Protocol):\n    def read(self): ...\nclass Store:\n    def read(self): return 1\nclass Service:\n    def __init__(self, store: Port):\n        self.store = store\n    def read(self): return self.store.read()\n"
_FUNCTION_EXAMPLE = _EXAMPLE + "def read_store(store: Port):\n    return store.read()\n"


_FACTORY_SOURCE = "import pytest\nfrom typing import Protocol\n\nclass Port(Protocol):\n    def read(self) -> int: ...\n\nclass Store:\n    def read(self) -> int:\n        return 1\n\nclass Service:\n    def __init__(self, store: Port) -> None:\n        self.store = store\n\n    def read(self) -> int:\n        return self.store.read()\n\n@pytest.fixture\ndef store_factory() -> type[Store]:\n    return Store\n\ndef test_read(store_factory: type[Store]) -> None:\n    if store_factory is Store:\n        service = Service(Store())\n        assert service.read() == 1\n"
_FACTORY_FIXED = "import pytest\nfrom typing import Protocol\n\nclass Port(Protocol):\n    def read(self) -> int: ...\n\nclass Store:\n    def read(self) -> int:\n        return 1\n\nclass Service:\n    def __init__(self, store: Port) -> None:\n        self.store = store\n\n    def read(self) -> int:\n        return self.store.read()\n\n@pytest.fixture\ndef store_factory() -> type[Store]:\n    return Store\n\ndef test_read(store_factory: type[Store]) -> None:\n    if store_factory is Store:\n        service = Service(store_factory())\n        assert service.read() == 1\n"

_BORROWED_STORES = "from abc import ABC, abstractmethod\nclass Queue(ABC):\n    @abstractmethod\n    def retry(self) -> bool: ...\nclass QueueStore(Queue):\n    def __init__(self, resource: object) -> None:\n        self.resource = resource\n    def retry(self) -> bool:\n        return True\nclass Owner:\n    def __init__(self, resource: object) -> None:\n        self.resource = resource\n    def read(self) -> bool:\n        return True\n"
_BORROWED_PROVIDER = "import pytest\nfrom app.stores import Owner, QueueStore\n@pytest.fixture\ndef resource() -> object:\n    return object()\n@pytest.fixture\ndef owner(resource: object) -> Owner:\n    return Owner(resource)\n@pytest.fixture\ndef queue_store(resource: object) -> QueueStore:\n    return QueueStore(resource)\n"


@final
class PreferPytestDependencyFixtures(ProjectRule):
    id = "prefer-pytest-dependency-fixtures"
    code = "SARJ526"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Reuse supplied pytest fixtures and pass test collaborators through fixture dependencies.",
        rationale="Constructing collaborators in a test bypasses pytest's dependency graph, caching and overrides even when only one test currently needs the setup.",
        remediation="Request function-scoped store, service and settings fixtures by parameter. Use a typed factory fixture for variants or multiple instances. Keep construction under test explicit and preserve setup ordering and the actual owner's cleanup; do not create global singletons or autouse fixtures.",
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Errors require a private module-level collaborator constructed with no arguments or empty literals. Every resolved reference must already be a reported collaborator use in a collected test, across at least two tests. Custom construction hooks, unresolved ancestry, exported or reassigned bindings and dynamic namespaces abstain from this tier. Other detections remain warnings.",
            "Repeated zero-argument construction of the same source-owned service in distinct collected tests is additionally checked when each fresh instance immediately performs a directly declared instance operation. Registration does not suppress this advisory; explicit class/member writes, custom construction/lookup hooks and unknown ancestry abstain. Named value models, enum records, unresolved or shadowed classes, constructor arguments, constructor-failure tests and single-test freshness checks abstain. These findings have no fix: fixture scope and mutable-state isolation require deliberate selection. Existing nominal compatibility and factory-fix proofs are unchanged.",
            "Source-visible module-level collaborator instances must also enter tests through fixtures. Argument binding must be explicit: starred positional arguments, keyword unpacking and duplicate bindings abstain rather than guessing collaborator ownership.",
            "Safe fixes only reuse an already-requested typed factory inside an authored runtime identity guard over a closed source-owned collaborator graph. They change only its immediate constructor callee; no fixture, signature, guard, setup event or lifecycle is introduced. All other findings require review.",
            "Checks collected pytest functions and plain test classes. A local or inline class construction must feed a proven stored-and-invoked ABC/Protocol collaborator, or a proven BaseSettings instance must be passed to a call. Names alone never identify a service. Constructor failure tests, fixtures, dynamic/unresolved sources, generated and test-support paths are excluded. No automatic fixture extraction or lifecycle change.",
            "A source-owned function parameter is also a collaborator when its ABC/Protocol declares a method actually invoked on that exact parameter. Explicit positional/keyword binding is required; decorated, generic, variadic, reassigned, patched and unresolved functions abstain. Undecorated private module helpers are checked only when their unique binding has nonempty references that are all direct calls from eligible collected tests, outside pytest.raises. Public, unreferenced, exported, escaped, nested or indirectly called helpers and dynamic namespaces abstain. The private visibility gate does not infer collaborator types; this one-hop local ownership proof cannot detect another module importing a private test helper. Helper findings have no automatic fix.",
            "Native HTTPX Client/AsyncClient constructors also enter through fixtures, including managed clients and runtime-import aliases; source definitions are not required. Opaque constructor factories and reassigned or patched providers are excluded. No transport or teardown is synthesized.",
            "Also reports source-resolved constructors whose class matches a supplied fixture annotation or implements its ABC/Protocol. Parametrized values, shadowed constructors and unresolved types are excluded. A different configuration needs a typed factory fixture; the rule never replaces an instance automatically.",
            "Native pytest collected-parameter facts distinguish requested instances and factories from default arguments, module/class parameter data and visible generation hooks. A requested factory annotated with the unshadowed builtin type[SourceOwnedClass] also establishes that exact collaborator contract. Direct construction bypasses that requested factory and produces a manual warning; calling the supplied factory, construction inside pytest.raises, parametrized factories, shadowed type and unresolved class annotations abstain. No fix changes constructor arguments, borrowed connections, resource acquisition or lifetime.",
            "Also recognizes an unrequested function-scoped provider in the test module, ancestor conftest or a literal pytest_plugins registration when a source-owned ABC implementation borrows an attribute of a typed requested fixture. Its single assigned instance must perform an operation before a later assertion directly observes the original fixture; constructor-only and direct-subject observations abstain. Only direct one-input providers are supported; factories, variants, broader lifetimes, class-local providers, unexplained overrides and nested/dynamic registration abstain. Parametrized owner data, unresolved marks and visible generation hooks abstain. Ambient marks need direct module/class declarations; imported, read/escaped, augmented or indirectly assigned pytestmark bindings abstain. Provider class matching does not prove resource or lifecycle equivalence; these findings require manual fixture/factory selection and have no automatic fix.",
        ),
        examples=(
            RuleExample(
                example_id="shared-module-collaborator",
                scenario="shared-module-collaborator",
                title="Two tests pass the same module-level store into a service",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_store.py",
                        _EXAMPLE
                        + "_STORE = Store()\n\n"
                        + "def test_first():\n    assert Service(_STORE).read() == 1\n\n"
                        + "def test_second():\n    assert Service(_STORE).read() > 0\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_store.py"),
                expected_count=2,
                public=True,
            ),
            RuleExample(
                example_id="isolated-module-collaborator",
                scenario="shared-module-collaborator",
                title="Each test requests a fresh store",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_store.py",
                        "import pytest\n"
                        + _EXAMPLE
                        + "@pytest.fixture\ndef store() -> Store:\n    return Store()\n\n"
                        + "def test_first(store: Store):\n    assert Service(store).read() == 1\n\n"
                        + "def test_second(store: Store):\n    assert Service(store).read() > 0\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_store.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="repeated-service-subject",
                scenario="repeated-service",
                title="Repeated service operations should request the pytest fixture",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_reader.py",
                        "class Reader:\n    def read(self): return True\ndef test_first():\n    assert Reader().read()\ndef test_second():\n    assert Reader().read()\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_reader.py"),
                expected_count=2,
                public=True,
            ),
            RuleExample(
                example_id="injected-service-subject",
                scenario="repeated-service",
                title="A fixture owns the service lifetime without a global singleton",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_reader.py",
                        "import pytest\nclass Reader:\n    def read(self): return True\n@pytest.fixture\ndef reader(): return Reader()\ndef test_first(reader):\n    assert reader.read()\ndef test_second(reader):\n    assert reader.read()\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_reader.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="bypassed-probe-factory",
                scenario="requested-constructor-factory",
                title="Direct construction bypasses the requested typed factory",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_probe.py",
                        "import pytest\nclass Probe:\n    def __init__(self, connection): self.connection = connection\n@pytest.fixture\ndef probe_factory() -> type[Probe]:\n    return Probe\ndef test_connection(probe_factory: type[Probe], connection):\n    probe = Probe(connection)\n    assert probe.connection is connection\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_probe.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="requested-probe-factory",
                scenario="requested-constructor-factory",
                title="The fixture factory receives the same borrowed connection",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_probe.py",
                        "import pytest\nclass Probe:\n    def __init__(self, connection): self.connection = connection\n@pytest.fixture\ndef probe_factory() -> type[Probe]:\n    return Probe\ndef test_connection(probe_factory: type[Probe], connection):\n    probe = probe_factory(connection)\n    assert probe.connection is connection\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_probe.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="helper-function-collaborator",
                scenario="helper-function-collaborator",
                title="A test helper constructs the function's store dependency",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_read.py",
                        _FUNCTION_EXAMPLE
                        + "def _read():\n    store = Store()\n    return read_store(store)\ndef test_read():\n    assert _read() == 1\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_read.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="helper-injected-function-collaborator",
                scenario="helper-function-collaborator",
                title="The fixture dependency is passed through the helper",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_read.py",
                        _FUNCTION_EXAMPLE
                        + "def _read(store: Port):\n    return read_store(store)\ndef test_read(store: Port):\n    assert _read(store) == 1\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_read.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="duplicate-supplied-store",
                scenario="supplied-store",
                title="A second store bypasses the supplied fixture",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_store.py",
                        _EXAMPLE
                        + "def test_read(store: Store):\n    replacement = Store()\n    assert replacement.read() == 1\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_store.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="reuse-supplied-store",
                scenario="supplied-store",
                title="Use the supplied store fixture",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_store.py", _EXAMPLE + "def test_read(store: Store):\n    assert store.read() == 1\n"
                    ),
                ),
                focus_path=PurePosixPath("tests/test_store.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="constructed-collaborator",
                title="A test constructs its service's store",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_service.py",
                        _EXAMPLE
                        + "def test_read():\n    store = Store()\n    service = Service(store)\n    assert service.read() == 1\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_service.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="injected-collaborator",
                title="The store arrives through pytest",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python(
                        "tests/test_service.py",
                        _EXAMPLE
                        + "def test_read(store):\n    service = Service(store)\n    assert service.read() == 1\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_service.py"),
                expected_count=0,
                public=True,
            ),
            RuleExample(
                example_id="existing-factory-identity",
                title="An authored identity guard closes the existing factory",
                outcome=ExampleOutcome.MATCH,
                scenario="existing-factory-identity",
                files=(ExampleFile.python("tests/test_service.py", _FACTORY_SOURCE),),
                fixed_files=(ExampleFile.python("tests/test_service.py", _FACTORY_FIXED),),
                focus_path=PurePosixPath("tests/test_service.py"),
                expected_count=1,
            ),
            RuleExample(
                example_id="existing-factory-used",
                title="The identical existing factory supplies the collaborator",
                outcome=ExampleOutcome.NO_MATCH,
                scenario="existing-factory-identity",
                files=(ExampleFile.python("tests/test_service.py", _FACTORY_FIXED),),
                focus_path=PurePosixPath("tests/test_service.py"),
                expected_count=0,
            ),
            RuleExample(
                example_id="unrequested-plugin-collaborator",
                scenario="borrowed-fixture-resource",
                title="A visible plugin fixture owns the collaborator",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python("app/__init__.py", '"""Example application package."""\n'),
                    ExampleFile.python("app/stores.py", _BORROWED_STORES),
                    ExampleFile.python("tests/__init__.py", '"""Example test package."""\n'),
                    ExampleFile.python("tests/fixtures.py", _BORROWED_PROVIDER),
                    ExampleFile.python("tests/conftest.py", "pytest_plugins = ['tests.fixtures']\n"),
                    ExampleFile.python(
                        "tests/test_retry.py",
                        "from app.stores import Owner, QueueStore\ndef test_retry(owner: Owner):\n    queue = QueueStore(owner.resource)\n    queue.retry()\n    assert owner.read()\n",
                    ),
                ),
                focus_path=PurePosixPath("tests/test_retry.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="requested-plugin-collaborator",
                scenario="borrowed-fixture-resource",
                title="Request the collaborator through pytest",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python("app/__init__.py", '"""Example application package."""\n'),
                    ExampleFile.python("app/stores.py", _BORROWED_STORES),
                    ExampleFile.python("tests/__init__.py", '"""Example test package."""\n'),
                    ExampleFile.python("tests/fixtures.py", _BORROWED_PROVIDER),
                    ExampleFile.python("tests/conftest.py", "pytest_plugins = ['tests.fixtures']\n"),
                    ExampleFile.python(
                        "tests/test_retry.py", "def test_retry(queue_store):\n    assert queue_store.retry()\n"
                    ),
                ),
                focus_path=PurePosixPath("tests/test_retry.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or not is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        contracts = DeclaredContracts(context)
        hits: set[ast.expr] = set()
        borrowed: dict[ast.Call, DeclaredClass] = {}
        functions = tuple(
            function for function in collected_tests(context.tree.body) if ordinary_pytest_test(function, context)
        )
        fixture_parameters = _requested_fixture_parameters(functions, context, contracts)
        consumers: dict[SymbolRef, _FunctionConsumer | None] = {}
        for function in functions:
            hits.update(_constructed_dependencies(function, context, contracts, consumers, fixture_parameters))
            borrowed.update(_borrowed_fixture_constructors(function, context, contracts))
        hits.update(_repeated_service_subjects(functions, context, contracts))
        for helper in _test_owned_helpers(context, functions):
            aliases = bindings(helper)
            for call in (node for node in direct_nodes(helper) if isinstance(node, ast.Call)):
                if not _inside_raises(context, call, helper):
                    hits.update(_call_dependencies(call, context, contracts, aliases, consumers))
        hits.update(_borrowed_fixture_hits(borrowed, context, contracts, fixture_parameters))
        errors = _shared_module_collaborators(context, contracts, hits, functions)
        return self._fixture_diagnostics(context, hits, errors)

    def _fixture_diagnostics(
        self, context: PythonFileContext, hits: set[ast.expr], errors: set[ast.Name]
    ) -> list[Diagnostic]:
        return [
            Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                self.code,
                "Request this service, collaborator or settings value through a fixture; preserve function-scoped isolation and use typed factories for variants or fresh instances.",
                severity=Severity.ERROR if call in errors else Severity.WARNING,
            )
            for call in sorted(hits, key=lambda item: (item.lineno, item.col_offset))
            if not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _shared_module_collaborators(
    context: PythonFileContext,
    contracts: DeclaredContracts,
    hits: set[ast.expr],
    functions: Collection[ast.FunctionDef | ast.AsyncFunctionDef],
) -> set[ast.Name]:
    inventory = context.binding_inventory
    if context.tree is None or inventory.wildcard or context.dynamic_namespace:
        return set()
    module_bindings = inventory.bindings.get(context.tree, {})
    if "__all__" in module_bindings:
        return set()
    provenance = context.static_resource_provenance
    errors: set[ast.Name] = set()
    for statement in context.tree.body:
        target = _module_collaborator_target(statement, contracts)
        if (
            target is None
            or module_bindings.get(target.id) != (target,)
            or target.id in inventory.external_bindings
            or target.id in inventory.mutated
        ):
            continue
        reads = provenance.binding_reads(target.id, target)
        owners = {inventory.scope(read) for read in reads}
        if len(owners) > 1 and owners.issubset(functions) and all(read in hits for read in reads):
            errors.update(reads)
    return errors


def _module_collaborator_target(statement: ast.stmt, contracts: DeclaredContracts) -> ast.Name | None:
    match statement:
        case ast.Assign(targets=[ast.Name() as target], value=ast.Call() as call) if target.id.startswith("_"):
            pass
        case _:
            return None
    if not all(empty_literal_iterable(arg) for arg in call.args) or not all(
        keyword.arg is not None and empty_literal_iterable(keyword.value) for keyword in call.keywords
    ):
        return None
    model = contracts.class_type(call.func, at=call)
    if model is None or has_class_hook(model, contracts, CONSTRUCTION_HOOKS | {"__del__"}):
        return None
    return target


def _repeated_service_subjects(
    functions: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...],
    context: PythonFileContext,
    contracts: DeclaredContracts,
) -> Iterator[ast.Call]:
    constructions: dict[ast.ClassDef, dict[ast.Call, ast.FunctionDef | ast.AsyncFunctionDef]] = defaultdict(dict)
    for function in functions:
        if _parametrized_names(function, context) is None:
            continue
        for call in (node for node in direct_nodes(function) if isinstance(node, ast.Call)):
            model = _service_subject(call, function, context, contracts)
            if model is not None:
                constructions[model.declaration][call] = function
    for calls in constructions.values():
        if len(set(calls.values())) > 1:
            yield from calls


def _service_subject(
    call: ast.Call,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    contracts: DeclaredContracts,
) -> DeclaredClass | None:
    if call.args or call.keywords or _inside_raises(context, call, function):
        return None
    operation = context.parents.get(call)
    invoked = context.parents.get(operation) if operation is not None else None
    if not isinstance(operation, ast.Attribute) or not isinstance(invoked, ast.Call) or invoked.func is not operation:
        return None
    model = contracts.class_type(call.func, at=call)
    value_bases = MODEL_BASES | SETTINGS_BASES | {"enum.Enum", "enum.IntEnum", "enum.StrEnum", "typing.NamedTuple"}
    if model is None or contracts.inherits(model, value_bases) or operation.attr.startswith("__"):
        return None
    return model if _declared_service_operation(model, operation.attr, contracts) else None


def _declared_service_operation(model: DeclaredClass, name: str, contracts: DeclaredContracts) -> bool:
    if model.unit.tree is None or model.declaration.name in written_attribute_roots(model.unit.tree):
        return False
    protected = CONSTRUCTION_HOOKS | {name, "__init__", "__getattribute__", "__getattr__"}
    if any(
        isinstance(node, ast.Attribute) and node.attr in protected and isinstance(node.ctx, ast.Store | ast.Del)
        for node in ast.walk(model.unit.tree)
    ):
        return False
    if has_class_hook(model, contracts, CONSTRUCTION_HOOKS | {"__getattribute__", "__getattr__"}):
        return False
    method = direct_method_definition(model, name)
    if method is None:
        return False
    imports = contracts.imports_for(method.owner.unit)
    return all(
        imports.resolved_qualified_name(decorator)
        in {"typing.override", "typing_extensions.override", "typing.final", "typing_extensions.final"}
        for decorator in method.declaration.decorator_list
    )


def _borrowed_fixture_hits(
    borrowed: Mapping[ast.Call, DeclaredClass],
    context: PythonFileContext,
    contracts: DeclaredContracts,
    requested: frozenset[ast.arg],
) -> Iterator[ast.Call]:
    if not borrowed:
        return
    available = _visible_fixture_constructors(context, contracts)
    eligible = {call for call, model in borrowed.items() if model.declaration in available}
    if not eligible or not _stable_ambient_marks(context):
        return
    yield from (
        call for call in eligible if _borrowed_fixture_owner(call, context, contracts, requested, set()) is not None
    )


def _stable_ambient_marks(context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    if "pytestmark" in inventory.reads or "pytestmark" in inventory.external_bindings:
        return False
    for scope, names in inventory.bindings.items():
        if not isinstance(scope, ast.Module | ast.ClassDef):
            continue
        for binding in names.get("pytestmark", ()):
            parent = context.parents.get(binding)
            if not (
                isinstance(binding, ast.Name)
                and isinstance(binding.ctx, ast.Store)
                and isinstance(parent, ast.Assign | ast.AnnAssign)
                and (not isinstance(parent, ast.Assign) or len(parent.targets) == 1)
                and context.parents.get(parent) is scope
            ):
                return False
    return not any(node.attr == "pytestmark" for node in context.nodes(ast.Attribute))


def _borrowed_fixture_constructors(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    contracts: DeclaredContracts,
) -> Iterator[tuple[ast.Call, DeclaredClass]]:
    parametrized = _parametrized_names(function, context)
    if parametrized is None:
        return
    allocated = bindings(function)
    requested = (*function.args.args, *function.args.kwonlyargs)
    for call in (node for node in direct_nodes(function) if isinstance(node, ast.Call)):
        owner = _borrowed_fixture_owner(call, context, contracts, requested, parametrized)
        if owner is None or _inside_raises(context, call, function):
            continue
        receiver = next((name for name, expression in allocated.items() if expression is call), None)
        if receiver is None or not _arranges_observed_fixture(function, context, call, receiver, owner):
            continue
        model = contracts.class_type(call.func)
        if model is not None and contracts.inherits(
            model, frozenset({"abc.ABC", "typing.Protocol", "typing_extensions.Protocol"})
        ):
            yield call, model


def _borrowed_fixture_owner(
    call: ast.Call,
    context: PythonFileContext,
    contracts: DeclaredContracts,
    requested: Collection[ast.arg],
    parametrized: set[str],
) -> ast.arg | None:
    if len(call.args) != 1 or call.keywords:
        return None
    value = call.args[0]
    if not isinstance(value, ast.Attribute) or not isinstance(value.value, ast.Name):
        return None
    owner = context.static_resource_provenance.binding(value.value.id, value.value)
    if not isinstance(owner, ast.arg) or owner.annotation is None:
        return None
    if owner not in requested or owner.arg in parametrized:
        return None
    if owner.arg in context.static_resource_provenance.mutated or contracts.annotation(owner.annotation) is None:
        return None
    return owner


def _arranges_observed_fixture(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    allocation: ast.Call,
    receiver: str,
    owner: ast.arg,
) -> bool:
    statement = context.parents.get(allocation)
    target = (
        statement.targets[0]
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1
        else statement.target
        if isinstance(statement, ast.AnnAssign)
        else None
    )
    if not isinstance(target, ast.Name):
        return False
    operations = [
        node.lineno
        for node in direct_nodes(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == receiver
        and node.lineno > allocation.lineno
        and context.static_resource_provenance.binding(receiver, node.func.value) is target
        and context.static_resource_provenance.scope(node.func.value) is function
    ]
    return any(
        isinstance(assertion, ast.Assert)
        and any(allocation.lineno < line < assertion.lineno for line in operations)
        and any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == owner.arg
            and context.static_resource_provenance.binding(owner.arg, node.func.value) is owner
            and context.static_resource_provenance.scope(node.func.value) is function
            for node in ast.walk(assertion.test)
        )
        for assertion in direct_nodes(function)
    )


def _visible_fixture_constructors(context: PythonFileContext, contracts: DeclaredContracts) -> frozenset[ast.ClassDef]:
    names: Counter[str] = Counter()
    blocked: set[str] = set()
    candidates: list[tuple[str, ast.ClassDef]] = []
    for unit in _visible_fixture_units(context, contracts):
        if unit.tree is None:
            continue
        module_context = PythonFileContext(unit.path, unit.source, context.session)
        facts = module_context.binding_inventory
        if module_context.tree is None:
            continue
        fixtures = tuple(fixture_declarations(module_context.tree))
        blocked.update(_unexplained_fixture_exports(module_context, fixtures))
        if (
            facts.wildcard
            or module_context.dynamic_namespace
            or facts.bindings.get(module_context.tree, {}).get("pytest_generate_tests")
        ):
            return frozenset()
        for fixture in fixtures:
            names[fixture.name] += 1
            if (model := _provider_constructor(module_context, contracts, unit, fixture)) is not None:
                candidates.append((fixture.name, model))
    return frozenset(model for name, model in candidates if names[name] == 1 and name not in blocked)


def _visible_fixture_units(context: PythonFileContext, contracts: DeclaredContracts) -> tuple[SourceUnit, ...]:
    ancestors = frozenset(context.path.absolute().parents)
    units = {
        unit.path: unit
        for unit in contracts.project.source_units
        if unit.path == context.path or (unit.path.name == "conftest.py" and unit.path.absolute().parent in ancestors)
    }
    if contracts.unit is not None:
        units[contracts.unit.path] = contracts.unit
    for unit in tuple(units.values()):
        if unit.tree is None:
            continue
        plugins = _registered_fixture_plugins(PythonFileContext(unit.path, unit.source, context.session), contracts)
        if plugins is None:
            return ()
        units.update((plugin.path, plugin) for plugin in plugins)
    return tuple(units.values())


def _registered_fixture_plugins(
    context: PythonFileContext, contracts: DeclaredContracts
) -> tuple[SourceUnit, ...] | None:
    facts = context.binding_inventory
    plugin_bindings = facts.bindings.get(context.tree, {}).get("pytest_plugins", ())
    if not plugin_bindings:
        return ()
    if (
        len(plugin_bindings) != 1
        or facts.reads.get("pytest_plugins")
        or context.dynamic_namespace
        or context.tree is None
    ):
        return None
    assignment = context.parents.get(plugin_bindings[0])
    if assignment not in context.tree.body:
        return None
    modules = _literal_case_names(assignment.value if isinstance(assignment, ast.Assign | ast.AnnAssign) else None)
    if modules is None:
        return None
    plugins: list[SourceUnit] = []
    for module in modules:
        plugin = contracts.project.source_unit(module)
        if plugin is None or plugin.tree is None:
            return None
        plugin_context = PythonFileContext(plugin.path, plugin.source, context.session)
        if plugin_context.binding_inventory.bindings.get(plugin_context.tree, {}).get("pytest_plugins"):
            return None
        plugins.append(plugin)
    return tuple(plugins)


def _unexplained_fixture_exports(
    context: PythonFileContext, fixtures: tuple[FixtureDeclaration, ...]
) -> frozenset[str]:
    if context.tree is None:
        return frozenset()
    definitions = {fixture.node.name: fixture.node for fixture in fixtures if fixture.node in context.tree.body}
    return frozenset(
        name
        for name, definitions_at_name in context.binding_inventory.bindings.get(context.tree, {}).items()
        if definitions_at_name != (definitions.get(name),)
    )


def _provider_constructor(
    context: PythonFileContext, contracts: DeclaredContracts, unit: SourceUnit, fixture: FixtureDeclaration
) -> ast.ClassDef | None:
    function = fixture.node
    if context.tree is None or context.generated or function not in context.tree.body or function.returns is None:
        return None
    facts = context.binding_inventory
    if (
        facts.bindings.get(context.tree, {}).get(function.name) != (function,)
        or function.name in facts.external_bindings | facts.mutated
        or not _function_scope_provider(function, fixture.decorator)
    ):
        return None
    if len(function.body) != 1 or not isinstance(function.body[0], ast.Return):
        return None
    returned = function.body[0].value
    if not isinstance(returned, ast.Call) or len(returned.args) != 1 or returned.keywords:
        return None
    argument = returned.args[0]
    if not isinstance(argument, ast.Name) or argument.id not in {arg.arg for arg in function.args.args}:
        return None
    root = returned.func
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or not isinstance(
        context.static_resource_provenance.binding(root.id, returned.func), ast.alias | ast.ClassDef
    ):
        return None
    model = contracts.class_type(returned.func, unit)
    annotation = contracts.annotation(function.returns, unit)
    return (
        model.declaration
        if model is not None and annotation is not None and _compatible_fixture(model, annotation, contracts)
        else None
    )


def _function_scope_provider(function: ast.FunctionDef | ast.AsyncFunctionDef, decorator: ast.expr) -> bool:
    arguments = function.args
    if (
        len(function.decorator_list) != 1
        or arguments.defaults
        or arguments.kw_defaults
        or arguments.vararg
        or arguments.kwarg
    ):
        return False
    if not isinstance(decorator, ast.Call):
        return True
    return not decorator.args and all(
        (
            keyword.arg in {"scope", "loop_scope"}
            and isinstance(keyword.value, ast.Constant)
            and keyword.value.value == "function"
        )
        or (keyword.arg == "name" and isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str))
        for keyword in decorator.keywords
    )


def _constructed_dependencies(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    contracts: DeclaredContracts,
    consumers: dict[SymbolRef, _FunctionConsumer | None],
    fixture_parameters: frozenset[ast.arg],
) -> Iterator[ast.expr]:
    aliases = bindings(function)
    fixture_types = _supplied_types(function, context, contracts, fixture_parameters)
    for call in (node for node in direct_nodes(function) if isinstance(node, ast.Call)):
        if _inside_raises(context, call, function):
            continue
        if context.resource_provenance.runtime_import_name(call.func) in _NATIVE_HTTP_CLIENTS:
            yield call
        model = contracts.class_type(call.func) if fixture_types else None
        if model is not None and any(_compatible_fixture(model, supplied, contracts) for supplied in fixture_types):
            yield call
        yield from _call_dependencies(call, context, contracts, aliases, consumers)


def _supplied_types(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    contracts: DeclaredContracts,
    fixture_parameters: frozenset[ast.arg],
) -> tuple[DeclaredClass, ...]:
    parametrized = _parametrized_names(function, context)
    if parametrized is None:
        return ()
    arguments = (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
    models: list[DeclaredClass] = []
    for argument in arguments:
        if argument not in fixture_parameters or argument.arg in parametrized or argument.annotation is None:
            continue
        annotation = argument.annotation
        if (
            isinstance(annotation, ast.Subscript)
            and isinstance(annotation.value, ast.Name)
            and annotation.value.id == "type"
            and context.static_resource_provenance.builtin_namespace_untouched
            and context.static_resource_provenance.binding("type", annotation) is None
        ):
            annotation = annotation.slice
        model = contracts.annotation(annotation)
        if model is not None:
            models.append(model)
    return tuple(models)


def _requested_fixture_parameters(
    functions: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...],
    context: PythonFileContext,
    contracts: DeclaredContracts,
) -> frozenset[ast.arg]:
    if not any(
        argument.annotation is not None
        for function in functions
        for argument in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
    ) or not _stable_ambient_marks(context):
        return frozenset()
    return frozenset(
        argument
        for _, parameters in FixtureContractParameters(context, contracts, ()).parameters
        for argument in parameters
    )


def _parametrized_names(
    function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> set[str] | None:
    parametrized: set[str] = set()
    for decorator in function.decorator_list:
        if (
            not isinstance(decorator, ast.Call)
            or context.imports.resolved_qualified_name(decorator.func) != "pytest.mark.parametrize"
        ):
            continue
        names = (
            decorator.args[0]
            if decorator.args
            else next((keyword.value for keyword in decorator.keywords if keyword.arg == "argnames"), None)
        )
        parsed = _literal_case_names(names)
        if parsed is None:
            return None
        parametrized.update(parsed)
    return parametrized


def _literal_case_names(names: ast.expr | None) -> set[str] | None:
    if isinstance(names, ast.Constant) and isinstance(names.value, str):
        return {name.strip() for name in names.value.split(",")}
    if not isinstance(names, ast.Tuple | ast.List):
        return None
    parsed: set[str] = set()
    for item in names.elts:
        if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
            return None
        parsed.add(item.value)
    return parsed


def _compatible_fixture(model: DeclaredClass, supplied: DeclaredClass, contracts: DeclaredContracts) -> bool:
    if model.declaration is supplied.declaration:
        return True
    if supplied.unit.module is None or not contracts.inherits(
        supplied, frozenset({"abc.ABC", "typing.Protocol", "typing_extensions.Protocol"})
    ):
        return False
    return contracts.inherits(model, frozenset({f"{supplied.unit.module}.{supplied.declaration.name}"}))


def _call_dependencies(
    call: ast.Call,
    context: PythonFileContext,
    contracts: DeclaredContracts,
    aliases: dict[str, ast.expr],
    consumers: dict[SymbolRef, _FunctionConsumer | None],
) -> Iterator[ast.expr]:
    spec = constructor(context, call.func, contracts.project, minimum_collaborators=1)
    visible_aliases = {key: item for key, item in aliases.items() if item.lineno < call.lineno}
    positional = spec.positional if spec is not None else tuple(f"argument-{index}" for index in range(len(call.args)))
    values = call_arguments(call, positional)
    if values is None:
        return
    constructed: set[ast.expr] = set()
    for name, value in values.items():
        resolved = unalias(value, visible_aliases)
        model = _constructed_class(resolved, contracts)
        if model is None:
            continue
        constructed.add(resolved)
        if (spec is not None and name in spec.collaborators) or contracts.inherits(model, SETTINGS_BASES):
            yield resolved
    if not constructed or spec is not None:
        return
    for value in _function_dependency_values(call, context, contracts, consumers):
        resolved = unalias(value, visible_aliases)
        if resolved in constructed:
            yield resolved


def _function_dependency_values(
    call: ast.Call,
    context: PythonFileContext,
    contracts: DeclaredContracts,
    consumers: dict[SymbolRef, _FunctionConsumer | None],
) -> Iterator[ast.expr]:
    consumer = _function_consumer(call.func, context, contracts, consumers)
    if consumer is None:
        return
    arguments = _bound_function_arguments(call, consumer.declaration)
    if arguments is None:
        return
    for name in consumer.collaborators & arguments.keys():
        yield arguments[name]


@dataclass(frozen=True)
class _FunctionConsumer:
    declaration: ast.FunctionDef | ast.AsyncFunctionDef
    collaborators: frozenset[str]


def _function_consumer(
    expression: ast.expr,
    context: PythonFileContext,
    contracts: DeclaredContracts,
    cache: dict[SymbolRef, _FunctionConsumer | None],
) -> _FunctionConsumer | None:
    root = expression.value if isinstance(expression, ast.Attribute) else expression
    provenance = context.static_resource_provenance
    if (
        contracts.unit is None
        or not isinstance(root, ast.Name)
        or provenance.dynamic_namespace
        or root.id in provenance.mutated
    ):
        return None
    binding = provenance.binding(root.id, root)
    if (
        not isinstance(binding, ast.alias | ast.FunctionDef | ast.AsyncFunctionDef)
        or provenance.scope(binding) is not context.tree
        or (symbol := contracts.project.resolve(contracts.unit, expression)) is None
    ):
        return None
    if symbol not in cache:
        cache[symbol] = _source_function_consumer(symbol, context, contracts)
    return cache[symbol]


def _source_function_consumer(
    symbol: SymbolRef, context: PythonFileContext, contracts: DeclaredContracts
) -> _FunctionConsumer | None:
    unit = contracts.project.source_unit(symbol.module)
    if (
        unit is None
        or unit.tree is None
        or not any(
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == symbol.name
            for node in unit.tree.body
        )
    ):
        return None
    owner_context = context if unit.path == context.path else PythonFileContext(unit.path, unit.source, context.session)
    owner = contracts if owner_context is context else DeclaredContracts(owner_context)
    declarations = owner_context.binding_inventory.bindings.get(owner_context.tree, {}).get(symbol.name, ())
    if len(declarations) != 1 or not isinstance(declaration := declarations[0], ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    return _declared_function_consumer(declaration, owner_context, owner)


def _declared_function_consumer(
    declaration: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    contracts: DeclaredContracts,
) -> _FunctionConsumer | None:
    arguments = declaration.args
    if declaration.decorator_list or declaration.type_params or arguments.vararg or arguments.kwarg:
        return None
    if (
        context.dynamic_namespace
        or context.binding_inventory.wildcard
        or declaration.name in context.binding_inventory.external_bindings
        or declaration.name in context.binding_inventory.mutated
    ):
        return None
    operations = [
        node.func
        for node in direct_nodes(declaration)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    ]
    collaborators: set[str] = set()
    for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
        model = contracts.annotation(argument.annotation) if argument.annotation is not None else None
        if (
            model is not None
            and contracts.inherits(model, PORT_BASES)
            and any(
                isinstance(operation.value, ast.Name)
                and operation.value.id == argument.arg
                and context.static_resource_provenance.binding(argument.arg, operation.value) is argument
                and method_definition(model, operation.attr, contracts) is not None
                for operation in operations
            )
        ):
            collaborators.add(argument.arg)
    return _FunctionConsumer(declaration, frozenset(collaborators)) if collaborators else None


def _bound_function_arguments(
    call: ast.Call,
    declaration: ast.FunctionDef | ast.AsyncFunctionDef,
) -> dict[str, ast.expr] | None:
    arguments = declaration.args
    positional = (*arguments.posonlyargs, *arguments.args)
    keyword_names = {argument.arg for argument in (*arguments.args, *arguments.kwonlyargs)}
    values = call_arguments(call, tuple(argument.arg for argument in positional))
    required = {argument.arg for argument in positional[: len(positional) - len(arguments.defaults)]}
    required.update(
        argument.arg
        for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
        if default is None
    )
    return (
        values
        if (
            values is not None
            and required <= values.keys()
            and all(keyword.arg in keyword_names for keyword in call.keywords)
        )
        else None
    )


def _test_owned_helpers(
    context: PythonFileContext,
    functions: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...],
) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    inventory = context.binding_inventory
    if context.tree is None or inventory.wildcard or context.dynamic_namespace:
        return
    module_bindings = inventory.bindings.get(context.tree, {})
    if "__all__" in module_bindings:
        return
    for declaration in context.tree.body:
        if (
            not isinstance(declaration, ast.FunctionDef | ast.AsyncFunctionDef)
            or declaration in functions
            or declaration.decorator_list
            or declaration.type_params
            or not declaration.name.startswith("_")
        ):
            continue
        if (
            module_bindings.get(declaration.name) != (declaration,)
            or declaration.name in inventory.external_bindings
            or declaration.name in inventory.mutated
            or declaration.args.vararg
            or declaration.args.kwarg
        ):
            continue
        reads = context.static_resource_provenance.binding_reads(declaration.name, declaration)
        if reads and all(
            isinstance(call := context.parents.get(node), ast.Call)
            and call.func is node
            and (owner := inventory.scope(node)) in functions
            and not _inside_raises(context, call, owner)
            for node in reads
        ):
            yield declaration


def _constructed_class(value: ast.expr, contracts: DeclaredContracts) -> DeclaredClass | None:
    if isinstance(value, ast.Name) and isinstance(
        contracts.context.static_resource_provenance.binding(value.id, value), ast.arg
    ):
        return None
    return contracts.value(value)


def _inside_raises(context: PythonFileContext, node: ast.AST, function: ast.AST) -> bool:
    while (parent := context.parents.get(node)) is not None and parent is not function:
        if isinstance(parent, ast.With | ast.AsyncWith) and any(
            isinstance(item.context_expr, ast.Call)
            and context.imports.resolves(item.context_expr.func, sources=frozenset({"pytest"}), symbol="raises")
            for item in parent.items
        ):
            return True
        node = parent
    return False
