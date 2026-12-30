from __future__ import annotations

from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_optional_status_enum_field import NoOptionalStatusEnumField


_PATH = Path("app/models.py")
_HEAD = (
    "from dataclasses import dataclass\nfrom enum import Enum, StrEnum\nfrom typing import Annotated, NamedTuple, Optional\n"
    "from pydantic import BaseModel, Field\nfrom pydantic_settings import BaseSettings\nfrom app.kinds import RunStatus\n"
    "class Phase(StrEnum):\n    A = 'a'\nclass Mode(Enum):\n    A = 1\nclass Sub(Phase):\n    pass\n"
)


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in NoOptionalStatusEnumField().check(path, source)]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("class A(BaseModel):\n    status: Phase | None = None\n", id="pipe-none"),
        pytest.param("class A(BaseModel):\n    status: Optional[Phase]\n", id="optional-required"),
        pytest.param("class A(BaseModel):\n    status: Phase = None\n", id="default-none"),
        pytest.param("class A(BaseModel):\n    state: Mode | None = None\n", id="state-name"),
        pytest.param("class A(BaseModel):\n    status: 'Phase | None' = None\n", id="quoted"),
        pytest.param("class A(BaseModel):\n    status: Annotated[Phase | None, Field()] = None\n", id="annotated"),
        pytest.param("class A(BaseModel):\n    status: Phase | None = Field(default=None)\n", id="field-default"),
        pytest.param("class A(BaseModel):\n    status: Sub | None = None\n", id="enum-subclass"),
        pytest.param("class A(BaseModel):\n    status: RunStatus | None = None\n", id="imported-status-type"),
        pytest.param("class A(BaseModel):\n    status: Optional[app.kinds.RunStatus] = None\n", id="attribute-type"),
        pytest.param("@dataclass\nclass A:\n    status: Phase | None = None\n", id="dataclass"),
        pytest.param(
            "from pydantic.dataclasses import dataclass as validated_dataclass\n"
            "@validated_dataclass(frozen=True, slots=True)\n"
            "class A:\n    status: Phase | None = None\n",
            id="pydantic-dataclass-call-alias",
        ),
        pytest.param(
            "import pydantic.dataclasses\n@pydantic.dataclasses.dataclass\nclass A:\n    status: Phase | None = None\n",
            id="pydantic-dataclass-bare",
        ),
        pytest.param("class A(BaseSettings):\n    status: Phase | None = None\n", id="settings"),
        pytest.param("class A(NamedTuple):\n    status: Phase | None\n", id="named-tuple"),
    ],
)
def test_reports(body: str) -> None:
    found = NoOptionalStatusEnumField().check(_PATH, _HEAD + body)
    assert len(found) == 1
    assert found[0].severity is Severity.ERROR
    assert not found[0].fixes


def test_near_misses(subtests: pytest.Subtests) -> None:
    for case, body in [
        ("required", "class A(BaseModel):\n    status: Phase\n"),
        ("member-default", "class A(BaseModel):\n    status: Phase = Phase.A\n"),
        ("plain-string", "class A(BaseModel):\n    status: str | None = None\n"),
        ("unknown-type", "class A(BaseModel):\n    status: Other | None = None\n"),
        ("other-name", "class A(BaseModel):\n    kind: Phase | None = None\n"),
        ("prefixed-name", "class A(BaseModel):\n    call_status: Phase | None = None\n"),
        ("evidence-model", "class RetryEvidence(BaseModel):\n    status: Phase | None = None\n"),
        ("plural-name", "class A(BaseModel):\n    statuses: Phase | None = None\n"),
        ("private", "class A(BaseModel):\n    _status: Phase | None = None\n"),
        ("plain-class", "class A:\n    status: Phase | None = None\n"),
        ("required-named-tuple", "class A(NamedTuple):\n    status: Phase\n"),
        (
            "pydantic-dataclass-default",
            (
                "from pydantic.dataclasses import dataclass as validated_dataclass\n"
                "@validated_dataclass(frozen=True)\nclass A:\n    status: Phase = Phase.A\n"
            ),
        ),
        (
            "pydantic-dataclass-partial",
            (
                "from pydantic.dataclasses import dataclass as validated_dataclass\n"
                "@validated_dataclass(frozen=True)\nclass CallPlanUpdate:\n    status: Phase | None = None\n"
            ),
        ),
        ("partial-named-tuple", "class CallQuery(NamedTuple):\n    status: Phase | None\n"),
        ("local-non-enum", "class RunStatus:\n    pass\nclass A(BaseModel):\n    status: RunStatus | None = None\n"),
        ("update-model", "class UpdateA(BaseModel):\n    status: Phase | None = None\n"),
        ("filter-model", "class CallFilter(BaseModel):\n    status: Phase | None = None\n"),
        ("suppressed", "class A(BaseModel):\n    status: Phase | None = None  # sarj-noqa: SARJ682 -- wire contract\n"),
    ]:
        with subtests.test(case):
            assert not _lines(_HEAD + body)


