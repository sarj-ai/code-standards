import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze, check_source, main
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.prefer_nominal_id_types import PreferNominalIdTypes
from sarj_python_lint.rules.require_explicit_service_contract import RequireExplicitServiceContract
from sarj_python_lint.rules.require_keyword_only_swap_prone_params import RequireKeywordOnlySwapProneParams


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from contextlib import AbstractContextManager
    from typing import Literal

    from sarj_python_lint.rule_base import Diagnostic, Rule, RuleExample


def _check(source: str, path: str = "app/services/files.py") -> list[Diagnostic]:
    return PreferNominalIdTypes().check(Path(path), source)


@pytest.mark.parametrize(
    "example",
    tuple(PreferNominalIdTypes.public_examples().values()),
    ids=tuple(PreferNominalIdTypes.public_examples()),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


@pytest.mark.parametrize(
    ("source", "path"),
    [
        ("def move(file_id: str, folder_id: str) -> None: ...\n", "app/service.py"),
        ("def _move(file_id: str, folder_id: str) -> None: ...\n", "app/service.py"),
        ("@app.post('/')\ndef move(file_id: str, folder_id: str) -> None: ...\n", "app/routes.py"),
        (
            "from typing import override\nclass Store:\n    @override\n    def put(self, session_id: str, scenario_id: str) -> None: ...\n",
            "tests/fakes/store.py",
        ),
        ("class _Pair:\n    left_id: str\n    right_id: str\n", "tests/fakes/models.py"),
    ],
)
def test_flags_swappable_ids_in_private_decorated_and_test_boundaries(source: str, path: str) -> None:
    findings = _check(source, path)

    assert len(findings) == 1
    assert findings[0].code == "SARJ093"
    assert findings[0].severity is Severity.ERROR


@pytest.mark.parametrize(
    "source",
    [
        "def load(file_id: str) -> None: ...\n",
        "def load(file_id: str, shard_id: int) -> None: ...\n",
        "from typing import NewType\nFileId = NewType('FileId', str)\nFolderId = NewType('FolderId', str)\ndef load(file_id: FileId, folder_id: FolderId) -> None: ...\n",
        "def load(request_id: str, file_id: str) -> None: ...\n",
        "from sqlalchemy.orm import Mapped\nclass Row:\n    file_id: Mapped[str]\n    folder_id: Mapped[str]\n",
        "from pydantic import BaseModel, Field\nclass Wire(BaseModel):\n    file_id: str = Field(alias='fileId')\n",
        "from uuid import UUID\nfrom pydantic import BaseModel\nclass Job(BaseModel):\n    run_id: UUID | None\n",
    ],
)
def test_allows_distinct_nominal_operational_and_wire_ids(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    ("parameters", "claim"),
    [
        (
            "call_id: CallId, trunk_id: str, sip_call_id: SipCallId",
            "`trunk_id` uses a raw carrier (a raw slot also accepts the nominal `call_id`, `sip_call_id`);",
        ),
        (
            "call_id: CallId, trunk_id: str, room_id: str",
            "`trunk_id`, `room_id` are swappable ID-shaped roles with the same carrier (a raw slot also accepts the nominal `call_id`);",
        ),
    ],
)
def test_does_not_call_distinct_nominal_ids_swappable(parameters: str, claim: str) -> None:
    source = (
        "from typing import NewType\nCallId = NewType('CallId', str)\nSipCallId = NewType('SipCallId', str)\n"
        f"def verify({parameters}) -> None: ...\n"
    )

    [finding] = _check(source)

    assert finding.message.startswith(claim)


@pytest.mark.parametrize(
    "path",
    [
        "app/generated/client.py",
        "app/migrations/versions/001.py",
        "app/providers/github/client.py",
        "common/integrations/vendor/crm/models/calls.py",
        "common/adapters/vendor/v2/models.py",
    ],
)
def test_skips_generated_migrations_and_external_adapters(path: str) -> None:
    assert _check("class Call:\n    who_id: str\n    what_id: str\n", path) == []


def test_checks_swappable_ids_in_first_party_integration_models() -> None:
    findings = _check(
        "from dataclasses import dataclass\nfrom uuid import UUID\n"
        "@dataclass\nclass Task:\n    canary_request_id: UUID\n    suite_run_id: UUID\n",
        "python/integration/example/service/integration/models/task.py",
    )
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert "canary_request_id" in findings[0].message
    assert "suite_run_id" in findings[0].message


@pytest.mark.parametrize(
    ("source", "boundary", "roles"),
    [
        (
            (
                "from typing_extensions import TypedDict as Record, NotRequired\n"
                "class TaskFailureFields(Record):\n    task_id: str\n    organization_id: NotRequired[str | None]\n"
            ),
            "TypedDict",
            ("task_id", "organization_id"),
        ),
        (
            (
                "from typing import Annotated\nfrom pydantic import BaseModel, Field as WireField\n"
                "class ToolInput(BaseModel):\n"
                "    tool_call_id: Annotated[str, WireField(validation_alias='toolCallId')]\n"
                "    approval_id: str\n"
            ),
            "Pydantic model",
            ("tool_call_id", "approval_id"),
        ),
        (
            (
                "from typing import NewType\nfrom uuid import UUID\nfrom pydantic import BaseModel, Field\n"
                "TaskId = NewType('TaskId', UUID)\n"
                "class Task(BaseModel):\n    id: TaskId\n    suite_run_id: UUID | None\n"
                "    voice_canary_run_id: UUID | None\n    priority: int = Field(alias='taskPriority')\n"
            ),
            "Pydantic model",
            ("suite_run_id", "voice_canary_run_id"),
        ),
        (
            (
                "from typing import NewType\nfrom pydantic import BaseModel\n"
                "ScenarioId = NewType('ScenarioId', str)\n"
                "class Message(BaseModel):\n    scenario_id: ScenarioId\n    sip_trunk_id: str | None = None\n"
            ),
            "Pydantic model",
            ("scenario_id", "sip_trunk_id"),
        ),
        (
            (
                "from pydantic import BaseModel\nclass OutboundCallConfig(BaseModel):\n"
                "    schedule_config_id: str\n    sip_trunk_id: str\n"
            ),
            "class with a settings-like name",
            ("schedule_config_id", "sip_trunk_id"),
        ),
        (
            "class Credentials:\n    account_id: str\n    member_id: str\n",
            "class with a settings-like name",
            ("account_id", "member_id"),
        ),
        (
            (
                "from fastapi import APIRouter\nfrom uuid import UUID\n"
                "class Service:\n    def build(self):\n        router = APIRouter()\n"
                "        @router.get('/conversation')\n"
                "        async def get_conversation(suite_id: UUID, run_id: UUID): ...\n"
            ),
            "nested route",
            ("suite_id", "run_id"),
        ),
    ],
)
def test_advises_on_new_identifier_boundaries(source: str, boundary: str, roles: tuple[str, str]) -> None:
    findings = _check(source)

    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert boundary in findings[0].message
    assert all(f"`{role}`" in findings[0].message for role in roles)


def test_keeps_covered_fields_as_errors_without_repeating_them() -> None:
    source = (
        "from pydantic import Field\n"
        "class Payload:\n    approval_id: str\n    operation_group_id: str\n"
        "    tool_call_id: str = Field(alias='toolCallId')\n"
    )

    findings = _check(source)

    assert [item.severity for item in findings] == [Severity.ERROR, Severity.ERROR]
    assert "`approval_id`, `operation_group_id`" in findings[0].message
    assert "wire alias" in findings[1].message
    assert findings[1].line == 5


def test_exempts_import_proven_settings_descendants_with_elsewhere_matching_ids() -> None:
    source = (
        "from typing import NewType\n"
        "from pydantic import Field\n"
        "from pydantic_settings import BaseSettings as SettingsBase\n"
        "AppId = NewType('AppId', str)\n"
        "class SharedSettings(SettingsBase): ...\n"
        "class VendorConnection(SharedSettings):\n"
        "    app_id: str = Field(alias='APP_ID')\n"
        "    client_id: str\n"
    )

    assert _check(source) == []


def test_preserves_an_established_return_domain_for_functions_and_properties() -> None:
    source = (
        "from typing import NewType\nfrom uuid import UUID\n"
        "BatchRootCallId = NewType('BatchRootCallId', UUID)\n"
        "def get_batch_root_call_id() -> UUID | None: ...\n"
        "class Batch:\n"
        "    @property\n"
        "    def batch_root_call_ids(self) -> list[UUID]: ...\n"
    )

    findings = _check(source)

    assert [(item.line, item.severity) for item in findings] == [(4, Severity.WARNING), (7, Severity.WARNING)]
    assert all("returns a raw carrier" in item.message for item in findings)


@pytest.mark.parametrize(
    ("bases", "expected"),
    [("", [6, 8]), ("(Protocol)", [6, 8]), ("(Generator)", [6]), ("(ABC, Generator)", [6])],
)
def test_return_check_respects_inherited_method_contracts(bases: str, expected: list[int]) -> None:
    source = (
        "from abc import ABC\nfrom typing import NewType, Protocol\nfrom uuid import UUID\n"
        "CallId = NewType('CallId', UUID)\n"
        "class Generator:\n    def call_ids(self) -> tuple[UUID, ...]: ...\n"
        f"class Fake{bases}:\n    def call_ids(self) -> tuple[UUID, ...]: ...\n"
    )

    findings = [item.line for item in _check(source) if "returns a raw carrier" in item.message]

    assert findings == expected


@pytest.mark.parametrize(
    "example",
    [
        "def get_call_id() -> CallId: ...\n",
        "def delete_by_ids() -> int: ...\n",
        "def get_batch_root_call_id() -> UUID: ...\n",
        "def get_call_ids() -> UUID: ...\n",
        "def get_call_id() -> UUID: ...  # sarj-noqa: SARJ093 — provider contract is raw\n",
        "def build():\n    def get_call_id() -> UUID: ...\n",
        "def build():\n    @dictionary.get('/value')\n    def move(first_id: str, second_id: str): ...\n",
    ],
)
def test_insufficient_return_and_nested_boundary_evidence_stays_silent(example: str) -> None:
    source = (
        "from typing import NewType\nfrom uuid import UUID\n"
        "CallId = NewType('CallId', UUID)\n"
        "DeleteById = NewType('DeleteById', int)\n" + example
    )
    assert _check(source) == []


def test_warns_on_bare_carriers_for_validated_roles_in_models_and_functions() -> None:
    source = (
        "from typing import Annotated as Meta\n"
        "from pydantic import AfterValidator as Normalize, BaseModel, Field\n"
        "PhoneNumber = Meta[str, Normalize(normalize_phone_number)]\n"
        "ClientId = Meta[str, Field(pattern='^[a-z]+$')]\n"
        "class Contact(BaseModel):\n    phone_number: str | None\n"
        "def is_blocked(phone_number: str) -> bool: ...\n"
        "def lookup(client_id: str) -> None: ...\n"
    )

    findings = _check(source)

    assert [(finding.line, finding.severity) for finding in findings] == [
        (6, Severity.WARNING),
        (7, Severity.WARNING),
        (8, Severity.WARNING),
    ]
    assert all("`PhoneNumber`" in finding.message for finding in findings[:2])
    assert "`ClientId`" in findings[2].message


def test_allows_a_matching_validated_id_alias_on_a_model(tmp_path: Path) -> None:
    findings = _project_check(
        tmp_path,
        "from typing import NewType\nfrom pydantic import BaseModel\nfrom example.types import AudioScenarioId\n"
        "ScenarioId = NewType('ScenarioId', str)\n"
        "class Message(BaseModel):\n    id: ScenarioId\n    audio_scenario_id: AudioScenarioId\n",
        "from typing import Annotated\nfrom pydantic import Field\n"
        "AudioScenarioId = Annotated[str, Field(pattern='^[a-z]+$')]\n",
    )

    assert findings == []


def test_finds_a_validated_integer_role_in_the_owning_distribution(tmp_path: Path) -> None:
    findings = _project_check(
        tmp_path,
        "def schedule(retry_count: int | None) -> None: ...\n",
        "from typing import Annotated\nfrom pydantic.functional_validators import BeforeValidator\n"
        "RetryCount = Annotated[int, BeforeValidator(validate_count)]\n",
    )

    [finding] = findings
    assert finding.severity is Severity.WARNING
    assert "`RetryCount`" in finding.message


@pytest.mark.parametrize(
    "example",
    [
        "def is_blocked(phone_number: PhoneNumber) -> None: ...\n",
        "def is_blocked(phone_number: int) -> None: ...\n",
        "def is_blocked(phone_number: Annotated[str, AfterValidator(normalize)]) -> None: ...\n",
        "def is_blocked(number: str) -> None: ...\n",
        "def named(name: str) -> None: ...\n",
        "def lookup(client_id: str) -> None: ...\n",
        "def update(display_name: str) -> None: ...\n",
        "def title(user_name: str) -> None: ...\n",
        "def update(phone_number: str) -> None: ...  # sarj-noqa: SARJ093 — provider contract is raw\n",
    ],
)
def test_any_other_role_alias_ambiguity_or_framework_metadata_abstains(example: str) -> None:
    source = (
        "from typing import Annotated\n"
        "from fastapi import Path, Query\n"
        "from pydantic import AfterValidator, Field, StringConstraints\n"
        "PhoneNumber = Annotated[str, AfterValidator(normalize)]\n"
        "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n"
        "Name = Annotated[str, StringConstraints(min_length=1)]\n"
        "ClientId = Annotated[str, Field(pattern='x'), Query()]\n"
        "DisplayName = Annotated[str, Field(pattern='x'), Path()]\n"
        "UserName = Annotated[str, Field(pattern='x')]\n"
        "UserName = Annotated[str, AfterValidator(normalize)]\n" + example
    )
    assert _check(source) == []


def test_duplicate_validated_aliases_across_modules_are_ambiguous(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\nversion = "0.1.0"\n')
    definitions = (
        "from typing import Annotated\nfrom pydantic import StringConstraints\n"
        "StringUUID = Annotated[str, StringConstraints(min_length=1)]\n"
    )
    (tmp_path / "first.py").write_text(definitions)
    (tmp_path / "second.py").write_text(definitions)
    path = tmp_path / "api.py"
    source = "def read(string_uuid: str) -> None: ...\n"
    path.write_text(source)

    assert PreferNominalIdTypes().check(path, source) == []


@pytest.mark.parametrize(
    "declaration",
    [
        "from enum import StrEnum as Token\nclass SettleReason(Token):\n    DONE = 'done'\n",
        "import enum\nclass SettleReason(str, enum.Enum):\n    DONE = 'done'\n",
        "import enum\nclass SettleReason(enum.StrEnum):\n    DONE = enum.auto()\n",
        "from typing import Literal\ntype SettleReason = Literal['done', 'cancelled']\n",
        "from typing_extensions import Literal as Choices, TypeAlias\nSettleReason: TypeAlias = Choices['done']\n",
    ],
)
def test_closed_string_role_warns_on_a_bare_optional_parameter(declaration: str) -> None:
    [finding] = _check(declaration + "def settle_batch_call(settle_reason: str | None = None) -> None: ...\n")
    assert finding.severity is Severity.WARNING
    assert "`settle_reason` has the established string domain `SettleReason`" in finding.message


@pytest.mark.parametrize("first", ["types", "service"])
def test_a_project_scan_finds_the_string_domain_in_any_file_order(tmp_path: Path, first: str) -> None:
    _project_check(
        tmp_path,
        "def settle(settle_reason: str | None) -> None: ...\n",
        "from typing import Literal\ntype SettleReason = Literal['done', 'cancelled']\n",
    )
    order = sorted(["types", "service"], key=lambda name: name != first)
    [finding] = analyze([PreferNominalIdTypes.id], [tmp_path / "example" / f"{name}.py" for name in order])
    assert "`settle_reason` has the established string domain `SettleReason`" in finding.message


def test_closed_string_model_warns_only_for_the_matching_domain(tmp_path: Path) -> None:
    findings = _project_check(
        tmp_path,
        "from pydantic import BaseModel, Field\n"
        "from example.types import STTProvider\n"
        "class SessionAnalytics(BaseModel):\n    stt_provider: str | None = None\n"
        "class WireAnalytics(BaseModel):\n    stt_provider: str = Field(validation_alias='sttProvider')\n"
        "class HistoricAnalytics(BaseModel):\n    stt_provider: str = Field(default='other')\n"
        "def historic(*, stt_provider: str = 'other') -> None: ...\n"
        "def current(stt_provider: STTProvider) -> None: ...\n",
        "from enum import StrEnum\nclass STTProvider(StrEnum):\n    WHISPER = 'whisper'\n    GROQ = 'groq'\n",
    )
    [finding] = findings
    assert finding.line == 4
    assert finding.severity is Severity.WARNING
    assert "`STTProvider`" in finding.message


def test_private_string_role_is_visible_only_in_its_module(tmp_path: Path) -> None:
    declarations = "from typing import Literal\n_CallStatus = Literal['idle', 'busy']\n"
    slot = "def dispatch(call_status: str) -> None: ...\n"
    [finding] = _check(declarations + slot)
    assert "`_CallStatus`" in finding.message
    assert _project_check(tmp_path, slot, declarations) == []


def test_closed_string_role_abstains_on_unproven_domains_and_exempt_paths(subtests: pytest.Subtests) -> None:
    for path, declaration in [
        ("app/service.py", "from enum import Enum\nclass EventType(Enum):\n    CALL = 'call'\n"),
        ("app/service.py", "from typing import Literal\ntype EventType = Literal['call', 1]\n"),
        ("app/service.py", "from enum import StrEnum\nclass EventType(StrEnum):\n    CALL = 'call'\nEventType = str\n"),
        ("app/service.py", "from typing import Literal\nEventType = Literal['call']\nEventType = Literal['chat']\n"),
        ("app/service.py", "from unrelated import Literal\nEventType = Literal['call']\n"),
        ("app/service.py", "import typing\ntyping.Literal = str\nEventType = typing.Literal['call']\n"),
        ("tests/models.py", "from typing import Literal\nEventType = Literal['call']\n"),
        ("generated/models.py", "from typing import Literal\nEventType = Literal['call']\n"),
        (
            "app/service.py",
            "# Generated by an OpenAPI generator. Do not edit.\nfrom typing import Literal\nEventType = Literal['call']\n",
        ),
        ("app/adapters/bank/models.py", "from typing import Literal\nEventType = Literal['call']\n"),
    ]:
        with subtests.test(path=path, declaration=declaration):
            assert _check(declaration + "def send(event_type: str) -> None: ...\n", path) == []


def test_closed_string_roles_require_multiple_tokens_and_respect_suppression() -> None:
    source = (
        "from typing import Literal\nStatus = Literal['call', 'chat']\nEventType = Literal['call']\n"
        "def send(status: str, event_type: str) -> None: ...  # sarj-noqa: SARJ093 — externally supplied\n"
        "def listen(status: str) -> None: ...\n"
    )
    assert _check(source) == []


def test_closed_string_roles_consider_unique_declarations_in_direct_dependencies(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text('[tool.uv.workspace]\nmembers = ["app", "common", "sibling"]\n')
    app, common, sibling = (tmp_path / name for name in ("app", "common", "sibling"))
    for package in (app, common, sibling):
        package.mkdir()
    (app / "pyproject.toml").write_text('[project]\nname = "app"\ndependencies = ["common"]\n')
    (common / "pyproject.toml").write_text('[project]\nname = "common"\n')
    (sibling / "pyproject.toml").write_text('[project]\nname = "sibling"\n')
    (common / "domains.py").write_text(
        "from enum import StrEnum\nclass EventType(StrEnum):\n    CALL = 'call'\n    CHAT = 'chat'\n"
        "from typing import Literal\nPlaybackMode = Literal['play', 'record']\n"
    )
    (app / "domains.py").write_text("from typing import Literal\nEventType = Literal['queue']\n")
    (sibling / "tools.py").write_text("from typing import Literal\nToolName = Literal['weather']\n")
    (app / "test_domains.py").write_text("from typing import Literal\nPlaybackMode = Literal['test']\n")
    (app / "generated.py").write_text(
        "# Generated by an OpenAPI generator. Do not edit.\nfrom typing import Literal\n"
        "PlaybackMode = Literal['generated']\n"
    )
    source = "def handle(event_type: str, tool_name: str, playback_mode: str) -> None: ...\n"
    path = app / "service.py"
    path.write_text(source)

    [finding] = PreferNominalIdTypes().check(path, source)
    assert finding.severity is Severity.WARNING
    assert "`PlaybackMode`" in finding.message


def test_exact_suppression_is_recognized() -> None:
    source = (
        "def bridge(\n"
        "    legacy_id: str,  # sarj-noqa: SARJ093 — provider contract is raw\n"
        "    file_id: str,\n"
        ") -> None: ...\n"
    )
    assert _check(source) == []


def test_invalid_source_is_ignored() -> None:
    assert _check("def broken( -> None:\n") == []


@pytest.mark.parametrize(
    ("imports", "decorator"),
    [
        ("from typing import override", "override"),
        ("from typing import override as inherited", "inherited"),
        ("import typing as types", "types.override"),
        ("from typing_extensions import override", "override"),
    ],
)
def test_inherited_override_preserves_public_raw_id_contract(imports: str, decorator: str) -> None:
    source = (
        f"{imports}\nfrom external_api import TransportPort\n"
        "class Adapter(TransportPort):\n"
        f"    @{decorator}\n"
        "    def route(self, source_id: str, destination_id: str) -> str:\n"
        "        return source_id + destination_id\n"
    )

    assert _check(source) == []
    independent = source + "def internal(file_id: str, folder_id: str) -> None: ...\n"
    assert len(_check(independent)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "from foreign import override\nclass Adapter:\n    @override\n    def route(self, source_id: str, destination_id: str) -> None: ...\n",
        "from typing import override\ndef override(value): return value\nclass Adapter:\n    @override\n    def route(self, source_id: str, destination_id: str) -> None: ...\n",
    ],
)
def test_noncanonical_or_noninherited_override_does_not_hide_owned_ids(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "suffix",
    [
        "def unrelated(inherited: object) -> None: pass\n",
        "inherited = object()\n",
    ],
)
def test_declaration_time_override_alias_survives_later_or_unrelated_binding(suffix: str) -> None:
    source = (
        "from typing import override as inherited\n"
        "from external_api import TransportPort\n"
        "class Adapter(TransportPort):\n"
        "    @inherited\n"
        "    def route(self, source_id: str, destination_id: str) -> str:\n"
        "        return source_id + destination_id\n"
    )

    assert _check(source + suffix) == []


def _project_check(tmp_path: Path, source: str, definitions: str) -> list[Diagnostic]:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "0.1.0"\n')
    package = tmp_path / "example"
    package.mkdir(exist_ok=True)
    (package / "__init__.py").write_text("")
    (package / "types.py").write_text(definitions)
    path = package / "service.py"
    path.write_text(source)
    return PreferNominalIdTypes().check(path, source)


@pytest.mark.parametrize(
    ("header", "annotation", "expected"),
    [
        (
            "from typing import Protocol, TYPE_CHECKING\nif TYPE_CHECKING:\n    from uuid import UUID\n",
            "UUID",
            True,
        ),
        (
            "from typing import Protocol\nimport typing\nif typing.TYPE_CHECKING:\n    import uuid\n",
            "uuid.UUID",
            True,
        ),
        (
            "from typing import Protocol, TYPE_CHECKING\nif TYPE_CHECKING:\n    pass\nelse:\n    from uuid import UUID\n",
            "UUID",
            False,
        ),
        (
            "from typing import Protocol, TYPE_CHECKING\nif TYPE_CHECKING:\n    from uuid import UUID\nUUID = other\n",
            "UUID",
            False,
        ),
    ],
)
def test_owned_contract_resolves_unshadowed_type_checking_imports(header: str, annotation: str, expected: bool) -> None:
    source = header + f"class TaskStore(Protocol):\n    def get(self, task_id: {annotation}) -> None: ...\n"
    assert [item.severity for item in _check(source)] == ([Severity.ERROR] if expected else [])


@pytest.mark.parametrize("shadowing", ["", "\ndef binding(FolderId: object) -> None: ...\n"])
def test_type_checking_nominal_imports_preserve_shadowing(tmp_path: Path, shadowing: str) -> None:
    source = (
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from example.types import FolderId\n"
        "def move(file_id: str, folder_id: FolderId) -> None: ...\n" + shadowing
    )
    findings = _project_check(tmp_path, source, "from typing import NewType\nFolderId = NewType('FolderId', str)\n")
    assert [item.severity for item in findings] == ([] if shadowing else [Severity.ERROR])


def test_checks_established_id_in_first_party_integration(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "integration"\nversion = "0.1.0"\n')
    package = tmp_path / "example/service/integration"
    package.mkdir(parents=True)
    (package / "ids.py").write_text("from typing import NewType\nRunId = NewType('RunId', str)\n")
    path = package / "platform_api.py"
    source = "from dataclasses import dataclass\n@dataclass\nclass Conversation:\n    run_id: str | None\n"
    path.write_text(source)

    findings = PreferNominalIdTypes().check(path, source)

    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert "`run_id` uses a raw carrier despite an established matching nominal identifier" in findings[0].message


@pytest.mark.parametrize(
    "source",
    [
        "def load(file_id: str) -> None: ...\n",
        "def load(file_id: str | None) -> None: ...\n",
        "def load(file_ids: list[str]) -> None: ...\n",
        "from collections.abc import Sequence\ndef load(file_ids: Sequence[str]) -> None: ...\n",
        "from dataclasses import dataclass\n@dataclass(frozen=True, slots=True)\nclass FileIndex:\n    file_id: str\n    path: str\n",
        "class FileIndex:\n    file_id: str\n    def __init__(self, file_id: str) -> None: ...\n",
        "type Raw = str\ndef load(file_id: Raw) -> None: ...\n",
        "def load(file_id: 'str') -> None: ...\n",
    ],
)
def test_single_id_reuses_an_established_nominal_type_as_an_error(tmp_path: Path, source: str) -> None:
    findings = _project_check(tmp_path, source, "from typing import NewType\nFileId = NewType('FileId', str)\n")
    assert len(findings) == 1
    assert findings[0].code == "SARJ093"
    assert findings[0].severity is Severity.ERROR


@pytest.mark.parametrize(
    ("source", "definitions"),
    [
        ("def load(file_id: str) -> None: ...\n", ""),
        ("def load(file_id: int) -> None: ...\n", "from typing import NewType\nFileId = NewType('FileId', str)\n"),
        ("def load(file_id: str) -> None: ...\n", "from typing import NewType\nFileId = NewType('WrongName', str)\n"),
        (
            "from example.types import FileId\ndef load(file_id: FileId) -> None: ...\n",
            "from typing import NewType\nFileId = NewType('FileId', str)\n",
        ),
        (
            "def load(file_id: str) -> None: ...  # sarj-noqa: SARJ093 -- raw external boundary\n",
            "from typing import NewType\nFileId = NewType('FileId', str)\n",
        ),
    ],
)
def test_single_id_needs_an_unambiguous_matching_domain_type(tmp_path: Path, source: str, definitions: str) -> None:
    assert _project_check(tmp_path, source, definitions) == []


@pytest.mark.parametrize(
    "source",
    [
        "from example.types import FolderId\ndef move(file_id: str, folder_id: FolderId) -> None: ...\n",
        "from example.types import FolderId as Parent\ndef move(file_id: str, folder_id: Parent) -> None: ...\n",
        "import example.types as ids\ndef move(file_id: str, folder_id: ids.FolderId) -> None: ...\n",
        "from example.types import Raw\ndef move(file_id: Raw, folder_id: str) -> None: ...\n",
    ],
)
def test_imported_carriers_are_blocking(tmp_path: Path, source: str) -> None:
    findings = _project_check(
        tmp_path, source, "from typing import NewType\nFolderId = NewType('FolderId', str)\ntype Raw = str\n"
    )
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


def test_existing_domain_brands_admit_non_id_roles(tmp_path: Path) -> None:
    findings = _project_check(
        tmp_path,
        "def record(room_name: str, call_id: str) -> None: ...\n",
        "from typing import NewType\nRoomName = NewType('RoomName', str)\nCallId = NewType('CallId', str)\n",
    )
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


@pytest.mark.parametrize(
    "definitions",
    [
        "from unrelated import NewType\nRoomName = NewType('RoomName', str)\n",
        "from typing import NewType\nRoomName = NewType('RoomName', int)\n",
        "from typing import NewType\nRoomName = NewType('RoomName', str)\nRoomName = str\n",
        "type RoomName = str\n",
        "",
    ],
)
def test_non_id_roles_require_proven_matching_nominals(tmp_path: Path, definitions: str) -> None:
    assert _project_check(tmp_path, "def record(room_name: str, call_id: str) -> None: ...\n", definitions) == []


def test_imported_carrier_cycles_are_unknown(tmp_path: Path) -> None:
    assert (
        _project_check(
            tmp_path,
            "from example.types import Raw\ndef move(file_id: Raw, folder_id: str) -> None: ...\n",
            "type Raw = Other\ntype Other = Raw\n",
        )
        == []
    )


def test_old_errors_remain_errors_with_project_context(tmp_path: Path) -> None:
    findings = _project_check(tmp_path, "def move(file_id: str, folder_id: str) -> None: ...\n", "")
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


@pytest.mark.parametrize(
    "source",
    [
        "from example.types import FolderId\nFolderId = object\ndef move(file_id: str, folder_id: FolderId) -> None: ...\n",
        "import example.types as ids\nids.FolderId = object\ndef move(file_id: str, folder_id: ids.FolderId) -> None: ...\n",
        "from example.types import FolderId\ndef move(file_id: str, folder_id: FolderId) -> None: ...\ndef other(FolderId): ...\n",
        "from example.types import FolderId\ndef move(file_id: str, folder_id: FolderId) -> None: ...  # sarj-noqa: SARJ093\n",
    ],
)
def test_imported_expansion_preserves_shadowing_and_exclusions(tmp_path: Path, source: str) -> None:
    assert _project_check(tmp_path, source, "from typing import NewType\nFolderId = NewType('FolderId', str)\n") == []


def test_typeddict_uses_imported_nominal_carrier_for_swappability(tmp_path: Path) -> None:
    findings = _project_check(
        tmp_path,
        "from example.types import FolderId\nfrom typing import TypedDict\n"
        "class Payload(TypedDict):\n    file_id: str\n    folder_id: FolderId\n",
        "from typing import NewType\nFolderId = NewType('FolderId', str)\n",
    )

    [finding] = findings
    assert finding.severity is Severity.ERROR
    assert "TypedDict" in finding.message


@pytest.mark.parametrize("depends", [False, True])
def test_domain_brands_require_declared_dependency(tmp_path: Path, *, depends: bool) -> None:
    (tmp_path / ".git").mkdir()
    consumer = tmp_path / "consumer"
    consumer.mkdir()
    dependencies = '["shared-domain"]' if depends else "[]"
    (consumer / "pyproject.toml").write_text(f'[project]\nname = "consumer"\ndependencies = {dependencies}\n')
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "pyproject.toml").write_text('[project]\nname = "shared-domain"\n')
    (shared / "types.py").write_text("from typing import NewType\nRoomName = NewType('RoomName', str)\n")
    path = consumer / "service.py"
    source = "def record(room_name: str, call_id: str) -> None: ...\n"
    path.write_text(source)
    findings = PreferNominalIdTypes().check(path, source)
    assert len(findings) == int(depends)


@pytest.mark.parametrize("visibility", ["unique", "duplicate", "unreadable"])
def test_domain_brand_uniqueness_requires_complete_distribution_traversal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    visibility: Literal["unique", "duplicate", "unreadable"],
) -> None:
    (tmp_path / ".git").mkdir()
    consumer = tmp_path / "consumer"
    consumer.mkdir()
    (consumer / "pyproject.toml").write_text('[project]\nname = "consumer"\ndependencies = ["shared"]\n')
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "pyproject.toml").write_text('[project]\nname = "shared"\n')
    (shared / "ids.py").write_text("from typing import NewType\nRoomName = NewType('RoomName', str)\n")
    second = tmp_path / "second_shared"
    if visibility != "unique":
        second.mkdir()
        (second / "pyproject.toml").write_text('[project]\nname = "shared"\n')
    path = consumer / "service.py"
    source = "def record(room_name: str, call_id: str) -> None: ...\n"
    path.write_text(source)
    real_scandir = os.scandir

    def scan(directory: str | Path) -> AbstractContextManager[Iterator[os.DirEntry[str]]]:
        if Path(directory) == second:
            raise PermissionError(13, "fixture denied directory enumeration", str(directory))
        return real_scandir(directory)

    if visibility == "unreadable":
        monkeypatch.setattr(  # sarj-noqa: SARJ445 -- fail one included directory through the real walk's public scandir error path.
            os, "scandir", scan
        )

    findings = PreferNominalIdTypes().check(path, source)

    assert len(findings) == int(visibility == "unique")


