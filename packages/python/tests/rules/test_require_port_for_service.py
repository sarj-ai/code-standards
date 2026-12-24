from __future__ import annotations

import ast
from pathlib import Path
import textwrap
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.require_port_for_service import RequirePortForService


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


def _check(source: str, path: str = "app/services/thing_service.py") -> list[Diagnostic]:
    return RequirePortForService().check(Path(path), textwrap.dedent(source))


_PUBLIC_EXAMPLES = RequirePortForService.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample, tmp_path: Path) -> None:
    paths: list[Path] = []
    for item_path, item_source in example.files.items():
        path = tmp_path / item_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(item_source)
        if path.suffix == ".py":
            paths.append(path)
    diagnostics = analyze([RequirePortForService.id], paths, root=tmp_path)
    assert len(diagnostics) == example.expected_count


@pytest.mark.parametrize("module", ["typing", "typing_extensions"])
def test_aliased_protocol_still_declares_the_visible_service_port(module: str) -> None:
    example = _PUBLIC_EXAMPLES["declared-service-port"]
    source = example.focus_source.replace("from typing import Protocol", f"from {module} import Protocol as Contract")
    source = source.replace("ThingServicePort(Protocol)", "ThingServicePort(Contract)")
    assert _check(source) == []


def test_unrelated_protocol_named_import_does_not_prove_a_port() -> None:
    example = _PUBLIC_EXAMPLES["declared-service-port"]
    source = example.focus_source.replace("from typing import Protocol", "from domain import Protocol as Contract")
    source = source.replace("ThingServicePort(Protocol)", "ThingServicePort(Contract)")
    assert len(_check(source)) == 1


# The canonical offender: a concrete service, an injected first-party port, two public methods, no abstract base.
_SERVICE = textwrap.dedent(
    """
    class ThingService:
        def __init__(self, store: ThingDAO) -> None:
            self.store = store

        def read(self, key: str) -> str:
            return self.store.get(key)

        def write(self, key: str, value: str) -> None:
            self.store.put(key, value)
    """
)


def test_flags_concrete_service_with_injected_collaborator() -> None:
    diags = _check(_SERVICE)
    assert len(diags) == 1
    assert diags[0].code == "SARJ071"
    assert diags[0].line == 2
    assert diags[0].col == 1
    assert diags[0].severity is Severity.WARNING


@pytest.mark.parametrize(
    "declaration",
    [
        "from typing import Protocol as Contract\nclass ThingServicePort(Contract):",
        "from typing import Protocol as Contract\nclass ThingServicePort[T](Contract[T]):",
        "from typing_extensions import Protocol as Contract\nclass ThingServicePort[T](Contract[T]):",
        "from typing_extensions import Protocol as Contract\nclass ThingServicePort(Contract):",
        "from abc import ABC as Contract\nclass ThingServicePort(Contract):",
        "from abc import ABCMeta as Contract\nclass ThingServicePort(metaclass=Contract):",
    ],
)
def test_aliased_local_interface_satisfies_the_service_port(declaration: str) -> None:
    source = (
        declaration
        + "\n    def read(self, key: str) -> str: ...\n    def write(self, key: str, value: str) -> None: ...\n"
        + _SERVICE
    )
    assert _check(source) == []


def test_unrelated_aliased_base_does_not_manufacture_a_local_port() -> None:
    source = (
        "from framework import Protocol as Contract\nclass ThingServicePort(Contract):\n"
        "    def read(self, key: str) -> str: ...\n    def write(self, key: str, value: str) -> None: ...\n"
    ) + _SERVICE
    assert len(_check(source)) == 1


def test_one_method_service_with_production_consumer_and_test_subclass_needs_port(tmp_path: Path) -> None:
    root = tmp_path / "project"
    package = root / "app"
    tests = root / "tests"
    package.mkdir(parents=True)
    tests.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    (package / "__init__.py").write_text("")
    definition = package / "extraction.py"
    consumer = package / "executor.py"
    fake = tests / "fakes.py"
    definition.write_text(
        "class DocumentExtractionService:\n"
        "    def __init__(self, store: ObjectStore) -> None:\n"
        "        self.store = store\n"
        "    async def extract(self, task_id: str) -> None:\n"
        "        await self.store.get(task_id)\n"
    )
    consumer.write_text(
        "from app.extraction import DocumentExtractionService\n"
        "class TaskExecutor:\n"
        "    def __init__(self, extraction: DocumentExtractionService) -> None:\n"
        "        self.extraction = extraction\n"
    )
    fake.write_text(
        "from app.extraction import DocumentExtractionService\n"
        "class RecordingDocumentExtractionService(DocumentExtractionService):\n"
        "    async def extract(self, task_id: str) -> None: ...\n"
    )
    loaded = {path: path.read_text() for path in (definition, consumer, fake)}
    rule = RequirePortForService()
    rule.prepare(ProjectIndexSet.build(list(loaded), loaded))

    diagnostics = rule.check(definition, loaded[definition])

    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ071"
    assert "replaced in tests by a subclass or mock spec" in diagnostics[0].message


def test_one_method_service_without_test_substitution_does_not_need_port(tmp_path: Path) -> None:
    root = tmp_path / "project"
    package = root / "app"
    package.mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    (package / "__init__.py").write_text("")
    definition = package / "extraction.py"
    consumer = package / "executor.py"
    definition.write_text("class DocumentExtractionService:\n    def extract(self) -> None: ...\n")
    consumer.write_text(
        "from app.extraction import DocumentExtractionService\n"
        "class TaskExecutor:\n"
        "    def __init__(self, extraction: DocumentExtractionService) -> None:\n"
        "        self.extraction = extraction\n"
    )
    loaded = {path: path.read_text() for path in (definition, consumer)}
    rule = RequirePortForService()
    rule.prepare(ProjectIndexSet.build(list(loaded), loaded))

    assert rule.check(definition, loaded[definition]) == []


@pytest.mark.parametrize(
    ("consumer_body", "substitute_body"),
    [
        (
            "@dataclass\nclass ExecutionContext:\n    crm_service: ZohoCRMService\n",
            "class RecordingZohoCRMService(ZohoCRMService):\n    async def update_record(self) -> None: ...\n",
        ),
        (
            "class NotificationsHandler:\n    async def route(self, crm_service: ZohoCRMService) -> None: ...\n",
            "from unittest import mock\nfake = mock.Mock(spec=ZohoCRMService)\n",
        ),
        (
            "class DeskTool:\n    def __init__(self, client: ZohoCRMService) -> None:\n        self.client = client\n",
            "from unittest.mock import MagicMock\nfake = MagicMock(spec_set=ZohoCRMService)\n",
        ),
    ],
)
def test_proven_concrete_service_substitution_needs_port(
    tmp_path: Path, consumer_body: str, substitute_body: str
) -> None:
    root = tmp_path / "project"
    package = root / "app"
    tests = root / "tests"
    package.mkdir(parents=True)
    tests.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    (package / "__init__.py").write_text("")
    definition = package / "crm.py"
    consumer = package / "consumer.py"
    substitute = tests / "test_consumer.py"
    definition.write_text(
        "class ZohoCRMService:\n"
        "    def __init__(self, dao: ZohoCRMDAO) -> None:\n"
        "        self.dao = dao\n"
        "    async def update_record(self) -> None: ...\n"
        "    async def attach_call_to_record(self) -> None: ...\n"
    )
    consumer.write_text(f"from dataclasses import dataclass\nfrom app.crm import ZohoCRMService\n{consumer_body}")
    substitute.write_text(f"from app.crm import ZohoCRMService\n{substitute_body}")
    loaded = {path: path.read_text() for path in (definition, consumer, substitute)}
    rule = RequirePortForService()
    rule.prepare(ProjectIndexSet.build(list(loaded), loaded))

    diagnostics = rule.check(definition, loaded[definition])

    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ071"
    assert diagnostics[0].severity is Severity.WARNING


@pytest.mark.parametrize(
    ("substitute_body", "expected"),
    [
        pytest.param("", 0, id="no-test-replacement"),
        pytest.param(
            "class Spy(Settlement):\n"
            "    @override\n"
            "    async def settle(self) -> bool:\n"
            "        self.calls += 1\n"
            "        return await super().settle()\n",
            0,
            id="spy-runs-the-real-operation",
        ),
        pytest.param(
            "class Labelled(Settlement):\n    def __init__(self) -> None:\n        self.label = 'x'\n",
            0,
            id="constructor-only",
        ),
        pytest.param(
            "class Extended(Settlement):\n    async def helper(self) -> bool:\n        return True\n",
            0,
            id="added-method",
        ),
        pytest.param(
            "class Spy(Settlement):\n    async def settle(self) -> bool:\n        return await super().complete()\n",
            1,
            id="delegates-to-another-operation",
        ),
        pytest.param(
            "class Mixed(Settlement):\n"
            "    async def settle(self) -> bool:\n"
            "        return await super().settle()\n"
            "    async def complete(self) -> bool:\n"
            "        return True\n",
            1,
            id="one-operation-replaced",
        ),
        pytest.param(
            "async def fixed(self: Settlement) -> bool:\n"
            "    return True\n"
            "class Assigned(Settlement):\n"
            "    settle = fixed\n",
            1,
            id="assigned-replacement",
        ),
        pytest.param(
            "class Seam(Settlement): pass\n"
            "class Gone(Seam):\n"
            "    async def settle(self) -> bool:\n"
            "        return False\n",
            1,
            id="indirect-replacement",
        ),
        pytest.param(
            "class Canned(Settlement):\n"
            "    async def settle(self) -> bool:\n"
            "        if self.canned:\n"
            "            return True\n"
            "        return await super().settle()\n",
            1,
            id="one-path-skips-the-base",
        ),
        pytest.param(
            "class Canned(Settlement):\n"
            "    async def settle(self) -> bool:\n"
            "        if self.live:\n"
            "            return await super().settle()\n"
            "        return True\n",
            1,
            id="later-path-skips-the-base",
        ),
        pytest.param(
            "class Flaky(Settlement):\n"
            "    async def settle(self) -> bool:\n"
            "        if self.fails:\n"
            "            raise RuntimeError\n"
            "        return await super().settle()\n",
            0,
            id="fault-around-the-base",
        ),
        pytest.param(
            "class Spy(Settlement):\n"
            "    async def settle(self) -> bool:\n"
            "        return await Settlement.settle(self)\n",
            0,
            id="explicit-base-call",
        ),
        pytest.param(
            "class Annotated(Settlement):\n    settle: object = None\n",
            1,
            id="annotated-assignment",
        ),
    ],
)
def test_shared_concrete_dependency_needs_port_only_when_a_test_replaces_an_operation(
    tmp_path: Path, substitute_body: str, expected: int
) -> None:
    package = tmp_path / "app"
    tests = tmp_path / "tests"
    package.mkdir()
    tests.mkdir()
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    (package / "__init__.py").write_text("")
    definition = package / "settlement.py"
    loaded = {
        definition: "class Settlement:\n"
        "    async def settle(self) -> bool: ...\n"
        "    async def complete(self) -> bool: ...\n",
        package / "consumers.py": "from app.settlement import Settlement\n"
        "class Creator:\n"
        "    def __init__(self, settlement: Settlement) -> None:\n"
        "        self.settlement = settlement\n"
        "class Retry:\n"
        "    def __init__(self, settlement: Settlement) -> None:\n"
        "        self.settlement = settlement\n",
        tests / "test_consumers.py": f"from app.settlement import Settlement\n{substitute_body}",
    }
    for path, source in loaded.items():
        path.write_text(source)
    rule = RequirePortForService()
    rule.prepare(ProjectIndexSet.build(list(loaded), loaded))

    assert len(rule.check(definition, loaded[definition])) == expected