def test_deep_union_does_not_recurse() -> None:
    members = " | ".join(["int"] * 3000)
    assert not _lines(_HEAD + f"class A(BaseModel):\n    status: Phase | {members} | None = None\n")


def test_tests_are_excluded() -> None:
    assert not _lines(_HEAD + "class A(BaseModel):\n    status: Phase | None = None\n", Path("tests/test_models.py"))


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "from app.kinds import AgentState\nclass A(BaseModel):\n    state: AgentState | None = None\n",
            id="imported-state",
        ),
        pytest.param(
            "FlowState = dict[str, int]\nclass A(BaseModel):\n    state: FlowState | None = None\n", id="dict-alias"
        ),
        pytest.param(
            "FlowStatus = Literal['a']\nclass A(BaseModel):\n    status: FlowStatus | None = None\n", id="literal-alias"
        ),
        pytest.param("class PlayList(BaseModel):\n    status: Phase | None = None\n", id="list-word-is-partial"),
    ],
)
def test_non_enum_names_and_list_models(body: str) -> None:
    assert _lines("from typing import Literal\n" + _HEAD + body) == []


@pytest.mark.parametrize("name", ["Playlist", "Listener", "Checklist"])
def test_names_containing_list_letters_are_inspected(name: str) -> None:
    assert _lines(_HEAD + f"class {name}(BaseModel):\n    status: Phase | None = None\n")


def test_reports_aliased_imported_status_enum() -> None:
    source = (
        "from pydantic import BaseModel\n"
        "from app.kinds import RunStatus as _Current\n"
        "class Job(BaseModel):\n"
        "    status: _Current | None = None\n"
    )
    assert _lines(source) == [4]


def test_reports_enum_subclass_declared_before_base() -> None:
    source = (
        "from __future__ import annotations\n"
        "from enum import StrEnum\n"
        "from pydantic import BaseModel\n"
        "class Sub(Phase):\n"
        "    pass\n"
        "class Phase(StrEnum):\n"
        "    A = 'a'\n"
        "class Job(BaseModel):\n"
        "    status: Sub | None = None\n"
    )
    assert _lines(source) == [9]


def _project_lines(root: Path, files: dict[str, str], focus: str) -> list[int]:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return [item.line for item in analyze([NoOptionalStatusEnumField.id], [root / focus])]