def test_duplicate_domain_brand_definitions_are_unknown(tmp_path: Path) -> None:
    definitions = "from typing import NewType\nRoomName = NewType('RoomName', str)\n"
    _project_check(tmp_path, "", definitions)
    (tmp_path / "example" / "more.py").write_text(definitions)
    assert _project_check(tmp_path, "def record(room_name: str, call_id: str) -> None: ...\n", definitions) == []


def test_explicit_first_party_reexport_chain(tmp_path: Path) -> None:
    _project_check(tmp_path, "", "type Raw = str\n")
    (tmp_path / "example" / "exports.py").write_text(
        "from example.types import Raw as Carrier\ntype Export = Carrier\n"
    )
    source = "from example.exports import Export\ndef move(file_id: Export, folder_id: str) -> None: ...\n"
    findings = _project_check(tmp_path, source, "type Raw = str\n")
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


def test_local_established_non_id_brand_is_blocking() -> None:
    findings = _check(
        "from typing import NewType\nRoomName = NewType('RoomName', str)\ndef record(room_name: str, call_id: str) -> None: ...\n"
    )
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


def test_local_unrelated_newtype_factory_does_not_establish_domain() -> None:
    assert (
        _check(
            "from unrelated import NewType\nRoomName = NewType('RoomName', str)\ndef record(room_name: str, call_id: str) -> None: ...\n"
        )
        == []
    )


