from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_presence_mirror_flag import NoPresenceMirrorFlag
from sarj_python_lint.rules.no_state_dependent_nullable import NoStateDependentNullable
from sarj_python_lint.rules.prefer_discriminated_model_union import PreferDiscriminatedModelUnion
from sarj_python_lint.rules.prefer_outcome_variants import PreferOutcomeVariants


_HEADER = """\
import enum
from dataclasses import dataclass, field
from typing import NamedTuple

from pydantic import BaseModel


class Step(enum.StrEnum):
    ADD = "add"
    KEEP = "keep"
    REFUSE = "refuse"


class Other(enum.StrEnum):
    ONE = "one"

"""


_BOOL_FIELDS = "    enabled: bool\n    seconds: int | None = None\n    retries: int | None = None\n"
_BOOL_FACTORY = (
    "def timeout(enabled: bool, retries: int) -> Timeout:\n"
    "    if enabled:\n"
    "        return Timeout(enabled=True, seconds=0, retries=retries)\n"
    "    return Timeout(enabled=False)\n"
)


def _check(body: str, path: str = "app/routing.py", severity: Severity = Severity.ERROR) -> list[str]:
    diagnostics = NoStateDependentNullable().check(Path(path), _HEADER + body)
    assert all(item.severity is severity for item in diagnostics)
    return [item.message for item in diagnostics]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Plan:\n"
            "    route: str\n"
            "    step: Step\n"
            "    added: dict[str, str]\n"
            "    blocker: str | None = None\n"
            "def plan(route: str, blocker: str | None) -> Plan:\n"
            "    if blocker is not None:\n"
            "        return _refuse(route, blocker)\n"
            "    if not route:\n"
            "        return Plan(route, Step.KEEP, {})\n"
            "    return Plan(route, Step.ADD, {route: route})\n"
            "def _refuse(route: str, blocker: str) -> Plan:\n"
            "    return Plan(route, Step.REFUSE, {}, blocker)\n",
            id="state-with-nullable-payload",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Clash:\n"
            "    kind: Step\n"
            "    header: str = ''\n"
            "    names: tuple[str, ...] = ()\n"
            "def clash(header: str, names: tuple[str, ...]) -> Clash:\n"
            "    if not header:\n"
            "        return Clash(Step.REFUSE)\n"
            "    return Clash(Step.ADD, header, names)\n",
            id="kind-with-placeholder-defaults",
        ),
        pytest.param(
            "class Window(NamedTuple):\n"
            "    step: Step\n"
            "    opens_at: int | None\n"
            "def window(now: int, zone: str | None) -> Window:\n"
            "    if zone is None:\n"
            "        return Window(Step.REFUSE, None)\n"
            "    return Window(Step.ADD, now)\n",
            id="named-tuple-required-optional",
        ),
        pytest.param(
            "class Joined(BaseModel):\n"
            "    step: Step\n"
            "    member_id: str | None = None\n"
            "def join(member_id: str, known: bool) -> Joined:\n"
            "    if known:\n"
            "        return Joined(step=Step.KEEP)\n"
            "    return Joined(step=Step.ADD, member_id=member_id)\n",
            id="pydantic-keywords",
        ),
        pytest.param(
            "@dataclass(frozen=True)\n"
            "class Ticket:\n"
            "    step: Step\n"
            "    note: str = field(default='')\n"
            "    @classmethod\n"
            "    def refused(cls, note: str) -> 'Ticket':\n"
            "        return cls(Step.REFUSE, note)\n"
            "    @classmethod\n"
            "    def kept(cls) -> 'Ticket':\n"
            "        return cls(Step.KEEP)\n",
            id="cls-constructions",
        ),
    ],
)
def test_reports_a_field_set_only_for_some_tag_members(body: str) -> None:
    messages = _check(body)

    assert len(messages) == 1
    assert "per tag value" in messages[0]


def test_message_names_the_field_and_its_members() -> None:
    body = (
        "@dataclass(frozen=True)\n"
        "class Result:\n"
        "    step: Step\n"
        "    reason: str | None = None\n"
        "def run(ok: bool) -> Result:\n"
        "    return Result(Step.ADD) if ok else Result(Step.REFUSE, 'no')\n"
    )

    assert _check(body) == [
        (
            "The constructions of `Result` in this module set `reason` only for Step.REFUSE (tag `step`), so the "
            "other tag/field combinations stay representable. Split it into one frozen record per tag value with "
            "that state's fields required, joined by a union."
        )
    ]


