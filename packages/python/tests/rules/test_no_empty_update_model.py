from pathlib import Path
from textwrap import dedent

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules import REGISTRY
from sarj_python_lint.rules.no_empty_update_model import NoEmptyUpdateModel


_PATH = Path("app/projects.py")
_IMPORTS = """\
from typing import Annotated, Self
import pydantic
from fastapi import APIRouter, Body, HTTPException
from pydantic import MISSING, AfterValidator, BaseModel, Field, model_validator
router = APIRouter()
"""
_MODEL = """\
class UpdateProject(BaseModel):
    name: str | MISSING = MISSING
"""
_CONSUMER = "async def update(changes: UpdateProject) -> None: ...\n"


def _flagged(body: str, path: Path = _PATH) -> list[str]:
    source = _IMPORTS + dedent(body)
    found = NoEmptyUpdateModel().check(path, source)
    assert all(issue.severity is Severity.WARNING and not issue.fixes for issue in found)
    return [source.splitlines()[issue.line - 1].strip() for issue in found]


def test_documented_examples() -> None:
    verify_native_rule(NoEmptyUpdateModel, analyze)


@pytest.mark.parametrize("example", ["update-model-requires-a-change", "handler-receives-a-change"])
def test_recommended_code_passes_every_python_rule(example: str, tmp_path: Path) -> None:
    documentation = NoEmptyUpdateModel.documentation
    assert documentation is not None
    documented = documentation.examples[example]
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\nrequires-python = ">=3.14"\n')
    paths = [tmp_path / name for name in documented.files]
    for path, source in zip(paths, documented.files.values(), strict=True):
        path.parent.mkdir(exist_ok=True)
        path.write_text(source)

    assert analyze(list(REGISTRY), paths) == []


@pytest.mark.parametrize(
    "consumer",
    [
        pytest.param(_CONSUMER, id="update-function"),
        pytest.param("async def _patch_project(changes: UpdateProject): ...\n", id="private-verb-prefix"),
        pytest.param("async def update_many(changes: list[tuple[str, UpdateProject]]): ...\n", id="bulk"),
        pytest.param("async def edit(*, changes: 'UpdateProject | None'): ...\n", id="quoted-keyword-only"),
        pytest.param(
            "@router.patch('/p')\nasync def rename(body: Annotated[UpdateProject, Body()]): ...\n", id="patch-route"
        ),
    ],
)
def test_reports_model_received_as_update(consumer: str) -> None:
    assert _flagged(_MODEL + consumer) == ["class UpdateProject(BaseModel):"]


@pytest.mark.parametrize(
    "model",
    [
        pytest.param("class UpdateProject(pydantic.BaseModel):\n    name: str = pydantic.MISSING\n", id="qualified"),
        pytest.param(
            "class UpdateProject(BaseModel):\n    name: str = Field(default=MISSING)\n    size: int = Field(MISSING)\n",
            id="field-default",
        ),
        pytest.param(
            "class Base(BaseModel):\n    pass\nclass UpdateProject(Base):\n    name: str = MISSING\n",
            id="unvalidated-base",
        ),
    ],
)
def test_reports_omittable_field_forms(model: str) -> None:
    assert len(_flagged(model + _CONSUMER)) == 1


_OTHER_MODELS = {
    "never-received": (_MODEL),
    "read-despite-name": (_MODEL + "async def list_projects(matching: UpdateProject): ...\n"),
    "validated-parameter": (_MODEL + "def update(changes: Annotated[UpdateProject, AfterValidator(check)]): ...\n"),
    "required-field": ("class UpdateProject(BaseModel):\n    id: str\n    name: str | MISSING = MISSING\n" + _CONSUMER),
    "none-may-mean-omitted": ("class UpdateProject(BaseModel):\n    name: str | None = None\n" + _CONSUMER),
    "no-fields": ("class UpdateProject(BaseModel):\n    pass\n" + _CONSUMER),
    "inherited-required-field": (
        "class Base(BaseModel):\n    id: str\nclass UpdateProject(Base):\n    name: str = MISSING\n" + _CONSUMER
    ),
    "unresolved-base": ("from vendor import Base\nclass UpdateProject(Base):\n    name: str = MISSING\n" + _CONSUMER),
    "class-decorator": ("from vendor import min_fields_set\n@min_fields_set(1)\n" + _MODEL + _CONSUMER),
    "post-init": (_MODEL + "    def model_post_init(self, context: object) -> None: ...\n" + _CONSUMER),
    "not-pydantic": ("class UpdateProject:\n    name: str = MISSING\n" + _CONSUMER),
    "shadowed-sentinel": ("MISSING = object()\nclass UpdateProject(BaseModel):\n    name: str = MISSING\n" + _CONSUMER),
}