def test_mutated_typing_namespace_does_not_establish_brand(tmp_path: Path) -> None:
    assert (
        _project_check(
            tmp_path,
            "def record(room_name: str, call_id: str) -> None: ...\n",
            "import typing\ntyping.NewType = other_factory\nRoomName = typing.NewType('RoomName', str)\n",
        )
        == []
    )


def test_test_only_brand_does_not_prescribe_production_type(tmp_path: Path) -> None:
    _project_check(tmp_path, "", "")
    (tmp_path / "example" / "test_models.py").write_text(
        "from typing import NewType\nRoomName = NewType('RoomName', str)\n"
    )
    assert _project_check(tmp_path, "def record(room_name: str, call_id: str) -> None: ...\n", "") == []


def test_expanded_class_does_not_hide_existing_constructor_error(tmp_path: Path) -> None:
    findings = _project_check(
        tmp_path,
        "from example.types import FolderId\nclass Move:\n    file_id: str\n    folder_id: FolderId\n    def __init__(self, file_id: str, folder_id: str) -> None: ...\n",
        "from typing import NewType\nFolderId = NewType('FolderId', str)\n",
    )
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert findings[0].line == 5


@pytest.mark.parametrize(("carrier", "exit_code"), [("FolderId", 1), ("str", 1)])
def test_native_cli_blocks_expanded_nominal_violations(tmp_path: Path, carrier: str, exit_code: int) -> None:
    source = f"from example.types import FolderId\ndef move(file_id: str, folder_id: {carrier}) -> None: ...\n"
    _project_check(tmp_path, source, "from typing import NewType\nFolderId = NewType('FolderId', str)\n")
    path = tmp_path / "example" / "service.py"
    assert main(["check", "--rule", PreferNominalIdTypes.id, str(path)]) == exit_code


def test_expanded_error_owns_generic_keyword_only_warning() -> None:
    source = "from typing import NewType\nApiKey = NewType('ApiKey', str)\ndef record(api_key: str, call_id: str) -> None: ...\n"
    findings = check_source(
        [RequireKeywordOnlySwapProneParams(), PreferNominalIdTypes()],
        Path("app/service.py"),
        source,
    )
    assert {(finding.code, finding.severity) for finding in findings} == {
        ("SARJ093", Severity.ERROR),
    }


@pytest.mark.parametrize(
    "source",
    [
        "from example.types import FolderId\ndef move(file_id: str, folder_id: 'FolderId') -> None: ...\n",
        "from example.types import Raw\ntype Local = Raw\ndef move(file_id: Local, folder_id: str) -> None: ...\n",
        "from example.types import Raw\ntype Local = Raw\ntype Next = Local\ndef move(file_id: Next, folder_id: str) -> None: ...\n",
    ],
)
def test_demanded_annotations_preserve_quotes_and_local_aliases(tmp_path: Path, source: str) -> None:
    findings = _project_check(
        tmp_path, source, "from typing import NewType\nFolderId = NewType('FolderId', str)\ntype Raw = str\n"
    )
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


@pytest.mark.parametrize("include_brand", [True, False])
@pytest.mark.parametrize("excluded", [True, False])
@pytest.mark.parametrize("globs", [True, False])
def test_duplicate_distribution_names_are_scoped_by_declared_workspace(
    tmp_path: Path, *, include_brand: bool, excluded: bool, globs: bool
) -> None:
    (tmp_path / ".git").mkdir()
    for product, brand in (("first", include_brand), ("second", True)):
        root = tmp_path / product
        root.mkdir()
        members = '["*"]' if globs else '["consumer", "shared"]'
        exclusions = '["shared"]' if excluded else "[]"
        (root / "pyproject.toml").write_text(f"[tool.uv.workspace]\nmembers = {members}\nexclude = {exclusions}\n")
        for member in ("consumer", "shared"):
            package = root / member
            package.mkdir()
            dependencies = '["shared"]' if member == "consumer" else "[]"
            (package / "pyproject.toml").write_text(f'[project]\nname = "{member}"\ndependencies = {dependencies}\n')
        if brand:
            (root / "shared" / "ids.py").write_text("from typing import NewType\nRoomName = NewType('RoomName', str)\n")
    path = tmp_path / "first" / "consumer" / "service.py"
    source = "def record(room_name: str, call_id: str) -> None: ...\n"
    path.write_text(source)
    findings = PreferNominalIdTypes().check(path, source)
    assert len(findings) == int(include_brand and not excluded)


@pytest.mark.parametrize(
    ("definitions", "expected"),
    [
        (
            "import typing\nRoomName = typing.ＮｅｗＴｙｐｅ('RoomName', str)\nCallId = typing.ＮｅｗＴｙｐｅ('CallId', str)\n",
            1,
        ),
        (
            "import ｔｙｐｉｎｇ\nRoomName = ｔｙｐｉｎｇ.ＮｅｗＴｙｐｅ('RoomName', str)\nCallId = ｔｙｐｉｎｇ.ＮｅｗＴｙｐｅ('CallId', str)\n",
            1,
        ),
        ("import unrelated as typing\nRoomName = typing.ＮｅｗＴｙｐｅ('RoomName', str)\n", 0),
        ("import typing\nRoomName = typing.ＮｅｗＴｙｐｅ('RoomName', int)\n", 0),
        ("RoomName = 'ＮｅｗＴｙｐｅ'\nCallId = 'CallId'\n", 0),
        ("import typing\nRoomName = typing.ＮｅｗＴｙｐｅ('RoomName', str)\ntyping = unrelated\n", 0),
    ],
)
def test_native_normalized_nonfocus_factory_keeps_canonical_role_ownership(
    tmp_path: Path, definitions: str, expected: int
) -> None:
    diagnostics = _project_check(tmp_path, "def record(room_name: str, call_id: str) -> None: ...\n", definitions)
    assert len(diagnostics) == expected
    assert all(item.code == "SARJ093" and item.severity is Severity.ERROR for item in diagnostics)


