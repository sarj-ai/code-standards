from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import check_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_optional_composite import PreferOptionalComposite


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


P = Path("app/models.py")
_VERSION_CHECK = (
    "    def has_version(self):\n        return self.version_id is not None and self.version_number is not None\n"
)
_READ_VERSION = (
    "\ndef has_version(state: State):\n    return state.version_id is not None and state.version_number is not None\n"
)


def _check(source: str, path: Path = P) -> list[Diagnostic]:
    return PreferOptionalComposite().check(path, source)


def _model(fields: str, imports: str = "") -> str:
    return "from pydantic import BaseModel\n" + imports + "class State(BaseModel):\n" + fields + _VERSION_CHECK


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """from pydantic import BaseModel
class SpeechSettings(BaseModel):
    eot_timeout_ms: int | None = None
    eot_threshold: float | None = None
""",
            id="independent-timeout-and-threshold",
        ),
        pytest.param(
            """from pydantic import BaseModel
class CallSettings(BaseModel):
    max_duration_end_call_message: str | None = None
    max_duration_warning_message: str | None = None
""",
            id="independent-message-overrides",
        ),
        pytest.param(
            """from pydantic import BaseModel
class Activity(BaseModel):
    tool_calls: int | None
    tool_errors: int | None

def activity(calls, errors):
    if calls is None:
        return Activity(tool_calls=None, tool_errors=None)
    return Activity(tool_calls=len(calls), tool_errors=len(errors))
""",
            id="independent-counts-in-one-constructor",
        ),
        pytest.param(
            """from pydantic import BaseModel
class Filters(BaseModel):
    scheduled_from: str | None = None
    scheduled_to: str | None = None

def bounds(filters: Filters):
    if filters.scheduled_from is not None:
        add_lower_bound(filters.scheduled_from)
    if filters.scheduled_to is not None:
        add_upper_bound(filters.scheduled_to)
""",
            id="one-sided-time-filters",
        ),
        pytest.param(
            """from pydantic import BaseModel, model_validator
class Route(BaseModel):
    outbound_setid: int | None
    inbound_group_id: int | None
    inbound_auth_username: str | None

    @model_validator(mode="after")
    def check_route(self):
        if self.outbound_setid is None and self.inbound_group_id is None and self.inbound_auth_username is None:
            raise ValueError("provide any route")
        return self
""",
            id="any-route-satisfies-validator",
        ),
        pytest.param(
            """from pydantic import BaseModel
class Columns(BaseModel):
    outbound_setid: int | None
    outbound_auth_username: str | None

def save(columns: Columns):
    update(outbound_setid=columns.outbound_setid, outbound_auth_username=columns.outbound_auth_username)
""",
            id="forwarded-routing-and-auth-columns",
        ),
        pytest.param(
            """from pydantic import BaseModel
class Columns(BaseModel):
    livekit_inbound_trunk_id: str | None
    livekit_outbound_trunk_id: str | None

def columns(config):
    return Columns(
        livekit_inbound_trunk_id=None,
        livekit_outbound_trunk_id=outbound_column(config.livekit_outbound_trunk_id),
    )
""",
            id="independent-trunk-provisioning",
        ),
        pytest.param(
            """from pydantic import BaseModel
class Row(BaseModel):
    inbound_group_id: int | None
    inbound_auth_username: str | None

    def to_config(self):
        return route(inbound_group_id=self.inbound_group_id, inbound_auth_username=self.inbound_auth_username)
""",
            id="independent-row-columns-forwarded-by-method",
        ),
        pytest.param(
            """from pydantic import BaseModel
class ConnectionState(BaseModel):
    outbound_registration: str | None
    outbound_subscriber_present: bool | None

def state(config):
    return ConnectionState(
        outbound_registration=registration(config.outbound_auth_username),
        outbound_subscriber_present=present(config.outbound_auth_username),
    )
""",
            id="independent-provider-observations",
        ),
        pytest.param(
            """from pydantic import BaseModel, model_validator
class Route(BaseModel):
    expected_outbound_host: str | None = None
    expected_outbound_username: str | None = None

    @model_validator(mode="after")
    def check_host(self):
        if self.expected_outbound_host is not None and self.expected_outbound_host not in HOSTS:
            raise ValueError("unexpected host")
        return self
""",
            id="independent-routing-assertions",
        ),
    ],
)
def test_independent_fields_are_accepted(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            """from dataclasses import dataclass
@dataclass(frozen=True)
class Candidate:
    sip_trunk_id: str | None
    sip_account_id: int | None

def approved(candidate: Candidate, admission):
    return candidate.sip_trunk_id == admission.trunk_pin and candidate.sip_account_id == admission.account_pin
""",
            id="joint-dispatch-pins",
        ),
        pytest.param(
            """from pydantic import BaseModel
class Applied(BaseModel):
    updated_by: str | None
    updated_at: str | None

def import_version(applied: Applied):
    return insert_version(saved_by=applied.updated_by, created_at=legacy_time(applied.updated_at))
""",
            id="legacy-audit-metadata",
        ),
        pytest.param(
            """from pydantic import BaseModel, model_validator
class AudioInput(BaseModel):
    audio_filename: str | None
    audio_scenario_id: str | None

    @model_validator(mode="after")
    def check_source(self):
        if self.audio_filename is not None and self.audio_scenario_id is not None:
            raise ValueError("pick one input")
        return self
""",
            id="mutually-exclusive-input-sources",
        ),
        pytest.param(
            """from pydantic import BaseModel
from psycopg import AsyncCursor

class Summary(BaseModel):
    saved_by: str | None
    saved_by_name: str | None

class VersionRows:
    def __init__(self, cursor: AsyncCursor):
        self._cursor = cursor

    async def read(self):
        await self._cursor.execute(
            '''SELECT version.saved_by::text, actor.email AS saved_by_name
               FROM version LEFT JOIN actor ON actor.id = version.saved_by'''
        )
        return Summary.model_validate(await self._cursor.fetchone())
""",
            id="joined-version-author",
        ),
        pytest.param(
            """from pydantic import BaseModel
from psycopg import AsyncCursor

class State(BaseModel):
    latest_version_id: str | None
    latest_version_number: int | None

async def read(cursor: AsyncCursor):
    await cursor.execute(
        '''SELECT latest.id AS latest_version_id, latest.number AS latest_version_number
           FROM (SELECT 1) anchor LEFT JOIN LATERAL (
               SELECT version.id, version.number FROM version ORDER BY version.number DESC LIMIT 1
           ) latest ON TRUE'''
    )
    return State.model_validate(await cursor.fetchone())
""",
            id="latest-version-from-one-joined-row",
        ),
    ],
)
def test_same_module_evidence_is_rejected(source: str) -> None:
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR


