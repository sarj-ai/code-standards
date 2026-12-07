from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_field_by_field_model_copy import NoFieldByFieldModelCopy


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
    verify_native_rule(NoFieldByFieldModelCopy, analyze)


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