@pytest.mark.parametrize(
    ("imports", "first", "second"),
    [
        ("", "int", "int"),
        ("from uuid import UUID as Key\n", "Key", "Key"),
        ("import uuid as identifiers\n", "identifiers.UUID", "identifiers.UUID"),
        ("import builtins as native\n", "native.str", "str"),
        ("from typing import List\n", "list[str]", "List[str]"),
        ("from typing import Optional\n", "Optional[str]", "str | None"),
        ("from typing import Annotated\n", "Annotated[str, 'wire']", "str"),
        ("from typing_extensions import Annotated as Meta\n", "Meta[str, 'wire']", "str"),
        ("from typing import Union\n", "Union[str, None]", "None | str"),
        ("from collections.abc import Sequence as Seq\n", "Seq[str]", "Seq[str]"),
        ("", "tuple[str, ...]", "tuple[str, ...]"),
        ("", "list[set[str]]", "list[set[str]]"),
    ],
)
def test_proven_carriers_preserve_aliases_and_container_shapes(imports: str, first: str, second: str) -> None:
    source = f"{imports}def move(left_id: {first}, right_id: {second}) -> None: ...\n"
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].severity is Severity.ERROR


def test_unlike_or_unknown_carriers_do_not_prove_swappability(subtests: pytest.Subtests) -> None:
    for imports, first, second in [
        ("", "str", "int"),
        ("", "list[str]", "set[str]"),
        ("", "str", "list[str]"),
        ("", "tuple[str, str]", "tuple[str, str]"),
        ("", "dict[str, str]", "dict[str, str]"),
        ("", "str | int", "str"),
        ("from typing import Any\n", "str | Any", "str"),
        ("from typing import Literal\n", "Literal['dev']", "str"),
        ("from other import Sequence\n", "Sequence[str]", "Sequence[str]"),
        ("from other import UUID\n", "UUID", "UUID"),
        ("", "'invalid['", "str"),
        ("", "None", "None"),
    ]:
        with subtests.test(imports=imports, first=first, second=second):
            assert _check(f"{imports}def move(left_id: {first}, right_id: {second}) -> None: ...\n") == []


@pytest.mark.parametrize(
    "source",
    [
        "def move(left_id: str, /, right_id: str) -> None: ...\n",
        "def move(*, left_id: str, right_id: str) -> None: ...\n",
        "def move(left_id: str, *right_ids: str) -> None: ...\n",
        "async def move(left_id: str, right_id: str) -> None: ...\n",
        "class Store:\n    def move(self, left_id: str, right_id: str) -> None: ...\n",
    ],
)
def test_signature_forms_still_expose_role_confusion(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "def configure(service_version: str = 'dev') -> None: ...\n",
        "def configure(service_version: str = 'dev', protocol_version: str = 'v1') -> None: ...\n",
        "def configure(service_version: str = 'dev', file_id: str = '') -> None: ...\n",
        "def configure(file_id: str, **values: str) -> None: ...\n",
        "def configure(file_id, folder_id) -> None: ...\n",
        "def outer():\n    def move(left_id: str, right_id: str) -> None: ...\n",
        "from typing import TypedDict as Wire\nclass Payload(Wire):\n    left_id: str\n",
    ],
)
def test_defaults_and_unproven_roles_do_not_invent_domain_types(source: str) -> None:
    assert _check(source) == []


def test_unstable_local_carrier_aliases_are_unknown(subtests: pytest.Subtests) -> None:
    for prefix in [
        "type Raw = str\nRaw = object\n",
        "type Raw = str\ndel Raw\n",
        "type Raw = str\nRaw += suffix\n",
        "type Raw = str\nif condition:\n    Raw = object\n",
        "type Raw = str\ndef other(Raw): ...\n",
        "type Raw = str\ntry: ...\nexcept Exception as Raw: ...\n",
        "type Raw = str\nmatch value:\n    case Raw: ...\n",
        "type Raw[str] = str\n",
    ]:
        with subtests.test(prefix=prefix):
            assert _check(f"{prefix}def move(left_id: Raw, right_id: str) -> None: ...\n") == []


@pytest.mark.parametrize(
    "source",
    [
        "def move[str](left_id: str, right_id: str) -> None: ...\n",
        "class Pair[str]:\n    left_id: str\n    right_id: str\n",
        "class Pair[str]:\n    def move(self, left_id: str, right_id: str) -> None: ...\n",
        "type Raw = str\ndef move[Raw](left_id: Raw, right_id: str) -> None: ...\n",
        "from uuid import UUID\ndef move[UUID](left_id: UUID, right_id: UUID) -> None: ...\n",
    ],
)
def test_type_parameters_do_not_resolve_to_outer_carriers(source: str) -> None:
    assert _check(source) == []


def test_unrelated_type_parameter_preserves_proven_ids() -> None:
    assert len(_check("def move[T](left_id: str, right_id: str, value: T) -> None: ...\n")) == 1


def test_nominal_carriers_require_an_unmodified_valid_factory(subtests: pytest.Subtests) -> None:
    for definitions in [
        "from typing import NewType\nFolderId = NewType('WrongName', str)\n",
        "from typing import NewType\nFolderId = NewType('FolderId', str, extra)\n",
        "from typing import NewType\nFolderId = NewType('FolderId', str, extra=True)\n",
        "from typing import NewType\nFolderId = NewType(name, str)\n",
        "import typing\ntyping.NewType = other\nFolderId = typing.NewType('FolderId', str)\n",
        "import typing\ndel typing.NewType\nFolderId = typing.NewType('FolderId', str)\n",
        "import typing\nsetattr(typing, 'NewType', other)\nFolderId = typing.NewType('FolderId', str)\n",
        "import typing\ndelattr(typing, 'NewType')\nFolderId = typing.NewType('FolderId', str)\n",
        "import typing\nfrom builtins import setattr as change\nchange(typing, 'NewType', other)\nFolderId = typing.NewType('FolderId', str)\n",
        "import typing\ntyping.__dict__['NewType'] = other\nFolderId = typing.NewType('FolderId', str)\n",
        "import typing\ntyping.__setattr__('NewType', other)\nFolderId = typing.NewType('FolderId', str)\n",
    ]:
        with subtests.test(definitions=definitions):
            assert _check(f"{definitions}def move(left_id: str, right_id: FolderId) -> None: ...\n") == []


@pytest.mark.parametrize(
    "definitions",
    [
        "from typing import NewType\ntype Raw = str\nFolderId = NewType('FolderId', Raw)\n",
        "from typing import NewType as Brand\nRaw = str\nFolderId = Brand('FolderId', Raw)\n",
        "from typing import NewType\nBaseId = NewType('BaseId', str)\nFolderId = NewType('FolderId', BaseId)\n",
        "from typing_extensions import TypeAliasType, NewType\nRaw = TypeAliasType('Raw', str)\nFolderId = NewType('FolderId', Raw)\n",
    ],
)
def test_nominal_carriers_resolve_proven_alias_chains(definitions: str) -> None:
    diagnostics = _check(f"{definitions}def move(left_id: str, right_id: FolderId) -> None: ...\n")
    assert len(diagnostics) == 1
    assert diagnostics[0].severity is Severity.ERROR


def test_multiple_shapes_produce_one_stable_boundary_diagnostic() -> None:
    source = "def move(file_id: str, folder_id: str, user_id: int, team_id: int) -> None: ...\n"
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == 1
    assert diagnostics[0].col == source.index("str") + 1
    assert diagnostics[0].message == (
        "`file_id`, `folder_id`, `user_id`, `team_id` are swappable ID-shaped roles with the same carrier; "
        "introduce or reuse `typing.NewType` or nominal value-object identifiers and propagate them through this boundary."
    )


def test_class_constructor_and_independent_method_have_distinct_owners() -> None:
    diagnostics = _check(
        "class Pair:\n"
        "    left_id: str\n"
        "    right_id: str\n"
        "    def __init__(self, left_id: str, right_id: str) -> None: ...\n"
        "    def move(self, left_id: str, right_id: str) -> None: ...\n"
    )
    assert [(item.line, item.severity) for item in diagnostics] == [(2, Severity.ERROR), (5, Severity.ERROR)]


@pytest.mark.parametrize("code", ["SARJ0930", "SARJ094", "SARJ034"])
def test_other_suppression_codes_do_not_hide_nominal_diagnostic(code: str) -> None:
    source = f"def move(left_id: str, right_id: str) -> None: ...  # sarj-noqa: {code}\n"
    assert len(_check(source)) == 1


def test_repeated_rule_checks_refresh_project_sources(tmp_path: Path) -> None:
    rule = PreferNominalIdTypes()
    source = "from example.types import FolderId\ndef move(file_id: str, folder_id: FolderId) -> None: ...\n"
    _project_check(tmp_path, source, "from typing import NewType\nFolderId = NewType('FolderId', str)\n")
    path = tmp_path / "example" / "service.py"
    assert len(rule.check(path, source)) == 1
    (tmp_path / "example" / "types.py").write_text("class FolderId: ...\n")
    assert rule.check(path, source) == []


@pytest.mark.parametrize(
    "source",
    [
        "from .types import Raw\ndef move(file_id: Raw, folder_id: str) -> None: ...\n",
        "if condition:\n    from example.types import Raw\ndef move(file_id: Raw, folder_id: str) -> None: ...\n",
        "from example.types import *\ndef move(file_id: Raw, folder_id: str) -> None: ...\n",
    ],
)
def test_unproven_import_ownership_stays_unknown(tmp_path: Path, source: str) -> None:
    assert _project_check(tmp_path, source, "type Raw = str\n") == []


@pytest.mark.parametrize(
    "definition",
    [
        "Raw = TypeAliasType('Raw', str)\n",
        "Raw = TypeAliasType('Raw', value=str)\n",
        "Raw = TypeAliasType(name='Raw', value=str)\n",
        "Raw = TypeAliasType('Raw', str, type_params=())\n",
    ],
)
def test_type_alias_factory_preserves_supported_argument_forms(definition: str) -> None:
    diagnostics = _check(
        f"from typing_extensions import TypeAliasType\n{definition}def move(left_id: Raw, right_id: str) -> None: ...\n"
    )
    assert len(diagnostics) == 1
    assert diagnostics[0].severity is Severity.ERROR


@pytest.mark.parametrize(
    "definition",
    [
        "Raw = TypeAliasType('Different', str)\n",
        "Raw = TypeAliasType('Raw', str, extra)\n",
        "Raw = TypeAliasType('Raw', str, value=int)\n",
        "Raw = TypeAliasType('Raw', str, **extra)\n",
        "Raw = TypeAliasType('Raw', str, unexpected=True)\n",
        "Raw = TypeAliasType(name, str)\n",
        "Raw = TypeAliasType(*arguments)\n",
        "Raw = TypeAliasType('Raw', str, type_params=(T,))\n",
    ],
)
def test_type_alias_factory_requires_proven_non_generic_signature(definition: str) -> None:
    assert (
        _check(
            f"from typing_extensions import TypeAliasType\n{definition}"
            "def move(left_id: Raw, right_id: str) -> None: ...\n"
        )
        == []
    )


def test_modified_type_alias_factory_is_unknown() -> None:
    assert (
        _check(
            "import typing_extensions as types\n"
            "types.TypeAliasType = other\n"
            "Raw = types.TypeAliasType('Raw', str)\n"
            "def move(left_id: Raw, right_id: str) -> None: ...\n"
        )
        == []
    )


@pytest.mark.parametrize("filename", ["test_models.py", "models_test.py", "conftest.py"])
def test_pytest_only_brand_does_not_establish_production_role(tmp_path: Path, filename: str) -> None:
    _project_check(tmp_path, "", "")
    (tmp_path / "example" / filename).write_text("from typing import NewType\nRoomName = NewType('RoomName', str)\n")
    assert _project_check(tmp_path, "def record(room_name: str, call_id: str) -> None: ...\n", "") == []


@pytest.mark.parametrize("role", ["service_version", "protocol_version", "room_names", "roomname"])
def test_non_id_roles_need_exact_established_brand_evidence(tmp_path: Path, role: str) -> None:
    assert (
        _project_check(
            tmp_path,
            f"def record({role}: str = 'dev', call_id: str = '') -> None: ...\n",
            "from typing import NewType\nRoomName = NewType('RoomName', str)\n",
        )
        == []
    )


def test_service_version_can_use_existing_nominal_domain_evidence(tmp_path: Path) -> None:
    diagnostics = _project_check(
        tmp_path,
        "def record(service_version: str = 'dev', call_id: str = '') -> None: ...\n",
        "from typing import NewType\nServiceVersion = NewType('ServiceVersion', str)\n",
    )
    assert len(diagnostics) == 1
    assert diagnostics[0].severity is Severity.ERROR


@pytest.mark.parametrize("schema", ["generated", "invalid", "wildcard", "shadowed", "nested"])
def test_unknown_definition_sources_cannot_establish_domain_roles(tmp_path: Path, schema: str) -> None:
    definition = "from typing import NewType\nRoomName = NewType('RoomName', str)\n"
    match schema:
        case "generated":
            definition = "# @generated\n" + definition
        case "invalid":
            definition += "def invalid(\n"
        case "wildcard":
            definition = "from foreign import *\n" + definition
        case "shadowed":
            definition += "def other(RoomName): ...\n"
        case _:
            definition = "def factory():\n" + "".join(f"    {line}\n" for line in definition.splitlines())
    assert _project_check(tmp_path, "def record(room_name: str, call_id: str) -> None: ...\n", definition) == []


