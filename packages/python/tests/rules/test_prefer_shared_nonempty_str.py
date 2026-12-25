import importlib.util
from pathlib import Path

import pydantic
import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_shared_nonempty_str import PreferSharedNonemptyStr


_HEADER = "from typing import Annotated\nimport pydantic\nfrom pydantic import BaseModel, Field, StringConstraints, field_validator\n"


def test_documented_examples() -> None:
    verify_native_rule(PreferSharedNonemptyStr, analyze)


def test_lone_min_length_on_str_fields(subtests: pytest.Subtests) -> None:
    for declaration, expected in [
        ("phone_number: str = Field(min_length=1)", 1),
        ("phrase: str = Field(min_length=1, description='spoken phrase')", 1),
        ("phrase: Annotated[str, Field(min_length=1)]", 1),
        ("phrase: Annotated[str, StringConstraints(min_length=1)] | None = None", 1),
        ("phrase: Annotated[str, pydantic.StringConstraints(min_length=1)]", 1),
        ("phrase: str = Field(min_length=1, max_length=40)", 0),
        ("phrase: str = Field(min_length=1, pattern=r'\\S')", 0),
        ("phrase: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]", 0),
        ("phrase: str = Field(min_length=2)", 0),
        ("phrase: str", 0),
        ("phrases: list[str] = Field(min_length=1)", 0),
        ("count: int = Field(ge=1)", 0),
    ]:
        with subtests.test(declaration=declaration, expected=expected):
            source = _HEADER + "class Message(BaseModel):\n    " + declaration + "\n"
            diagnostics = PreferSharedNonemptyStr().check(Path("app/models.py"), source)
            assert [item.severity for item in diagnostics] == [Severity.ERROR] * expected


def test_shared_alias_is_reused_in_multiple_models() -> None:
    source = (
        _HEADER
        + "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n"
        + "class Bounded(BaseModel):\n"
        + "    title: str = Field(min_length=1, max_length=80)\n"
        + "class Message(BaseModel):\n"
        + "    text: str = Field(min_length=1)\n"
        + "class Transcript(BaseModel):\n"
        + "    spoken: str | None = Field(default=None, min_length=1)\n"
    )
    diagnostics = PreferSharedNonemptyStr().check(Path("app/models.py"), source)
    assert len(diagnostics) == 2
    fixed = apply_fixes(source, [fix for diagnostic in diagnostics for fix in diagnostic.fixes])
    assert fixed == source.replace("text: str = Field(min_length=1)", "text: NonEmptyStr").replace(
        "spoken: str | None = Field(default=None, min_length=1)", "spoken: NonEmptyStr | None = Field(default=None)"
    )


def test_an_alias_that_adds_a_schema_definition_has_no_fix(tmp_path: Path) -> None:
    alias = "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n"
    model = "class Message(BaseModel):\n    text: str = Field(min_length=1)\n"
    [plain] = PreferSharedNonemptyStr().check(Path("app/models.py"), _HEADER + alias + model)
    [typed] = PreferSharedNonemptyStr().check(Path("app/models.py"), f"{_HEADER}type {alias}{model}")
    assert (bool(plain.fixes), typed.fixes) == (True, ())
    rewritten = "class Message(BaseModel):\n    text: NonEmptyStr\n"
    before = _load_model(tmp_path, "before", _HEADER + model).model_json_schema()
    assert _load_model(tmp_path, "plain", _HEADER + alias + rewritten).model_json_schema() == before
    assert "$defs" in _load_model(tmp_path, "typed", f"{_HEADER}type {alias}{rewritten}").model_json_schema()


def test_field_with_its_own_validator_is_left_alone() -> None:
    source = (
        _HEADER
        + "class Message(BaseModel):\n    phrase: str = Field(min_length=1)\n"
        + "    @field_validator('phrase')\n    @classmethod\n    def _strip(cls, value: str) -> str:\n        return value.strip()\n"
    )
    assert PreferSharedNonemptyStr().check(Path("app/models.py"), source) == []


