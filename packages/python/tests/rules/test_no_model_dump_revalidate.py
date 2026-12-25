from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_model_dump_revalidate import NoModelDumpRevalidate


def test_documented_examples() -> None:
    verify_native_rule(NoModelDumpRevalidate, analyze)


_TYPED = "def update(evidence: Evidence, task: Task) -> Evidence:\n    return "
_TRY = "def with_speed(settings: Settings, speed: float) -> Settings:\n    try:\n        return "
_CAUGHT = "\n    except ValidationError:\n        raise\n"


def test_revalidated_dumps(subtests: pytest.Subtests) -> None:
    for source, count in [
        (_TYPED + "Evidence.model_validate({**evidence.model_dump(), 'status': task.status})\n", 1),
        (_TYPED + "Evidence.model_validate(evidence.model_dump() | {'status': task.status})\n", 1),
        ("evidence = Evidence(id=1)\nEvidence.model_validate({**evidence.model_dump(), 'count': 3})\n", 1),
        (
            "class Evidence:\n    def done(self):\n        return Evidence.model_validate({**self.model_dump(), 'done': True})\n",
            1,
        ),
        (
            "def _view() -> View: ...\n\n\ndef busy():\n    view = _view()\n    return View.model_validate({**view.model_dump(), 'busy': True})\n",
            1,
        ),
        (
            "class Read:\n    evidence: Evidence\n\n\nEvidence.model_validate({**read.evidence.model_dump(), 'count': 3})\n",
            1,
        ),
        ("Evidence.model_validate({**read.evidence.model_dump(), 'count': 3})\n", 0),
        ("type(settings).model_validate({**settings.model_dump(), 'speed': speed})\n", 1),
        ("View.model_validate(row.model_dump(exclude={'internal'}))\n", 1),
        ("model.model_validate(row.model_dump())\n", 1),
        ("Entry.model_validate(requested.model_dump(mode='python', exclude={'prompt'}))\n", 1),
        ("Report.model_validate_json(report.model_dump_json())\n", 1),
        ("from pydantic import ValidationError\n\n" + _TRY + "View.model_validate(settings.model_dump())" + _CAUGHT, 1),
        (
            "from pydantic import ValidationError\n\n"
            + _TRY
            + "Settings.model_validate({**settings.model_dump(), 'speed': speed})"
            + _CAUGHT,
            0,
        ),
        (
            "import pydantic\n\n"
            + _TRY
            + "Settings.model_validate(settings.model_dump())"
            + _CAUGHT.replace("Valid", "pydantic.Valid"),
            0,
        ),
        ("Batch.model_validate({**batch.model_dump(), **updates})\n", 0),
        ("Batch.model_validate(batch.model_dump() | updates)\n", 0),
        ("Params.model_validate(self.model_dump(by_alias=True))\n", 0),
        ("Result.model_validate(self.model_dump(exclude_unset=True))\n", 0),
        ("Report.model_validate({**probe.model_dump(include={'a'}), 'phase': phase})\n", 0),
        (
            "def build(probe: Probe) -> Report:\n    return Report.model_validate({**probe.model_dump(), 'phase': phase})\n",
            0,
        ),
        ("Config.model_validate(config.model_copy(update={'a': a}).model_dump())\n", 0),
        ("JsonObject.model_validate(proof.model_dump(mode='json'))\n", 0),
        ("fields = JsonFields.model_validate_json(record.model_dump_json()).root\n", 0),
        ("fields = JsonFields.model_validate(record.model_dump()).root\n", 0),
        ("name = View.model_validate(record.model_dump()).name\n", 1),
        ("root = type(tree).model_validate(tree.model_dump()).root\n", 1),
        ("Report.model_validate_json(payload)\n", 0),
        ("Report.model_validate({'nested': nested.model_dump()})\n", 0),
        ("Report.model_validate(json.loads(report.model_dump_json()))\n", 0),
        ("Report.model_validate(report.model_dump())  # sarj-noqa: SARJ771\n", 0),
        ("Report.model_validate(obj=report.model_dump())\n", 1),
        ("Report.model_validate_json(json_data=report.model_dump_json())\n", 1),
        (
            (
                "def update(evidence: Evidence | None) -> Evidence:\n"
                "    assert evidence is not None\n"
                "    return Evidence.model_validate({**evidence.model_dump(), 'done': True})\n"
            ),
            1,
        ),
        (
            (
                "from typing import Annotated, Optional\n"
                "def update(evidence: Optional[Annotated[Evidence, 'meta']]) -> Evidence:\n"
                "    assert evidence is not None\n"
                "    return Evidence.model_validate({**evidence.model_dump(), 'done': True})\n"
            ),
            1,
        ),
        (
            (
                "from typing import Self\n"
                "class Evidence:\n"
                "    @classmethod\n"
                "    def mark(cls, item: Self) -> Self:\n"
                "        return cls.model_validate({**item.model_dump(), 'done': True})\n"
            ),
            1,
        ),
    ]:
        with subtests.test(source=source, count=count):
            assert len(NoModelDumpRevalidate().check(Path("app/report.py"), source)) == count


@pytest.mark.parametrize(
    ("source", "remedy"),
    [
        (
            _TYPED + "Evidence.model_validate({**evidence.model_dump(), 'status': task.status})\n",
            "`evidence.model_copy(update=...)`, which skips validation",
        ),
        (
            "Target.model_validate(src.model_dump())\n",
            "`Target.model_validate(src, from_attributes=True)`. That skips the source's serializers",
        ),
        ("type(src).model_validate(src.model_dump())\n", "`src.model_copy(deep=True)`"),
    ],
)
def test_message_names_the_remedy_for_the_shape(source: str, remedy: str) -> None:
    [diagnostic] = NoModelDumpRevalidate().check(Path("app/report.py"), source)
    assert remedy in diagnostic.message


@pytest.mark.parametrize("path", ["app/tests/test_report.py", "tests/fakes/report_store.py", "app/conftest.py"])
def test_skips_test_round_trips(path: str) -> None:
    assert NoModelDumpRevalidate().check(Path(path), "Report.model_validate_json(report.model_dump_json())\n") == []