def test_mock_spec_without_production_typed_consumer_does_not_need_port(tmp_path: Path) -> None:
    root = tmp_path / "project"
    package = root / "app"
    tests = root / "tests"
    package.mkdir(parents=True)
    tests.mkdir()
    (root / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    (package / "__init__.py").write_text("")
    definition = package / "crm.py"
    substitute = tests / "test_crm.py"
    definition.write_text("class ZohoCRMService:\n    def update_record(self) -> None: ...\n")
    substitute.write_text(
        "from unittest import mock\nfrom app.crm import ZohoCRMService\nmock.Mock(spec=ZohoCRMService)\n"
    )
    loaded = {path: path.read_text() for path in (definition, substitute)}
    rule = RequirePortForService()
    rule.prepare(ProjectIndexSet.build(list(loaded), loaded))

    assert rule.check(definition, loaded[definition]) == []


@pytest.mark.parametrize(
    ("mock_source", "targets"),
    [
        ("from unittest.mock import Mock as M\nM(spec=First)\nM(spec_set=Second)\n", {"First", "Second"}),
        ("import unittest.mock as m\nm.Mock(spec=First)\nm.create_autospec(Second)\n", {"First", "Second"}),
        (
            "from unittest import mock as m\nm.AsyncMock(spec=First)\nm.MagicMock(spec_set=Second)\n",
            {"First", "Second"},
        ),
        ("from unittest.mock import create_autospec as auto\nauto(First, spec_set=True)\n", {"First"}),
        ("from unittest.mock import Mock\nMock(First)\nMock(spec='First')\nMock(spec=unknown)\n", set[str]()),
        ("from unrelated import Mock\nMock(spec=First)\n", set[str]()),
        ("from unittest.mock import Mock\ndef nested():\n    return Mock(spec=Second)\n", {"Second"}),
        ("from unittest.mock import Mock\nMock(spec=First)\nMock(spec_set=First)\n", {"First"}),
        ("from unittest.mock import Mock\nMock(spec=Other)\n", {"Other"}),
        ("def nested():\n    from unittest.mock import Mock\n    return Mock(spec=First)\n", set[str]()),
    ],
    ids=[
        "symbol-alias",
        "module-alias",
        "namespace-alias",
        "autospec",
        "unresolved",
        "unrelated",
        "nested",
        "duplicate",
        "same-name-different-module",
        "local-import-scope",
    ],
)
def test_project_mock_specs_preserve_targets_paths_and_unit_replacement(
    tmp_path: Path, mock_source: str, targets: set[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    definition = package / "services.py"
    substitute = tmp_path / "test_services.py"
    production_mock = package / "mocks.py"
    other_definition = package / "other.py"
    imports = (
        "from app.services import FirstService as First, SecondService as Second\n"
        "from app.other import FirstService as Other\n"
    )
    sources = {
        definition: "class FirstService: pass\nclass SecondService: pass\n",
        other_definition: "class FirstService: pass\n",
        substitute: imports + mock_source,
        production_mock: "from .services import FirstService as First\nfrom unittest.mock import Mock\nMock(spec=First)\n",
        tmp_path / "malformed.py": "this is not valid Python!\n",
    }
    for path, source in sources.items():
        path.write_text(source)
    indexes = ProjectIndexSet.build(list(sources), sources)
    unit = indexes.unit(definition)
    assert unit is not None

    for name in ("Second", "Missing", "First"):
        expected: set[Path] = {production_mock} if name == "First" else set()
        if name in targets:
            expected.add(substitute)
        assert indexes.test_mock_specs(unit, f"{name}Service") == frozenset(expected)
    other = indexes.unit(other_definition)
    assert other is not None
    assert indexes.test_mock_specs(other, "FirstService") == (
        frozenset({substitute}) if "Other" in targets else frozenset()
    )

    replacement_sources = {**sources, substitute: f"{imports}from unittest.mock import Mock\nMock(spec=Second)\n"}
    replacement = ProjectIndexSet.build(list(replacement_sources), replacement_sources).unit(substitute)
    assert replacement is not None
    updated = indexes.with_unit(replacement)
    assert updated.test_mock_specs(unit, "FirstService") == frozenset({production_mock})
    assert updated.test_mock_specs(unit, "SecondService") == frozenset({substitute})
    assert indexes.test_mock_specs(unit, "SecondService") == (
        frozenset({substitute}) if "Second" in targets else frozenset()
    )


def test_namespace_package_manager_with_mocked_consumer_needs_port(tmp_path: Path) -> None:
    root = tmp_path / "project"
    common = root / "common"
    agent = root / "agent"
    definition = common / "sarj" / "plt" / "common" / "integrations_manager.py"
    consumer = agent / "sarj" / "plt" / "agent" / "tool_builder.py"
    substitute = agent / "tests" / "test_tool_builder.py"
    for path in (definition, consumer, substitute):
        path.parent.mkdir(parents=True, exist_ok=True)
    for project in (common, agent):
        (project / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    definition.write_text(
        "class IntegrationsManager:\n"
        "    def __init__(self, store: CredentialStore) -> None:\n"
        "        self.store = store\n"
        "    def get_client(self) -> object: ...\n"
    )
    consumer.write_text(
        "from sarj.plt.common.integrations_manager import IntegrationsManager\n"
        "class ToolBuilder:\n"
        "    def __init__(self, manager: IntegrationsManager) -> None:\n"
        "        self.manager = manager\n"
    )
    substitute.write_text(
        "from unittest import mock\n"
        "from sarj.plt.common.integrations_manager import IntegrationsManager\n"
        "manager = mock.Mock(spec=IntegrationsManager)\n"
    )
    loaded = {path: path.read_text() for path in (definition, consumer, substitute)}
    rule = RequirePortForService()
    rule.prepare(ProjectIndexSet.build(list(loaded), loaded))

    diagnostics = rule.check(definition, loaded[definition])

    assert len(diagnostics) == 1
    assert "replaced in tests by a subclass or mock spec" in diagnostics[0].message


def test_message_is_exactly_the_shipped_text() -> None:
    # Mutation testing requires the complete diagnostic text to be pinned.
    assert _check(_SERVICE)[0].message == (
        "`ThingService` injects `ThingDAO` and exposes 2 public methods with no recognizable in-file "
        "or inherited port. If a real consumer needs substitution, define a small consumer-owned "
        "`Protocol` and type that consumer against it; otherwise suppress this advisory instead of "
        "adding an unused abstraction."
    )


def test_message_does_not_overstate_that_mocking_is_the_only_test_seam() -> None:
    message = _check(_SERVICE)[0].message
    assert "only way" not in message
    assert "consumer-owned" in message


def test_message_does_not_cite_another_repos_class_names() -> None:
    # The fix instruction has to be readable in any repository the rule runs in.
    message = _check(_SERVICE)[0].message
    assert "TaskStore" not in message
    assert "this codebase" not in message


def test_message_reports_the_public_method_count() -> None:
    assert "exposes 2 public methods" in _check(_SERVICE)[0].message


def test_message_counts_only_the_public_methods() -> None:
    message = _check(
        """
        class ThingService:
            def __init__(self, store: ThingDAO) -> None:
                self.store = store

            def read(self) -> str:
                return self.store.get()

            def write(self) -> None:
                self.store.put()

            def wipe(self) -> None: ...

            def _helper(self) -> None: ...
        """
    )[0].message
    assert "exposes 3 public methods" in message


def test_diagnostic_points_at_the_class_not_the_constructor() -> None:
    diags = _check(
        """
        import os


        class ThingService:
            def __init__(self, store: ThingDAO) -> None:
                self.store = store

            def read(self) -> str:
                return self.store.get()

            def write(self) -> None:
                self.store.put()
        """
    )
    assert [(d.line, d.col) for d in diags] == [(5, 1)]


@pytest.mark.parametrize(
    "class_name",
    ["ThingService", "ThingStore", "ThingDAO", "ThingDao", "PaymentGateway", "TokenProvider"],
    ids=["Service", "Store", "DAO", "Dao", "Gateway", "Provider"],
)
def test_service_family_names_fire(class_name: str) -> None:
    assert len(_check(_SERVICE.replace("ThingService", class_name))) == 1


@pytest.mark.parametrize(
    "class_name",
    [
        "ThingClient",
        "ThingRepository",
        "ThingRepo",
        "ThingManager",
        "ThingRouter",
        "ThingMiddleware",
        "ThingAdapter",
        "ThingBuilder",
        "ThingHandler",
        "ThingHelper",
        "StateProposer",
        "QueryContextProcessor",
        "AirflowInstance",
        "Restore",
        "Bookstore",
    ],
    ids=[
        "Client-is-a-vendor-wrapper",
        "Repository-is-overloaded",
        "Repo-is-overloaded",
        "Manager",
        "Router-is-the-composition-root",
        "Middleware",
        "Adapter",
        "Builder",
        "Handler",
        "Helper",
        "Proposer-is-not-house-port-vocabulary",
        "Processor-is-not-house-port-vocabulary",
        "Instance-is-not-house-port-vocabulary",
        "lowercase-store-tail",
        "compound-word",
    ],
)
def test_names_outside_the_service_family_are_silent(class_name: str) -> None:
    assert _check(_SERVICE.replace("ThingService", class_name)) == []


def test_private_class_is_exempt() -> None:
    assert _check(_SERVICE.replace("ThingService", "_ThingService")) == []


def test_public_twin_of_the_private_class_fires() -> None:
    assert len(_check(_SERVICE.replace("ThingService", "InternalThingService"))) == 1


@pytest.mark.parametrize("class_name", ["BaseThingService", "AbstractThingService"], ids=["Base", "Abstract"])
def test_base_named_class_is_the_port_being_asked_for(class_name: str) -> None:
    assert _check(_SERVICE.replace("ThingService", class_name)) == []


def test_base_prefix_needs_a_capital_to_count() -> None:
    # `Baseline...` is a word beginning with "Base", not a base class.
    assert len(_check(_SERVICE.replace("ThingService", "BaselineService"))) == 1


def _handler_service(parameter: str) -> str:
    return f"""
        class ThingService:
            def __init__(self, store: ThingDAO) -> None:
                self.store = store

            def read(self, {parameter}) -> str:
                return self.store.get()

            def write(self) -> None:
                self.store.put()
        """


@pytest.mark.parametrize(
    "parameter",
    [
        "request: Request",
        "request: fastapi.Request",
        "response: Response",
        "background_tasks: BackgroundTasks",
        "websocket: WebSocket",
        "file: UploadFile",
        "x_mock: Annotated[list[str] | None, Header()] = None",
        "page: Annotated[int, Query()] = 1",
        "store: Annotated[ThingStore, Depends(get_store)]",
        "payload: Annotated[dict[str, str], Body()]",
        "thing_id: Annotated[str, Path()]",
        "name: Annotated[str, Form()]",
        "upload: Annotated[bytes, File()]",
        "session: Annotated[str, Cookie()]",
        "scopes: Annotated[str, Security(oauth)]",
        "store: ThingStore = Depends(get_store)",
        "x_mock: str = Header(None)",
    ],
    ids=[
        "Request",
        "dotted-Request",
        "Response",
        "BackgroundTasks",
        "WebSocket",
        "UploadFile",
        "Annotated-Header",
        "Annotated-Query",
        "Annotated-Depends",
        "Annotated-Body",
        "Annotated-Path",
        "Annotated-Form",
        "Annotated-File",
        "Annotated-Cookie",
        "Annotated-Security",
        "default-Depends",
        "default-Header",
    ],
)
def test_route_handler_signatures_suppress(parameter: str) -> None:
    # A first-party `ReceiptService` is `ReceiptRouter`'s body: a router that happens to be named `*Service`, so the name gate cannot see it.
    assert _check(_handler_service(parameter)) == []


def test_the_same_class_without_the_web_parameter_fires() -> None:
    assert len(_check(_handler_service("key: str"))) == 1


def test_pathlib_path_parameter_is_not_a_route_marker() -> None:
    # `Path` is a FastAPI marker only in its call form; `path: Path` is pathlib.
    assert len(_check(_handler_service("path: Path"))) == 1


def test_private_method_taking_a_request_does_not_suppress() -> None:
    # Only the public surface decides whether the class is a transport boundary.
    assert (
        len(
            _check(
                """
                class ThingService:
                    def __init__(self, store: ThingDAO) -> None:
                        self.store = store

                    def read(self) -> str:
                        return self.store.get()

                    def write(self) -> None:
                        self.store.put()

                    def _log(self, request: Request) -> None: ...
                """
            )
        )
        == 1
    )


def test_domain_type_ending_in_request_is_not_a_route_marker() -> None:
    assert len(_check(_handler_service("args: ExtractFromUrlRequest"))) == 1


@pytest.mark.parametrize(
    "base",
    [
        "ABC",
        "abc.ABC",
        "Protocol",
        "typing.Protocol",
        "ThingStorePort",
        "livekit.agents.Agent",
        "BaseHTTPMiddleware",
        "celery.Task",
        "BaseModel",
        "TypedDict",
        "NamedTuple",
        "Enum",
        "Exception",
        "LoggingMixin",
        "object, ThingMixin",
    ],
    ids=[
        "ABC",
        "dotted-ABC",
        "Protocol",
        "dotted-Protocol",
        "first-party-port",
        "livekit-Agent",
        "starlette-middleware",
        "celery-Task",
        "pydantic",
        "TypedDict",
        "NamedTuple",
        "Enum",
        "Exception",
        "mixin",
        "object-plus-mixin",
    ],
)
def test_any_base_class_suppresses(base: str) -> None:
    assert _check(_SERVICE.replace("class ThingService:", f"class ThingService({base}):")) == []


def test_explicit_object_base_still_fires() -> None:
    assert len(_check(_SERVICE.replace("class ThingService:", "class ThingService(object):"))) == 1


def test_external_base_with_same_tail_suppresses_project_evidence(tmp_path: Path) -> None:
    root = tmp_path / "project"
    package = root / "app"
    package.mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    (package / "__init__.py").write_text("")
    definition = package / "tts.py"
    definition.write_text(
        "from framework import tts\n"
        "class TTS(tts.TTS[str]):\n"
        "    def synthesize(self, text: str): ...\n"
        "    def stream(self): ...\n"
    )
    consumers: list[Path] = []
    for name in ("first", "second"):
        consumer = package / f"{name}.py"
        consumer.write_text(
            "from app.tts import TTS\n"
            f"class {name.title()}:\n"
            "    def __init__(self, tts: TTS) -> None:\n"
            "        self.tts = tts\n"
        )
        consumers.append(consumer)
    paths = [definition, *consumers]
    loaded = {path: path.read_text() for path in paths}
    rule = RequirePortForService()
    rule.prepare(ProjectIndexSet.build(paths, loaded))

    assert rule.check(definition, loaded[definition]) == []


def test_generic_base_does_not_count_as_a_service_port() -> None:
    assert len(_check(_SERVICE.replace("class ThingService:", "class ThingService(Generic[T]):"))) == 1


def test_unknown_metaclass_does_not_count_as_a_service_port() -> None:
    assert len(_check(_SERVICE.replace("class ThingService:", "class ThingService(metaclass=SingletonMeta):"))) == 1


def test_metaclass_keyword_suppresses() -> None:
    assert _check(_SERVICE.replace("class ThingService:", "class ThingService(metaclass=ABCMeta):")) == []


def test_abstractmethod_in_body_suppresses() -> None:
    assert (
        _check(
            """
            class ThingService:
                def __init__(self, store: ThingStore) -> None:
                    self.store = store

                @abstractmethod
                def read(self) -> str: ...

                def write(self) -> None: ...
            """
        )
        == []
    )


def test_overload_signatures_do_not_turn_a_concrete_service_into_a_port() -> None:
    diagnostics = _check(
        """
        class ThingService:
            def __init__(self, store: ThingDAO) -> None:
                self.store = store

            @overload
            def read(self) -> str: ...

            def read(self) -> str:
                return self.store.get()

            def write(self) -> None:
                self.store.put()
        """
    )
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ071"


@pytest.mark.parametrize(
    "decorator",
    ["@implementer(IThingService)", "@zope.interface.implementer(IThingService)", "@runtime_checkable"],
    ids=["zope-implementer", "dotted-implementer", "runtime_checkable"],
)
def test_interface_declaring_class_decorator_suppresses(decorator: str) -> None:
    assert _check(f"{decorator}\n{_SERVICE.lstrip()}") == []


def test_unrelated_class_decorator_still_fires() -> None:
    assert len(_check(f"@final\n{_SERVICE.lstrip()}")) == 1


@pytest.mark.parametrize(
    "decorator",
    ["@dataclass", "@dataclass(frozen=True)", "@dataclasses.dataclass", "@define", "@attrs.define"],
    ids=["dataclass", "frozen-dataclass", "dotted-dataclass", "attrs-define", "dotted-attrs"],
)
def test_record_decorators_suppress(decorator: str) -> None:
    assert _check(f"{decorator}\n{_SERVICE.lstrip()}") == []


def test_parameter_typed_by_a_same_module_data_class_is_not_a_collaborator() -> None:
    assert (
        _check(
            """
            class ThingRow(BaseModel):
                key: str


            class ThingService:
                def __init__(self, row: ThingRow) -> None:
                    self.row = row

                def read(self) -> str: ...

                def write(self) -> None: ...
            """
        )
        == []
    )


def test_parameter_typed_by_a_same_module_service_class_is_a_collaborator() -> None:
    assert (
        len(
            _check(
                """
                class ThingDAO:
                    def get(self) -> str: ...
                    def put(self) -> None: ...


                class ThingService:
                    def __init__(self, store: ThingDAO) -> None:
                        self.store = store

                    def read(self) -> str:
                        return self.store.get()

                    def write(self) -> None:
                        self.store.put()
                """
            )
        )
        # Both classes are service-shaped with two public methods, but only the one
        # that injects a collaborator fires.
        == 1
    )


def test_parameter_typed_by_a_same_module_enum_is_not_a_collaborator() -> None:
    assert (
        _check(
            """
            class Theme(Enum):
                DARK = "dark"


            class ThingService:
                def __init__(self, theme: Theme) -> None:
                    self.theme = theme

                def read(self) -> str: ...

                def write(self) -> None: ...
            """
        )
        == []
    )


@pytest.mark.parametrize(
    "declaration",
    [
        "class ThingRow(TypedDict):\n    key: str",
        "class ThingRow(NamedTuple):\n    key: str",
        "@dataclass\nclass ThingRow:\n    key: str",
        "@attrs.define\nclass ThingRow:\n    key: str",
    ],
    ids=["TypedDict", "NamedTuple", "dataclass", "attrs"],
)
def test_same_module_record_is_a_value_not_a_collaborator(declaration: str) -> None:
    declaration = textwrap.indent(declaration, "        ")
    source = f"""
{declaration}


        class ThingService:
            def __init__(self, row: ThingRow) -> None:
                self.row = row

            def read(self) -> str: ...

            def write(self) -> None: ...
        """
    assert _check(source) == []


@pytest.mark.parametrize(
    "annotation",
    [
        "str",
        "int",
        "bool",
        "float",
        "bytes",
        "Path",
        "UUID",
        "datetime",
        "timedelta",
        "Decimal",
        "list[str]",
        "dict[str, int]",
        "frozenset[str]",
        "Sequence[str]",
        "Callable[[], None]",
        "Dict[str, Any]",
        "List[int]",
        "Optional[Dict[str, Any]]",
        "str | None",
        "Any",
    ],
    ids=[
        "str",
        "int",
        "bool",
        "float",
        "bytes",
        "Path",
        "UUID",
        "datetime",
        "timedelta",
        "Decimal",
        "list",
        "dict",
        "frozenset",
        "Sequence",
        "Callable",
        "typing-Dict",
        "typing-List",
        "Optional-Dict",
        "optional-str",
        "Any",
    ],
)
def test_value_parameters_are_not_collaborators(annotation: str) -> None:
    assert _check(_SERVICE.replace("store: ThingDAO", f"store: {annotation}")) == []


@pytest.mark.parametrize(
    "annotation",
    [
        "ServerSettings",
        "AppConfig",
        "Configuration",
        "RetryOptions",
        "Logger",
        "structlog.Logger",
        "Clock",
        "JobContext",
        "ViewportSize",
    ],
    ids=["Settings", "Config", "Configuration", "Options", "Logger", "dotted-Logger", "Clock", "Context", "Size"],
)
def test_configuration_and_ambient_runtime_are_not_collaborators(annotation: str) -> None:
    assert _check(_SERVICE.replace("store: ThingDAO", f"store: {annotation}")) == []


def test_one_real_collaborator_beside_configuration_still_fires() -> None:
    assert (
        len(
            _check(
                """
                class ThingService:
                    def __init__(self, settings: ServerSettings, store: ThingDAO) -> None:
                        self.settings = settings
                        self.store = store

                    def read(self) -> str:
                        return self.store.get()

                    def write(self) -> None:
                        self.store.put()
                """
            )
        )
        == 1
    )


@pytest.mark.parametrize(
    "annotation",
    [
        "ThingDAO",
        "stores.ThingDAO",
        "'ThingDAO'",
        "Annotated[ThingDAO, Dep()]",
    ],
    ids=["plain", "dotted", "forward-ref", "Annotated"],
)
def test_collaborator_annotation_forms(annotation: str) -> None:
    assert len(_check(_SERVICE.replace("store: ThingDAO", f"store: {annotation}"))) == 1


@pytest.mark.parametrize(
    "annotation",
    ["ThingDAO | None", "Optional[ThingDAO]", "Union[ThingDAO, None]"],
    ids=["pep604", "Optional", "Union"],
)
def test_optional_collaborator_does_not_imply_a_service_port(annotation: str) -> None:
    assert _check(_SERVICE.replace("store: ThingDAO", f"store: {annotation}")) == []


def test_union_with_none_is_an_optional_collaborator() -> None:
    assert _check(_SERVICE.replace("store: ThingDAO", "store: Union[ThingDAO, None]")) == []


def test_union_of_only_values_is_not_a_collaborator() -> None:
    assert _check(_SERVICE.replace("store: ThingDAO", "store: Union[str, int, None]")) == []


def test_unannotated_parameter_is_not_a_collaborator() -> None:
    assert (
        _check(
            """
            class ThingService:
                def __init__(self, store) -> None:
                    self.store = store

                def read(self) -> str: ...

                def write(self) -> None: ...
            """
        )
        == []
    )


def test_collaborator_must_be_stored_on_self() -> None:
    assert (
        _check(
            """
            class ThingService:
                def __init__(self, store: ThingStore) -> None:
                    store.warm()

                def read(self) -> str: ...

                def write(self) -> None: ...
            """
        )
        == []
    )


@pytest.mark.parametrize(
    "methods",
    [
        """
        def read(self) -> str:
            return self.dao.name

        def write(self) -> None:
            consume(self.dao)
        """,
        """
        def read(self) -> str:
            return self.dao.get()

        def write(self) -> None:
            pass
        """,
        """
        def read(self) -> str:
            def later() -> str:
                return self.dao.get()
            return later.__name__

        def write(self) -> None:
            callback = lambda: self.dao.put()
            consume(callback)
        """,
    ],
    ids=["read-and-pass", "only-one-method", "nested-callables"],
)
def test_collaborator_needs_calls_from_two_public_methods(methods: str) -> None:
    source = f"""
        class ThingService:
            def __init__(self, dao: ThingDAO) -> None:
                self.dao = dao

{textwrap.indent(textwrap.dedent(methods), "            ")}
    """

    assert _check(source) == []


def test_nested_constructor_storage_does_not_retain_a_collaborator() -> None:
    assert (
        _check(
            """
            class ThingService:
                def __init__(self, dao: ThingDAO) -> None:
                    def install() -> None:
                        self.dao = dao

                def read(self) -> str:
                    return self.dao.get()

                def write(self) -> None:
                    self.dao.put()
            """
        )
        == []
    )


def test_collaborator_stored_under_a_private_attribute_counts() -> None:
    source = _SERVICE.replace("self.store", "self._store")
    assert len(_check(source)) == 1


def test_collaborator_stored_under_a_differently_named_attribute_counts() -> None:
    source = _SERVICE.replace("self.store", "self.backend")
    assert len(_check(source)) == 1


def test_unrelated_value_stored_under_the_parameter_name_does_not_count() -> None:
    assert _check(_SERVICE.replace("self.store = store", "self.store = None")) == []


def test_collaborator_stored_by_annotated_assignment_counts() -> None:
    assert len(_check(_SERVICE.replace("self.store = store", "self.store: ThingDAO = store"))) == 1


def test_collaborator_stored_through_cast_counts() -> None:
    source = "from typing import cast\n" + _SERVICE.replace("self.store = store", "self.store = cast(ThingDAO, store)")
    assert len(_check(source)) == 1


def test_unproven_local_cast_does_not_count_as_transparent() -> None:
    source = _SERVICE.replace("self.store = store", "self.store = cast(ThingDAO, store)")
    assert _check(source) == []


def test_overwritten_constructor_field_does_not_retain_the_injected_collaborator() -> None:
    source = _SERVICE.replace("self.store = store", "self.store = store\n        self.store = DefaultDAO()")
    assert _check(source) == []


def test_constructor_field_written_from_two_parameters_has_ambiguous_provenance() -> None:
    source = _SERVICE.replace("store: ThingDAO", "store: ThingDAO, mode: str").replace(
        "self.store = store", "self.store = store\n        self.store = mode"
    )
    assert _check(source) == []


def test_statically_dead_constructor_storage_does_not_retain_the_collaborator() -> None:
    source = _SERVICE.replace("self.store = store", "if False:\n            self.store = store")
    assert _check(source) == []


@pytest.mark.parametrize("terminator", ["return", "raise RuntimeError"], ids=["return", "raise"])
def test_unreachable_constructor_storage_does_not_retain_the_collaborator(terminator: str) -> None:
    source = _SERVICE.replace("self.store = store", f"{terminator}\n        self.store = store")
    assert _check(source) == []


@pytest.mark.parametrize(
    "replacement",
    [
        "self.store = store\n        if flag:\n            self.store = DefaultDAO()",
        "self.store = store\n        with scope():\n            self.store = DefaultDAO()",
        "if flag:\n            return\n        else:\n            raise RuntimeError\n        self.store = store",
        "while True:\n            pass\n        self.store = store",
    ],
    ids=["dynamic-if-write", "with-write", "terminating-if", "nonterminating-while"],
)
def test_ambiguous_constructor_control_flow_abstains(replacement: str) -> None:
    assert _check(_SERVICE.replace("self.store = store", replacement)) == []


def test_collaborator_stored_with_default_fallback_is_exempt() -> None:
    source = _SERVICE.replace("self.store = store", "self.store = store or DefaultDAO()")
    assert _check(source) == []


@pytest.mark.parametrize(
    "signature",
    [
        "dao: ThingDAO = DefaultDAO()",
        "*, dao: ThingDAO = DefaultDAO()",
    ],
    ids=["positional", "keyword-only"],
)
def test_defaulted_collaborator_does_not_imply_a_service_port(signature: str) -> None:
    source = _SERVICE.replace("store: ThingDAO", signature).replace("store", "dao")
    assert _check(source) == []


@pytest.mark.parametrize(
    "signature",
    [
        "store: ThingStore, dao: ThingDAO",
        "dao: ThingDAO, store: ThingStore",
    ],
    ids=["persistence-first", "persistence-last"],
)
def test_persistence_dependency_exempts_the_whole_application_service(signature: str) -> None:
    assert (
        _check(
            f"""
            class ProvisioningService:
                def __init__(self, {signature}) -> None:
                    self.store = store
                    self.dao = dao

                def add(self) -> None:
                    self.store.add()
                    self.dao.reload()

                def remove(self) -> None:
                    self.store.remove()
                    self.dao.reload()
            """
        )
        == []
    )


def test_optional_persistence_dependency_does_not_hide_a_required_collaborator() -> None:
    assert (
        len(
            _check(
                """
                class ThingService:
                    def __init__(self, dao: ThingDAO, store: ThingStore | None = None) -> None:
                        self.dao = dao
                        self.store = store

                    def read(self) -> str:
                        return self.dao.get()

                    def write(self) -> None:
                        self.dao.put()
                """
            )
        )
        == 1
    )


def test_unrelated_transformation_of_collaborator_does_not_count_as_storage() -> None:
    assert _check(_SERVICE.replace("self.store = store", "self.store = summarize(store)")) == []


def test_keyword_only_collaborator_counts() -> None:
    assert len(_check(_SERVICE.replace("self, store:", "self, *, store:"))) == 1


def test_class_without_init_is_exempt() -> None:
    assert (
        _check(
            """
            class ThingService:
                store: ThingStore

                def read(self) -> str: ...

                def write(self) -> None: ...
            """
        )
        == []
    )


def test_single_public_method_is_a_function_in_a_trenchcoat() -> None:
    assert (
        _check(
            """
            class ThingService:
                def __init__(self, store: ThingStore) -> None:
                    self.store = store

                def read(self) -> str: ...
            """
        )
        == []
    )


def test_call_only_strategy_object_is_exempt() -> None:
    assert (
        _check(
            """
            class ThingService:
                def __init__(self, store: ThingStore) -> None:
                    self.store = store

                def __call__(self) -> str: ...

                def __repr__(self) -> str: ...
            """
        )
        == []
    )


def test_private_methods_do_not_reach_the_floor() -> None:
    assert (
        _check(
            """
            class ThingService:
                def __init__(self, store: ThingStore) -> None:
                    self.store = store

                def read(self) -> str: ...

                def _helper(self) -> None: ...
            """
        )
        == []
    )


@pytest.mark.parametrize(
    "decorator",
    ["@property", "@cached_property", "@staticmethod", "@classmethod", "@functools.cached_property"],
    ids=["property", "cached_property", "staticmethod", "classmethod", "dotted-cached_property"],
)
def test_descriptors_and_factories_do_not_reach_the_floor(decorator: str) -> None:
    assert (
        _check(
            f"""
            class ThingService:
                def __init__(self, store: ThingStore) -> None:
                    self.store = store

                def read(self) -> str: ...

                {decorator}
                def other(self) -> str: ...
            """
        )
        == []
    )


def test_async_public_methods_count() -> None:
    assert (
        len(
            _check(
                """
                class ThingService:
                    def __init__(self, store: ThingDAO) -> None:
                        self.store = store

                    async def read(self) -> str:
                        return await self.store.get()

                    async def write(self) -> None:
                        await self.store.put()
                """
            )
        )
        == 1
    )


def test_class_named_after_a_port_defined_in_the_module_is_exempt() -> None:
    # litellm's `CachedOAuthTokenStore` beside `class OAuthTokenStore(Protocol)`:
    # structural conformance is still substitutability.
    assert (
        _check(
            """
            class TokenStore(Protocol):
                def fetch(self) -> str: ...


            class CachedTokenStore:
                def __init__(self, inner: TokenStore) -> None:
                    self.inner = inner

                def fetch(self) -> str: ...

                def invalidate(self) -> None: ...
            """
        )
        == []
    )


def test_class_named_after_an_imported_port_is_exempt() -> None:
    assert (
        _check(
            """
            from app.ports import TokenStore


            class CachedTokenStore:
                def __init__(self, inner: TokenStore) -> None:
                    self.inner = inner

                def fetch(self) -> str: ...

                def invalidate(self) -> None: ...
            """
        )
        == []
    )


def test_class_whose_suffix_is_not_in_scope_still_fires() -> None:
    assert (
        len(
            _check(
                """
                from app.ports import SomethingElse


                class CachedTokenStore:
                    def __init__(self, inner: ThingDAO) -> None:
                        self.inner = inner

                    def fetch(self) -> str:
                        return self.inner.fetch()

                    def invalidate(self) -> None:
                        self.inner.invalidate()
                """
            )
        )
        == 1
    )


def test_name_containing_a_service_tail_mid_word_is_silent() -> None:
    # The gate is a tail, not a substring: `BigThingServiceRunner` contains `Service` but does not end in it. (The
    # conjunct that the *port suffix* must itself be service-shaped is pinned separately, below.)
    assert (
        len(
            _check(
                """
                from app.models import ThingService


                class BigThingServiceRunner:
                    def __init__(self, store: ThingStore) -> None:
                        self.store = store

                    def read(self) -> str: ...

                    def write(self) -> None: ...
                """
            )
        )
        == 0
    )


def test_port_suffix_must_start_at_a_camel_case_boundary() -> None:
    # `ationService` is a suffix of `NotificationService` and is service-shaped, but it starts mid-word, so it is a coincidence rather than a qualified port name.
    assert (
        len(
            _check(
                """
                from app.legacy import ationService


                class NotificationService:
                    def __init__(self, store: ThingDAO) -> None:
                        self.store = store

                    def read(self) -> str:
                        return self.store.get()

                    def write(self) -> None:
                        self.store.put()
                """
            )
        )
        == 1
    )


def test_uppercase_suffix_that_is_not_service_shaped_does_not_exempt() -> None:
    # `AO` starts at a capital and is in scope, but it is not a port name — this is the
    # conjunct that stops a partial token from acting as one.
    assert (
        len(
            _check(
                """
                from app.legacy import AO


                class PaymentDAO:
                    def __init__(self, store: ThingDAO) -> None:
                        self.store = store

                    def read(self) -> str:
                        return self.store.get()

                    def write(self) -> None:
                        self.store.put()
                """
            )
        )
        == 1
    )


def test_port_suffix_may_start_one_character_in() -> None:
    # `PTokenStore` qualifies `TokenStore` with a single letter; the suffix scan has to
    # start at index 1, not 2.
    assert (
        _check(
            """
            from app.ports import TokenStore


            class PTokenStore:
                def __init__(self, inner: TokenStore) -> None:
                    self.inner = inner

                def fetch(self) -> str: ...

                def invalidate(self) -> None: ...
            """
        )
        == []
    )


def test_the_whole_class_name_is_not_its_own_port() -> None:
    # The scan must stay on *proper* suffixes: a class is never exempted by itself.
    assert (
        len(
            _check(
                """
                class TokenStore:
                    def __init__(self, inner: ThingGateway) -> None:
                        self.inner = inner

                    def fetch(self) -> str:
                        return self.inner.fetch()

                    def invalidate(self) -> None:
                        self.inner.invalidate()
                """
            )
        )
        == 1
    )


def test_import_alias_binds_the_port_name() -> None:
    assert (
        _check(
            """
            from app.ports import Port as TokenStore


            class CachedTokenStore:
                def __init__(self, inner: TokenStore) -> None:
                    self.inner = inner

                def fetch(self) -> str: ...

                def invalidate(self) -> None: ...
            """
        )
        == []
    )


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_thing.py",
        "app/tests/helpers.py",
        "app/conftest.py",
        "app/thing_test.py",
        "common/testing/llm_judge.py",
        "app/fakes/thing.py",
        "app/mocks/thing.py",
        "webserver/test_fakes/stores.py",
        "app/fakes.py",
        "app/mock_thing_store.py",
    ],
    ids=[
        "tests-dir",
        "nested-tests-dir",
        "conftest",
        "test-suffix",
        "testing-dir",
        "fakes-dir",
        "mocks-dir",
        "test_fakes-dir",
        "fakes-stem",
        "mock-stem",
    ],
)
def test_test_and_double_paths_are_exempt(path: str) -> None:
    assert _check(_SERVICE, path=path) == []


@pytest.mark.parametrize(
    "path",
    [
        "scripts/provision.py",
        "bin/run.py",
        "tools/backfill.py",
        "db/migrations/0001_init.py",
        "app/management/commands/sync.py",
    ],
    ids=["scripts", "bin", "tools", "migrations", "management-commands"],
)
def test_program_directories_are_exempt(path: str) -> None:
    assert _check(_SERVICE, path=path) == []


def test_library_path_fires() -> None:
    assert len(_check(_SERVICE, path="app/services/thing_service.py")) == 1


def test_nested_tools_package_is_library_code() -> None:
    assert len(_check(_SERVICE, path="app/services/tools/thing_service.py")) == 1


def test_module_with_a_main_guard_is_a_program() -> None:
    # A first-party `AdminApiClient` lives in an argparse provisioning script that
    # nothing imports; there is no consumer to decouple.
    program = (
        f'{_SERVICE}\n\ndef main() -> None:\n    ThingService(store=None)\n\n\nif __name__ == "__main__":\n    main()\n'
    )
    assert _check(program) == []


def test_same_module_without_the_main_guard_fires() -> None:
    library = f"{_SERVICE}\n\ndef main() -> None:\n    ThingService(store=None)\n"
    assert len(_check(library)) == 1


def test_main_guard_must_be_top_level() -> None:
    # A `__name__` check buried inside a function does not make the module a program.
    nested = f'{_SERVICE}\n\ndef main() -> None:\n    if __name__ == "__main__":\n        pass\n'
    assert len(_check(nested)) == 1


def test_a_top_level_if_that_is_not_a_main_guard_does_not_exempt() -> None:
    # The `if` has to test `__name__`; any other module-level branch is ordinary code.
    guarded = f"{_SERVICE}\n\nif TYPE_CHECKING:\n    from app.stores import ThingStore\n"
    assert len(_check(guarded)) == 1


@pytest.mark.parametrize(
    "test",
    [
        "__name__ != '__main__'",
        "__name__ == '__worker__'",
        "__name__ == '__main__' and ENABLED",
        "__name__",
    ],
)
def test_only_the_exact_main_guard_exempts_a_module(test: str) -> None:
    source = f"{_SERVICE}\n\nif {test}:\n    main()\n"
    assert len(_check(source)) == 1


def test_reversed_main_guard_exempts_a_module() -> None:
    source = f"{_SERVICE}\n\nif '__main__' == __name__:\n    main()\n"
    assert _check(source) == []


def test_generated_source_is_exempt() -> None:
    assert _check(f'"""@generated by protoc - do not edit."""\n{_SERVICE}') == []


def test_near_identical_source_without_the_generated_header_fires() -> None:
    assert len(_check(f'"""Thing services."""\n{_SERVICE}')) == 1


def test_syntax_error_source_yields_nothing() -> None:
    assert _check("class ThingService(:\n    def (") == []


def test_empty_source_yields_nothing() -> None:
    assert _check("") == []


def test_unparseable_forward_reference_is_ignored() -> None:
    assert _check(_SERVICE.replace("store: ThingDAO", 'store: "Thing DAO"')) == []


def test_non_string_constant_annotation_is_ignored() -> None:
    assert _check(_SERVICE.replace("store: ThingDAO", "store: None")) == []


@pytest.mark.parametrize(
    "annotation",
    ["Awaitable[ThingDAO]", "Final[ThingDAO]", "ClassVar[ThingDAO]"],
    ids=["Awaitable", "Final", "ClassVar"],
)
def test_transparent_generics_are_unwrapped(annotation: str) -> None:
    assert len(_check(_SERVICE.replace("store: ThingDAO", f"store: {annotation}"))) == 1


def test_only_the_first_argument_of_a_transparent_generic_is_read() -> None:
    # Known limit, pinned so it is a decision rather than a surprise: unwrapping takes `elts[0]`, so `Coroutine[Any, Any, ThingDAO]` reduces to `Any` and reads as a value.
    assert _check(_SERVICE.replace("store: ThingDAO", "store: Coroutine[Any, Any, ThingDAO]")) == []


def test_subscripted_project_type_keeps_the_container_name() -> None:
    # `stores.Registry[Row]` is a project type, so the outer name is the collaborator.
    assert len(_check(_SERVICE.replace("store: ThingDAO", "store: stores.Registry[Row]"))) == 1


@pytest.mark.parametrize(
    "annotation",
    ["dict[str, ThingStore]", "list[ThingStore]", "tuple[ThingStore, ...]"],
    ids=["dict", "list", "tuple"],
)
def test_subscripted_builtin_container_is_still_a_value(annotation: str) -> None:
    # A collection of collaborators is a collection, not one injected port: only the
    # container's own name is read, so these must not unwrap to `ThingStore`.
    assert _check(_SERVICE.replace("store: ThingDAO", f"store: {annotation}")) == []


def test_nested_class_is_outside_the_file_level_architecture_boundary() -> None:
    nested = f"class Outer:\n{textwrap.indent(_SERVICE, '    ')}"
    assert _check(nested) == []


def test_function_local_class_is_outside_the_file_level_architecture_boundary() -> None:
    assert (
        _check(
            """
        def build_service() -> type:
            class ThingService:
                def __init__(self, store: ThingDAO) -> None:
                    self.store = store

                def read(self) -> str:
                    return self.store.get()

                def write(self) -> None:
                    self.store.put()

            return ThingService
        """
        )
        == []
    )


def test_multiple_findings_are_sorted_by_position() -> None:
    diags = _check(
        """
            class BService:
                def __init__(self, store: BDAO) -> None:
                    self.store = store

                def read(self) -> str:
                    return self.store.get()

                def write(self) -> None:
                    self.store.put()


            class AService:
                def __init__(self, store: ADAO) -> None:
                    self.store = store

                def read(self) -> str:
                    return self.store.get()

                def write(self) -> None:
                    self.store.put()
        """
    )
    assert [d.line for d in diags] == sorted(d.line for d in diags)
    assert len(diags) == 2


def test_rule_metadata() -> None:
    rule = RequirePortForService()
    assert rule.id == "require-port-for-service"
    assert rule.code == "SARJ071"
    assert rule.documentation is not None
    assert rule.documentation.aliases == ()
    assert len(rule.description) >= 10


def test_local_concrete_base_does_not_count_as_a_service_port() -> None:
    source = """
class LocalBase:
    def helper(self) -> None: ...

class BillingService(LocalBase):
    def __init__(self, dao: BillingDAO) -> None:
        self.dao = dao

    def charge(self) -> None:
        self.dao.charge()
    def refund(self) -> None:
        self.dao.refund()
"""
    assert len(_check(source)) == 1


def test_transitively_inherited_local_protocol_counts_as_a_port() -> None:
    source = """
class Port(Protocol):
    def charge(self) -> None: ...
    def refund(self) -> None: ...

class SpecializedPort(Port):
    pass

class BillingService(SpecializedPort):
    def __init__(self, repo: BillingRepository) -> None:
        self.repo = repo

    def charge(self) -> None: ...
    def refund(self) -> None: ...
"""
    assert _check(source) == []


@pytest.mark.parametrize("annotation", ["AsyncConnectionPool", "httpx.AsyncClient", "AsyncSession"])
def test_runtime_driver_handle_is_not_treated_as_a_missing_port(annotation: str) -> None:
    source = _SERVICE.replace("store: ThingDAO", f"store: {annotation}")

    assert _check(source) == []


@pytest.mark.parametrize("annotation", ["ThingStore", "ThingRepository", "ThingRepo"])
def test_persistence_backed_service_does_not_imply_another_port(annotation: str) -> None:
    assert _check(_SERVICE.replace("store: ThingDAO", f"store: {annotation}")) == []


def test_absolute_top_level_script_path_is_exempt(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    (repository / ".git").mkdir(parents=True)

    assert RequirePortForService().check(repository / "scripts" / "sync.py", _SERVICE) == []


def test_absolute_nested_tools_package_remains_library_code(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    (repository / ".git").mkdir(parents=True)

    diagnostics = RequirePortForService().check(repository / "src" / "app" / "tools" / "service.py", _SERVICE)

    assert len(diagnostics) == 1


def test_literal_annotation_is_a_value_not_a_collaborator() -> None:
    assert _check(_SERVICE.replace("store: ThingDAO", "store: Literal['primary']")) == []


def test_framework_decorated_callback_is_not_a_service_boundary() -> None:
    source = _SERVICE.replace(
        "    def read(self, key: str) -> str:",
        "    @router.get('/things/{key}')\n    def read(self, key: str) -> str:",
    )
    assert _check(source) == []


def test_named_structural_protocol_satisfies_the_boundary_without_inheritance() -> None:
    source = """
class ThingServicePort(Protocol):
    def read(self, key: str) -> str: ...
    def write(self, key: str, value: str) -> None: ...

class ThingService:
    def __init__(self, dao: ThingDAO) -> None:
        self.dao = dao

    def read(self, key: str) -> str:
        return self.dao.get(key)

    def write(self, key: str, value: str) -> None:
        self.dao.put(key, value)

def sync(service: ThingServicePort) -> None:
    service.write("inbox", service.read("outbox"))
"""
    assert _check(source) == []


def test_exact_class_suppression_is_honored() -> None:
    source = _SERVICE.replace("class ThingService:", "class ThingService:  # sarj-noqa: SARJ071")
    assert _check(source) == []


def test_unrelated_class_suppression_does_not_hide_the_advisory() -> None:
    source = _SERVICE.replace("class ThingService:", "class ThingService:  # sarj-noqa: SARJ072")
    assert len(_check(source)) == 1


def test_calls_in_statically_dead_branches_do_not_supply_behavioral_evidence() -> None:
    source = _SERVICE.replace(
        "return self.store.get(key)", "if False:\n            self.store.get(key)\n        return ''"
    ).replace("self.store.put(key, value)", "if False:\n            self.store.put(key, value)")
    assert _check(source) == []


def test_calls_in_statically_dead_loops_do_not_supply_behavioral_evidence() -> None:
    source = _SERVICE.replace(
        "return self.store.get(key)", "while False:\n            self.store.get(key)\n        return ''"
    ).replace("self.store.put(key, value)", "while False:\n            self.store.put(key, value)")
    assert _check(source) == []


@pytest.mark.parametrize(
    ("read_body", "write_body"),
    [
        ("return None\n        self.store.get(key)", "return None\n        self.store.put(key, value)"),
        (
            "raise RuntimeError\n        self.store.get(key)",
            "raise RuntimeError\n        self.store.put(key, value)",
        ),
        ("return False and self.store.get(key)", "return True or self.store.put(key, value)"),
    ],
    ids=["after-return", "after-raise", "short-circuited-boolean"],
)
def test_unreachable_calls_do_not_supply_behavioral_evidence(read_body: str, write_body: str) -> None:
    source = _SERVICE.replace("return self.store.get(key)", read_body).replace("self.store.put(key, value)", write_body)
    assert _check(source) == []


@pytest.mark.parametrize(
    ("read_body", "write_body"),
    [
        (
            "with scope():\n            return None\n            self.store.get(key)",
            "with scope():\n            return None\n            self.store.put(key, value)",
        ),
        (
            "try:\n            return None\n            self.store.get(key)\n        finally:\n            pass",
            "try:\n            return None\n            self.store.put(key, value)\n        finally:\n            pass",
        ),
        (
            "for _ in ():\n            self.store.get(key)\n        return ''",
            "for _ in ():\n            self.store.put(key, value)",
        ),
        (
            "while True:\n            break\n            self.store.get(key)\n        return ''",
            "while True:\n            break\n            self.store.put(key, value)",
        ),
        (
            "match key:\n            case _:\n                return None\n                self.store.get(key)",
            "match key:\n            case _:\n                return None\n                self.store.put(key, value)",
        ),
    ],
    ids=["with", "try", "empty-for", "after-break", "match"],
)
def test_unsupported_compound_suites_do_not_supply_behavioral_evidence(read_body: str, write_body: str) -> None:
    source = _SERVICE.replace("return self.store.get(key)", read_body).replace("self.store.put(key, value)", write_body)
    assert _check(source) == []


@pytest.mark.parametrize(
    "prefix",
    [
        "while True:\n            pass",
        "match key:\n            case _:\n                return None",
    ],
    ids=["nonterminating-while", "terminating-match"],
)
def test_unsupported_compound_before_a_call_makes_the_method_abstain(prefix: str) -> None:
    source = _SERVICE.replace("return self.store.get(key)", f"{prefix}\n        return self.store.get(key)").replace(
        "self.store.put(key, value)", f"{prefix}\n        self.store.put(key, value)"
    )
    assert _check(source) == []


def test_nested_static_boolean_short_circuit_does_not_supply_behavioral_evidence() -> None:
    source = _SERVICE.replace("return self.store.get(key)", "return (0 or 1) or self.store.get(key)").replace(
        "self.store.put(key, value)", "return (1 and 0) and self.store.put(key, value)"
    )
    assert _check(source) == []


def test_chained_comparison_does_not_supply_unreachable_behavioral_evidence() -> None:
    source = _SERVICE.replace("return self.store.get(key)", "return 0 > 1 > self.store.get(key)").replace(
        "self.store.put(key, value)", "return 0 > 1 > self.store.put(key, value)"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    ("read_body", "write_body"),
    [
        (
            "return [self.store.get(key) for _ in ()]",
            "return [self.store.put(key, value) for _ in values if False]",
        ),
        (
            "return (self.store.get(key) for _ in values)",
            "return (self.store.put(key, value) for _ in values)",
        ),
    ],
    ids=["comprehensions", "deferred-generators"],
)
def test_expression_level_loops_do_not_supply_behavioral_evidence(read_body: str, write_body: str) -> None:
    source = _SERVICE.replace("return self.store.get(key)", read_body).replace("self.store.put(key, value)", write_body)
    assert _check(source) == []


def test_calls_in_statically_true_branches_supply_behavioral_evidence() -> None:
    source = _SERVICE.replace(
        "return self.store.get(key)", "if True:\n            return self.store.get(key)\n        return ''"
    ).replace("self.store.put(key, value)", "if True:\n            self.store.put(key, value)")
    assert len(_check(source)) == 1


def test_chained_collaborator_calls_supply_behavioral_evidence() -> None:
    source = _SERVICE.replace("self.store.get", "self.store.users.get").replace(
        "self.store.put", "self.store.users.put"
    )
    assert len(_check(source)) == 1


def test_unrelated_import_named_service_does_not_look_like_a_port() -> None:
    assert len(_check("from framework import Service\n" + _SERVICE)) == 1


def test_pep_695_service_class_passes_the_lexical_prefilter() -> None:
    source = _SERVICE.replace("class ThingService:", "class ThingService[T]:")
    assert len(_check(source)) == 1


_FACTORY_BOUNDARY = textwrap.dedent(
    """
    from importlib import import_module
    from typing import Protocol, runtime_checkable

    @runtime_checkable
    class Backend(Protocol):
        def read(self, key: str) -> str: ...
        def write(self, key: str, value: str) -> None: ...

    class Coordinator:
        def __init__(self, *, enabled: bool) -> None:
            backend: object = import_module('_native_backend')
            if not isinstance(backend, Backend):
                raise TypeError('missing native backend')
            self.backend: Backend = backend

        def read(self, key: str) -> str:
            return self.backend.read(key)

        def write(self, key: str, value: str) -> None:
            self.backend.write(key, value)

    class Consumer:
        def receive(self, key: str) -> str:
            return Coordinator(enabled=True).read(key)

        def send(self, key: str, value: str) -> None:
            Coordinator(enabled=True).write(key, value)
    """
)

_FACTORY_CASES = (
    EvaluationCase("native-lookup", Language.PYTHON, _FACTORY_BOUNDARY, ExpectedOutcome.MATCH),
    EvaluationCase(
        "top-level-function-consumers",
        Language.PYTHON,
        _FACTORY_BOUNDARY.split("class Consumer:", 1)[0]
        + "\ndef receive(key: str) -> str:\n    return Coordinator(enabled=True).read(key)\n\ndef send(key: str, value: str) -> None:\n    Coordinator(enabled=True).write(key, value)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "direct-factory-storage",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("self.backend: Backend = backend", "self.backend: Backend = native_backend()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "unused-port-homonym",
        Language.PYTHON,
        _FACTORY_BOUNDARY + "\nclass CoordinatorPort(Protocol):\n    def read(self, key: str) -> str: ...\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "one-consumed-operation",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("Coordinator(enabled=True).write(key, value)", "Coordinator(enabled=True).read(key)"),
    ),
    EvaluationCase(
        "static-utility-is-not-second-operation",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "class Consumer:",
            "    @staticmethod\n    def inspect(key: str, value: str) -> None: ...\n\nclass Consumer:",
        ).replace("Coordinator(enabled=True).write(key, value)", "Coordinator(enabled=True).inspect(key, value)"),
    ),
    EvaluationCase(
        "unused-concrete-class",
        Language.PYTHON,
        _FACTORY_BOUNDARY.split("class Consumer:", 1)[0],
    ),
    EvaluationCase(
        "unknown-api",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("self.backend: Backend = backend", "self.backend: Unknown = backend"),
    ),
    EvaluationCase(
        "qualified-type-homonym",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("self.backend: Backend = backend", "self.backend: external.Backend = backend"),
    ),
    EvaluationCase(
        "raw-object-api",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("self.backend: Backend = backend", "self.backend: object = backend"),
    ),
    EvaluationCase(
        "unresolved-value-origin",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("backend: object = import_module('_native_backend')", "backend: object = OTHER"),
    ),
    EvaluationCase(
        "rebound-factory-value",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "self.backend: Backend = backend", "backend = OTHER\n        self.backend: Backend = backend"
        ),
    ),
    EvaluationCase(
        "overwritten-field",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "self.backend: Backend = backend", "self.backend: Backend = backend\n        self.backend = OTHER"
        ),
    ),
    EvaluationCase(
        "data-owner",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "class Coordinator:", "from dataclasses import dataclass\n@dataclass\nclass Coordinator:"
        ),
    ),
    EvaluationCase(
        "persistence-collaborator",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("Backend", "BackendStore"),
    ),
    EvaluationCase(
        "runtime-driver-handle",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("Backend", "Connection"),
    ),
    EvaluationCase(
        "framework-implementation",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("class Coordinator:", "from framework import Handler\nclass Coordinator(Handler):"),
    ),
    EvaluationCase(
        "constructor-shadowed-in-consumer",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "def receive(self, key: str)", "def receive(self, key: str, Coordinator: object)"
        ).replace("def send(self, key: str, value: str)", "def send(self, key: str, value: str, Coordinator: object)"),
    ),
    EvaluationCase(
        "constructor-import-shadowed-in-consumer",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "return Coordinator(enabled=True).read(key)",
            "from unrelated import Coordinator\n        return Coordinator(enabled=True).read(key)",
        ).replace(
            "Coordinator(enabled=True).write(key, value)",
            "from unrelated import Coordinator\n        Coordinator(enabled=True).write(key, value)",
        ),
    ),
    EvaluationCase(
        "constructor-rebound-in-consumer",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "return Coordinator(enabled=True).read(key)",
            "Coordinator = OTHER\n        return Coordinator(enabled=True).read(key)",
        ).replace(
            "Coordinator(enabled=True).write(key, value)",
            "Coordinator = OTHER\n        Coordinator(enabled=True).write(key, value)",
        ),
    ),
    EvaluationCase(
        "constructor-function-rebinding",
        Language.PYTHON,
        _FACTORY_BOUNDARY + "\ndef Coordinator(*, enabled: bool) -> object:\n    return OTHER\n",
    ),
    EvaluationCase(
        "dormant-construction",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "return Coordinator(enabled=True).read(key)",
            "return 'value'\n        return Coordinator(enabled=True).read(key)",
        ),
    ),
    EvaluationCase(
        "exact-suppression",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("class Coordinator:", "class Coordinator:  # sarj-noqa: SARJ071"),
    ),
    EvaluationCase(
        "wrong-suppression",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("class Coordinator:", "class Coordinator:  # sarj-noqa: SARJ095"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "module-rebinding",
        Language.PYTHON,
        _FACTORY_BOUNDARY + "\nCoordinator = OTHER\n",
    ),
    EvaluationCase(
        "dead-conditional-consumer",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "return Coordinator(enabled=True).read(key)",
            "if False:\n            return Coordinator(enabled=True).read(key)\n        return ''",
        ),
    ),
    EvaluationCase(
        "inherited-public-protocol",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "class Coordinator:",
            "class Operations(Protocol):\n    def read(self, key: str) -> str: ...\n    def write(self, key: str, value: str) -> None: ...\n\nclass Coordinator(Operations):",
        ),
    ),
    EvaluationCase(
        "inherited-public-abc",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace("class Coordinator:", "from abc import ABC\nclass Coordinator(ABC):"),
    ),
    EvaluationCase(
        "malformed-input",
        Language.PYTHON,
        _FACTORY_BOUNDARY + "\nclass Broken(\n",
    ),
    EvaluationCase(
        "public-protocol-consumer",
        Language.PYTHON,
        _FACTORY_BOUNDARY.replace(
            "class Consumer:",
            "class CoordinatorPort(Protocol):\n    def read(self, key: str) -> str: ...\n    def write(self, key: str, value: str) -> None: ...\n\ndef coordinator() -> CoordinatorPort:\n    return Coordinator(enabled=True)\n\nclass Consumer:",
        )
        .replace("Coordinator(enabled=True).read(key)", "coordinator().read(key)")
        .replace("Coordinator(enabled=True).write(key, value)", "coordinator().write(key, value)"),
    ),
)