def test_ignores_models_that_are_not_empty_updates(subtests: pytest.Subtests) -> None:
    for name, body in _OTHER_MODELS.items():
        with subtests.test(name):
            assert _flagged(body) == []


@pytest.mark.parametrize(
    "check",
    [
        pytest.param("    if not body.model_fields_set:\n", id="falsy"),
        pytest.param("    if body.model_fields_set == set():\n", id="equals-empty-set"),
        pytest.param("    if len(body.model_fields_set) == 0:\n", id="zero-length"),
        pytest.param("    if not body.model_dump(mode='json', exclude_unset=True):\n", id="dump"),
        pytest.param("    fields = body.model_fields_set\n    if not fields:\n", id="local-set"),
        pytest.param("    values = body.model_dump(exclude_unset=True)\n    if not values:\n", id="local-dump"),
    ],
)
def test_reports_refusal_of_an_empty_parameter(check: str) -> None:
    body = f"def rename(body: Rename) -> None:\n{check}        raise HTTPException(422)\n    save(body)\n"
    assert _flagged(body) == [check.splitlines()[-1].strip()]


_OTHER_CHECKS = {
    "empty-value-is-valid": (
        "def apply(override: Override, base: Base):\n    if not override.model_fields_set:\n        return base\n"
    ),
    "model-validator": (
        "class Change(BaseModel):\n    @model_validator(mode='after')\n    def check(self) -> Self:\n"
        "        if not self.model_fields_set:\n            raise ValueError\n        return self\n"
    ),
    "reusable-validator": (
        "def require_change(body: Change) -> Change:\n    if not body.model_fields_set:\n"
        "        raise ValueError\n    return body\n"
    ),
    "some-fields-do-not-count": (
        "def rename(body: Change):\n    if not body.model_fields_set - {'version'}:\n        raise ValueError\n"
    ),
    "nulls-do-not-count": (
        "def rename(body: Change):\n    if not body.model_dump(exclude_unset=True, exclude_none=True):\n"
        "        raise ValueError\n"
    ),
    "one-field-required": (
        "def rename(body: Change):\n    if 'name' not in body.model_fields_set:\n        raise ValueError\n"
    ),
    "not-a-parameter": (
        "def read():\n    reply = fetch()\n    if not reply.model_fields_set:\n        raise ValueError\n"
    ),
}


def test_ignores_checks_the_model_cannot_replace(subtests: pytest.Subtests) -> None:
    for name, body in _OTHER_CHECKS.items():
        with subtests.test(name):
            assert _flagged(body) == []


def test_reports_refusal_when_the_dump_is_extended_afterwards() -> None:
    body = (
        "def rename(body: Rename) -> None:\n    values = body.model_dump(exclude_unset=True)\n    if not values:\n"
        "        raise HTTPException(422)\n    values['updated_at'] = now()\n    save(values)\n"
    )
    assert _flagged(body) == ["if not values:"]


def test_ignores_test_files() -> None:
    assert _flagged(_MODEL + _CONSUMER, Path("tests/test_projects.py")) == []


def test_model_is_judged_by_consumers_in_other_modules(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    package = tmp_path / "app"
    package.mkdir()
    sources = {
        "__init__.py": "",
        "base.py": "from pydantic import BaseModel\nclass Schema(BaseModel):\n    pass\n",
        "models.py": (
            "from pydantic import MISSING\nfrom app.base import Schema\n"
            "class UpdateProject(Schema):\n    name: str | MISSING = MISSING\n"
            "class ProjectFilter(Schema):\n    name: str | MISSING = MISSING\n"
        ),
        "store.py": (
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from app.models import ProjectFilter, UpdateProject\n"
            "class Store:\n    async def update(self, changes: UpdateProject): ...\n"
            "    async def list(self, matching: ProjectFilter): ...\n"
        ),
    }
    for name, source in sources.items():
        (package / name).write_text(source)

    found = analyze(["no-empty-update-model"], sorted(package.iterdir()))

    assert [(issue.path.name, issue.line) for issue in found] == [("models.py", 3)]
