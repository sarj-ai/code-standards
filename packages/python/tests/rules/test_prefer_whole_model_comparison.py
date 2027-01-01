from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_whole_model_comparison import PreferWholeModelComparison


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_STORE: Final = (
    "from dataclasses import dataclass\nfrom pydantic import BaseModel\n\n\n"
    "class NewUser(BaseModel):\n    name: str\n    email: str\n\n\n"
    "class User(NewUser):\n    id: int\n\n    @property\n    def label(self) -> str:\n        return self.name\n\n\n"
    "@dataclass\nclass Row:\n    id: int\n    name: str\n\n\n"
    "class Tag(BaseModel):\n    id: int\n    text: str\n\n    def __eq__(self, other: object) -> bool: ...\n\n\n"
    "def read_row() -> Row: ...\n\n\n"
    "class UserStore:\n"
    "    async def create(self, user: NewUser) -> User: ...\n"
    "    async def get(self, user_id: int) -> User | None: ...\n"
    "    async def tag(self) -> Tag: ...\n"
)
_TWO_FIELDS: Final = "assert found.id == created.id\nassert found.email == created.email"


def _findings(root: Path, body: str, *, name: str = "tests/test_users.py", test: str = "test_read") -> list[Diagnostic]:
    indented = "".join(f"    {line}\n" for line in body.splitlines())
    sources = {
        "app/__init__.py": "",
        "app/users.py": _STORE,
        name: (
            "from app.users import NewUser, Row, User, UserStore, read_row\n\n\n"
            f"async def {test}(store: UserStore, user: NewUser, other: User) -> None:\n"
            f"    created = await store.create(user)\n    found = await store.get(created.id)\n{indented}"
        ),
    }
    for path, source in sources.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    return analyze([PreferWholeModelComparison.id], [root / path for path in sources])


def test_two_fields_of_a_stored_record_are_reported_once(tmp_path: Path) -> None:
    [finding] = _findings(tmp_path, _TWO_FIELDS)

    assert (finding.line, finding.message) == (
        7,
        (
            "These assertions compare 2 fields of `found` with `created`; a change in a field that no assertion names goes unnoticed. "
            "Compare the whole record: `assert found == created.model_copy(update={...})`, naming only the fields that changed."
        ),
    )


@pytest.mark.parametrize(
    "body",
    [
        "assert found is not None\n" + _TWO_FIELDS,
        'assert found.id == created.id\nassert found.name == "Sara"\nassert found.email == created.email',
        "assert found.id == created.id\nassert created.email == found.email",
        "assert found.id is created.id\nassert found.email == created.email",
        "if found:\n    assert found.id == created.id\n    assert found.email == created.email",
        "assert other.id == created.id\nassert other.email == created.email",
    ],
    ids=[
        "after-a-none-check",
        "around-a-literal-check",
        "either-side-first",
        "identity",
        "in-a-branch",
        "parameter",
    ],
)
def test_the_form_of_the_assertions_does_not_matter(tmp_path: Path, body: str) -> None:
    assert len(_findings(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "assert found == created",
        'assert found == created.model_copy(update={"name": "Sara"})',
        "assert found.id == created.id",
        "assert found.id == created.id\nassert found.id == created.id",
        "assert found.id == created.id\nassert found.name != created.name",
        "assert found.id == created.id\nassert found.name == created.email",
        "assert found.name == user.name\nassert found.email == user.email",
        "assert found.id == created.id\nassert found.label == created.label",
        'assert found.id == created.id, "same row"\nassert found.email == created.email',
        "assert found.id == created.id\nfound = await store.get(1)\nassert found.email == created.email",
        "first, second = read_row(), read_row()\nassert first.id == second.id\nassert first.name == second.name",
        "first = read_row()\nsecond = read_row()\nassert first.id == second.id\nassert first.name == second.name",
        f"{_TWO_FIELDS}\nassert found == created",
        'assert found.id == created.id\ncreated.name = "Sara"\nassert found.email == created.email',
        "first = await store.tag()\nsecond = await store.tag()\nassert first.id == second.id\nassert first.text == second.text",
        "assert found.id == unknown.id\nassert found.email == unknown.email",
    ],
    ids=[
        "whole-record",
        "whole-record-with-a-change",
        "one-field",
        "one-field-twice",
        "a-field-that-differs",
        "two-different-fields",
        "input-of-another-model",
        "property",
        "message",
        "read-again-in-between",
        "unpacked-values",
        "dataclass",
        "whole-record-as-well",
        "changed-in-between",
        "own-equality",
        "unknown-value",
    ],
)
def test_other_assertions_are_not_reported(tmp_path: Path, body: str) -> None:
    assert _findings(tmp_path, body) == []


def test_helpers_and_product_code_are_not_reported(tmp_path: Path) -> None:
    assert _findings(tmp_path, _TWO_FIELDS, test="check_read") == []
    assert _findings(tmp_path, _TWO_FIELDS, name="app/checks.py") == []
