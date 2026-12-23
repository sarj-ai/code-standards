from dataclasses import dataclass
from pathlib import Path
from textwrap import indent

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_guarded_flag_pair import NoGuardedFlagPair


_HEADER = """\
from dataclasses import dataclass
from typing import Self

from pydantic import BaseModel, model_validator

"""
_RECORD = """\
class Record:
    opened: bool = False
    pending: bool = False
"""
_GUARD = """\
if self.pending and not self.opened:
    raise ValueError("invalid state")
"""


def _check(body: str, path: str = "app/shipping.py") -> list[str]:
    return [item.message for item in NoGuardedFlagPair().check(Path(path), _HEADER + body)]


def test_documented_examples() -> None:
    assert verify_native_rule(NoGuardedFlagPair, analyze) == 3


@pytest.mark.parametrize(
    ("body", "count"),
    [
        pytest.param(
            "class Parcel(BaseModel):\n"
            "    dispatch_started: bool = False\n"
            "    dispatch_pending: bool = False\n"
            "    @model_validator(mode='after')\n"
            "    def check(self) -> Self:\n"
            "        if self.dispatch_pending and not self.dispatch_started:\n"
            "            raise ValueError('pending requires started')\n"
            "        return self\n",
            1,
            id="pending-requires-started",
        ),
        pytest.param(
            "class Courier(BaseModel):\n"
            "    signs: bool = False\n"
            "    vetted: bool = False\n"
            "    @model_validator(mode='after')\n"
            "    def check(self) -> Self:\n"
            "        if self.signs and not self.vetted:\n"
            "            msg = 'only a vetted courier signs'\n"
            "            raise ValueError(msg)\n"
            "        return self\n",
            1,
            id="capability-implies-other",
        ),
        pytest.param(
            "@dataclass\n"
            "class Route:\n"
            "    open: bool = False\n"
            "    sealed: bool = False\n"
            "    def __post_init__(self) -> None:\n"
            "        if self.open and self.sealed:\n"
            "            raise ValueError('open and sealed')\n",
            1,
            id="mutually-exclusive-dataclass",
        ),
        pytest.param(
            "class Gate:\n"
            "    def __init__(self) -> None:\n"
            "        self._armed = False\n"
            "        self._fired = False\n"
            "    def fire(self) -> None:\n"
            "        self._fired = True\n"
            "    def check(self) -> None:\n"
            "        if self._fired and not self._armed:\n"
            "            raise RuntimeError('fired before armed')\n",
            1,
            id="init-flags",
        ),
        pytest.param(
            "class Parcel(BaseModel):\n"
            "    dispatch_started: bool = False\n"
            "    dispatch_pending: bool = False\n"
            "    def check(self) -> None:\n"
            "        if self.dispatch_pending and not self.dispatch_started:\n"
            "            raise ValueError('a')\n"
            "    def again(self) -> None:\n"
            "        if not self.dispatch_started and self.dispatch_pending:\n"
            "            raise ValueError('b')\n",
            1,
            id="one-finding-per-pair",
        ),
    ],
)
def test_reports_guarded_flag_pairs(body: str, count: int) -> None:
    assert len(_check(body)) == count


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "@dataclass\nclass Ledger:\n    room_created: bool = False\n    rule_created: bool = False\n"
            "    def cleanup(self) -> None:\n"
            "        if self.room_created:\n"
            "            raise RuntimeError('room')\n",
            id="independent-flags",
        ),
        pytest.param(
            "class Webhook(BaseModel):\n    enabled: bool = False\n    url: str | None = None\n"
            "    @model_validator(mode='after')\n    def check(self) -> Self:\n"
            "        if self.enabled and self.url is None:\n            raise ValueError('url')\n        return self\n",
            id="flag-and-nullable",
        ),
        pytest.param(
            "class Parcel(BaseModel):\n    a: bool = False\n    b: bool = False\n    c: bool = False\n"
            "    def check(self) -> None:\n"
            "        if self.a and self.b and not self.c:\n            raise ValueError('abc')\n",
            id="three-term-chain",
        ),
        pytest.param(
            "class Parcel(BaseModel):\n    started: bool = False\n    pending: bool = False\n"
            "    @property\n    def passed(self) -> bool:\n"
            "        if self.pending and not self.started:\n            return False\n        return True\n",
            id="returns-not-raises",
        ),
        pytest.param(
            "class Parcel(BaseModel):\n    started: bool = False\n    count: int = 0\n"
            "    def check(self, pending: bool) -> None:\n"
            "        if pending and not self.started:\n            raise ValueError('x')\n",
            id="parameter-not-field",
        ),
        pytest.param(
            "class Parcel(BaseModel):\n    started: bool = False\n    pending: bool = False\n"
            "    def check(self, other: 'Parcel') -> None:\n"
            "        if other.pending and not other.started:\n            raise ValueError('x')\n",
            id="other-receiver",
        ),
    ],
)
def test_ignores_other_shapes(body: str) -> None:
    assert _check(body) == []