@pytest.mark.parametrize("path", ["app/logging.py", "app/telemetry/service.py", "app/audit/models.py"])
def test_operational_paths_exclude_domain_role_diagnostics(path: str) -> None:
    assert _check("def move(file_id: str, folder_id: str) -> None: ...\n", path) == []


def test_operational_name_substrings_do_not_hide_unrelated_domain_functions() -> None:
    assert len(_check("def catalog(file_id: str, folder_id: str) -> None: ...\n")) == 1


@pytest.mark.parametrize("brand_on_disk", [True, False])
def test_current_focus_source_controls_canonical_role_evidence(tmp_path: Path, *, brand_on_disk: bool) -> None:
    brand = "from typing import NewType\nRoomName = NewType('RoomName', str)\n"
    boundary = "def record(room_name: str, call_id: str) -> None: ...\n"
    _project_check(tmp_path, brand + boundary if brand_on_disk else boundary, "")
    current_source = boundary if brand_on_disk else brand + boundary
    diagnostics = PreferNominalIdTypes().check(tmp_path / "example" / "service.py", current_source)
    assert len(diagnostics) == int(not brand_on_disk)
    assert all(item.severity is Severity.ERROR for item in diagnostics)


def test_distinct_class_and_constructor_roles_retain_both_diagnostics() -> None:
    diagnostics = _check(
        "class Move:\n"
        "    file_id: str\n"
        "    folder_id: str\n"
        "    def __init__(self, user_id: int, team_id: int) -> None: ...\n"
    )
    assert [(item.line, item.severity) for item in diagnostics] == [(2, Severity.ERROR), (4, Severity.ERROR)]


def test_distinct_class_and_constructor_carriers_retain_both_diagnostics() -> None:
    diagnostics = _check(
        "class Move:\n"
        "    file_id: str\n"
        "    folder_id: str\n"
        "    def __init__(self, file_id: int, folder_id: int) -> None: ...\n"
    )
    assert [(item.line, item.severity) for item in diagnostics] == [(2, Severity.ERROR), (4, Severity.ERROR)]


def test_distinct_expanded_class_roles_do_not_disappear_behind_constructor(tmp_path: Path) -> None:
    diagnostics = _project_check(
        tmp_path,
        "class Move:\n"
        "    room_name: str\n"
        "    call_id: str\n"
        "    def __init__(self, file_id: str, folder_id: str) -> None: ...\n",
        "from typing import NewType\nRoomName = NewType('RoomName', str)\n",
    )
    assert [(item.line, item.severity) for item in diagnostics] == [(2, Severity.ERROR), (4, Severity.ERROR)]


@pytest.mark.parametrize("quote_annotation", [True, False])
def test_wire_alias_metadata_survives_forward_annotation_strings(*, quote_annotation: bool) -> None:
    field = "Annotated[str, Field(alias='fileId')]"
    folder = "Annotated[str, Field(serialization_alias='folderId')]"
    if quote_annotation:
        field, folder = repr(field), repr(folder)
    [finding] = _check(
        "from typing import Annotated\nfrom pydantic import Field\n"
        f"class Payload:\n    file_id: {field}\n    folder_id: {folder}\n"
    )
    assert finding.severity is Severity.ERROR
    assert "wire alias" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        "class Pair:\n    file_id: str\n    file_id: str\n",
        "type Raw = str\nclass Pair:\n    file_id: Raw\n    file_id: str\n",
        "class Pair:\n    file_id: str\n    ｆｉｌｅ＿ｉｄ: str\n",
        "class Pair:\n    file_id: str\n    file_id: str\n    def __init__(self, file_id: str) -> None: ...\n",
    ],
)
def test_repeated_declarations_do_not_create_a_second_role(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    ("source", "line"),
    [
        ("class Pair:\n    file_id: str\n    file_id: str\n    folder_id: str\n", 2),
        (
            (
                "class Pair:\n    file_id: str\n    file_id: str\n"
                "    def __init__(self, file_id: str, folder_id: str) -> None: ...\n"
            ),
            4,
        ),
        (
            ("class Pair:\n    file_id: str\n    folder_id: str\n    def __init__(self, file_id: str) -> None: ...\n"),
            2,
        ),
    ],
)
def test_distinct_roles_survive_repeated_class_or_single_constructor_declarations(source: str, line: int) -> None:
    diagnostics = _check(source)
    assert len(diagnostics) == 1
    assert diagnostics[0].line == line
    assert diagnostics[0].message.count("`file_id`") == 1
    assert "`folder_id`" in diagnostics[0].message


def test_duplicate_nominal_then_raw_role_keeps_the_raw_annotation() -> None:
    diagnostics = _check(
        "from typing import NewType\nFileId = NewType('FileId', str)\nFolderId = NewType('FolderId', str)\n"
        "class Pair:\n    file_id: FileId\n    file_id: str\n    folder_id: FolderId\n"
    )
    assert len(diagnostics) == 1
    assert diagnostics[0].line == 6
    assert diagnostics[0].message.count("`file_id`") == 1


@pytest.mark.parametrize(
    "final_annotation",
    ["FileId", "object", "int", "list[str]"],
)
def test_final_class_annotation_replaces_an_earlier_raw_id(final_annotation: str) -> None:
    source = (
        "from typing import NewType\nFileId = NewType('FileId', str)\n"
        f"class Pair:\n    file_id: str\n    file_id: {final_annotation}\n    folder_id: FileId\n"
    )
    assert _check(source) == []


def test_final_wire_alias_replaces_an_earlier_domain_field() -> None:
    source = (
        "from pydantic import Field\nclass Pair:\n    file_id: str\n"
        "    file_id: str = Field(alias='fileId')\n    folder_id: str\n"
    )
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR
    assert finding.line == 4


def test_final_raw_carrier_keeps_its_own_location_after_a_different_declaration() -> None:
    source = "class Pair:\n    file_id: int\n    file_id: str\n    folder_id: str\n"
    [finding] = _check(source)
    assert finding.line == 3
    assert finding.message.count("`file_id`") == 1


def test_equivalent_raw_redeclaration_preserves_exact_suppression() -> None:
    source = (
        "class Pair:\n    file_id: str  # sarj-noqa: SARJ093 -- raw external contract\n"
        "    file_id: str\n    folder_id: str\n"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "mutation",
    [
        "vars(typing)['NewType'] = other\n",
        "namespace = vars(typing)\nnamespace['NewType'] = other\n",
        "from builtins import vars as namespace\nnamespace(typing)['NewType'] = other\n",
        "import builtins as native\nnative.vars(typing)['NewType'] = other\n",
    ],
)
def test_builtin_vars_exposure_cannot_prove_factory_identity(mutation: str) -> None:
    assert (
        _check(
            f"import typing\n{mutation}FolderId = typing.NewType('FolderId', str)\n"
            "def move(file_id: str, folder_id: FolderId) -> None: ...\n"
        )
        == []
    )


@pytest.mark.parametrize(
    "unrelated",
    [
        "vars(other)['NewType'] = replacement\n",
    ],
)
def test_unrelated_or_unproven_vars_calls_do_not_shadow_typing(unrelated: str) -> None:
    diagnostics = _check(
        f"import typing\n{unrelated}FolderId = typing.NewType('FolderId', str)\n"
        "def move(file_id: str, folder_id: FolderId) -> None: ...\n"
    )
    assert len(diagnostics) == 1
    assert diagnostics[0].severity is Severity.ERROR


@pytest.mark.parametrize(("leaf", "expected_count"), [("str", 1), ("Unknown", 0)])
def test_deep_forward_union_preserves_known_carriers_without_recursion(leaf: str, expected_count: int) -> None:
    annotation = " | ".join(["str", *(["None"] * 2_999), leaf])
    diagnostics = _check(f"def move(file_id: {annotation!r}, folder_id: str) -> None: ...\n")
    assert len(diagnostics) == expected_count
    assert all(item.severity is Severity.ERROR and item.line == 1 for item in diagnostics)


def test_unmarked_inherited_raw_id_contract_is_preserved() -> None:
    source = (
        "class Port:\n    def route(self, source_id: str, destination_id: str) -> str: ...\n"
        "class Adapter(Port):\n"
        "    def route(self, source_id: str, destination_id: str) -> str:\n        return source_id + destination_id\n"
        "    def internal(self, file_id: str, folder_id: str) -> None: ...\n"
    )
    assert [item.line for item in _check(source)] == [2, 6]


def test_inherited_names_from_imported_ancestors_preserve_contracts(tmp_path: Path) -> None:
    base = (
        "from abc import ABC\nclass Parent(ABC):\n"
        "    def inherited(self, file_id: str, folder_id: str) -> None: ...\n"
        "class Port(Parent):\n    delegated = Parent.inherited\n"
    )
    source = (
        "from example.types import Port\nclass Adapter(Port):\n"
        "    def inherited(self, file_id: str, folder_id: str) -> None: ...\n"
        "    def delegated(self, file_id: str, folder_id: str) -> None: ...\n"
        "    def __init__(self, file_id: str, folder_id: str) -> None: ...\n"
        "    def owned(self, file_id: str, folder_id: str) -> None: ...\n"
    )
    files = {"example/types.py": base, "example/service.py": source}
    assert [item.line for item in _indexed_check(tmp_path, files, "example/service.py", every=True)] == [6]


@pytest.mark.parametrize(
    ("imports", "base"),
    [
        ("", "object"),
        ("import builtins\n", "builtins.object"),
        ("from builtins import object as Root\n", "Root"),
        ("from abc import ABC\n", "ABC"),
        ("import abc as contracts\n", "contracts.ABC"),
        ("from abc import ABC as Port\n", "Port"),
        ("from typing import Protocol\n", "Protocol"),
        ("from typing import Protocol as Port\n", "Port"),
        ("import typing as contracts\n", "contracts.Protocol"),
        ("from typing_extensions import Protocol\n", "Protocol"),
        ("from typing import Generic, TypeVar\nT = TypeVar('T')\n", "Generic[T]"),
        ("from typing import Protocol, TypeVar\nT = TypeVar('T')\n", "Protocol[T]"),
        ("from abc import ABC\nfrom typing import Generic, TypeVar\nT = TypeVar('T')\n", "ABC, Generic[T]"),
    ],
)
@pytest.mark.parametrize(
    "body",
    [
        "    file_id: str\n    folder_id: str\n",
        "    def move(self, file_id: str, folder_id: str) -> None: ...\n",
    ],
)
def test_marker_bases_do_not_hide_owned_nominal_boundaries(imports: str, base: str, body: str) -> None:
    findings = _check(f"{imports}class Files({base}):\n{body}")
    assert len(findings) == 1
    assert findings[0].code == "SARJ093"
    assert findings[0].severity is Severity.ERROR


def test_unproven_or_mutated_bases_preserve_inherited_contracts(subtests: pytest.Subtests) -> None:
    for source in [
        "from foreign import Port\nclass Files(Port):\n",
        "from abc import ABC\nfrom foreign import Port\nclass Files(ABC, Port):\n",
        "from foreign import object\nclass Files(object):\n",
        "from foreign import Protocol\nclass Files(Protocol):\n",
        "from abc import ABC\nABC = replacement\nclass Files(ABC):\n",
        "import abc\nabc.ABC = replacement\nclass Files(abc.ABC):\n",
        "import abc\nexpose(abc)\nclass Files(abc.ABC):\n",
        "import typing\nexpose(typing)\nclass Files(typing.Protocol):\n",
        "import builtins\nbuiltins.object = replacement\nclass Files(object):\n",
        "import builtins\nexpose(builtins)\nclass Files(object):\n",
    ]:
        with subtests.test(source=source):
            assert _check(source + "    def move(self, file_id: str, folder_id: str) -> None: ...\n") == []


@pytest.mark.parametrize("body", ["    file_id: str\n", "    def load(self, file_id: str) -> None: ...\n"])
def test_owned_contract_reuses_established_single_id_brand(tmp_path: Path, body: str) -> None:
    findings = _project_check(
        tmp_path,
        "from abc import ABC\nclass Files(ABC):\n" + body,
        "from typing import NewType\nFileId = NewType('FileId', str)\n",
    )
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


def test_service_contract_requirement_keeps_nominal_ids_blocking() -> None:
    source = (
        "from abc import ABC, abstractmethod\n"
        "class FilePort(ABC):\n"
        "    @abstractmethod\n"
        "    def move(self, file_id: str, folder_id: str) -> None: ...\n"
        "class FileService(FilePort):\n"
        "    def __init__(self, worker: Worker) -> None:\n        self.worker = worker\n"
        "    def move(self, file_id: str, folder_id: str) -> None:\n"
        "        self.worker.move(file_id, folder_id)\n"
    )
    rules: list[Rule] = [RequireExplicitServiceContract(), PreferNominalIdTypes()]
    findings = check_source(rules, Path("app/service.py"), source)
    assert [(finding.code, finding.severity) for finding in findings] == [("SARJ093", Severity.ERROR)]
    assert check_source(rules[::-1], Path("app/service.py"), source) == findings


