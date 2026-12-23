from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_empty_string_absence_default import NoEmptyStringAbsenceDefault


_SETTINGS = """from pydantic import Field
from pydantic_settings import BaseSettings


class Credentials(BaseSettings):
    token: str = Field(default="")
    description: str = ""
    optional: str | None = None
"""


def test_public_examples() -> None:
    assert verify_native_rule(NoEmptyStringAbsenceDefault, analyze) == 2


@pytest.mark.parametrize(
    "body",
    [
        "if settings.token:\n        return settings.token",
        "return not settings.token",
        "return settings.token or 'local'",
        "return settings.token and 'configured'",
        "return '' == settings.token",
        "return settings.token != ''",
        "return len(settings.token) > 0",
        "return len(settings.token) == 0",
        "return bool(len(settings.token))",
    ],
)
def test_report_one_at_the_field_with_the_read_location(body: str) -> None:
    source = f"{_SETTINGS}\n\ndef use(settings: Credentials):\n    {body}\n    return not settings.token\n"
    findings = NoEmptyStringAbsenceDefault().check(Path("app/settings.py"), source)
    assert [(item.line, item.severity, item.fixes) for item in findings] == [(6, Severity.ERROR, ())]
    assert "app/settings.py:12" in findings[0].message


def test_direct_dataclass_method() -> None:
    source = """from dataclasses import dataclass as record


@record(frozen=True)
class Endpoint:
    url: str = ""

    def connect(self):
        if self.url:
            return self.url
"""
    findings = NoEmptyStringAbsenceDefault().check(Path("app/endpoint.py"), source)
    assert [item.line for item in findings] == [6]
    assert "app/endpoint.py:9" in findings[0].message


@pytest.mark.parametrize(
    ("default", "expected"),
    [('field(default="", init=False)', [6]), ("field(init=False)", []), ('field(default="x")', [])],
)
def test_dataclass_field_default(default: str, expected: list[int]) -> None:
    source = f"""from dataclasses import dataclass, field


@dataclass(slots=True)
class Client:
    token: str = {default}

    def request(self):
        if not self.token:
            return None
        return self.token
"""
    findings = NoEmptyStringAbsenceDefault().check(Path("app/client.py"), source)
    assert [item.line for item in findings] == expected


def test_read_from_a_pydantic_after_validator() -> None:
    source = (
        _SETTINGS.replace("import Field", "import Field, model_validator")
        + """
    @model_validator(mode="after")
    def validate(self):
        if not self.token:
            raise ValueError("token required")
        return self
"""
    )
    findings = NoEmptyStringAbsenceDefault().check(Path("app/settings.py"), source)
    assert [item.line for item in findings] == [6]


_HOLDER = """


class Holder:
    def __init__(self, settings: Credentials, other: Credentials, unannotated) -> None:
        {init}

    def use(self):
        if self._settings.token:
            return self._settings.token
"""


@pytest.mark.parametrize(
    ("init", "expected"),
    [
        ("self._settings = settings", [6]),
        ("self._settings = unannotated", []),
        ("self._settings = Credentials()", []),
        ("settings = other\n        self._settings = settings", []),
        ("if other:\n            self._settings = settings", []),
        (
            "self._settings = settings\n\n    def reset(self, other: Credentials) -> None:\n        self._settings = other",
            [],
        ),
    ],
    ids=["parameter", "unannotated", "call", "rebound", "conditional", "reassigned"],
)
def test_instance_attribute_set_once_from_an_initializer_parameter(init: str, expected: list[int]) -> None:
    source = _SETTINGS + _HOLDER.format(init=init)
    findings = NoEmptyStringAbsenceDefault().check(Path("app/settings.py"), source)
    assert [item.line for item in findings] == expected


def test_only_a_truth_test_on_the_right_field_counts() -> None:
    source = (
        _SETTINGS
        + """


class Other:
    token: str = ""


def use(settings: Credentials, wrong: Other, unknown):
    if wrong.token or unknown.token or settings.optional:
        return f"{settings.token}: {settings.description}" + settings.description
    return "constant" or settings.token
"""
    )
    assert NoEmptyStringAbsenceDefault().check(Path("app/settings.py"), source) == []