@pytest.mark.parametrize(
    ("wire", "consumer"),
    [
        pytest.param(
            "from pydantic import BaseModel\nclass DeploymentStatus(BaseModel):\n    ready: int = 0\n",
            "from pydantic import BaseModel\nfrom .wire import DeploymentStatus\n"
            "class Snapshot(BaseModel):\n    status: DeploymentStatus | None = None\n",
            id="imported-basemodel-ending-in-status",
        ),
        pytest.param(
            "from dataclasses import dataclass\n@dataclass\nclass ClusterStatus:\n    ready: int = 0\n",
            "from pydantic import BaseModel\nfrom .wire import ClusterStatus\n"
            "class Snapshot(BaseModel):\n    status: ClusterStatus | None = None\n",
            id="imported-dataclass-ending-in-status",
        ),
        pytest.param(
            "class ReleaseStatus:\n    ready: int = 0\n",
            "from pydantic import BaseModel\nimport app.wire\n"
            "class Snapshot(BaseModel):\n    status: app.wire.ReleaseStatus | None = None\n",
            id="module-qualified-non-enum-status",
        ),
        pytest.param(
            "from pydantic import BaseModel\nclass DeploymentStatus(BaseModel):\n    ready: int = 0\n",
            "from pydantic import BaseModel\nfrom .wire import DeploymentStatus\n"
            "type MaybeDeploymentStatus = DeploymentStatus | None\n"
            "class Snapshot(BaseModel):\n    status: MaybeDeploymentStatus = None\n",
            id="alias-to-imported-non-enum-status",
        ),
        pytest.param(
            "from typing import NewType\nDeliveryStatus = NewType('DeliveryStatus', str)\n",
            "from pydantic import BaseModel\nfrom .wire import DeliveryStatus\n"
            "class ParcelReceipt(BaseModel):\n    status: DeliveryStatus | None = None\n",
            id="imported-newtype-ending-in-status",
        ),
        pytest.param(
            "from typing import NewType\nDeliveryStatus = NewType('DeliveryStatus', str)\n",
            "from pydantic import BaseModel\nimport app.wire\n"
            "class ParcelReceipt(BaseModel):\n    status: app.wire.DeliveryStatus | None = None\n",
            id="module-qualified-newtype-ending-in-status",
        ),
        pytest.param(
            "from pydantic import BaseModel\nclass DeploymentStatus(BaseModel):\n    ready: int = 0\n",
            "from pydantic import BaseModel\nfrom . import wire\n"
            "class Snapshot(BaseModel):\n    status: wire.DeploymentStatus | None = None\n",
            id="from-dot-import-module-non-enum-status",
        ),
        pytest.param(
            "from pydantic import BaseModel\nclass DeploymentStatus(BaseModel):\n    ready: int = 0\n",
            "from pydantic import BaseModel\nfrom app import wire\n"
            "class Snapshot(BaseModel):\n    status: wire.DeploymentStatus | None = None\n",
            id="from-pkg-import-module-non-enum-status",
        ),
        pytest.param(
            "class Outer:\n    class DeploymentStatus:\n        pass\n",
            "from pydantic import BaseModel\nfrom .wire import Outer\n"
            "class Snapshot(BaseModel):\n    status: Outer.DeploymentStatus | None = None\n",
            id="cross-module-nested-non-enum-status",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING, TypedDict\n"
            "if TYPE_CHECKING:\n    class RuntimeStatus(TypedDict):\n        ok: bool\n",
            "from pydantic import BaseModel\nfrom .wire import RuntimeStatus\n"
            "class Snapshot(BaseModel):\n    status: RuntimeStatus | None = None\n",
            id="imported-conditional-typeddict-ending-in-status",
        ),
    ],
)
def test_skips_imported_project_non_enum_status_classes(tmp_path: Path, wire: str, consumer: str) -> None:
    files = {"app/__init__.py": "", "app/wire.py": wire, "app/snapshot.py": consumer}
    assert _project_lines(tmp_path, files, "app/snapshot.py") == []


