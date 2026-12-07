from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.no_field_by_field_model_copy import NoFieldByFieldModelCopy


if TYPE_CHECKING:
    from pathlib import Path


_RULE = "no-field-by-field-model-copy"
_FIELDS = ("a", "b", "c", "d", "e", "f")
_MODELS = (
    "import pydantic\nfrom pydantic import BaseModel\n\n\nclass Base(BaseModel):\n    pass\n\n\n"
    "class Target(Base):\n" + "".join(f"    {name}: int\n" for name in _FIELDS) + "\n\n"
    "class Plain:\n    pass\n"
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'fixture'\nversion = '0.1.0'\n", encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "models.py").write_text(_MODELS, encoding="utf-8")
    return tmp_path


def _copy(callee: str, *, fields: tuple[str, ...] = _FIELDS, source: str = "src") -> str:
    return f"{callee}(" + ", ".join(f"{name}={source}.{name}" for name in fields) + ")"


def _check(project: Path, name: str, body: str) -> list[str]:
    path = project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return [finding.message for finding in analyze([_RULE], [path])]


def test_documented_examples() -> None:
    def analyze_examples(rule_ids: list[str], paths: list[Path]) -> list[Diagnostic]:
        findings = analyze(rule_ids, paths)
        assert all(finding.severity is Severity.ERROR for finding in findings)
        return findings

    verify_native_rule(NoFieldByFieldModelCopy, analyze_examples)


@pytest.mark.parametrize(
    ("body", "count"),
    [
        (f"from app.models import Target\n\n\ndef f(src):\n    return {_copy('Target')}\n", 1),
        (f"import app.models as models\n\n\ndef f(src):\n    return {_copy('models.Target')}\n", 1),
        (f"from app.models import Target\n\n\ndef f(src):\n    return {_copy('Target', fields=_FIELDS[:5])}\n", 0),
        (f"from app.models import Target\n\n\ndef f(src):\n    return {_copy('Target')[:-1]}, g=1)\n", 0),
        (
            f"from app.models import Target\n\n\ndef f(src, o):\n    return {_copy('Target', fields=_FIELDS[:5])[:-1]}, f=o.f)\n",
            0,
        ),
        (f"from app.models import Plain\n\n\ndef f(src):\n    return {_copy('Plain')}\n", 0),
        (f"def f(src):\n    return {_copy('dict')}\n", 0),
    ],
)
def test_reports_only_pure_copies_into_project_models(project: Path, body: str, count: int) -> None:
    assert len(_check(project, "app/use.py", body)) == count


@pytest.mark.parametrize(
    ("model_body", "level"),
    [
        ("    pass\n", Severity.ERROR),
        ("    omitted: int = 0\n", Severity.WARNING),
        ("    a: int = pydantic.Field(validation_alias='other_a')\n", Severity.WARNING),
        ("    model_config = pydantic.ConfigDict(alias_generator=str.upper)\n", Severity.WARNING),
        (
            (
                "    @pydantic.model_validator(mode='before')\n"
                "    @classmethod\n"
                "    def backfill(cls, data):\n"
                "        return {**data, 'a': 0} if isinstance(data, dict) else data\n"
            ),
            Severity.WARNING,
        ),
        (
            ("    @pydantic.model_validator(mode='after')\n    def check_values(self):\n        return self\n"),
            Severity.ERROR,
        ),
    ],
)
def test_copy_severity_preserves_diagnostic(project: Path, model_body: str, level: Severity) -> None:
    path = project / "app" / "use.py"
    path.write_text(
        f"import pydantic\nfrom app.models import Target\n\nclass Projection(Target):\n{model_body}"
        "\n\nclass Producer:\n"
        + "".join(f"    {name}: int\n" for name in _FIELDS)
        + f"\n    def snapshot(self):\n        return {_copy('Projection', source='self')}\n",
        encoding="utf-8",
    )
    [finding] = analyze([_RULE], [path])
    assert finding.severity is level
    assert (finding.line, finding.col) == (len(model_body.splitlines()) + 16, 16)
    assert finding.message == (
        "`Projection(...)` copies 6 fields one by one from `self`; use "
        "`Projection.model_validate(self, from_attributes=True)`, or embed or merge the two types."
    )


@pytest.mark.parametrize("target", ["Projection", "Target"])
def test_copy_into_source_model_or_base_remains_advisory(project: Path, target: str) -> None:
    path = project / "app" / "use.py"
    path.write_text(
        "from app.models import Target\n\nclass Projection(Target):\n"
        f"    def snapshot(self):\n        return {_copy(target, source='self')}\n",
        encoding="utf-8",
    )
    [finding] = analyze([_RULE], [path])
    assert finding.severity is Severity.WARNING


def test_copy_into_subclass_remains_advisory(project: Path) -> None:
    path = project / "app" / "use.py"
    path.write_text(
        "from app.models import Target\n\nclass Producer(Target):\n"
        f"    def snapshot(self):\n        return {_copy('Projection', source='self')}\n"
        "\n\nclass Projection(Producer):\n    pass\n",
        encoding="utf-8",
    )
    [finding] = analyze([_RULE], [path])
    assert finding.severity is Severity.WARNING


@pytest.mark.parametrize("annotation", ["", ": Target"])
def test_copy_from_unknown_or_same_model_parameter_remains_advisory(project: Path, annotation: str) -> None:
    path = project / "app" / "use.py"
    path.write_text(
        "from app.models import Target\n\n"
        f"def duplicate(source{annotation}) -> Target:\n    return {_copy('Target', source='source')}\n",
        encoding="utf-8",
    )
    [finding] = analyze([_RULE], [path])
    assert finding.severity is Severity.WARNING
    assert (finding.line, finding.col) == (4, 12)
    assert "`Target.model_validate(source, from_attributes=True)`" in finding.message


def test_resolves_cls_in_a_class_method(project: Path) -> None:
    body = (
        "from app.models import Base\n\n\nclass Mirror(Base):\n"
        + "".join(f"    {name}: int\n" for name in _FIELDS)
        + f"\n    @classmethod\n    def of(cls, src):\n        return {_copy('cls')}\n"
    )
    [message] = _check(project, "app/mirror.py", body)
    assert message.startswith("`Mirror(...)` copies 6 fields one by one from `src`")
    assert "`Mirror.model_validate(src, from_attributes=True)`" in message


def test_skips_tests(project: Path) -> None:
    body = f"from app.models import Target\n\n\ndef test_copy(src):\n    assert {_copy('Target')}\n"
    assert _check(project, "tests/test_copy.py", body) == []


def test_deep_expressions_do_not_recurse(project: Path) -> None:
    body = "from app.models import Target\n\n\nvalue: " + " | ".join(f"T{index}" for index in range(3001)) + "\n"
    assert _check(project, "app/deep.py", body) == []
