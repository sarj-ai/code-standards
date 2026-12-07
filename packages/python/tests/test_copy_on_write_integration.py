from __future__ import annotations

from dataclasses import replace
import sys
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze, check_source, main
from sarj_python_lint._analysis_session import AnalysisSession  # sarj-noqa: SARJ048 -- Control real checker order.
from sarj_python_lint.rules import REGISTRY
from sarj_python_lint.rules._project_index import ProjectIndexSet  # sarj-noqa: SARJ048 -- Control snapshot order.
from sarj_python_lint.rules.no_input_model_mutation import NoInputModelMutation


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_rule_contracts import RuleId


_RULES = ("no-input-model-mutation", "no-before-validator-input-mutation", "no-unused-copy-result")


_CONTAINED_MUTATIONS = (
    "from pydantic import BaseModel, model_validator\n\n\n"
    "class Attachment(BaseModel):\n    values: list[str]\n\n\n"
    "class Record(BaseModel):\n    attachment: Attachment\n\n\n"
    "def transform(record: Record) -> Record:\n"
    "    child = record.attachment.model_copy(update={'values': []})\n"
    "    parent = record.model_copy(update={'attachment': child})\n"
    "    child.values = record.attachment.values\n"
    "    parent.attachment.values.append('unsafe')\n    return parent\n\n\n"
    "class BeforeRecord(BaseModel):\n    values: list[str]\n\n"
    "    @model_validator(mode='before')\n    @classmethod\n"
    "    def normalize(cls, data: dict[str, list[str]]) -> dict[str, list[str]]:\n"
    "        child = {'values': []}\n        parent = {'nested': child}\n"
    "        child['values'] = data['values']\n"
    "        parent['nested']['values'].append('unsafe')\n        return parent['nested']\n"
)


@pytest.mark.parametrize(
    ("layout", "order", "expected_count"),
    [
        ("collision", "normal", 0),
        ("collision", "reversed", 0),
        ("plain", "normal", 0),
        ("pydantic", "normal", 1),
    ],
)
def test_module_candidates_preserve_conservative_borrowed_model_classification(
    tmp_path: Path, layout: str, order: str, expected_count: int
) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "module-collision"\nversion = "0.1.0"\n')
    target = tmp_path / "consumer.py"
    source = 'from models import Record\ndef update(record: Record):\n    record.name = "new"\n'
    target.write_text(source)
    plain = "class Record:\n    name: str\n"
    pydantic = "from pydantic import BaseModel\nclass Record(BaseModel):\n    name: str\n"
    (tmp_path / "models.py").write_text(pydantic if layout == "pydantic" else plain)
    if layout == "collision":
        (tmp_path / "src").mkdir()
        (tmp_path / "src/models.py").write_text(pydantic)
    project = ProjectIndexSet.build([target], {target: source})
    snapshot = project.source_snapshot()
    if order == "reversed":
        snapshot = replace(snapshot, units=tuple(reversed(snapshot.units)))
    project = ProjectIndexSet.from_source_snapshot(snapshot)
    model_unit = project.source_unit("models")
    if layout == "collision":
        assert model_unit is None
    else:
        assert model_unit is not None
        assert model_unit.path == tmp_path / "models.py"
    session = AnalysisSession()
    session.project = project
    rule = NoInputModelMutation()
    rule.prepare_session(session)
    rule.prepare(project)

    findings = check_source([rule], target, source, session=session)

    assert [
        (finding.path, finding.code, finding.line, finding.col, finding.severity.value) for finding in findings
    ] == [(target, "SARJ481", 3, 5, "error")] * expected_count


@pytest.mark.parametrize("filename", ["app/records.py", "tests/test_records.py"])
@pytest.mark.parametrize("suppressed", [None, "SARJ481", "SARJ482"])
def test_contained_mutations_keep_rule_ownership_order_severity_and_suppression(
    tmp_path: Path, filename: str, suppressed: str | None
) -> None:
    source = _CONTAINED_MUTATIONS
    if suppressed is not None:
        expression = (
            "parent.attachment.values.append('unsafe')"
            if suppressed == "SARJ481"
            else "parent['nested']['values'].append('unsafe')"
        )
        source = source.replace(expression, f"{expression}  # sarj-noqa: {suppressed} -- explicit shared contract")
    target = tmp_path / filename
    target.parent.mkdir(parents=True)
    target.write_text(source)

    findings = analyze(list(_RULES), [target])

    assert [(finding.code, finding.line, finding.col, finding.severity.value) for finding in findings] == [
        finding for finding in [("SARJ481", 16, 5, "error"), ("SARJ482", 29, 9, "error")] if finding[0] != suppressed
    ]