_SIGN_IN = (
    "class SignInPlan(BaseModel):\n    email_password: bool\n    username_password: bool\n"
    "    mailer: str | None = None\n"
    "    @model_validator(mode='after')\n    def check(self) -> Self:\n"
    "        if self.email_password and self.mailer is None:\n            raise ValueError('mailer')\n"
    "        if self.email_password and self.username_password:\n            raise ValueError('both')\n"
    "        return self\n"
)


@pytest.mark.parametrize(
    ("body", "advice"),
    [
        (_SIGN_IN, " Because `mailer` depends on `email_password`, use a discriminated union"),
        (_SIGN_IN.replace("if self.email_password and self.mailer is None", "if self.mailer"), None),
        (
            _SIGN_IN.replace(
                "        if self.email_password and self.mailer is None:\n            raise ValueError('mailer')",
                "        def check_other(self):\n"
                "            if self.email_password and self.mailer is None:\n"
                "                raise ValueError('mailer')",
            ),
            None,
        ),
    ],
    ids=["dependent-nullable", "no-dependent-field", "shadowed-receiver"],
)
def test_advises_variant_union_for_state_dependent_fields(body: str, advice: str | None) -> None:
    [message] = _check(body)
    assert message.startswith("`SignInPlan` keeps `email_password` and `username_password` as two bools")
    assert (advice in message) if advice else ("Because" not in message)


def test_skips_tests() -> None:
    body = (
        "class Parcel(BaseModel):\n    started: bool = False\n    pending: bool = False\n"
        "    def check(self) -> None:\n        if self.pending and not self.started:\n            raise ValueError('x')\n"
    )
    assert _check(body, "tests/test_parcel.py") == []


@dataclass(frozen=True, slots=True)
class _Site:
    owner: str
    line: int
    column: int


def _native_sites(tmp_path: Path, source: str) -> list[_Site]:
    path = tmp_path / "shipping.py"
    path.write_text(source, encoding="utf-8")
    return [_Site(item.message.split("`")[1], item.line, item.col) for item in analyze([NoGuardedFlagPair.id], [path])]


@pytest.mark.parametrize(
    ("opened", "pending", "expected"),
    [
        pytest.param("int = 0", "int = 1", [], id="integer-fields"),
        pytest.param("bool = False", "bool = True", [_Site("Adapter", 9, 17)], id="bool-fields"),
    ],
)
def test_receiver_local_class_owns_guard(tmp_path: Path, opened: str, pending: str, expected: list[_Site]) -> None:
    source = _RECORD + (
        "    def check_adapter(self) -> None:\n"
        "        class Adapter:\n"
        f"            opened: {opened}\n"
        f"            pending: {pending}\n"
        "            def check(self) -> None:\n" + indent(_GUARD, " " * 16) + "        Adapter().check()\n"
    )
    assert _native_sites(tmp_path, source) == expected