def test_composed_query_binds_version_columns_to_the_model() -> None:
    source = """from psycopg import AsyncCursor
from psycopg.sql import SQL
from pydantic import BaseModel

class Summary(BaseModel):
    edited_from_version_id: str | None
    edited_from_version_number: int | None

COLUMNS = '''SELECT version.edited_from_version_id::text, source.number AS edited_from_version_number'''
JOIN = '''FROM version LEFT JOIN version source ON source.id = version.edited_from_version_id'''
HISTORY = SQL("").join((SQL(COLUMNS), SQL(" "), SQL(JOIN)))

async def history(cursor: AsyncCursor):
    await cursor.execute(HISTORY)
    rows = await cursor.fetchall()
    return tuple(Summary.model_validate(row) for row in rows)
"""
    assert len(_check(source)) == 1
    assert (
        _check(source.replace("Summary.model_validate(row)", "Summary.model_validate(options, context={'row': row})"))
        == []
    )


_CLASS_ROW = """from psycopg.rows import class_row, dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

class Summary(BaseModel):
    saved_by: str | None
    saved_by_email: str | None

class Other(BaseModel):
    id: str

class Store:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self.pool = pool

    async def history(self):
        async with self.pool.connection() as conn, conn.cursor(row_factory=class_row(Summary)) as cursor:
            await cursor.execute(
                '''SELECT version.saved_by::text, author.email AS saved_by_email
                   FROM version LEFT JOIN author ON author.id = version.saved_by'''
            )
            return await cursor.fetchall()
"""