@pytest.mark.parametrize("case", _FACTORY_CASES, ids=tuple(case.case_id for case in _FACTORY_CASES))
def test_factory_boundary_needs_concrete_behavior_and_production_consumption(case: EvaluationCase) -> None:
    path = Path("app/routing.py")
    rule = RequirePortForService()
    rule.prepare(ProjectIndexSet.single(path, case.source))
    diagnostics = rule.check(path, case.source)
    assert len(diagnostics) == (1 if case.expected is ExpectedOutcome.MATCH else 0)
    if diagnostics:
        assert diagnostics[0].severity is Severity.WARNING
        assert "Coordinator" in diagnostics[0].message


@pytest.mark.parametrize(
    ("consumer_file", "prefix", "constructor", "expected"),
    [
        ("routing.py", "from app.native.adapter import Coordinator as Adapter\n", "Adapter", 1),
        ("routing.py", "import app.native.adapter as native\n", "native.Coordinator", 1),
        ("routing.py", "from app.native.adapter import Coordinator\nCoordinator = OTHER\n", "Coordinator", 0),
        ("test_routing.py", "from app.native.adapter import Coordinator\n", "Coordinator", 0),
        ("routing.py", "# @generated - do not edit\nfrom app.native.adapter import Coordinator\n", "Coordinator", 0),
        ("routing.py", "from unrelated.adapter import Coordinator\n", "Coordinator", 0),
    ],
    ids=["alias", "namespace", "rebound", "tests", "generated", "unrelated"],
)
def test_factory_consumers_resolve_owned_namespace_without_guessing(
    tmp_path: Path, consumer_file: str, prefix: str, constructor: str, expected: int
) -> None:
    package = tmp_path / "app"
    native = package / "native"
    native.mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    definition = native / "adapter.py"
    consumer = package / consumer_file
    source, consumers = _FACTORY_BOUNDARY.split("class Consumer:", 1)
    sources = {
        definition: source,
        consumer: prefix
        + "class Consumer:"
        + consumers.replace("Coordinator(enabled=True)", f"{constructor}(enabled=True)"),
    }
    for path, text in sources.items():
        path.write_text(text)
    rule = RequirePortForService()
    rule.prepare(ProjectIndexSet.build(list(sources), sources))
    assert len(rule.check(definition, source)) == expected