_REFUSAL = (
    "@dataclass(frozen=True)\n"
    "class Refusal:\n"
    "    step: Step\n"
    "    field: str | None\n"
    "def kept() -> Refusal:\n"
    "    return Refusal(Step.KEEP, None)\n"
)


@pytest.mark.parametrize(
    "factory",
    [
        pytest.param(
            "def refuse(*, name: str | None) -> Refusal:\n"
            "    return Refusal(step=Step.REFUSE, field=name)\n"
            "def examples() -> tuple[Refusal, Refusal]:\n"
            "    return refuse(name=None), refuse(name='size')\n",
            id="keyword-only",
        ),
        pytest.param(
            "from typing import Optional\n"
            "async def refuse(name: Optional[str], /) -> Refusal:\n"
            "    'The field is optional.'\n"
            "    return Refusal(Step.REFUSE, name)\n",
            id="positional-only-with-docstring",
        ),
        pytest.param(
            "from typing import Union as Choice\n"
            "def refuse(name: Choice[None, str]) -> Refusal:\n"
            "    return Refusal(Step.REFUSE, name)\n",
            id="imported-union",
        ),
    ],
)
def test_forwarding_nullable_parameter_does_not_prove_presence(factory: str) -> None:
    assert _check(_REFUSAL + factory) == []


@pytest.mark.parametrize(
    "factory",
    [
        pytest.param(
            "def refuse(name: str | None) -> Refusal:\n"
            "    if name is None:\n"
            "        raise ValueError('field required')\n"
            "    return Refusal(Step.REFUSE, name)\n",
            id="guarded",
        ),
        pytest.param(
            "def refuse(name: str | None) -> Refusal:\n    return Refusal(Step.REFUSE, name or 'size')\n",
            id="fallback",
        ),
        pytest.param(
            "def refuse(name: str | None) -> Refusal:\n"
            "    if name is not None:\n"
            "        return Refusal(Step.REFUSE, name)\n"
            "    return kept()\n",
            id="narrowed-in-branch",
        ),
        pytest.param(
            "def refuse(name: str, other: str | None) -> Refusal:\n    return Refusal(Step.REFUSE, name)\n",
            id="different-parameter",
        ),
        pytest.param(
            "class Optional[T](str): pass\n"
            "def refuse(name: Optional[str]) -> Refusal:\n"
            "    return Refusal(Step.REFUSE, name)\n",
            id="unrelated-generic",
        ),
    ],
)
def test_only_direct_nullable_forwarding_is_excluded(factory: str) -> None:
    assert len(_check(_REFUSAL + factory)) == 1


@pytest.mark.parametrize("annotation", ["None", "Optional[None]"])
def test_none_only_parameter_does_not_hide_a_field_required_in_another_state(annotation: str) -> None:
    body = (
        "from typing import Optional\n"
        "class Result(NamedTuple):\n"
        "    step: Step\n"
        "    field: str | None\n"
        f"def kept(name: {annotation}) -> Result:\n"
        "    return Result(Step.KEEP, name)\n"
        "def refuse() -> Result:\n"
        "    return Result(Step.REFUSE, 'size')\n"
        "def add() -> Result:\n"
        "    return Result(Step.ADD, None)\n"
    )

    assert len(_check(body)) == 1


def test_forwarding_nullable_parameter_preserves_other_required_fields() -> None:
    body = (
        "class Issue(NamedTuple):\n"
        "    step: Step\n"
        "    field: str | None\n"
        "    reason: str | None\n"
        "def refuse(name: str | None, reason: str) -> Issue:\n"
        "    return Issue(Step.REFUSE, name, reason)\n"
        "def kept() -> Issue:\n"
        "    return Issue(Step.KEEP, None, None)\n"
    )

    messages = _check(body)

    assert len(messages) == 1
    assert "`reason` only for Step.REFUSE" in messages[0]
    assert "`field`" not in messages[0]


@pytest.mark.parametrize("text", ["(name := name or 'size')", "required_reason(name)"])
def test_parameter_used_in_another_argument_is_not_forwarded(text: str) -> None:
    body = (
        "class Issue(NamedTuple):\n"
        "    step: Step\n"
        "    text: str\n"
        "    field: str | None\n"
        "def required_reason(name: str | None) -> str:\n"
        "    if name is None:\n"
        "        raise ValueError('field required')\n"
        "    return name + ' is invalid'\n"
        "def refuse(name: str | None) -> Issue:\n"
        f"    return Issue(Step.REFUSE, {text}, name)\n"
        "def kept() -> Issue:\n"
        "    return Issue(Step.KEEP, 'kept', None)\n"
    )

    assert len(_check(body)) == 1