def test_class_row_cursor_reads_the_joined_record() -> None:
    [finding] = _check(_CLASS_ROW)
    assert "`saved_by`, `saved_by_email`" in finding.message
    assigned = _CLASS_ROW.replace(
        "        async with self.pool.connection() as conn, conn.cursor(row_factory=class_row(Summary)) as cursor:",
        "        cursor = self.pool.cursor(row_factory=class_row(Summary))\n        if cursor:",
    )
    assert len(_check(assigned)) == 1


@pytest.mark.parametrize(
    ("written", "replacement"),
    [
        pytest.param("class_row(Summary)", "class_row(Other)", id="another-model"),
        pytest.param("from psycopg.rows import class_row", "from app.rows import class_row", id="another-class-row"),
        pytest.param(
            "conn.cursor(row_factory=class_row(Summary)) as cursor",
            "conn.cursor(row_factory=class_row(Summary)) as summaries, conn.cursor(row_factory=dict_row) as cursor",
            id="query-on-another-cursor",
        ),
        pytest.param("author.email AS", "version.email AS", id="unjoined-column"),
    ],
)
def test_class_row_without_evidence_for_the_model_is_accepted(written: str, replacement: str) -> None:
    assert _check(_CLASS_ROW.replace(written, replacement)) == []


def test_joined_actor_and_timestamp_written_together() -> None:
    source = """from psycopg import AsyncCursor
from pydantic import BaseModel

class State(BaseModel):
    in_use_by: str | None
    in_use_by_email: str | None
    in_use_since: str | None

async def read(cursor: AsyncCursor):
    await cursor.execute(
        '''SELECT s.in_use_by, actor.email AS in_use_by_email, s.in_use_since
           FROM scenario s LEFT JOIN actor ON actor.id = s.in_use_by'''
    )
    return State.model_validate(await cursor.fetchone())

async def apply(cursor: AsyncCursor, actor_id):
    await cursor.execute(
        'UPDATE scenario SET in_use_by = %s, in_use_since = NOW()',
        (actor_id,),
    )
"""
    [finding] = _check(source)
    assert "`in_use_since`" in finding.message
    [actor_only] = _check(source.replace(", in_use_since = NOW()", ""))
    assert "`in_use_since`" not in actor_only.message


@pytest.mark.parametrize(
    ("annotation", "imports"),
    [
        ("str | None", ""),
        ("None | str", ""),
        ("Optional[str]", "from typing import Optional\n"),
        ("typing.Optional[str]", "import typing\n"),
        ("Union[str, None]", "from typing import Union\n"),
        ("Annotated[str | None, 'wire']", "from typing import Annotated\n"),
        ("Annotated[Optional[str], 'wire']", "from typing import Annotated, Optional\n"),
        ("'str | None'", ""),
        ("Alias", "type Alias = str | None\n"),
        ("Alias", "from typing import TypeAlias, Optional\nAlias: TypeAlias = Optional[str]\n"),
    ],
)
def test_explicit_outer_nullability(annotation: str, imports: str) -> None:
    fields = f"    version_id: {annotation} = None\n    version_number: {annotation} = None\n"
    findings = _check(_model(fields, imports))
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert "version_" in findings[0].message


def test_exact_supplied_pair_survives_unrelated_field_factories_and_methods() -> None:
    source = """import pydantic
from typing import Annotated
Text = Annotated[str, pydantic.BeforeValidator(normalize)]
class CallDetail(pydantic.BaseModel):
    scenario_id: ScenarioId
    scenario_version_id: ScenarioVersionId | None = None
    scenario_version_number: pydantic.PositiveInt | None = None
    scenario_data: dict[str, object] | None = None
    flags: list[Flag] = pydantic.Field(default_factory=list[Flag])
    @pydantic.field_validator('flags')
    @classmethod
    def validate_flags(cls, values):
        return values
    def has_version(self):
        return self.scenario_version_id is not None and self.scenario_version_number is not None
"""
    findings = _check(source)
    assert len(findings) == 1
    assert findings[0].line == 6
    assert "scenario_version_" in findings[0].message
    assert "scenario_data" not in findings[0].message
    assert "valid partial states" in findings[0].message