_AUDIT_FACTORY_REBINDINGS = (
    "backend, other = OTHER, None",
    "backend, *other = [OTHER]",
    "backend += OTHER",
    "del backend",
    "(backend := OTHER)",
    "from external import backend",
    "def backend():\n            return OTHER",
    "class backend:\n            pass",
    "try:\n            raise ValueError\n        except ValueError as backend:\n            pass",
    "match OTHER:\n            case backend:\n                pass",
)


@pytest.mark.parametrize("rebinding", _AUDIT_FACTORY_REBINDINGS)
def test_factory_origins_reject_real_runtime_rebindings(rebinding: str, tmp_path: Path) -> None:
    source = _FACTORY_BOUNDARY.replace(
        "self.backend: Backend = backend", f"{rebinding}\n        self.backend: Backend = backend"
    )
    assert not _analyze_factory_source(source, tmp_path)


@pytest.mark.parametrize(
    "mutation",
    [
        "self.backend, other = OTHER, None",
        "self.backend, *other = [OTHER]",
        "self.backend += OTHER",
        "del self.backend",
    ],
)
def test_factory_field_mutations_invalidate_retained_api(mutation: str, tmp_path: Path) -> None:
    source = _FACTORY_BOUNDARY.replace(
        "self.backend: Backend = backend", f"self.backend: Backend = backend\n        {mutation}"
    )
    assert not _analyze_factory_source(source, tmp_path)