def test_native_cli_blocks_owned_abstract_contract_ids(tmp_path: Path) -> None:
    path = tmp_path / "owned.py"
    path.write_text(
        "from abc import ABC, abstractmethod\nclass FilePort(ABC):\n"
        "    @abstractmethod\n    def move(self, file_id: str, folder_id: str) -> None: ...\n"
    )
    assert main(["check", "--rule", PreferNominalIdTypes.id, str(path)]) == 1


def test_unencodable_forward_annotation_is_not_a_nominal_role() -> None:
    source = "def move(file_id: '\\ud800', folder_id: str) -> None: ...\n"
    assert _check(source) == []


@pytest.mark.parametrize(
    "exposure",
    [
        "def replace(ns): ns.NewType = lambda name, value: value\nreplace(typing)\n",
        "from foreign import vars\nvars(typing)['NewType'] = replacement\n",
        "typing.__getattribute__('__dict__')['NewType'] = replacement\n",
        "namespace = typing\nnamespace.NewType = replacement\n",
    ],
)
def test_escaped_canonical_factory_cannot_establish_named_domain_roles(exposure: str) -> None:
    source = (
        f"import typing\n{exposure}RoomName = typing.NewType('RoomName', str)\n"
        "CallId = typing.NewType('CallId', str)\n"
        "def record(room_name: str, call_id: str) -> None: ...\n"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "mutation",
    [
        "builtins.str = Carrier",
        "setattr(builtins, 'str', Carrier)",
        "delattr(builtins, 'str')",
        "vars(builtins)['str'] = Carrier",
        "builtins.__getattribute__('__dict__')['str'] = Carrier",
    ],
)
def test_builtin_provider_mutation_invalidates_bare_carrier_identity(mutation: str) -> None:
    source = f"import builtins\nclass Carrier: pass\n{mutation}\ndef move(file_id: str, folder_id: str): ...\n"
    assert _check(source) == []


def test_unrelated_builtin_member_write_preserves_primitive_identity() -> None:
    source = "import builtins\nsetattr(builtins, 'audit_marker', True)\ndef move(file_id: str, folder_id: str): ...\n"
    [finding] = _check(source)
    assert finding.code == "SARJ093"
    assert finding.severity is Severity.ERROR


def test_unescaped_canonical_factory_still_establishes_named_domain_roles() -> None:
    source = (
        "import typing\nRoomName = typing.NewType('RoomName', str)\n"
        "CallId = typing.NewType('CallId', str)\n"
        "def record(room_name: str, call_id: str) -> None: ...\n"
    )
    [finding] = _check(source)
    assert finding.code == "SARJ093"
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    "source",
    [
        "import builtins\nclass Carrier: pass\nsetattr(builtins, 'str', Carrier)\nfrom builtins import str as Raw\ndef move(file_id: Raw, folder_id: Raw): ...\n",
        "import builtins as native\nimport builtins as other\nclass Carrier: pass\nsetattr(native, 'str', Carrier)\ndef move(file_id: other.str, folder_id: other.str): ...\n",
    ],
)
def test_replaced_builtin_carrier_cannot_reenter_through_imported_aliases(source: str) -> None:
    assert _check(source) == []


def test_replacing_string_provider_does_not_hide_an_unchanged_bare_integer() -> None:
    source = "import builtins\nclass Carrier: pass\nsetattr(builtins, 'str', Carrier)\ndef move(file_id: int, folder_id: int): ...\n"
    [finding] = _check(source)
    assert finding.code == "SARJ093"
    assert finding.severity is Severity.ERROR


def test_one_raw_domain_id_in_an_owned_contract_is_an_error() -> None:
    source = (
        "from abc import ABC, abstractmethod\n"
        "class Store(ABC):\n"
        "    @abstractmethod\n"
        "    async def stop(self, notice_id: str) -> None: ...\n"
    )
    [finding] = PreferNominalIdTypes().check(Path("app/store.py"), source)
    assert finding.code == "SARJ093"
    assert finding.severity is Severity.ERROR
    assert finding.line == 4


def test_local_abstract_contract_and_implementation_keep_the_nominal_boundary() -> None:
    source = "from abc import ABC, abstractmethod\nclass Store(ABC):\n    @abstractmethod\n    def stop(self, notice_id: str): ...\nclass DatabaseStore(Store):\n    def stop(self, notice_id: str): return None\n"
    findings = _check(source)
    assert [(finding.line, finding.severity) for finding in findings] == [(4, Severity.ERROR), (6, Severity.ERROR)]


_DOMAIN_BOUNDARY = (
    "from typing import Literal\nEnvironment = Literal['dev', 'prod']\n"
    "class Record:\n    environment: Environment\n"
    "def verify(record: Record, environment: str) -> None:\n"
    "    if record.environment != environment:\n        raise ValueError('Mismatched domain')\n"
    "def check(record: Record, environment: str) -> None:\n    verify(record, environment)\n"
)


@pytest.mark.parametrize(
    "source",
    [
        _DOMAIN_BOUNDARY,
        _DOMAIN_BOUNDARY + "def unrelated(Environment: str) -> str:\n    return Environment\n",
        _DOMAIN_BOUNDARY + "def unrelated(Literal: object) -> object:\n    return Literal\n",
        _DOMAIN_BOUNDARY.replace("Environment = Literal", "type Environment = Literal"),
        _DOMAIN_BOUNDARY.replace(
            "Environment = Literal['dev', 'prod']",
            "from typing import NewType\nEnvironment = NewType('Environment', str)",
        ),
        _DOMAIN_BOUNDARY.replace(
            "Environment = Literal['dev', 'prod']",
            "from enum import StrEnum\nclass Environment(StrEnum):\n    DEV = 'dev'\n    PROD = 'prod'",
        ),
        _DOMAIN_BOUNDARY.replace("environment: str", "environment: str | None"),
        _DOMAIN_BOUNDARY.replace("environment: str", "environment: 'str'"),
    ],
)
def test_established_domain_survives_primitive_erasure_and_unrelated_shadowing(source: str) -> None:
    findings = _check(source)
    assert len(findings) == 2
    assert all(finding.code == "SARJ093" and finding.severity is Severity.ERROR for finding in findings)
    assert all("Environment" in finding.message for finding in findings)


@pytest.mark.parametrize(
    "source",
    [
        _DOMAIN_BOUNDARY.replace("environment: str", "environment: Environment"),
        "from typing import Literal\nEnvironment = Literal['dev', 'prod']\ndef description(environment: str) -> str:\n    return environment\n",
        "from typing import Literal\nEnvironment = Literal['dev', 'prod']\nclass Record:\n    environment: Environment\ndef matches(record: Record, query: str) -> bool:\n    return record.environment == query\n",
        "from typing import Literal\nEnvironment = Literal['dev', 'prod']\nclass Record:\n    Environment = str\n    environment: Environment\ndef verify(record: Record, environment: str) -> None:\n    if record.environment != environment:\n        raise ValueError('Mismatched')\n",
        _DOMAIN_BOUNDARY.replace(
            "Environment = Literal['dev', 'prod']", "Environment = Literal['dev', 'prod']\nEnvironment = str"
        ),
    ],
)
def test_names_or_comparisons_alone_do_not_prove_domain_contracts(source: str) -> None:
    assert _check(source) == []


def test_typed_callee_establishes_domain_without_parameter_name_matching() -> None:
    source = "from typing import Literal\nMode = Literal['read', 'write']\ndef consume(value: Mode) -> None: ...\ndef caller(text: str) -> None:\n    consume(text)\n"
    findings = _check(source)
    assert len(findings) == 1
    assert "Mode" in findings[0].message


def test_domain_flow_respects_binding_ownership_and_call_shapes(subtests: pytest.Subtests) -> None:
    for case, source, expected in [
        (
            "transitive-domain-flow",
            "from typing import Literal\nMode = Literal['read', 'write']\ndef consume(value: Mode) -> None: ...\ndef middle(value: str) -> None:\n    consume(value)\ndef outer(value: str) -> None:\n    middle(value)\n",
            2,
        ),
        (
            "keyword-domain-flow",
            "from typing import Literal\nMode = Literal['read', 'write']\ndef consume(*, value: Mode) -> None: ...\ndef caller(raw: str) -> None:\n    consume(value=raw)\n",
            1,
        ),
        (
            "qualified-typing-provider",
            "import typing as t\nMode = t.Literal['read', 'write']\ndef consume(value: Mode) -> None: ...\ndef caller(raw: str) -> None:\n    consume(raw)\n",
            1,
        ),
        (
            "imported-builtin-carrier",
            "from typing import Literal\nfrom builtins import str as Raw\nMode = Literal['read', 'write']\ndef consume(value: Mode) -> None: ...\ndef caller(raw: Raw) -> None:\n    consume(raw)\n",
            1,
        ),
        (
            "unrelated-type-parameter",
            "from typing import Literal\nMode = Literal['read', 'write']\ndef consume(value: Mode) -> None: ...\ndef unrelated[Mode](value: Mode) -> Mode: return value\ndef caller(raw: str) -> None:\n    consume(raw)\n",
            1,
        ),
        (
            "actual-generic-shadow",
            "from typing import Literal\nMode = Literal['read', 'write']\ndef consume[Mode](value: Mode) -> None: ...\ndef caller(raw: str) -> None:\n    consume(raw)\n",
            0,
        ),
        (
            "generic-alias-not-a-closed-domain",
            "from typing import Literal\ntype Mode[T] = Literal['read', 'write']\ndef consume(value: Mode) -> None: ...\ndef caller(raw: str) -> None:\n    consume(raw)\n",
            0,
        ),
        (
            "mutated-typing-provider",
            "import typing as t\nt.Literal = custom\nMode = t.Literal['read', 'write']\ndef consume(value: Mode) -> None: ...\ndef caller(raw: str) -> None:\n    consume(raw)\n",
            0,
        ),
        (
            "unknown-enum-carrier",
            "from enum import Enum\nclass Mode(Enum):\n    READ = 'read'\n    WRITE = dynamic_value\ndef consume(value: Mode) -> None: ...\ndef caller(raw: str) -> None:\n    consume(raw)\n",
            0,
        ),
        (
            "unknown-keyword-expansion",
            "from typing import Literal\nMode = Literal['read', 'write']\ndef consume(value: Mode) -> None: ...\ndef caller(raw: str, options: dict) -> None:\n    consume(raw, **options)\n",
            0,
        ),
        (
            "decorated-callee-contract",
            "from typing import Literal\nMode = Literal['read', 'write']\n@external\ndef consume(value: Mode) -> None: ...\ndef caller(raw: str) -> None:\n    consume(raw)\n",
            0,
        ),
        (
            "exact-code-required-adapter-exception",
            "from typing import Literal\nMode = Literal['read', 'write']\ndef consume(value: Mode) -> None: ...\ndef caller(raw: str) -> None:  # sarj-noqa: SARJ093 -- This adapter deliberately preserves its external wire signature.\n    consume(raw)\n",
            0,
        ),
    ]:
        with subtests.test(case):
            assert len(_check(source)) == expected


def test_raw_input_factory_preserves_its_validated_domain_return_contract() -> None:
    source = (
        "from typing import Literal\nMode = Literal['read', 'write']\n"
        "def consume(value: Mode) -> None: ...\n"
        "def parse(raw: str) -> Mode:\n"
        "    if raw == 'read':\n        consume(raw)\n        return raw\n"
        "    if raw == 'write':\n        return raw\n"
        "    raise ValueError('Unknown mode')\n"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from typing import Literal\nMode = Literal['read', 'write']\ndef consume(Mode: int, value: Mode) -> None: ...\ndef caller(raw: str) -> None:\n    consume(0, raw)\n",
            id="parameter-value-does-not-shadow-annotation",
        ),
        pytest.param(
            "from typing import Literal\nMode = Literal['read', 'write']\ndef consume(value: Mode) -> None: ...\ndef caller(str: int, raw: str) -> None:\n    consume(raw)\n",
            id="builtin-value-does-not-shadow-annotation",
        ),
    ],
)
def test_function_annotation_namespace_precedes_value_parameters(source: str) -> None:
    assert len(_check(source)) == 1


def test_generic_carrier_alias_is_not_replaced_by_a_module_value() -> None:
    source = "from typing import Literal\nMode = Literal['read', 'write']\nRaw = str\ndef consume(value: Mode) -> None: ...\ndef caller[Raw](value: Raw) -> None:\n    consume(value)\n"
    assert _check(source) == []


_RECORDS = {
    "pydantic": "from pydantic import BaseModel\nclass Message(BaseModel):\n",
    "dataclass": "from dataclasses import dataclass\n@dataclass(frozen=True)\nclass Message:\n",
    "named-tuple": "from typing import NamedTuple\nclass Message(NamedTuple):\n",
    "typed-dict": "from typing import TypedDict\nclass Message(TypedDict):\n",
}


def _indexed_check(
    tmp_path: Path, files: dict[str, str], focus: str = "app/message.py", *, every: bool = False
) -> list[Diagnostic]:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\nversion = "0.1.0"\n')
    sources: dict[Path, str] = {}
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        sources[path] = source
    rule = PreferNominalIdTypes()
    rule.prepare(ProjectIndexSet.build(list(sources), sources))
    findings = rule.check(tmp_path / focus, sources[tmp_path / focus])
    return [finding for finding in findings if every or "has the project" in finding.message]