def test_forwarded_field_still_counts_as_a_catalog_key() -> None:
    body = (
        "class Issue(NamedTuple):\n"
        "    step: Step\n"
        "    identifier: str | None\n"
        "    field: str | None\n"
        "def refuse(ID: str | None) -> Issue:\n"
        "    return Issue(Step.REFUSE, ID, 'size')\n"
        "def kept() -> Issue:\n"
        "    return Issue(Step.KEEP, 'forever', None)\n"
    )

    assert _check(body) == []


def test_bool_group_requires_two_fields_even_after_nullable_forwarding() -> None:
    body = (
        "class Timeout(BaseModel):\n" + _BOOL_FIELDS + "def active(count: int | None) -> Timeout:\n"
        "    return Timeout(enabled=True, seconds=20, retries=count)\n"
        "def disabled() -> Timeout:\n"
        "    return Timeout(enabled=False)\n"
    )

    assert _check(body) == []


def test_bool_literal_groups_handle_zero_and_explicit_none() -> None:
    factory = _BOOL_FACTORY.replace("Timeout(enabled=False)", "Timeout(enabled=False, seconds=None, retries=None)")

    messages = _check("class Timeout(BaseModel):\n" + _BOOL_FIELDS + factory, severity=Severity.WARNING)

    assert len(messages) == 1
    assert "`seconds` only for True, `retries` only for True (tag `enabled`)" in messages[0]


@pytest.mark.parametrize(
    ("fields", "off_call"),
    [
        pytest.param(_BOOL_FIELDS, "Timeout(enabled=enabled) if retries else Timeout(enabled=False)", id="dynamic-tag"),
        pytest.param(_BOOL_FIELDS, "Timeout(enabled=0)", id="integer-tag"),
        pytest.param(_BOOL_FIELDS, "Timeout(enabled=True) if retries else Timeout(enabled=False)", id="same-tag-mixed"),
        pytest.param(_BOOL_FIELDS, "Timeout(enabled=False, retries=0)", id="one-dependent-payload"),
        pytest.param(_BOOL_FIELDS, "Timeout(enabled=False, **options)", id="unpacked-keywords"),
        pytest.param(_BOOL_FIELDS, "Timeout(False)", id="positional-arguments"),
        pytest.param(
            _BOOL_FIELDS.replace("retries: int | None = None", "retries: int | None = 0"),
            "Timeout(enabled=False)",
            id="omitted-non-null-default",
        ),
    ],
)
def test_bool_groups_abstain_when_calls_do_not_prove_shared_payload(fields: str, off_call: str) -> None:
    factory = _BOOL_FACTORY.replace("Timeout(enabled=False)", off_call)

    assert _check("class Timeout(BaseModel):\n" + fields + factory) == []


@pytest.mark.parametrize(
    ("config", "code", "severity"),
    [
        ("_FROZEN", "SARJ796", Severity.WARNING),
        ("ConfigDict(frozen=True)", "SARJ510", Severity.ERROR),
    ],
)
def test_bool_groups_report_once_with_other_rules(tmp_path: Path, config: str, code: str, severity: Severity) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    path = tmp_path / "timeouts.py"
    path.write_text(
        "from pydantic import BaseModel, ConfigDict\n"
        "_FROZEN = ConfigDict(frozen=True)\n"
        "class Timeout(BaseModel):\n"
        f"    model_config = {config}\n" + _BOOL_FIELDS + _BOOL_FACTORY,
        encoding="utf-8",
    )

    diagnostics = analyze(
        [
            PreferDiscriminatedModelUnion.id,
            PreferOutcomeVariants.id,
            NoPresenceMirrorFlag.id,
            NoStateDependentNullable.id,
        ],
        [path],
    )

    assert [(item.code, item.severity) for item in diagnostics] == [(code, severity)]