def test_skips_reexported_project_newtype_and_cycle_but_flags_reexported_external_status(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    with subtests.test("reexported-newtype"):
        files = {
            "app/__init__.py": "",
            "app/pkg/__init__.py": "from .wire import DeliveryStatus\n",
            "app/pkg/wire.py": "from typing import NewType\nDeliveryStatus = NewType('DeliveryStatus', str)\n",
            "app/snapshot.py": (
                "from pydantic import BaseModel\nfrom app.pkg import DeliveryStatus\n"
                "class ParcelReceipt(BaseModel):\n    status: DeliveryStatus | None = None\n"
            ),
        }
        assert _project_lines(tmp_path / "newtype", files, "app/snapshot.py") == []

    with subtests.test("reexport-cycle-in-project"):
        files = {
            "app/__init__.py": "",
            "app/a.py": "from .b import LoopStatus\n",
            "app/b.py": "from .a import LoopStatus\n",
            "app/snapshot.py": (
                "from pydantic import BaseModel\nfrom .a import LoopStatus\n"
                "class Snapshot(BaseModel):\n    status: LoopStatus | None = None\n"
            ),
        }
        assert _project_lines(tmp_path / "cycle", files, "app/snapshot.py") == []

    with subtests.test("reexported-external-status"):
        files = {
            "app/__init__.py": "",
            "app/pkg/__init__.py": "from third_party_lib import ExternalStatus\n",
            "app/snapshot.py": (
                "from pydantic import BaseModel\nfrom app.pkg import ExternalStatus\n"
                "class Snapshot(BaseModel):\n    status: ExternalStatus | None = None\n"
            ),
        }
        assert _project_lines(tmp_path / "external", files, "app/snapshot.py") == [4]


def test_skips_reexported_non_enum_status_model(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/pkg/__init__.py": "from .wire import DeploymentStatus\n",
        "app/pkg/wire.py": "from pydantic import BaseModel\nclass DeploymentStatus(BaseModel):\n    ready: int = 0\n",
        "app/snapshot.py": (
            "from pydantic import BaseModel\nfrom app.pkg import DeploymentStatus\n"
            "class Snapshot(BaseModel):\n    status: DeploymentStatus | None = None\n"
        ),
    }
    assert _project_lines(tmp_path, files, "app/snapshot.py") == []


@pytest.mark.parametrize(
    ("states", "consumer", "expected"),
    [
        pytest.param(
            "from enum import StrEnum\nclass AlertState(StrEnum):\n    FIRING = 'firing'\n    RESOLVED = 'resolved'\n",
            "from pydantic import BaseModel\nfrom .states import AlertState\n"
            "class AlertRecord(BaseModel):\n    state: AlertState | None = None\n",
            [4],
            id="imported-strenum-state",
        ),
        pytest.param(
            "from enum import IntEnum, unique\n@unique\nclass CallPhase(IntEnum):\n    INIT = 1\n    LIVE = 2\n",
            "from pydantic import BaseModel\nfrom .states import CallPhase\n"
            "class CallRecord(BaseModel):\n    status: CallPhase | None = None\n",
            [4],
            id="imported-unique-intenum",
        ),
        pytest.param(
            "from enum import StrEnum\nclass BasePhase(StrEnum):\n    A = 'a'\nclass SubPhase(BasePhase):\n    pass\n",
            "from pydantic import BaseModel\nimport app.states\n"
            "class Record(BaseModel):\n    state: app.states.SubPhase | None = None\n",
            [4],
            id="module-qualified-imported-enum-subclass",
        ),
        pytest.param(
            "from enum import StrEnum\nclass AlertState(StrEnum):\n    FIRING = 'firing'\n",
            "from pydantic import BaseModel\nfrom . import states\n"
            "class AlertRecord(BaseModel):\n    state: states.AlertState | None = None\n",
            [4],
            id="from-dot-import-module-enum-state",
        ),
        pytest.param(
            "from enum import StrEnum\nclass AlertState(StrEnum):\n    FIRING = 'firing'\n",
            "from pydantic import BaseModel\nfrom app import states\n"
            "class AlertRecord(BaseModel):\n    state: states.AlertState | None = None\n",
            [4],
            id="from-pkg-import-module-enum-state",
        ),
        pytest.param(
            "from enum import StrEnum\nclass AlertState(StrEnum):\n    FIRING = 'firing'\n",
            "from pydantic import BaseModel\nfrom .states import AlertState\n"
            "class AlertRecord(BaseModel):\n    state: AlertState\n",
            [],
            id="required-imported-enum-state",
        ),
    ],
)
def test_reports_imported_project_enums_regardless_of_name(
    tmp_path: Path, states: str, consumer: str, expected: list[int]
) -> None:
    files = {"app/__init__.py": "", "app/states.py": states, "app/record.py": consumer}
    assert _project_lines(tmp_path, files, "app/record.py") == expected


def test_reports_reexported_imported_enum(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/pkg/__init__.py": "from .states import AlertState\n",
        "app/pkg/states.py": "from enum import StrEnum\nclass AlertState(StrEnum):\n    FIRING = 'firing'\n",
        "app/record.py": (
            "from pydantic import BaseModel\nfrom app.pkg import AlertState\n"
            "class AlertRecord(BaseModel):\n    state: AlertState | None = None\n"
        ),
    }
    assert _project_lines(tmp_path, files, "app/record.py") == [4]


@pytest.mark.parametrize(
    ("consumer", "expected"),
    [
        pytest.param(
            "from enum import StrEnum\nfrom .base import DomainRecord\n"
            "class SyncJobStatus(StrEnum):\n    QUEUED = 'queued'\n"
            "class SyncJob(DomainRecord):\n    status: SyncJobStatus | None = None\n",
            [6],
            id="imported-basemodel-subclass-optional-status",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom .base import MidRecord\n"
            "class SyncJobStatus(StrEnum):\n    QUEUED = 'queued'\n"
            "class SyncJob(MidRecord):\n    status: SyncJobStatus | None = None\n",
            [6],
            id="multi-hop-imported-basemodel-subclass",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom .base import DomainSettings\n"
            "class SyncJobStatus(StrEnum):\n    QUEUED = 'queued'\n"
            "class AppSettings(DomainSettings):\n    status: SyncJobStatus | None = None\n",
            [6],
            id="imported-basesettings-subclass",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom .base import DomainRecord\n"
            "class SyncJobStatus(StrEnum):\n    QUEUED = 'queued'\n"
            "class SyncJob(DomainRecord):\n    status: SyncJobStatus = SyncJobStatus.QUEUED\n",
            [],
            id="imported-basemodel-subclass-required-status",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom . import base\n"
            "class SyncJobStatus(StrEnum):\n    QUEUED = 'queued'\n"
            "class SyncJob(base.DomainRecord):\n    status: SyncJobStatus | None = None\n",
            [6],
            id="from-dot-import-module-basemodel-subclass",
        ),
        pytest.param(
            "from enum import StrEnum\nfrom .base import DomainRecord\n"
            "class SyncJobStatus(StrEnum):\n    QUEUED = 'queued'\n"
            "class SyncJobUpdate(DomainRecord):\n    status: SyncJobStatus | None = None\n",
            [],
            id="imported-basemodel-subclass-partial-update-skipped",
        ),
    ],
)
def test_reports_cross_module_pydantic_subclasses(tmp_path: Path, consumer: str, expected: list[int]) -> None:
    files = {
        "app/__init__.py": "",
        "app/base.py": (
            "from pydantic import BaseModel\n"
            "from pydantic_settings import BaseSettings\n"
            "class DomainRecord(BaseModel):\n    pass\n"
            "class MidRecord(DomainRecord):\n    pass\n"
            "class DomainSettings(BaseSettings):\n    pass\n"
        ),
        "app/jobs.py": consumer,
    }
    assert _project_lines(tmp_path, files, "app/jobs.py") == expected


def test_type_alias_resolution(subtests: pytest.Subtests) -> None:
    cases = [
        (
            "pep695-optional-alias",
            "type MaybePhase = Phase | None\nclass A(BaseModel):\n    status: MaybePhase = None\n",
            1,
        ),
        (
            "typing-typealias-optional",
            "from typing import TypeAlias\nMaybePhase: TypeAlias = Phase | None\nclass A(BaseModel):\n    status: MaybePhase = None\n",
            1,
        ),
        ("simple-union-alias", "MaybePhase = Phase | None\nclass A(BaseModel):\n    status: MaybePhase = None\n", 1),
        ("optional-subscript-alias", "MaybePhase = Optional[Phase]\nclass A(BaseModel):\n    status: MaybePhase\n", 1),
        (
            "pep695-enum-alias-made-optional",
            "type CurrentPhase = Phase\nclass A(BaseModel):\n    status: CurrentPhase | None = None\n",
            1,
        ),
        (
            "simple-enum-name-alias-made-optional",
            "CurrentPhase = Phase\nclass A(BaseModel):\n    status: CurrentPhase | None = None\n",
            1,
        ),
        (
            "chained-type-aliases",
            "type Inner = Phase | None\ntype Outer = Inner\nclass A(BaseModel):\n    status: Outer = None\n",
            1,
        ),
        (
            "non-optional-pep695-alias",
            "type CurrentPhase = Phase\nclass A(BaseModel):\n    status: CurrentPhase = Phase.A\n",
            0,
        ),
        (
            "cyclic-alias-does-not-recurse",
            "type Loop = Loop | None\nclass A(BaseModel):\n    status: Loop = None\n",
            0,
        ),
    ]
    for case, body, expected in cases:
        with subtests.test(case):
            assert len(_lines(_HEAD + body)) == expected


def test_reports_imported_project_type_alias(tmp_path: Path) -> None:
    files = {
        "app/__init__.py": "",
        "app/aliases.py": (
            "from enum import StrEnum\n"
            "class InvoiceStatus(StrEnum):\n    DRAFT = 'draft'\n"
            "type MaybeInvoiceStatus = InvoiceStatus | None\n"
        ),
        "app/invoices.py": (
            "from pydantic import BaseModel\n"
            "from .aliases import MaybeInvoiceStatus\n"
            "class InvoiceRecord(BaseModel):\n    status: MaybeInvoiceStatus = None\n"
        ),
    }
    assert _project_lines(tmp_path, files, "app/invoices.py") == [4]


def test_skips_same_file_nested_non_enum_status_and_local_shadowing_function_class() -> None:
    nested_status = (
        "from pydantic import BaseModel\n"
        "class Outer:\n"
        "    class RunStatus:\n"
        "        pass\n"
        "class Snapshot(BaseModel):\n"
        "    status: Outer.RunStatus | None = None\n"
    )
    assert _lines(nested_status) == []

    nested_plain_subclass = (
        "from enum import StrEnum\n"
        "from pydantic import BaseModel\n"
        "class Phase(StrEnum):\n"
        "    A = 'a'\n"
        "class Base(BaseModel):\n"
        "    pass\n"
        "def make_helper() -> None:\n"
        "    class Base:\n"
        "        pass\n"
        "    class Helper(Base):\n"
        "        status: Phase | None = None\n"
    )
    assert _lines(nested_plain_subclass) == []


def test_local_shadowing_of_imported_project_enum_and_external_nested_status(
    tmp_path: Path, subtests: pytest.Subtests
) -> None:
    with subtests.test("local-non-enum-class-shadows-imported-enum"):
        files = {
            "app/__init__.py": "",
            "app/states.py": "from enum import StrEnum\nclass RunStatus(StrEnum):\n    OK = 'ok'\n",
            "app/models.py": (
                "from pydantic import BaseModel\n"
                "from .states import RunStatus\n"
                "class RunStatus(BaseModel):\n"
                "    ready: int = 0\n"
                "class Snapshot(BaseModel):\n"
                "    status: RunStatus | None = None\n"
            ),
        }
        assert _project_lines(tmp_path / "shadow_class", files, "app/models.py") == []

    with subtests.test("local-newtype-shadows-imported-enum"):
        files = {
            "app/__init__.py": "",
            "app/states.py": "from enum import StrEnum\nclass RunStatus(StrEnum):\n    OK = 'ok'\n",
            "app/models.py": (
                "from typing import NewType\n"
                "from pydantic import BaseModel\n"
                "from .states import RunStatus\n"
                "RunStatus = NewType('RunStatus', str)\n"
                "class Snapshot(BaseModel):\n"
                "    status: RunStatus | None = None\n"
            ),
        }
        assert _project_lines(tmp_path / "shadow_newtype", files, "app/models.py") == []

    with subtests.test("local-enum-subclass-shadows-imported-non-enum"):
        files = {
            "app/__init__.py": "",
            "app/states.py": "from enum import StrEnum\nclass BaseState(StrEnum):\n    OK = 'ok'\n",
            "app/wire.py": "from pydantic import BaseModel\nclass RunStatus(BaseModel):\n    ready: int = 0\n",
            "app/models.py": (
                "from pydantic import BaseModel\n"
                "from .states import BaseState\n"
                "from .wire import RunStatus\n"
                "class RunStatus(BaseState):\n"
                "    pass\n"
                "class Snapshot(BaseModel):\n"
                "    status: RunStatus | None = None\n"
            ),
        }
        assert _project_lines(tmp_path / "shadow_with_enum", files, "app/models.py") == [7]

    with subtests.test("local-non-enum-class-shadows-imported-alias-in-quoted-annotation"):
        files = {
            "app/__init__.py": "",
            "app/states.py": "from enum import StrEnum\nclass AlertState(StrEnum):\n    FIRING = 'firing'\n",
            "app/aliases.py": "from .states import AlertState\ntype CurrentState = AlertState | None\n",
            "app/models.py": (
                "from pydantic import BaseModel\n"
                "from .aliases import CurrentState\n"
                "class CurrentState(BaseModel):\n"
                "    ready: int = 0\n"
                "class Snapshot(BaseModel):\n"
                "    state: 'CurrentState' = None\n"
            ),
        }
        assert _project_lines(tmp_path / "shadow_quoted_alias", files, "app/models.py") == []

    with subtests.test("reexported-external-outer-status-still-flagged"):
        files = {
            "app/__init__.py": "",
            "app/pkg/__init__.py": "from third_party_lib import ExternalOuter\n",
            "app/snapshot.py": (
                "from pydantic import BaseModel\n"
                "from app.pkg import ExternalOuter\n"
                "class Snapshot(BaseModel):\n"
                "    status: ExternalOuter.RunStatus | None = None\n"
            ),
        }
        assert _project_lines(tmp_path / "ext_outer", files, "app/snapshot.py") == [4]