@pytest.mark.parametrize("record", list(_RECORDS), ids=list(_RECORDS))
def test_reports_a_str_field_named_after_a_project_new_type(tmp_path: Path, record: str) -> None:
    findings = _indexed_check(
        tmp_path,
        {
            "app/types.py": "from typing import NewType\nSipTrunkId = NewType('SipTrunkId', str)\n",
            "app/message.py": _RECORDS[record] + "    sip_trunk_id: str | None\n",
        },
        every=True,
    )
    assert [(finding.line, finding.severity) for finding in findings] == [
        (4 if record == "dataclass" else 3, Severity.ERROR)
    ]


@pytest.mark.parametrize(
    "field",
    [
        "sip_trunk_id: SipTrunkId | None",
        "_sip_trunk_id: str",
        "sip_trunk_id: int",
        "trunk_id: str",
    ],
)
def test_keeps_typed_private_and_unrelated_fields(tmp_path: Path, field: str) -> None:
    files = {
        "app/types.py": "from typing import NewType\nSipTrunkId = NewType('SipTrunkId', str)\n",
        "app/message.py": "from app.types import SipTrunkId\n" + _RECORDS["pydantic"] + f"    {field}\n",
    }
    assert _indexed_check(tmp_path, files) == []


@pytest.mark.parametrize("path", ["app/audit/entry.py", "app/logging.py", "app/telemetry/events.py"])
def test_operational_records_use_the_project_id_types(tmp_path: Path, path: str) -> None:
    files = {
        "app/types.py": (
            "from typing import NewType\nApiKeyId = NewType('ApiKeyId', str)\nRequestId = NewType('RequestId', str)\n"
        ),
        path: _RECORDS["pydantic"] + "    api_key_id: str\n    request_id: str\n    span_id: str\n",
    }
    findings = _indexed_check(tmp_path, files, path, every=True)
    assert [(finding.line, finding.severity) for finding in findings] == [(3, Severity.ERROR), (4, Severity.ERROR)]


def test_settings_and_test_modules_keep_their_raw_fields(tmp_path: Path) -> None:
    types = "from typing import NewType\nSipTrunkId = NewType('SipTrunkId', str)\n"
    settings = "from pydantic_settings import BaseSettings\nclass Settings(BaseSettings):\n    sip_trunk_id: str\n"
    test = _RECORDS["pydantic"] + "    sip_trunk_id: str\n"
    files = {"app/types.py": types, "app/settings.py": settings, "tests/test_message.py": test}
    assert _indexed_check(tmp_path, files, "app/settings.py") == []
    assert _indexed_check(tmp_path, files, "tests/test_message.py") == []


def test_reports_a_role_that_other_declarations_already_type(tmp_path: Path) -> None:
    types = "from typing import NewType\nScenarioInsightId = NewType('ScenarioInsightId', str)\n"
    use = "from app.types import ScenarioInsightId\nasync def link(insight_id: ScenarioInsightId) -> None: ...\n"
    model = (
        "from pydantic import BaseModel, ConfigDict\nclass InsightUpdate(BaseModel):\n"
        "    model_config = ConfigDict(extra='forbid')\n    insight_id: str\n    title: str | None = None\n"
    )
    findings = _indexed_check(tmp_path, {"app/types.py": types, "app/link.py": use, "app/message.py": model})
    assert [finding.line for finding in findings] == [4]


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        ("str | None", 1),
        ("int", 0),
        ("ScenarioInsightId", 0),
    ],
)
def test_owned_parameter_uses_same_carrier_nominal_role_evidence(
    tmp_path: Path, annotation: str, expected: int
) -> None:
    types = "from typing import NewType\nScenarioInsightId = NewType('ScenarioInsightId', str)\n"
    use = "from app.types import ScenarioInsightId\nasync def link(insight_id: ScenarioInsightId) -> None: ...\n"
    source = f"from app.types import ScenarioInsightId\ndef store(insight_id: {annotation}) -> None: ...\n"
    findings = _indexed_check(
        tmp_path, {"app/types.py": types, "app/link.py": use, "app/message.py": source}, every=True
    )
    assert [(finding.severity, "ScenarioInsightId" in finding.message) for finding in findings] == [
        (Severity.WARNING, True)
    ] * expected


def test_a_longer_type_name_alone_does_not_claim_a_role(tmp_path: Path) -> None:
    types = "from typing import NewType\nScenarioInsightId = NewType('ScenarioInsightId', str)\n"
    model = _RECORDS["pydantic"] + "    insight_id: str\n"
    assert _indexed_check(tmp_path, {"app/types.py": types, "app/message.py": model}) == []


@pytest.mark.parametrize(
    ("prefix", "same_module", "visible"),
    [
        pytest.param("_", False, False, id="private-cross-module"),
        pytest.param("_", True, True, id="private-same-module"),
        pytest.param("", False, True, id="public-cross-module"),
    ],
)
def test_usage_roles_respect_project_type_visibility(
    tmp_path: Path, prefix: str, *, same_module: bool, visible: bool
) -> None:
    delay_type = f"{prefix}RetryDelaySeconds"
    job_type = f"{prefix}RetryJobId"
    provider = (
        "from typing import NewType\nfrom pydantic import BaseModel\n"
        f"{delay_type} = NewType({delay_type!r}, int)\n"
        f"{job_type} = NewType({job_type!r}, str)\n"
        f"class Retry(BaseModel):\n    delay_seconds: {delay_type}\n"
        f"def enqueue(job_id: {job_type}) -> None: ...\n"
    )
    consumer = _RECORDS["pydantic"] + "    delay_seconds: int | None\ndef load(job_id: str | None) -> None: ...\n"
    files = (
        {"app/message.py": provider + consumer}
        if same_module
        else {
            "app/retry.py": provider,
            "app/message.py": consumer,
        }
    )

    findings = _indexed_check(tmp_path, files, every=True)

    assert [finding.severity for finding in findings] == ([Severity.ERROR, Severity.WARNING] if visible else [])
    if visible:
        field, parameter = findings
        assert f"`{delay_type}`" in field.message
        assert f"`{job_type}`" in parameter.message


@pytest.mark.parametrize(
    "uses",
    [
        "def link(insight_id: ScenarioInsightId, other: OtherInsightId) -> None: ...\ndef other(insight_id: OtherInsightId) -> None: ...\n",
        "def link(owner: ScenarioInsightId) -> None: ...\n",
    ],
    ids=["ambiguous-uses", "unrelated-name"],
)
def test_usage_evidence_must_be_unique_and_share_the_role(tmp_path: Path, uses: str) -> None:
    types = "from typing import NewType\nScenarioInsightId = NewType('ScenarioInsightId', str)\nOtherInsightId = NewType('OtherInsightId', str)\n"
    files = {
        "app/types.py": types,
        "app/link.py": "from app.types import OtherInsightId, ScenarioInsightId\n" + uses,
        "app/message.py": _RECORDS["pydantic"] + "    insight_id: str\n    owner: str\n",
    }
    assert _indexed_check(tmp_path, files) == []


def test_duplicate_project_new_types_are_ambiguous(tmp_path: Path) -> None:
    declaration = "from typing import NewType\nSipTrunkId = NewType('SipTrunkId', str)\n"
    files = {
        "app/types.py": declaration,
        "other/types.py": declaration,
        "app/message.py": _RECORDS["pydantic"] + "    sip_trunk_id: str\n",
    }
    assert _indexed_check(tmp_path, files) == []


def test_validating_alias_is_reported_without_a_fix(tmp_path: Path) -> None:
    phone = (
        "from typing import Annotated\nfrom pydantic import AfterValidator\n"
        "def normalize(value: str) -> str:\n    return value\n"
        "PhoneNumber = Annotated[str, AfterValidator(normalize)]\n"
    )
    model = "from pydantic import BaseModel, Field\nclass BatchTestRow(BaseModel):\n    phone_number: str = Field(min_length=1)\n"
    findings = _indexed_check(tmp_path, {"app/phone.py": phone, "app/message.py": model})
    assert len(findings) == 1
    assert "changes the input" in findings[0].message
    assert findings[0].fixes == ()


def test_reports_a_label_once_its_nominal_type_exists(tmp_path: Path) -> None:
    record = "from dataclasses import dataclass\n@dataclass(frozen=True)\nclass FileChunks:\n    index_version: str\n"
    files = {"app/chunk_store.py": record}
    assert _indexed_check(tmp_path, files, "app/chunk_store.py") == []
    files["app/types.py"] = "from typing import NewType\nIndexVersion = NewType('IndexVersion', str)\n"
    assert len(_indexed_check(tmp_path, files, "app/chunk_store.py")) == 1


def test_script_records_do_not_borrow_project_nominal_types(tmp_path: Path) -> None:
    connector = "import pydantic\nclass Connector(pydantic.BaseModel):\n    connector_key: str\n"
    files = {
        "app/types.py": "from typing import NewType\nConnectorKey = NewType('ConnectorKey', str)\n",
        "app/scripts/provision.py": connector,
        "app/models.py": connector,
    }
    assert _indexed_check(tmp_path, files, "app/scripts/provision.py") == []
    assert len(_indexed_check(tmp_path, files, "app/models.py")) == 1


def _record_votes(field: str, count: int, prefix: str) -> str:
    return "".join(f"class {prefix}{index}(BaseModel):\n    {field}\n" for index in range(count))


@pytest.mark.parametrize(
    ("typed", "bare", "contested", "expected"),
    [(6, 1, 0, 1), (4, 1, 0, 0), (6, 4, 0, 0), (6, 1, 6, 0), (6, 1, 2, 0)],
    ids=["dominant", "small-population", "bare-ratio", "tied", "insufficient-dominance"],
)
def test_field_consensus_counts_exact_names_and_distinct_types(
    tmp_path: Path, typed: int, bare: int, contested: int, expected: int
) -> None:
    files = {
        "app/domains.py": "from enum import StrEnum\n"
        "class Language(StrEnum):\n    EN = 'en'\n"
        "class RegionLanguage(StrEnum):\n    ES = 'es'\n",
        "app/siblings.py": "from pydantic import BaseModel\nfrom app.domains import Language, RegionLanguage\n"
        + _record_votes("language: Language", typed, "Typed")
        + _record_votes("language: RegionLanguage", contested, "Contested")
        + _record_votes("language: str", bare - 1, "Bare"),
        "app/message.py": _RECORDS["pydantic"] + "    language: str | None = None\n    voice_language: str\n",
    }
    findings = _indexed_check(tmp_path, files, every=True)
    assert [(item.severity, "`Language`" in item.message) for item in findings] == [(Severity.WARNING, True)] * expected


@pytest.mark.parametrize(
    ("typed_field", "focus_field", "expected_type"),
    [
        ("port: Port", "port: int", "Port"),
        ("port: Port", "port: str", None),
        ("transport: Transport", "transport: str", "Transport"),
        ("speed: Speed", "speed: float", "Speed"),
    ],
)
def test_field_consensus_preserves_carrier_and_reports_on_native_records(
    tmp_path: Path, typed_field: str, focus_field: str, expected_type: str | None
) -> None:
    types = (
        "from typing import Annotated, Literal\nfrom pydantic import Field\n"
        "type Port = Annotated[int, Field(ge=0, le=65535)]\n"
        "type Transport = Literal['tcp', 'udp']\n"
        "type Speed = Annotated[float, Field(gt=0)]\n"
    )
    files = {
        "app/domains.py": types,
        "app/siblings.py": "from pydantic import BaseModel\nfrom app.domains import Port, Speed, Transport\n"
        + _record_votes(typed_field, 6, "Typed"),
        "app/message.py": "from typing import NamedTuple\nclass Row(NamedTuple):\n    " + focus_field + "\n",
    }
    findings = _indexed_check(tmp_path, files, every=True)
    assert [item.severity for item in findings] == ([] if expected_type is None else [Severity.WARNING])
    if expected_type is not None:
        assert f"`{expected_type}`" in findings[0].message


@pytest.mark.parametrize(
    ("focus", "statement", "expected"),
    [
        ("app/message.py", "api_key: str", 1),
        ("app/message.py", "api_key: str  # sarj-noqa: SARJ093 -- legacy interface", 0),
        ("tools/message.py", "api_key: str", 0),
        ("tests/test_message.py", "api_key: str", 0),
        ("app/mapping.py", "api_key: str", 0),
    ],
)
def test_field_consensus_on_records_respects_scope_and_secret_kwargs(
    tmp_path: Path, focus: str, statement: str, expected: int
) -> None:
    declaration = _RECORDS["typed-dict"] if focus.endswith("/mapping.py") else _RECORDS["dataclass"]
    files = {
        "app/siblings.py": "from pydantic import BaseModel, SecretStr\n"
        + _record_votes("api_key: SecretStr", 6, "Typed"),
        focus: declaration + f"    {statement}\n",
    }
    assert len(_indexed_check(tmp_path, files, focus, every=True)) == expected