@pytest.mark.parametrize(
    "storage",
    [
        "saved = backend\n        backend = OTHER\n        self.backend: Backend = saved",
        "saved = backend\n        snapshot = saved\n        backend = OTHER\n        saved = OTHER\n        self.backend: Backend = snapshot",
        "backend: Backend\n        self.backend: Backend = backend",
    ],
)
def test_factory_alias_snapshots_and_annotations_preserve_proven_api(storage: str, tmp_path: Path) -> None:
    source = _FACTORY_BOUNDARY.replace("self.backend: Backend = backend", storage)
    diagnostics = _analyze_factory_source(source, tmp_path)
    assert len(diagnostics) == 1
    assert "Coordinator" in diagnostics[0].message


@pytest.mark.parametrize(
    "termination",
    [
        "if True:\n            raise RuntimeError",
        "if not False:\n            raise RuntimeError",
        "if enabled:\n            raise RuntimeError\n        else:\n            raise ValueError",
        "while True:\n            pass",
        "with scope():\n            raise RuntimeError",
        "if True:\n            while True:\n                pass",
    ],
)
def test_definitely_terminated_constructor_never_proves_storage(termination: str, tmp_path: Path) -> None:
    source = _FACTORY_BOUNDARY.replace(
        "self.backend: Backend = backend", f"{termination}\n        self.backend: Backend = backend"
    )
    assert not _analyze_factory_source(source, tmp_path)