@pytest.mark.parametrize(
    ("nested_definition", "call", "expected"),
    [
        pytest.param("def check() -> None:\n", "check()", [_Site("Record", 9, 13)], id="capture"),
        pytest.param("def check(self: Adapter, /) -> None:\n", "check(adapter)", [], id="positional-only-parameter"),
        pytest.param("def check() -> None:\n            self = adapter\n", "check()", [], id="local-binding"),
    ],
)
def test_receiver_closure_binding(tmp_path: Path, nested_definition: str, call: str, expected: list[_Site]) -> None:
    source = (
        "class Adapter:\n    opened: int = 0\n    pending: int = 1\n"
        + _RECORD
        + "    def validate(self, adapter: Adapter, /) -> None:\n"
        + f"        {nested_definition}"
        + indent(_GUARD, " " * 12)
        + f"        {call}\n"
    )
    assert _native_sites(tmp_path, source) == expected


def test_deep_guard_in_except_and_match(tmp_path: Path) -> None:
    source = _RECORD + (
        "    async def validate(self) -> None:\n"
        "        try:\n"
        "            await self.load()\n"
        "        except ValueError:\n"
        "            match self:\n"
        "                case _:\n"
    )
    depth = 80
    source += "".join(f"{' ' * (20 + 4 * level)}if True:\n" for level in range(depth))
    source += indent(_GUARD, " " * (20 + 4 * depth))
    assert _native_sites(tmp_path, source) == [_Site("Record", 10 + depth, 21 + 4 * depth)]


def test_pair_uses_first_unsuppressed_guard_in_breadth_first_method_order(tmp_path: Path) -> None:
    source = _RECORD + (
        "    def validate(self) -> None:\n"
        "        if self.pending and not self.opened:  # sarj-noqa: SARJ739 -- reviewed legacy guard\n"
        "            raise ValueError('legacy state')\n"
        "        if enabled():\n"
        + indent(_GUARD, " " * 12)
        + indent(_GUARD, " " * 8)
        + "    def check(self) -> None:\n"
        + indent(_GUARD, " " * 8)
    )
    assert _native_sites(tmp_path, source) == [_Site("Record", 10, 9)]


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        pytest.param("self.pending is True and self.opened is False", [_Site("Record", 5, 9)], id="bool-literals"),
        pytest.param("self.pending is True and self.opened is None", [], id="non-bool-literal"),
    ],
)
def test_coverage_boolean_identity(tmp_path: Path, condition: str, expected: list[_Site]) -> None:
    source = (
        _RECORD + f"    def validate(self) -> None:\n        if {condition}:\n            raise ValueError('state')\n"
    )
    assert _native_sites(tmp_path, source) == expected


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        pytest.param("bool", [_Site("Record", 6, 9)], id="bool-annotation"),
        pytest.param("int", [], id="non-bool-annotation"),
    ],
)
def test_coverage_annotated_init_field(tmp_path: Path, annotation: str, expected: list[_Site]) -> None:
    source = (
        "class Record:\n"
        f"    def __init__(self, opened: {annotation}, pending: bool) -> None:\n"
        f"        self.opened: {annotation} = opened\n"
        "        self.pending: bool = pending\n"
        "    def validate(self) -> None:\n" + indent(_GUARD, " " * 8)
    )
    assert _native_sites(tmp_path, source) == expected


@pytest.mark.parametrize(
    ("test", "expected"),
    [
        pytest.param("self.count < 0 or (self.pending and not self.opened)", 1, id="one-side-of-or"),
        pytest.param("(self.opened and self.sealed) or (self.pending and not self.opened)", 2, id="both-sides-of-or"),
        pytest.param("self.pending or not self.opened", 0, id="or-of-single-flags"),
        pytest.param("(self.opened or self.sealed) and self.pending", 0, id="or-inside-and"),
    ],
)
def test_reads_each_side_of_an_or(test: str, expected: int) -> None:
    body = (
        _RECORD + "    sealed: bool = False\n    count: int = 0\n"
        f"    def __post_init__(self) -> None:\n        if {test}:\n            raise ValueError('state')\n"
    )
    assert len(_check(body)) == expected