def _packages_check(tmp_path: Path, files: Mapping[str, str | None]) -> int:
    (tmp_path / ".git").mkdir()
    contents: dict[str, str | None] = {
        "engine/pyproject.toml": '[project]\nname = "engine"\n',
        "chat/pyproject.toml": '[project]\nname = "chat"\n',
        "base/pyproject.toml": '[project]\nname = "base"\n',
        "bridge/pyproject.toml": '[project]\nname = "bridge"\ndependencies = ["base"]\n',
        "chat/chat/__init__.py": "",
        "chat/chat/api.py": "",
        "chat/chat/domain/__init__.py": "",
        "chat/chat/domain/ids.py": "from typing import NewType\nToolName = NewType('ToolName', str)\n",
        "engine/engine/records.py": _RECORDS["pydantic"] + "    tool_name: str\n",
        **files,
    }
    present = {tmp_path / name: content for name, content in contents.items() if content is not None}
    for path, content in present.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    sources = {path: content for path, content in present.items() if path.suffix == ".py"}
    rule = PreferNominalIdTypes()
    rule.prepare(ProjectIndexSet.build(list(sources), sources))
    focus = tmp_path / "engine/engine/records.py"
    return len(rule.check(focus, sources[focus]))


def _manifest(name: str, body: str = "") -> dict[str, str]:
    return {f"{name}/pyproject.toml": f'[project]\nname = "{name}"\n{body}\n'}


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({}, id="no-dependencies"),
        pytest.param(
            _manifest("engine", 'dependencies = ["pydantic"]') | _manifest("chat", 'dependencies = ["pydantic>=2"]'),
            id="shared-third-party",
        ),
        pytest.param(_manifest("engine", 'dependencies = ["bridge"]'), id="unshared-first-party"),
        pytest.param({"engine/engine/products/setup.py": "def setup() -> None: ...\n"}, id="module-named-setup"),
        pytest.param(
            {"engine/engine/setup.py": "def setup() -> None: ...\n"}, id="module-named-setup-beside-the-record"
        ),
        pytest.param(
            {"pyproject.toml": '[tool.uv.workspace]\nmembers = ["engine", "chat"]\n'}, id="unnamed-workspace-root"
        ),
        pytest.param({"chat/chat/client.py": "from chat.domain import ids\n"}, id="only-its-own-package-imports-it"),
        pytest.param(
            {
                "chat/sarj/ids.py": "from typing import NewType\nToolName = NewType('ToolName', str)\n",
                "chat/chat/domain/ids.py": "",
                "engine/sarj/engine.py": "class Engine: ...\n",
                "engine/engine/extra.py": "import sarj.engine\n",
            },
            id="shared-namespace",
        ),
        pytest.param(
            {
                "pyproject.toml": '[project]\nname = "root"\n',
                "engine/pyproject.toml": None,
                "chat/chat/client.py": "import chat.domain.ids\n",
            },
            id="nested-package-below-the-root-one",
        ),
    ],
)
def test_ignores_a_project_type_of_an_unrelated_package(tmp_path: Path, files: dict[str, str | None]) -> None:
    assert _packages_check(tmp_path, files) == 0


_NEEDS_LEGACY = _manifest("engine", 'dependencies = ["legacy"]')


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(_manifest("engine", 'dependencies = ["chat"]'), id="direct"),
        pytest.param(_manifest("chat", 'dependencies = ["engine"]'), id="reverse"),
        pytest.param(
            _manifest("engine", 'dependencies = ["base"]') | _manifest("chat", 'dependencies = ["bridge"]'),
            id="shared-transitive",
        ),
        pytest.param(_manifest("engine", 'optional-dependencies = {voice = ["chat"]}'), id="optional"),
        pytest.param(
            _manifest("engine", '[dependency-groups]\ndev = [{include-group = "test"}]\ntest = ["chat"]'), id="group"
        ),
        pytest.param(_manifest("engine", 'dynamic = ["dependencies"]'), id="dynamic-owner"),
        pytest.param(_manifest("chat", 'dynamic = ["optional-dependencies"]'), id="dynamic-target"),
        pytest.param(_manifest("engine", 'dependencies = ["not a requirement"]'), id="invalid-requirement"),
        pytest.param(
            _manifest("engine", 'dependencies = ["legacy"]')
            | {
                "legacy/pyproject.toml": '[project]\nname = "legacy"\n',
                "other/pyproject.toml": '[project]\nname = "legacy"\ndependencies = ["chat"]\n',
            },
            id="second-package-of-the-same-name",
        ),
        pytest.param(
            _NEEDS_LEGACY | {"legacy/pyproject.toml": '[tool.poetry]\nname = "legacy"\n'}, id="poetry-between"
        ),
        pytest.param(
            _NEEDS_LEGACY
            | {"legacy/pyproject.toml": '[tool.uv.workspace]\nmembers = []\n[tool.poetry]\nname = "legacy"\n'},
            id="poetry-workspace-between",
        ),
        pytest.param(_NEEDS_LEGACY | {"legacy/pyproject.toml": "[project\n"}, id="malformed-between"),
        pytest.param(
            _NEEDS_LEGACY | {"legacy/setup.py": "from setuptools import setup\nsetup(name='legacy')\n"},
            id="setuptools-between",
        ),
        pytest.param(
            _manifest("engine", '[tool.poetry.dependencies]\nchat = {path = "../chat"}'), id="poetry-dependencies"
        ),
        pytest.param(_manifest("engine", '[tool.uv]\ndev-dependencies = ["chat"]'), id="legacy-uv-dev"),
        pytest.param(_manifest("engine", '[tool.pdm.dev-dependencies]\ntest = ["chat"]'), id="pdm-dev"),
    ],
)
def test_reports_a_project_type_of_a_package_that_could_share_it(tmp_path: Path, files: dict[str, str | None]) -> None:
    assert _packages_check(tmp_path, files) == 1


@pytest.mark.parametrize(
    "source",
    [
        "from chat.domain.ids import ToolName",
        "from chat.domain.ids import *",
        "from chat.domain import ids",
        "from chat import domain",
        "from chat.api import client",
        "import chat",
        "import chat.domain.ids",
        "def load():\n    from chat.domain.ids import ToolName",
        "try:\n    import chat.api\nexcept ImportError:\n    pass",
        "if TYPE_CHECKING:\n    import chat.api",
        "import os\ndef broken(",
    ],
)
def test_reports_a_project_type_of_a_package_that_the_owner_imports(tmp_path: Path, source: str) -> None:
    assert _packages_check(tmp_path, {"engine/engine/extra.py": f"{source}\n"}) == 1


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(
            {"engine/engine/products/use.py": "from chat.domain.ids import ToolName\n"}, id="beside-setup-module"
        ),
        pytest.param({"engine/engine/products/setup.py": "from chat.domain import ids\n"}, id="in-setup-module"),
        pytest.param(
            {"chat/chat/domain/setup.py": "", "engine/engine/extra.py": "from chat.domain.ids import ToolName\n"},
            id="type-beside-setup-module",
        ),
        pytest.param(
            {
                "chat/chat/domain/ids.py": "",
                "chat/sarj/chat/ids.py": "from typing import NewType\nToolName = NewType('ToolName', str)\n",
                "engine/sarj/conv/use.py": "from ..chat.ids import ToolName\n",
            },
            id="relative-in-shared-namespace",
        ),
    ],
)
def test_reports_when_the_owner_imports_from_an_unusual_place(tmp_path: Path, files: dict[str, str]) -> None:
    assert _packages_check(tmp_path, {"engine/engine/products/setup.py": "def setup() -> None: ...\n"} | files) == 1


def test_judges_each_package_separately(tmp_path: Path) -> None:
    files = {
        "billing/pyproject.toml": '[project]\nname = "billing"\n',
        "billing/billing/ids.py": "from typing import NewType\nInvoiceId = NewType('InvoiceId', str)\n",
        "engine/engine/records.py": _RECORDS["pydantic"] + "    tool_name: str\n    invoice_id: str\n",
    }
    assert _packages_check(tmp_path, files | _manifest("engine", 'dependencies = ["billing"]')) == 1


def test_field_consensus_ignores_types_from_an_unrelated_distribution(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    mail = tmp_path / "other"
    mail.mkdir()
    (mail / "pyproject.toml").write_text('[project]\nname = "other"\nversion = "0.1"\n')
    files = {
        "other/other/domains.py": "from enum import StrEnum\nclass Language(StrEnum):\n    EN = 'en'\n",
        "other/other/siblings.py": "from pydantic import BaseModel\nfrom other.domains import Language\n"
        + _record_votes("language: Language", 6, "Typed"),
        "app/message.py": _RECORDS["pydantic"] + "    language: str\n",
    }
    assert _indexed_check(tmp_path, files, every=True) == []


def test_field_consensus_precedence_and_parallel_analysis(tmp_path: Path) -> None:
    files = {
        "app/siblings.py": "from typing import Annotated\nfrom pydantic import BaseModel, Field, SecretStr\n"
        "type Port = Annotated[int, Field(ge=0, le=65535)]\n"
        + _record_votes("api_key: SecretStr\n    port: Port", 6, "Typed"),
        "app/message.py": _RECORDS["pydantic"] + "    api_key: str\n    port: int\n",
    }
    _indexed_check(tmp_path, files, every=True)
    paths = [tmp_path / file for file in files]
    focus = tmp_path / "app/message.py"
    rules = ["prefer-nominal-id-types", "prefer-typed-settings-field", "prefer-secret-field-type"]
    expected = {(3, "SARJ613", Severity.WARNING), (4, "SARJ093", Severity.WARNING)}
    assert {(item.line, item.code, item.severity) for item in analyze(rules, paths) if item.path == focus} == expected
    assert {
        (item.line, item.code, item.severity) for item in analyze(rules, paths, jobs=2) if item.path == focus
    } == expected


def test_plural_project_nominal_parameter_warns_and_preserves_carriers(tmp_path: Path) -> None:
    files = {
        "app/ids.py": (
            "from typing import Annotated, NewType\n"
            "from pydantic import AfterValidator\n"
            "SipTrunkId = NewType('SipTrunkId', str)\n"
            "KamailioGroupId = NewType('KamailioGroupId', int)\n"
            "ValidatedTrunkId = Annotated[str, AfterValidator(str.strip)]\n"
        ),
        "app/usage.py": (
            "from pydantic import BaseModel\n"
            "from app.ids import KamailioGroupId, SipTrunkId, ValidatedTrunkId\n"
            "class Routing(BaseModel):\n"
            "    trunk_id: SipTrunkId\n"
            "    group_id: KamailioGroupId\n"
            "    validated_id: ValidatedTrunkId\n"
        ),
        "app/service.py": (
            "from collections.abc import Sequence\n"
            "from app.ids import KamailioGroupId, SipTrunkId\n"
            "def load_raw(trunk_ids: Sequence[str]) -> None: ...\n"
            "def load_opt(group_ids: list[int] | None = None) -> None: ...\n"
            "def load_typed(trunk_ids: Sequence[SipTrunkId], group_ids: list[KamailioGroupId] | None = None) -> None: ...\n"
            "def wrong_carrier(trunk_ids: list[int], group_ids: list[str]) -> None: ...\n"
            "def nested(trunk_ids: list[list[str]]) -> None: ...\n"
            "def validated(validated_ids: list[str]) -> None: ...\n"
            "def operational(request_ids: list[str]) -> None: ...\n"
        ),
    }
    findings = _indexed_check(tmp_path, files, "app/service.py", every=True)
    assert [(item.line, item.severity) for item in findings] == [
        (3, Severity.WARNING),
        (4, Severity.WARNING),
    ]
    assert "`SipTrunkId`" in findings[0].message
    assert "`KamailioGroupId`" in findings[1].message


@pytest.mark.parametrize(
    ("kind", "field_line", "expected"),
    [
        ("pydantic", "trunk_ids: list[str]", 1),
        ("pydantic", "trunk_ids: tuple[str, ...] | None = None", 1),
        ("dataclass", "trunk_ids: frozenset[str]", 1),
        ("named-tuple", "trunk_ids: tuple[str, ...]", 1),
        ("typed-dict", "trunk_ids: NotRequired[list[str]]", 1),
        ("pydantic", "trunk_ids: list[SipTrunkId]", 0),
        ("pydantic", "trunk_ids: list[int]", 0),
        ("pydantic", "trunk_ids: list[str]  # sarj-noqa: SARJ093 -- legacy payload", 0),
    ],
)
def test_plural_project_nominal_record_field_warns(tmp_path: Path, kind: str, field_line: str, expected: int) -> None:
    files = {
        "app/ids.py": "from typing import NewType\nSipTrunkId = NewType('SipTrunkId', str)\n",
        "app/usage.py": (
            "from pydantic import BaseModel\n"
            "from app.ids import SipTrunkId\n"
            "class Routing(BaseModel):\n"
            "    trunk_id: SipTrunkId\n"
        ),
        "app/message.py": (
            "from typing import NotRequired\nfrom app.ids import SipTrunkId\n" + _RECORDS[kind] + f"    {field_line}\n"
        ),
    }
    findings = _indexed_check(tmp_path, files, "app/message.py", every=True)
    assert [(item.severity, "`SipTrunkId`" in item.message) for item in findings] == [
        (Severity.WARNING, True)
    ] * expected


@pytest.mark.parametrize("focus", ["tools/message.py", "scripts/message.py", "tests/test_message.py"])
def test_plural_project_nominal_skips_non_production_paths(tmp_path: Path, focus: str) -> None:
    files = {
        "app/ids.py": "from typing import NewType\nSipTrunkId = NewType('SipTrunkId', str)\n",
        "app/usage.py": (
            "from pydantic import BaseModel\n"
            "from app.ids import SipTrunkId\n"
            "class Routing(BaseModel):\n"
            "    trunk_id: SipTrunkId\n"
        ),
        focus: _RECORDS["pydantic"] + "    trunk_ids: list[str]\n",
    }
    assert _indexed_check(tmp_path, files, focus, every=True) == []