def test_unconditional_raise_after_storage_does_not_prove_constructible_boundary(tmp_path: Path) -> None:
    source = _FACTORY_BOUNDARY.replace(
        "self.backend: Backend = backend", "self.backend: Backend = backend\n        raise RuntimeError"
    )
    assert not _analyze_factory_source(source, tmp_path)


@pytest.mark.parametrize(
    ("prefix", "owner", "expected"),
    [
        (
            "from typing import Protocol as Contract\nclass Operations(Contract):\n    def read(self, key: str) -> str: ...\n",
            "class Coordinator(Operations):",
            0,
        ),
        (
            "from abc import ABC as Contract\nclass Operations(Contract):\n    pass\n",
            "class Coordinator(Operations):",
            0,
        ),
        ("from dataclasses import dataclass as record\n@record\n", "class Coordinator:", 0),
        ("from attrs import define as record\n@record\n", "class Coordinator:", 0),
        (
            "from dataclasses import dataclass as record\n@record\nclass Record:\n    pass\n",
            "class Coordinator(Record):",
            0,
        ),
        (
            "from framework import Runtime\nclass RuntimeAdapter(Runtime):\n    pass\n",
            "class Coordinator(RuntimeAdapter):",
            0,
        ),
        ("class LocalBase:\n    pass\n", "class Coordinator(LocalBase):", 1),
    ],
)
def test_factory_owner_roles_resolve_aliases_and_local_ancestry(
    prefix: str, owner: str, expected: int, tmp_path: Path
) -> None:
    source = _FACTORY_BOUNDARY.replace("class Coordinator:", prefix + owner)
    assert len(_analyze_factory_source(source, tmp_path)) == expected


