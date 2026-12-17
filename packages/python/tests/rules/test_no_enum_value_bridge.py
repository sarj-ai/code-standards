from __future__ import annotations

from pathlib import Path
from textwrap import dedent

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_enum_value_bridge import NoEnumValueBridge


_PATH = Path("adapter.py")
_TYPES = """\
from enum import IntEnum

class ClientCode(IntEnum):
    OK = 1

class DomainCode(IntEnum):
    OK = 1

class Envelope:
    value: int

class SomeModel:
    def __init__(self, value: int) -> None:
        self.value = value
"""


def test_documented_examples() -> None:
    documentation = NoEnumValueBridge.documentation
    assert documentation is not None
    assert documentation.default_level is Severity.ERROR
    verify_native_rule(NoEnumValueBridge, analyze)


def test_reports_typed_values_and_named_members_in_test_files() -> None:
    source = _TYPES + dedent("""\

        def convert(client: ClientCode) -> tuple[DomainCode, DomainCode, DomainCode]:
            code: ClientCode = client
            return DomainCode(client.value), DomainCode(code.value), DomainCode(ClientCode.OK.value)
    """)
    findings = NoEnumValueBridge().check(Path("tests/test_adapter.py"), source)
    assert len(findings) == 3
    assert all(finding.severity is Severity.ERROR for finding in findings)
    assert all("Mapping[ClientCode, DomainCode] (SARJ600)" in finding.message for finding in findings)


@pytest.mark.parametrize(
    ("extra_source_member", "expected_lines"),
    [('OTHER = "other"', [18]), ("OTHER = auto()", [15, 18])],
)
def test_subset_exemption_requires_complete_literal_values(extra_source_member: str, expected_lines: list[int]) -> None:
    source = dedent(f"""\
        from enum import StrEnum, auto

        class Source(StrEnum):
            SCHEDULED = "scheduled"
            {extra_source_member}

            @property
            def is_scheduled(self) -> bool:
                return self.value in Scheduled

        class Scheduled(StrEnum):
            WORKFLOW = "scheduled"

        def project(name: Source) -> Scheduled:
            return Scheduled(name.value)

        def expand(kind: Scheduled) -> Source:
            return Source(kind.value)
    """)
    findings = NoEnumValueBridge().check(_PATH, source)
    assert [finding.line for finding in findings] == expected_lines


@pytest.mark.parametrize(
    ("path", "expected_lines"),
    [
        pytest.param(Path("tests/test_adapter.py"), [19, 20], id="test-module"),
        pytest.param(_PATH, [18, 19, 20], id="production-module"),
    ],
)
def test_only_the_expected_assert_operand_is_exempt(path: Path, expected_lines: list[int]) -> None:
    source = _TYPES + dedent("""\


        async def test_status(client: ClientCode, actual: DomainCode) -> None:
            assert actual is DomainCode(client.value)
            assert DomainCode(client.value) == actual
            saved = DomainCode(client.value)
            assert saved is actual
    """)
    assert sorted(finding.line for finding in NoEnumValueBridge().check(path, source)) == expected_lines


@pytest.mark.parametrize(
    "expression",
    [
        "DomainCode(row['code'])",
        "DomainCode(client)",
        "DomainCode(wrapper.value)",
        "DomainCode(opaque.value)",
        "SomeModel(client.value)",
        "UnknownEnum(client.value)",
        "DomainCode(domain.value)",
        "DomainCode(value=client.value)",
        "DomainCode(client.value, 0)",
        "{ClientCode.OK: DomainCode.OK}[client]",
    ],
)
def test_other_constructions_are_accepted(expression: str) -> None:
    source = (
        _TYPES
        + "\ndef convert(client: ClientCode, wrapper: Envelope, domain: DomainCode, opaque, row):\n"
        + f"    return {expression}\n"
    )
    assert NoEnumValueBridge().check(_PATH, source) == []


@pytest.mark.parametrize(
    ("namespace_change", "expected_count"),
    [
        pytest.param("", 1, id="static-namespace"),
        pytest.param("from external import *", 0, id="wildcard-import"),
        pytest.param("globals()['DomainCode'] = object", 0, id="dynamic-namespace"),
    ],
)
def test_multiline_value_argument_respects_namespace_guards(namespace_change: str, expected_count: int) -> None:
    source = (
        _TYPES
        + f"\n{namespace_change}\n"
        + dedent("""
        def convert(client: ClientCode) -> DomainCode:
            return DomainCode(
                client
                .value
            )
    """)
    )
    assert len(NoEnumValueBridge().check(_PATH, source)) == expected_count


def test_parameter_shadowing_blocks_enum_resolution() -> None:
    source = _TYPES + "\ndef convert(client: ClientCode, DomainCode):\n    return DomainCode(client.value)\n"
    assert NoEnumValueBridge().check(_PATH, source) == []


def test_nested_class_pattern_proves_only_its_own_capture() -> None:
    source = _TYPES + dedent("""\

        def convert(envelope: object) -> None:
            match envelope:
                case Envelope(value=ClientCode() as code):
                    DomainCode(code.value)
            DomainCode(code.value)
    """)
    [finding] = NoEnumValueBridge().check(_PATH, source)
    assert finding.line == len(source.splitlines()) - 1


def test_project_resolves_generated_reexports_and_annotated_fields(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    package = tmp_path / "client"
    package.mkdir()
    (package / "__init__.py").write_text("from .models import BatchCall, DomainCode\n", encoding="utf-8")
    (package / "models.py").write_text(
        dedent("""\
            # Code generated by a client generator. DO NOT EDIT.
            from enum import Enum as StdlibEnum

            class DomainCode(str, StdlibEnum):
                OK = "ok"

            class BatchCall:
                status: DomainCode
        """),
        encoding="utf-8",
    )
    entry = tmp_path / "adapter.py"
    entry.write_text(
        dedent("""\
            from enum import StrEnum
            import client as sdk

            class DomainCode(StrEnum):
                OK = "ok"

            def from_client(call: sdk.BatchCall) -> DomainCode:
                return DomainCode(call.status.value)

            def to_client(code: DomainCode) -> sdk.DomainCode:
                return sdk.DomainCode(code.value)
        """),
        encoding="utf-8",
    )

    findings = analyze([NoEnumValueBridge.id], [entry])
    assert [finding.line for finding in findings] == [8, 11]
    assert "Mapping[client.models.DomainCode, adapter.DomainCode]" in findings[0].message
    assert "Mapping[adapter.DomainCode, client.models.DomainCode]" in findings[1].message