@pytest.mark.parametrize(
    ("header", "read"),
    [
        ("from dataclasses import dataclass\n@dataclass(frozen=True)\nclass State:\n", _READ_VERSION),
        (
            "from typing import TypedDict\nclass State(TypedDict):\n",
            (
                "\ndef has_version(state: State):\n"
                "    return state['version_id'] is not None and state['version_number'] is not None\n"
            ),
        ),
        (
            "from typing_extensions import TypedDict\nclass State(TypedDict, total=False):\n",
            (
                "\ndef has_version(state: State):\n"
                "    return 'version_id' in state and 'version_number' in state and (\n"
                "        state['version_id'] is not None and state['version_number'] is not None\n"
                "    )\n"
            ),
        ),
    ],
)
def test_plain_record_families(header: str, read: str) -> None:
    assert len(_check(header + "    version_id: str | None\n    version_number: int | None\n" + read)) == 1


@pytest.mark.parametrize(
    "fields",
    [
        "    version_id: str\n    version_number: int | None\n",
        "    version_id: list[str | None]\n    version_number: int | None\n",
        "    version_id: str | None\n    version_number: list[int | None]\n",
        "    user_id: str | None\n    version_number: int | None\n",
        "    id: str | None\n    number: int | None\n",
        "    version_id: None\n    version_number: int | None\n",
        "    version_id: Alias\n    version_number: Alias\n",
    ],
)
def test_required_unrelated_and_unknown_annotations(fields: str) -> None:
    assert _check(_model(fields)) == []


@pytest.mark.parametrize(
    "source",
    [
        _model("    version_id: str | None\n    version_id: int\n    version_number: int | None\n"),
        _model(
            "    version_id: ClassVar[str | None]\n    version_number: int | None\n", "from typing import ClassVar\n"
        ),
        "from dataclasses import dataclass, InitVar\n@dataclass\nclass State:\n    version_id: InitVar[str | None]\n    version_number: int | None\n",
        _model("    version_id: Alias\n    version_number: Alias\n", "type Alias = Alias\n"),
        _model("    version_id: Alias\n    version_number: Alias\n", "type Alias = str | None\nAlias = int\n"),
        "class BaseModel: pass\nclass State(BaseModel):\n    version_id: str | None\n    version_number: int | None\n",
        "from pydantic import BaseModel\nclass Parent(BaseModel): pass\nclass State(Parent):\n    version_id: str | None\n    version_number: int | None\n",
        "from pydantic import BaseModel\n@unknown\nclass State(BaseModel):\n    version_id: str | None\n    version_number: int | None\n",
        "from pydantic import BaseModel\nclass State[T](BaseModel):\n    version_id: str | None\n    version_number: int | None\n",
        "from pydantic import BaseModel\nclass State(BaseModel):\n    version_id: str | None\n    version_number: int | None\nState = elsewhere\n",
        "import pydantic\npydantic.BaseModel = Other\nclass State(pydantic.BaseModel):\n    version_id: str | None\n    version_number: int | None\n",
    ],
    ids=[
        "duplicate-field",
        "class-metadata",
        "init-only-metadata",
        "recursive-alias",
        "rebound-alias",
        "shadowed-model-base",
        "inherited-model",
        "unknown-decorator",
        "generic-model",
        "rebound-model",
        "mutated-model-base",
    ],
)
def test_metadata_shadowing_rebinding_and_unknown_models(source: str) -> None:
    assert _check(source) == []


def test_one_maximal_group_not_overlapping_nested_prefixes() -> None:
    source = """from pydantic import BaseModel
class State(BaseModel):
    in_use_by: str | None
    in_use_by_name: str | None
    in_use_since: str | None

def read(usage):
    return State(
        in_use_by=usage["id"] if usage else None,
        in_use_by_name=usage.get("name") if usage else None,
        in_use_since=usage["since"] if usage else None,
    )
"""
    findings = _check(source)
    assert len(findings) == 1
    assert "nullable in_use_ fields" in findings[0].message


def test_independent_groups_emit_distinct_anchors() -> None:
    source = (
        _model(
            "    version_id: str | None\n    version_number: int | None\n    actor_id: str | None\n    actor_name: str | None\n"
        )
        + "    def has_actor(self):\n        return self.actor_id is not None and self.actor_name is not None\n"
    )
    findings = _check(source)
    assert [(finding.line, finding.col) for finding in findings] == [(3, 5), (5, 5)]