@pytest.mark.skipif(sys.version_info < (3, 15), reason="Dictionary-unpacking comprehensions require Python 3.15")
@pytest.mark.parametrize(
    "body",
    [
        "result = {**item for item in items}\n",
        "merge = lambda items: {**item for item in items}\n",
        "consume({**item for item in items})\n",
        "class Client:\n    def __init__(self, items):\n        self.values = {**item for item in items}\n",
    ],
)
@pytest.mark.parametrize("filename", ["app/helpers.py", "tests/test_helpers.py"])
def test_python_315_unpacking_runs_all_native_rules(body: str, filename: str, tmp_path: Path) -> None:
    source = "from typing import Any\n" + body + "def record() -> dict[str, Any]: ...\n"
    findings = check_source([rule() for rule in REGISTRY.values()], tmp_path / filename, source)
    assert "SARJ447" in {finding.code for finding in findings}


@pytest.mark.skipif(sys.version_info < (3, 15), reason="Dictionary-unpacking comprehensions require Python 3.15")
@pytest.mark.parametrize("expression", ["part", "part.pop('nested')"])
def test_unpacking_keeps_before_validator_mutation_ownership(expression: str, tmp_path: Path) -> None:
    target = tmp_path / "records.py"
    target.write_text(
        "from pydantic import BaseModel, field_validator\n"
        "class Record(BaseModel):\n    values: dict[str, object]\n"
        "    @field_validator('values', mode='before')\n    @classmethod\n"
        "    def normalize(cls, data: list[dict[str, object]]) -> dict[str, object]:\n"
        f"        result = {{**{expression} for part in data}}\n"
        "        result['added'] = True\n        return result\n"
    )
    findings = analyze(list(_RULES), [target])
    assert [finding.code for finding in findings] == (["SARJ482"] if ".pop" in expression else [])


@pytest.mark.parametrize("rule_id", ["no-unused-copy-result"])
def test_unused_copy_error_enters_blocking_baseline(
    rule_id: RuleId, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    example = next(iter(REGISTRY[rule_id].public_examples().values()))
    target = tmp_path / example.focus_path
    target.parent.mkdir(parents=True)
    target.write_text(example.focus_source)
    baseline = tmp_path / "baseline.json"
    command = ["check", "--rule", rule_id]
    assert main([*command, str(target)]) == 1
    assert "warning:" not in capsys.readouterr().out
    assert main([*command, "--update-baseline", str(baseline), str(target)]) == 0
    assert REGISTRY[rule_id].code in baseline.read_text()
    assert main([*command, "--baseline", str(baseline), str(target)]) == 0


def test_before_validator_owns_model_input_mutation(tmp_path: Path) -> None:
    target = tmp_path / "models.py"
    target.write_text(
        "from pydantic import BaseModel, model_validator\n"
        "class Record(BaseModel):\n    name: str\n"
        "    @model_validator(mode='before')\n    @classmethod\n"
        "    def normalize(cls, data: 'Record'):\n        data.name = 'new'\n        return data\n"
    )
    findings = analyze([*_RULES, "no-frozen-after-validator-field-write"], [target])
    assert [finding.code for finding in findings] == ["SARJ482"]


def test_frozen_after_validator_keeps_existing_diagnostic(tmp_path: Path) -> None:
    target = tmp_path / "models.py"
    target.write_text(
        "from pydantic import BaseModel, ConfigDict, model_validator\n"
        "class Record(BaseModel):\n    model_config = ConfigDict(frozen=True)\n    name: str\n"
        "    @model_validator(mode='after')\n"
        "    def normalize(self):\n        self.name = 'new'\n        return self\n"
    )
    findings = analyze([*_RULES, "no-frozen-after-validator-field-write"], [target])
    assert [finding.code for finding in findings] == ["SARJ401"]