def test_optional_text_under_a_lone_constraint_has_no_fix(subtests: pytest.Subtests) -> None:
    alias = "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n"
    for declaration, fixed in (
        ("text: Annotated[str | None, Field(min_length=1)] = None", False),
        ("text: Annotated[str | None, StringConstraints(min_length=1)]", False),
        ("text: Annotated[str, Field(min_length=1)] | None = None", True),
    ):
        with subtests.test(declaration):
            source = f"{_HEADER}{alias}class Message(BaseModel):\n    {declaration}\n"
            [item] = PreferSharedNonemptyStr().check(Path("app/models.py"), source)
            assert bool(item.fixes) is fixed


def test_message_names_the_shared_alias_found_by_structure(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "text.py").write_text(
        "from typing import Annotated\nimport pydantic\nRequiredText = Annotated[str, pydantic.Field(min_length=1)]\n",
        encoding="utf-8",
    )
    model = tmp_path / "app" / "models.py"
    model.write_text(_HEADER + "class Message(BaseModel):\n    phrase: str = Field(min_length=1)\n", encoding="utf-8")
    [item] = [entry for entry in analyze([PreferSharedNonemptyStr.id], [model]) if entry.code == "SARJ645"]
    assert "shared `RequiredText` from `app.text`" in item.message


@pytest.mark.parametrize(
    "declaration",
    [
        "variable_id: str = Field(min_length=1)",
        "expected: Annotated[str, pydantic.BeforeValidator(lambda x: x.strip())] = Field(min_length=1)",
        "phone_number: str = Field(min_length=1)",
        "token: str = Field(min_length=1, repr=False)",
    ],
    ids=["identifier", "transforming-validator", "named-type-exists", "credential"],
)
def test_fields_owned_by_other_types_are_left_alone(declaration: str) -> None:
    source = (
        _HEADER
        + "PhoneNumber = Annotated[str, pydantic.AfterValidator(str.strip)]\nclass Message(BaseModel):\n    "
        + declaration
        + "\n"
    )
    assert PreferSharedNonemptyStr().check(Path("app/models.py"), source) == []


def _load_model(directory: Path, name: str, source: str) -> type[pydantic.BaseModel]:
    path = directory / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    namespace: dict[str, object] = vars(module)
    model = namespace["Message"]
    assert isinstance(model, type)
    assert issubclass(model, pydantic.BaseModel)
    return model


def _accepts(model: type[pydantic.BaseModel], payload: dict[str, object]) -> bool:
    try:
        model.model_validate(payload)
    except pydantic.ValidationError:
        return False
    return True


@pytest.mark.parametrize(
    ("declaration", "fixed"),
    [
        ("phrase: str = Field(min_length=1)", "phrase: NonEmptyStr"),
        (
            "phrase: str = Field(min_length=1, description='Spoken')",
            "phrase: NonEmptyStr = Field(description='Spoken')",
        ),
        ("phrase: Annotated[str, Field(min_length=1)]", "phrase: NonEmptyStr"),
        ("phrase: Annotated[str, StringConstraints(min_length=1)] | None = None", "phrase: NonEmptyStr | None = None"),
        ("phrase: str = Field('hello', min_length=1)", "phrase: NonEmptyStr = Field('hello')"),
    ],
)
def test_alias_fix_keeps_validation_and_json_schema(tmp_path: Path, declaration: str, fixed: str) -> None:
    header = _HEADER + "NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\nclass Message(BaseModel):\n    "
    source = header + declaration + "\n"
    [diagnostic] = PreferSharedNonemptyStr().check(Path("app/models.py"), source)
    repaired = apply_fixes(source, diagnostic.fixes)
    assert repaired == header + fixed + "\n"
    before = _load_model(tmp_path, "before", source)
    after = _load_model(tmp_path, "after", repaired)
    assert after.model_json_schema() == before.model_json_schema()
    values = ("", " ", "text")
    assert [_accepts(after, {"phrase": value}) for value in values] == [
        _accepts(before, {"phrase": value}) for value in values
    ]