@pytest.mark.parametrize(
    "path",
    [Path("tests/models.py"), Path("vendor/models.py"), Path("generated/models.py")],
    ids=["test", "vendor", "generated"],
)
def test_external_ownership(path: Path) -> None:
    assert _check(_model("    version_id: str | None\n    version_number: int | None\n"), path) == []


def test_exact_code_suppression_and_malformed_source() -> None:
    source = _model(
        "    version_id: str | None  # sarj-noqa: SARJ541 -- preserve existing wire schema\n    version_number: int | None\n"
    )
    assert _check(source) == []
    assert check_source([PreferOptionalComposite()], P, source) == []
    assert _check("class State(BaseModel):\n    version_id: (") == []


@pytest.mark.parametrize(
    ("annotation", "imports"),
    [
        ("ClassVar[str]", "from typing import ClassVar\n"),
        ("'ClassVar[str | None]'", "from typing import ClassVar\n"),
        ("Annotated[ClassVar[str], 'meta']", "from typing import Annotated, ClassVar\n"),
        ("Metadata", "from typing import ClassVar, TypeAlias\nMetadata: TypeAlias = ClassVar[str]\n"),
    ],
    ids=["required-classvar", "quoted-classvar", "annotated-classvar", "aliased-classvar"],
)
def test_class_metadata_sibling_does_not_block_instance_group(annotation: str, imports: str) -> None:
    source = _model(
        f"    version_id: str | None\n    version_number: int | None\n    version_label: {annotation} = 'meta'\n",
        imports,
    )
    findings = _check(source)
    assert len(findings) == 1
    assert "version_label" not in findings[0].message


def test_init_only_sibling_does_not_block_dataclass_instance_group() -> None:
    source = (
        "from dataclasses import dataclass, InitVar\n@dataclass()\nclass State:\n"
        "    version_id: str | None\n    version_number: int | None\n    version_label: InitVar[str]\n" + _READ_VERSION
    )
    assert len(_check(source)) == 1
    assert _check(source.replace("InitVar[str]", "str")) == []


@pytest.mark.parametrize(
    "imports",
    [
        "import typing as t\nt.Optional = list\nfrom typing import Optional\n",
        "from typing import Optional\nimport typing as t\nt.Optional = list\n",
        "import typing_extensions as t\nt.Optional = list\nfrom typing_extensions import Optional\n",
    ],
    ids=["mutation-before-alias", "mutation-after-alias", "extensions-owner-mutation"],
)
def test_mutated_nullable_wrapper_owner_abstains(imports: str) -> None:
    fields = "    version_id: Optional[str]\n    version_number: Optional[int]\n"
    assert _check(_model(fields, imports)) == []
    stable = "\n".join(line for line in imports.split("\n") if ".Optional =" not in line)
    assert len(_check(_model(fields, stable))) == 1


def test_quoted_nullable_wrapper_namespace_mutation_abstains() -> None:
    source = _model(
        "    version_id: 't.Optional[str]'\n    version_number: 't.Optional[int]'\n",
        "import typing as t\n",
    )
    assert len(_check(source)) == 1
    assert _check(source.replace("class State", "t.Optional = list\nclass State")) == []


def test_class_value_shadowing_nullable_wrapper_abstains() -> None:
    source = _model(
        "    model_config = {'ignored_types': (type,)}\n    Optional = list\n"
        "    version_id: Optional[str]\n    version_number: Optional[int]\n",
        "from typing import Optional\n",
    )
    assert _check(source) == []
    assert len(_check(source.replace("    Optional = list\n", "    unrelated = list\n"))) == 1


def test_shadowed_or_mutated_metadata_sibling_still_blocks_group() -> None:
    fields = "    version_id: str | None\n    version_number: int | None\n    version_label: ClassVar[str]\n"
    shadowed = _model(
        "    model_config = {'ignored_types': (type,)}\n    ClassVar = list\n" + fields,
        "from typing import ClassVar\n",
    )
    mutated = _model(fields, "import typing as t\nfrom typing import ClassVar\nt.ClassVar = list\n")
    assert _check(shadowed) == []
    assert _check(mutated) == []
    assert _check(_model(fields.replace("ClassVar[str]", "str"))) == []