def test_reads_two_nested_ifs_as_one_guard(subtests: pytest.Subtests) -> None:
    for case, block, expected in [
        ("nested", "if self.pending:\n    if not self.opened:\n        raise ValueError('state')\n", 1),
        ("else-branch", "if self.pending:\n    pass\nelif not self.opened:\n    raise ValueError('state')\n", 0),
        ("same-flag", "if self.pending:\n    if self.pending:\n        raise ValueError('state')\n", 0),
        ("non-flag-inside", "if self.pending:\n    if self.count:\n        raise ValueError('state')\n", 0),
        (
            "raise-outside-inner-if",
            "if self.pending:\n    if not self.opened:\n        return\n    raise ValueError('state')\n",
            0,
        ),
        (
            "enclosing-condition",
            "if self.count > 3:\n    if self.pending:\n        if not self.opened:\n            raise ValueError('state')\n",
            0,
        ),
        (
            "elif-parent",
            "if self.count > 3:\n    pass\nelif self.pending:\n    if not self.opened:\n        raise ValueError('state')\n",
            0,
        ),
        (
            "early-exit-between",
            (
                "if self.pending:\n    if self.count > 3:\n        return\n"
                "    if not self.opened:\n        raise ValueError('state')\n"
            ),
            0,
        ),
    ]:
        with subtests.test(case):
            body = _RECORD + "    count: int = 0\n    def __post_init__(self) -> None:\n" + indent(block, " " * 8)
            assert len(_check(body)) == expected


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        pytest.param("Annotated[bool, Field(description='x')]", 1, id="annotated-bool"),
        pytest.param("typing.Annotated[StrictBool, 'x']", 1, id="qualified-annotated"),
        pytest.param("Annotated[int, Field(ge=0)]", 0, id="annotated-int"),
        pytest.param("bool | None", 0, id="nullable-bool"),
    ],
)
def test_reads_annotated_bool_fields(annotation: str, expected: int) -> None:
    body = (
        f"class Record:\n    opened: {annotation}\n    pending: {annotation}\n    def __post_init__(self) -> None:\n"
        + indent(_GUARD, " " * 8)
    )
    assert len(_check(body)) == expected


@pytest.mark.parametrize(
    ("annotation", "expected"), [pytest.param("bool", 1, id="bool"), pytest.param("int", 0, id="int")]
)
def test_reads_flags_assigned_from_bool_parameters(annotation: str, expected: int) -> None:
    body = (
        f"class Record:\n    def __init__(self, opened: {annotation}, *, pending: {annotation}) -> None:\n"
        "        self.opened = opened\n        self.pending = pending\n" + indent(_GUARD, " " * 8)
    )
    assert len(_check(body)) == expected


def test_reports_only_methods_that_check_the_record(subtests: pytest.Subtests) -> None:
    for case, method, expected in [
        ("construction", "def __post_init__(self) -> None:", 1),
        ("validator", "@pydantic.model_validator(mode='after')\n    def _opened_first(self) -> Self:", 1),
        ("attrs-construction", "def __attrs_post_init__(self) -> None:", 1),
        ("attrs-validator", "@opened.validator\n    def _opened_ok(self, attribute, value) -> None:", 1),
        ("check-method", "def _verify_state(self) -> None:", 1),
        ("call-precondition", "def send(self) -> None:", 0),
        ("verb-is-a-whole-word", "def checkout(self) -> None:", 0),
        ("property", "@property\n    def label(self) -> str:", 0),
    ]:
        with subtests.test(case):
            assert len(_check(_RECORD + f"    {method}\n" + indent(_GUARD, " " * 8))) == expected
