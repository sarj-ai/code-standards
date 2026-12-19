from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze, check_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.named_record_at_boundaries import NamedRecordAtBoundaries
from sarj_python_lint.rules.prefer_nominal_mapping_keys import PreferNominalMappingKeys


def test_documented_examples() -> None:
    verify_native_rule(PreferNominalMappingKeys, analyze)


@pytest.mark.parametrize(
    "declaration",
    [
        "def read() -> dict[str, float]:\n    return {'elapsed': 0.0}",
        "class Report:\n    timings: dict[str, float] = {'elapsed': 0.0}",
        "from collections.abc import Mapping as M\nclass Report:\n    values: M[str, str | float] = {'size': 1.0}",
        "from typing import Dict as D\nclass Report:\n    values: D[int, str] = {1: 'a', 2: 'b'}",
        (
            "from typing import Optional, Annotated\n"
            "class Report:\n    values: Annotated[Optional[dict[str, int]], 'units'] = {'elapsed': 1}"
        ),
        "from typing import Mapping\nclass Report:\n    values: Mapping[str, list[int]] = {'errors': []}",
        (
            "from typing import NewType\nStageId = NewType('StageId', str)\n"
            "def duration(values: dict[str, int], stage: StageId) -> int:\n    return values[stage]"
        ),
    ],
)
def test_mapping_boundary_requires_a_domain(declaration: str) -> None:
    findings = PreferNominalMappingKeys().check(Path("app/report.py"), declaration + "\n")
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert "TypedDict" in findings[0].message
    assert "nominal" in findings[0].message


@pytest.mark.parametrize(
    "source",
    [
        "def run():\n    counts: dict[str, int] = {}\n    return len(counts)\n",
        "def _algorithm(counts: dict[str, int]) -> int:\n    return sum(counts.values())\n",
        "from typing import TypedDict\nclass Timings(TypedDict):\n    total: float\n",
        "from typing import NewType\nStageId = NewType('StageId', str)\nclass Report:\n    values: dict[StageId, float]\n",
        "from enum import StrEnum\nclass Stage(StrEnum):\n    AUDIO = 'audio'\nclass Report:\n    values: dict[Stage, float]\n",
        "from typing import ClassVar\nclass Metadata:\n    values: ClassVar[dict[str, int]] = {}\n",
        "dict = custom_mapping\nclass Report:\n    values: dict[str, int]\n",
        "def read[dict](values: dict[str, int]) -> None: ...\n",
        "from typing import Any\nclass Report:\n    values: dict[str, Any]\n",
        "class Report:\n    values: dict[str, object]\n",
        "class _Accumulator:\n    counts: dict[str, int]\n",
        "class _Accumulator:\n    def record(self, counts: dict[str, int]) -> None: ...\n",
        "class Report:\n    values: dict[str, int]\n",
        "type Counts = dict[str, int]\n",
        (
            "def permitted(environment: dict[str, str]) -> bool:\n"
            "    return environment['BRANCH_NAME'] == 'dev' and environment['_SKIP_DEPLOY'] != 'true'\n"
        ),
        (
            "type ProcessEnvironment = dict[str, str]\n"
            "def process_environment(path: str, home: str) -> ProcessEnvironment:\n"
            "    return {'PATH': path, 'HOME': home}\n"
        ),
        (
            "from collections.abc import Mapping\n"
            "def routing_environment(address: str) -> Mapping[str, str]:\n"
            "    return {'PGHOSTADDR': address}\n"
        ),
        (
            "def parse_renames(rows: list[tuple[str, str]]) -> dict[str, str]:\n"
            "    renames: dict[str, str] = {}\n"
            "    for source, destination in rows:\n"
            "        renames[destination.removeprefix('python/')] = source.removeprefix('python/')\n"
            "    return renames\n"
        ),
        (
            "def count(values: dict[str, int], path: str) -> int:\n"
            "    return values.get('added', 0) + values.get('removed', 0) + values.get(path, 0)\n"
        ),
        "class Report:\n    values: dict[str, int]  # sarj-noqa: SARJ568 -- External protocol deliberately accepts arbitrary metric names.\n",
        "invalid python !\n",
    ],
)
def test_open_algorithms_nominal_keys_and_existing_owners(source: str) -> None:
    assert PreferNominalMappingKeys().check(Path("app/report.py"), source) == []


@pytest.mark.parametrize("path", ["tests/test_report.py", "app/generated/report.py", "vendor/report.py"])
def test_excluded_sources(path: str) -> None:
    assert PreferNominalMappingKeys().check(Path(path), "class Report:\n    values: dict[str, int]\n") == []


def test_quoted_and_aliased_boundary_annotations() -> None:
    source = (
        "from typing import NewType\nStageId = NewType('StageId', str)\n"
        "type Counts = dict[str, int]\ndef read(values: 'Counts', stage: StageId) -> int:\n"
        "    return values[stage]\n"
    )
    findings = PreferNominalMappingKeys().check(Path("app/report.py"), source)
    assert len(findings) == 1


def test_annotated_class_metadata_keeps_its_class_contract() -> None:
    source = (
        "from typing import Annotated, ClassVar\n"
        "class Metadata:\n    values: Annotated[ClassVar[dict[str, int]], 'registry'] = {}\n"
    )
    assert PreferNominalMappingKeys().check(Path("app/report.py"), source) == []


def test_fixed_record_return_owns_overlap_but_parameter_advice_remains() -> None:
    source = (
        "from typing import NewType\nStageId = NewType('StageId', str)\n"
        "def report(\n    values: dict[str, int],\n    stage: StageId,\n) -> dict[str, int]:\n"
        "    return {'count': values[stage]}\n"
    )
    findings = check_source([NamedRecordAtBoundaries(), PreferNominalMappingKeys()], Path("app/report.py"), source)
    assert [(finding.code, finding.line) for finding in findings] == [("SARJ008", 3), ("SARJ568", 4)]
    assert len(PreferNominalMappingKeys().check(Path("app/report.py"), source)) == 2