def test_mutated_record_owner_abstains_without_confusing_instance_writes() -> None:
    source = _model("    version_id: str | None\n    version_number: int | None\n")
    assert _check(source + "State.model_fields = {}\n") == []
    assert len(_check(source + "def clear(state):\n    state.version_id = None\n")) == 1


@pytest.mark.parametrize(
    "header",
    [
        "from dataclasses import dataclass\n@dataclass\nclass State:\n",
        "from dataclasses import dataclass as record\n@record\nclass State:\n",
        "import dataclasses as dc\n@dc.dataclass\nclass State:\n",
    ],
    ids=["bare", "bare-alias", "bare-namespace"],
)
def test_bare_dataclass_decorators(header: str) -> None:
    source = header + "    version_id: str | None\n    version_number: int | None\n" + _READ_VERSION
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "imports",
    [
        "import pydantic as p\np.BaseModel = object\n",
        "def replace():\n    global BaseModel\n    BaseModel = object\nreplace()\n",
        "Alias = BaseModel\nAlias.model_fields = {}\n",
        "configure(BaseModel)\n",
    ],
    ids=["owner-module-write", "global-rebind", "escaped-alias-write", "opaque-owner-callback"],
)
def test_unproven_runtime_model_owner_abstains(imports: str) -> None:
    fields = "    version_id: str | None\n    version_number: int | None\n"
    assert _check(_model(fields, imports)) == []
    assert len(_check(_model(fields))) == 1


@pytest.mark.parametrize(
    "runtime_import",
    ["    from builtins import object as BaseModel\n", "    from elsewhere import Model as BaseModel\n"],
    ids=["plain-class", "unknown-class"],
)
def test_type_checking_model_import_does_not_prove_runtime_base(runtime_import: str) -> None:
    source = (
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pydantic import BaseModel\nelse:\n"
        + runtime_import
        + "class State(BaseModel):\n    version_id: str | None\n    version_number: int | None\n"
    )
    assert _check(source) == []


@pytest.mark.parametrize("local", ["BaseModel", "pydantic"], ids=["direct-owner", "namespace-owner"])
def test_unrelated_local_owner_name_preserves_model(local: str) -> None:
    header = "from pydantic import BaseModel\nclass State(BaseModel):\n"
    if local == "pydantic":
        header = "import pydantic\nclass State(pydantic.BaseModel):\n"
    source = header + "    version_id: str | None\n    version_number: int | None\n" + _VERSION_CHECK
    assert len(_check(source + f"def helper({local}):\n    return {local}\n")) == 1


def test_captured_independent_import_survives_other_owner_name_rebind() -> None:
    source = (
        "from pydantic import BaseModel\nfrom pydantic import BaseModel as Captured\nBaseModel = object\n"
        "class State(Captured):\n    version_id: str | None\n    version_number: int | None\n" + _VERSION_CHECK
    )
    assert len(_check(source)) == 1


def test_type_checking_nullable_wrapper_does_not_prove_runtime_nullability() -> None:
    source = _model(
        "    version_id: Optional[str]\n    version_number: Optional[int]\n",
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from typing import Optional\n"
        "else:\n    from builtins import list as Optional\n",
    )
    assert _check(source) == []
    stable = _model(
        "    version_id: Optional[str]\n    version_number: Optional[int]\n", "from typing import Optional\n"
    )
    assert len(_check(stable)) == 1