@pytest.mark.parametrize(
    "replacement",
    [
        "from dataclasses import dataclass as record\n@record\nclass Backend(Protocol):",
        "from attrs import define as record\n@record\nclass Backend(Protocol):",
        "from dataclasses import dataclass as record\n@record\nclass Record:\n    pass\nclass Backend(Record):",
        "from framework import Runtime\nclass RuntimeAdapter(Runtime):\n    pass\nclass Backend(RuntimeAdapter):",
    ],
)
def test_factory_collaborator_data_and_framework_ancestry_abstain(replacement: str, tmp_path: Path) -> None:
    source = _FACTORY_BOUNDARY.replace("@runtime_checkable\nclass Backend(Protocol):", replacement)
    assert not _analyze_factory_source(source, tmp_path)


@pytest.mark.parametrize("rebinding", ["from external import Backend", "Backend = OTHER", "class Backend:\n    pass"])
def test_factory_annotation_requires_unique_owned_class(rebinding: str, tmp_path: Path) -> None:
    assert not _analyze_factory_source(_FACTORY_BOUNDARY + "\n" + rebinding + "\n", tmp_path)


def test_constructor_local_annotation_import_cannot_borrow_module_class(tmp_path: Path) -> None:
    source = _FACTORY_BOUNDARY.replace(
        "self.backend: Backend = backend", "from external import Backend\n        self.backend: Backend = backend"
    )
    assert not _analyze_factory_source(source, tmp_path)