def test_stays_silent(subtests: pytest.Subtests) -> None:
    for case, body in [
        (
            "field-passed-and-omitted-for-one-member",
            (
                "@dataclass(frozen=True)\n"
                "class Sent:\n"
                "    step: Step\n"
                "    code: int | None = None\n"
                "def send(code: int | None) -> Sent:\n"
                "    if code is None:\n"
                "        return Sent(Step.REFUSE)\n"
                "    if code >= 400:\n"
                "        return Sent(Step.REFUSE, code)\n"
                "    return Sent(Step.ADD, code)\n"
            ),
        ),
        (
            "module-level-table",
            (
                "@dataclass(frozen=True)\n"
                "class Mapping:\n"
                "    step: Step\n"
                "    code: str | None = None\n"
                "TABLE = {\n"
                "    'a': Mapping(Step.ADD, 'dup'),\n"
                "    'b': Mapping(Step.REFUSE),\n"
                "}\n"
            ),
        ),
        (
            "tag-not-a-literal-member",
            (
                "@dataclass(frozen=True)\n"
                "class Result:\n"
                "    step: Step\n"
                "    reason: str | None = None\n"
                "def run(ok: bool, step: Step) -> Result:\n"
                "    return Result(step) if ok else Result(Step.REFUSE, 'no')\n"
            ),
        ),
        (
            "members-of-two-enums",
            (
                "@dataclass(frozen=True)\n"
                "class Result:\n"
                "    step: Step | Other\n"
                "    reason: str | None = None\n"
                "def run(ok: bool) -> Result:\n"
                "    return Result(Other.ONE) if ok else Result(Step.REFUSE, 'no')\n"
            ),
        ),
        (
            "one-construction",
            (
                "@dataclass(frozen=True)\n"
                "class Result:\n"
                "    step: Step\n"
                "    reason: str | None = None\n"
                "def run() -> Result:\n"
                "    return Result(Step.REFUSE, 'no')\n"
            ),
        ),
        (
            "unpacked-keywords",
            (
                "@dataclass(frozen=True)\n"
                "class Result:\n"
                "    step: Step\n"
                "    reason: str | None = None\n"
                "def run(ok: bool, extra: dict[str, str]) -> Result:\n"
                "    return Result(Step.ADD, **extra) if ok else Result(Step.REFUSE, 'no')\n"
            ),
        ),
        (
            "positional-with-inherited-fields",
            (
                "@dataclass(frozen=True)\n"
                "class Base:\n"
                "    origin: str = ''\n"
                "@dataclass(frozen=True)\n"
                "class Result(Base):\n"
                "    step: Step = Step.ADD\n"
                "    reason: str | None = None\n"
                "def run(ok: bool) -> Result:\n"
                "    return Result('x', Step.ADD) if ok else Result('y', Step.REFUSE, 'no')\n"
            ),
        ),
        (
            "record-per-state",
            (
                "@dataclass(frozen=True)\n"
                "class Added:\n"
                "    route: str\n"
                "@dataclass(frozen=True)\n"
                "class Refused:\n"
                "    reason: str\n"
                "def run(ok: bool) -> Added | Refused:\n"
                "    return Added('r') if ok else Refused('no')\n"
            ),
        ),
        (
            "suppressed",
            (
                "@dataclass(frozen=True)\n"
                "class Result:  # sarj-noqa: SARJ796 -- legacy\n"
                "    step: Step\n"
                "    reason: str | None = None\n"
                "def run(ok: bool) -> Result:\n"
                "    return Result(Step.ADD) if ok else Result(Step.REFUSE, 'no')\n"
            ),
        ),
        (
            "not-a-record",
            (
                "class Plain:\n"
                "    def __init__(self, step: Step, reason: str | None = None) -> None:\n"
                "        self.step, self.reason = step, reason\n"
                "def run(ok: bool) -> Plain:\n"
                "    return Plain(Step.ADD) if ok else Plain(Step.REFUSE, 'no')\n"
            ),
        ),
        (
            "catalog-keyed-by-constant",
            (
                "FAST = 'fast-1'\nDEEP = 'deep-2'\n"
                "@dataclass(frozen=True)\n"
                "class Engine:\n"
                "    step: Step\n"
                "    name: str\n"
                "    effort: str | None = None\n"
                "PLAIN = Engine(Step.KEEP, FAST)\n"
                "def deep(effort: str) -> Engine:\n"
                "    return Engine(Step.ADD, DEEP, effort=effort)\n"
                "def other(effort: str) -> Engine:\n"
                "    return Engine(Step.REFUSE, 'other-3', effort)\n"
            ),
        ),
    ]:
        with subtests.test(case):
            assert _check(body) == []


def test_skips_tests() -> None:
    body = (
        "@dataclass(frozen=True)\n"
        "class Result:\n"
        "    step: Step\n"
        "    reason: str | None = None\n"
        "def run(ok: bool) -> Result:\n"
        "    return Result(Step.ADD) if ok else Result(Step.REFUSE, 'no')\n"
    )

    assert _check(body, path="tests/test_routing.py") == []