def test_global_rebinding_nullable_wrapper_abstains() -> None:
    source = _model(
        "    version_id: Optional[str]\n    version_number: Optional[int]\n",
        "from typing import Optional\ndef replace():\n    global Optional\n    Optional = list\nreplace()\n",
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    ("annotation", "imports"),
    [
        ("Annotated[ClassVar[str], 'meta']", "from typing import Annotated\n"),
        ("Annotated[InitVar[str], 'meta']", "from typing import Annotated\n"),
        ("Metadata", "type Metadata = ClassVar[str]\n"),
        ("Metadata", "type Metadata = InitVar[str]\n"),
        (
            "Metadata",
            "from typing import Annotated, TypeAlias\nMetadata: TypeAlias = Annotated[ClassVar[str], 'meta']\n",
        ),
    ],
    ids=["annotated-classvar", "annotated-initvar", "classvar-alias", "initvar-alias", "legacy-annotated-alias"],
)
def test_dataclass_runtime_metadata_wrappers_remain_instance_siblings(annotation: str, imports: str) -> None:
    source = (
        "from dataclasses import dataclass, InitVar\nfrom typing import ClassVar\n"
        + imports
        + "@dataclass()\nclass State:\n    version_id: str | None\n    version_number: int | None\n"
        f"    version_label: {annotation} = 'meta'\n" + _READ_VERSION
    )
    assert _check(source) == []


@pytest.mark.parametrize("metadata", ["ClassVar", "InitVar", "KW_ONLY"], ids=["class", "init-only", "keyword-only"])
def test_dataclass_bare_runtime_metadata_does_not_block_group(metadata: str) -> None:
    source = (
        "from dataclasses import dataclass, InitVar, KW_ONLY\nfrom typing import ClassVar\n"
        "@dataclass()\nclass State:\n    version_id: str | None\n    version_number: int | None\n"
        f"    version_label: {metadata}\n" + _READ_VERSION
    )
    assert len(_check(source)) == 1


def test_pydantic_bare_classvar_is_metadata() -> None:
    source = _model(
        "    version_id: str | None\n    version_number: int | None\n    version_label: ClassVar\n",
        "from typing import ClassVar\n",
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("annotation", "imports"),
    [
        ("Metadata", "from typing import ClassVar\ntype Metadata = ClassVar[str]\n"),
        ("InitVar[str]", "from dataclasses import InitVar\n"),
    ],
    ids=["pep695-classvar-alias", "dataclass-initvar"],
)
def test_pydantic_nonmetadata_sibling_still_blocks_group(annotation: str, imports: str) -> None:
    source = _model(
        "    model_config = {'arbitrary_types_allowed': True}\n"
        "    version_id: str | None\n    version_number: int | None\n"
        f"    version_label: {annotation} = 'meta'\n",
        imports,
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "replacement", ["    __annotations__ = {}\n", "    def __annotate__(format):\n        return {}\n"]
)
def test_replaced_annotation_namespace_abstains(replacement: str) -> None:
    assert _check(_model("    version_id: str | None\n    version_number: int | None\n") + replacement) == []


@pytest.mark.parametrize(
    "aliases",
    [
        "type Alias = Annotated[Alias, 'wire']\n",
        "type Alias = Annotated[Other, 'wire']\ntype Other = Annotated[Alias, 'wire']\n",
        "Alias: TypeAlias = Annotated['Alias', 'wire']\n",
    ],
    ids=["recursive-transparent", "mutual-transparent", "legacy-recursive-transparent"],
)
def test_recursive_metadata_aliases_are_bounded(aliases: str) -> None:
    imports = "from typing import Annotated, TypeAlias\n" + aliases
    assert _check(_model("    version_id: Alias\n    version_number: Alias\n", imports)) == []
    assert (
        _check(
            _model("    version_id: str | None\n    version_number: int | None\n    version_label: Alias\n", imports)
        )
        == []
    )


def test_type_only_model_base_abstains() -> None:
    source = (
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pydantic import BaseModel\n"
        "class State(BaseModel):\n    version_id: str | None\n    version_number: int | None\n"
    )
    assert _check(source) == []


def test_class_skipping_method_capture_preserves_runtime_owner_uncertainty() -> None:
    source = _model(
        "    version_id: str | None\n    version_number: int | None\n",
        "class Container:\n    BaseModel = object\n    def expose(self):\n        return BaseModel\n"
        "Alias = Container().expose()\nAlias.model_fields = {}\n",
    )
    assert _check(source) == []


def test_class_skipping_lambda_capture_preserves_runtime_owner_uncertainty() -> None:
    source = _model(
        "    version_id: str | None\n    version_number: int | None\n",
        "class Container:\n    BaseModel = object\n    def expose(self):\n        return lambda: BaseModel\n"
        "Alias = Container().expose()()\nAlias.model_fields = {}\n",
    )
    assert _check(source) == []