def test_dict_items_resolve_the_declared_value_type() -> None:
    source = (
        _SETTINGS
        + """


class Settings(BaseSettings):
    accounts: dict[str, Credentials]


def find_tokens(settings: Settings):
    for name, account in settings.accounts.items():
        if account.token:
            yield account.token
"""
    )
    findings = NoEmptyStringAbsenceDefault().check(Path("app/settings.py"), source)
    assert [item.line for item in findings] == [6]
    assert "app/settings.py:18" in findings[0].message


@pytest.mark.parametrize(
    ("annotation", "body", "expected"),
    [
        ("list[Credentials]", "return [item.token for item in rows if item.token]", [6]),
        ("list[Credentials]", "for item in rows:\n        yield item.token or 'local'", [6]),
        ("list[Credentials]", "return [item.token for item in rows[1:] if item.token]", [6]),
        ("list[Credentials]", "return [1 for item in rows for item, _ in others.items() if item.token]", []),
        ("list[Credentials]", "for item in rows:\n        item = other\n        yield item.token or 'local'", []),
        ("list[Credentials]", "return [[1 for item in others if item.token] for item in rows]", []),
        ("list[Credentials]", "return [other for other in rows[1 if other.token else 0:]]", []),
        ("Credentials", "return rows[1:].token or 'local'", []),
        ("list[Other]", "return [item.token for item in rows if item.token]", []),
        ("list[Credentials | None]", "return [item.token for item in rows if item.token]", []),
        ("list", "return [item.token for item in rows if item.token]", []),
        ("list[Credentials]", "return [item.token for item in rows]", []),
    ],
    ids=[
        "comprehension",
        "loop",
        "slice",
        "tuple-rebind",
        "loop-rebind",
        "inner-shadow",
        "first-iterable",
        "sliced-model",
        "other-model",
        "optional-element",
        "untyped",
        "no-absence-check",
    ],
)
def test_list_elements_resolve_the_declared_element_type(annotation: str, body: str, expected: list[int]) -> None:
    source = f"{_SETTINGS}\n\nclass Other:\n    token: str\n\n\ndef use(rows: {annotation}, others: dict[Other, int], other: Other):\n    {body}\n"
    findings = NoEmptyStringAbsenceDefault().check(Path("app/settings.py"), source)
    assert [item.line for item in findings] == expected


@pytest.mark.parametrize(("filter_expression", "expected"), [("value", [(6, "app/settings.py:17")]), ("alias", [])])
def test_local_tuple_forwarding_through_zip(filter_expression: str, expected: list[tuple[int, str]]) -> None:
    source = (
        _SETTINGS
        + f"""

_ALIASES = {{"production": ("token",)}}


def check(settings: Credentials):
    tokens = {{"production": (settings.token,)}}
    for name, aliases in _ALIASES.items():
        yield [alias for alias, value in zip(aliases, tokens[name], strict=True) if {filter_expression}]
"""
    )
    findings = NoEmptyStringAbsenceDefault().check(Path("app/settings.py"), source)
    assert [(item.line, item.message.partition(" at ")[2].partition(". ")[0]) for item in findings] == expected


def test_project_reports_on_declaration_and_uses_production_evidence(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\n', encoding="utf-8")
    settings = tmp_path / "settings.py"
    settings.write_text(_SETTINGS, encoding="utf-8")
    tests = tmp_path / "test_presence.py"
    imports = "from settings import Credentials as Auth\n\n\n"
    tests.write_text(
        imports + _SETTINGS + "\n\ndef local(record: Credentials):\n    return not record.token\n"
        "def check(auth: Auth):\n    return not auth.token\n",
        encoding="utf-8",
    )
    assert analyze([NoEmptyStringAbsenceDefault.id], [settings, tests]) == []

    consumer = tmp_path / "connect.py"
    consumer.write_text(
        imports + "def connect(auth: Auth):\n    current = auth\n    return current.token or 'local'\n",
        encoding="utf-8",
    )
    findings = analyze([NoEmptyStringAbsenceDefault.id], [settings])
    assert [(item.path, item.line) for item in findings] == [(settings, 6)]
    assert f"{consumer}:6" in findings[0].message