def _bound_alias_finding(tmp_path: Path, imports: str) -> Diagnostic:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "text.py").write_text(
        "from typing import Annotated\nimport pydantic\nNonEmptyStr = Annotated[str, pydantic.StringConstraints(min_length=1)]\n",
        encoding="utf-8",
    )
    model = tmp_path / "app" / "models.py"
    model.write_text(
        _HEADER + imports + "class Message(BaseModel):\n    phrase: str = Field(min_length=1)\n", encoding="utf-8"
    )
    [item] = [entry for entry in analyze([PreferSharedNonemptyStr.id], [model]) if entry.code == "SARJ645"]
    return item


def test_alias_the_module_does_not_bind_has_no_fix(tmp_path: Path) -> None:
    item = _bound_alias_finding(tmp_path, "")
    assert item.fixes == ()


def test_imported_alias_is_used_by_the_fix(tmp_path: Path) -> None:
    imports = "from app.text import NonEmptyStr\n"
    item = _bound_alias_finding(tmp_path, imports)
    source = _HEADER + imports + "class Message(BaseModel):\n    phrase: str = Field(min_length=1)\n"
    assert apply_fixes(source, item.fixes) == _HEADER + imports + "class Message(BaseModel):\n    phrase: NonEmptyStr\n"


def test_aliased_imported_alias_is_used_by_the_fix(tmp_path: Path) -> None:
    imports = "from app.text import NonEmptyStr as RequiredText\n"
    item = _bound_alias_finding(tmp_path, imports)
    source = _HEADER + imports + "class Message(BaseModel):\n    phrase: str = Field(min_length=1)\n"
    assert (
        apply_fixes(source, item.fixes) == _HEADER + imports + "class Message(BaseModel):\n    phrase: RequiredText\n"
    )


def test_wildcard_field_validator_leaves_fields_alone() -> None:
    source = (
        _HEADER
        + "class Message(BaseModel):\n    phrase: str = Field(min_length=1)\n"
        + "    @field_validator('*')\n    @classmethod\n    def _strip_all(cls, value: str) -> str:\n        return value.strip()\n"
    )
    assert PreferSharedNonemptyStr().check(Path("app/models.py"), source) == []


def test_bool_min_length_is_not_treated_as_int_one() -> None:
    source = _HEADER + "class Message(BaseModel):\n    phrase: str = Field(min_length=True)\n"
    assert PreferSharedNonemptyStr().check(Path("app/models.py"), source) == []


_ALIAS = "from typing import Annotated\nimport pydantic\nNonEmptyStr = Annotated[str, pydantic.StringConstraints(min_length=1)]\n"


def _workspace_message(tmp_path: Path, alias_path: str, model_package: str) -> str:
    (tmp_path / "pyproject.toml").write_text('[tool.uv.workspace]\nmembers = ["core", "server"]\n', encoding="utf-8")
    for name, dependencies in (("core", "[]"), ("server", '["core"]')):
        (tmp_path / name / name).mkdir(parents=True)
        (tmp_path / name / name / "__init__.py").write_text("", encoding="utf-8")
        (tmp_path / name / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\ndependencies = {dependencies}\n', encoding="utf-8"
        )
    alias = tmp_path / alias_path
    alias.parent.mkdir(parents=True, exist_ok=True)
    alias.write_text(_ALIAS, encoding="utf-8")
    model = tmp_path / model_package / model_package / "models.py"
    model.write_text(_HEADER + "class Message(BaseModel):\n    phrase: str = Field(min_length=1)\n", encoding="utf-8")
    [item] = [entry for entry in analyze([PreferSharedNonemptyStr.id], [model]) if entry.code == "SARJ645"]
    return item.message


@pytest.mark.parametrize(
    ("alias_path", "model_package", "expected"),
    [
        ("server/server/text.py", "core", "Declare one shared"),
        ("core/core/text.py", "server", "shared `NonEmptyStr` from `core.text`"),
        ("server/server/scripts/load.py", "server", "Declare one shared"),
    ],
    ids=["higher-package", "declared-dependency", "script"],
)
def test_message_names_only_an_importable_alias(
    tmp_path: Path, alias_path: str, model_package: str, expected: str
) -> None:
    assert expected in _workspace_message(tmp_path, alias_path, model_package)