def _analyze_factory_source(source: str, root: Path) -> list[Diagnostic]:
    ast.parse(source)
    (root / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    path = root / "app" / "routing.py"
    path.parent.mkdir(exist_ok=True)
    path.write_text(source)
    return analyze([RequirePortForService.id], [path], root=root)


@pytest.mark.parametrize(
    ("imports", "constructor", "expected"),
    [
        ("from app import adapter as native", "native.Coordinator", 0),
        ("import app.adapter", "app.adapter.Coordinator", 1),
        ("from app import adapter as native\nnative.Coordinator = OTHER", "native.Coordinator", 0),
        ("import app.adapter\napp.adapter = OTHER", "app.adapter.Coordinator", 0),
        ("from app.adapter import Coordinator\nclass Coordinator:\n    pass", "Coordinator", 0),
        ("from app.adapter import Coordinator\nfrom external import *", "Coordinator", 0),
    ],
)
def test_factory_constructor_imports_need_unique_owned_runtime_binding(
    imports: str, constructor: str, expected: int, tmp_path: Path
) -> None:
    implementation, consumer = _FACTORY_BOUNDARY.split("class Consumer:", 1)
    _analyze_factory_source("", tmp_path)
    path = tmp_path / "app" / "adapter.py"
    path.write_text(implementation)
    caller = tmp_path / "app" / "routing.py"
    caller.write_text(imports + "\nclass Consumer:" + consumer.replace("Coordinator", constructor))
    assert len(analyze([RequirePortForService.id], [path, caller], root=tmp_path)) == expected


def test_main_guard_consumer_is_a_program_not_library_boundary(tmp_path: Path) -> None:
    implementation, consumer = _FACTORY_BOUNDARY.split("class Consumer:", 1)
    _analyze_factory_source("", tmp_path)
    path = tmp_path / "app" / "adapter.py"
    path.write_text(implementation)
    caller = tmp_path / "app" / "routing.py"
    caller.write_text(
        "from app.adapter import Coordinator\nclass Consumer:" + consumer + "\nif __name__ == '__main__':\n    pass\n"
    )
    assert not analyze([RequirePortForService.id], [path, caller], root=tmp_path)


@pytest.mark.parametrize("duplicate_modules", [True, False])
def test_constructor_evidence_isolated_across_projects(duplicate_modules: bool, tmp_path: Path) -> None:
    paths: list[Path] = []
    for index, package in enumerate(("app", "app" if duplicate_modules else "other")):
        root = tmp_path / str(index)
        root.mkdir()
        (root / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
        path = root / package / "adapter.py"
        path.parent.mkdir()
        path.write_text(_FACTORY_BOUNDARY)
        paths.append(path)
    assert len(analyze([RequirePortForService.id], paths, root=tmp_path)) == (0 if duplicate_modules else 2)


@pytest.mark.parametrize("marker", ["", "class PackageMarker:\n    pass\n"])
@pytest.mark.parametrize("export", ["from unrelated import native\n", "native = OtherNamespace\n"])
@pytest.mark.parametrize(
    ("imports", "constructor", "expected"),
    [
        ("from app import native as adapter", "adapter.Coordinator", 0),
        ("import app", "app.native.Coordinator", 0),
        ("import app.native", "app.native.Coordinator", 1),
        ("import app.native as adapter", "adapter.Coordinator", 1),
    ],
)
def test_package_exports_cannot_prove_submodule_constructor(
    marker: str, export: str, imports: str, constructor: str, expected: int, *, tmp_path: Path
) -> None:
    implementation, consumer = _FACTORY_BOUNDARY.split("class Consumer:", 1)
    _analyze_factory_source("", tmp_path)
    provider = tmp_path / "app" / "native.py"
    provider.write_text(implementation)
    package = tmp_path / "app" / "__init__.py"
    package.write_text(marker + export)
    caller = tmp_path / "app" / "routing.py"
    caller.write_text(imports + "\nclass Consumer:" + consumer.replace("Coordinator", constructor))
    for path in (provider, package, caller):
        ast.parse(path.read_text())
    assert len(analyze([RequirePortForService.id], [provider, package, caller], root=tmp_path)) == expected


def test_provider_wildcard_import_cannot_prove_owned_collaborator_from_separate_consumer(tmp_path: Path) -> None:
    implementation, consumer = _FACTORY_BOUNDARY.split("class Consumer:", 1)
    _analyze_factory_source("", tmp_path)
    provider = tmp_path / "app" / "adapter.py"
    provider.write_text(implementation + "\nfrom external import *\n")
    caller = tmp_path / "app" / "routing.py"
    caller.write_text("from app.adapter import Coordinator\nclass Consumer:" + consumer)
    assert not analyze([RequirePortForService.id], [provider, caller], root=tmp_path)


@pytest.mark.parametrize(
    "declaration",
    [
        "def expose_port(cls):\n    return other_factory\n\n@expose_port\nclass Coordinator:",
        "def configure(unused=(Backend := object)):\n    pass\n\nclass Coordinator:",
        "configure = lambda unused=(Backend := object): unused\n\nclass Coordinator:",
        "def configure(unused=(Coordinator := other_factory)):\n    pass\n\nclass Consumer:",
    ],
)
def test_factory_boundary_needs_owned_runtime_classes(declaration: str, tmp_path: Path) -> None:
    owner = "class Consumer:" if "class Consumer:" in declaration else "class Coordinator:"
    source = _FACTORY_BOUNDARY.replace(owner, declaration)
    assert not _analyze_factory_source(source, tmp_path)


@pytest.mark.parametrize(
    "declaration",
    [
        "from typing import final as closed\n@closed\nclass Coordinator:",
        "def configure(unused=(runtime_value := None)):\n    pass\n\nclass Coordinator:",
        "def configure():\n    Backend = object\n\nclass Coordinator:",
    ],
)
def test_factory_boundary_preserves_identity_decorator_and_unrelated_bindings(declaration: str, tmp_path: Path) -> None:
    source = _FACTORY_BOUNDARY.replace("class Coordinator:", declaration)
    assert len(_analyze_factory_source(source, tmp_path)) == 1


@pytest.mark.parametrize("method", ["def read(self, key: str)", "def __init__(self, *, enabled: bool)"])
def test_factory_boundary_does_not_infer_replaced_method_bodies(method: str, tmp_path: Path) -> None:
    source = _FACTORY_BOUNDARY.replace(method, f"@replace_body\n    {method}")
    assert not _analyze_factory_source(source, tmp_path)


@pytest.mark.parametrize("decorator", ["final", "override"])
def test_factory_boundary_keeps_canonical_method_identity(decorator: str, tmp_path: Path) -> None:
    source = f"from typing import {decorator} as preserve\n" + _FACTORY_BOUNDARY.replace(
        "def read(self, key: str)", "@preserve\n    def read(self, key: str)"
    )
    assert len(_analyze_factory_source(source, tmp_path)) == 1


@pytest.mark.parametrize("operation", ["write", "inspect"])
def test_factory_boundary_counts_only_proven_consumed_operations(operation: str, tmp_path: Path) -> None:
    source = _FACTORY_BOUNDARY.replace(
        "class Consumer:",
        "    @replace_body\n    def inspect(self, key: str, value: str) -> None:\n        self.backend.write(key, value)\n\nclass Consumer:",
    ).replace("Coordinator(enabled=True).write(key, value)", f"Coordinator(enabled=True).{operation}(key, value)")
    assert len(_analyze_factory_source(source, tmp_path)) == (1 if operation == "write" else 0)
