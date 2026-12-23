from dataclasses import replace
from pathlib import Path

import pytest

from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Fix
from sarj_python_lint.rules.no_mutable_field_on_frozen_model import NoMutableFieldOnFrozenModel


_PATH = Path("app/report.py")
_MODEL = """\
from collections.abc import Collection, Sequence
from typing import AbstractSet, Annotated
from pydantic import BaseModel, ConfigDict, Field


class Report(BaseModel):
    model_config = ConfigDict(frozen=True)
"""
_DATACLASS = """\
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import AbstractSet


@dataclass(frozen=True)
class Report:
"""


def _fixes(source: str) -> tuple[Fix, ...]:
    (finding,) = NoMutableFieldOnFrozenModel().check(_PATH, source)
    return finding.fixes


@pytest.mark.parametrize(
    ("header", "before", "after"),
    [
        pytest.param(
            _MODEL,
            "issues: Sequence[str] = Field(default_factory=list[str], max_length=3)",
            "issues: Sequence[str] = Field(default_factory=tuple[str, ...], max_length=3)",
            id="typed-factory",
        ),
        pytest.param(
            _MODEL,
            "issues: Sequence[str] = Field(\n        default_factory=list[\n            str  # why\n        ],\n    )",
            "issues: Sequence[str] = Field(\n        default_factory=tuple[\n            str, ...  # why\n        ],\n    )",
            id="multiline-factory-keeps-its-comment",
        ),
        pytest.param(
            _MODEL,
            "issues: Sequence[str] | None = Field(default_factory=list)",
            "issues: Sequence[str] | None = Field(default_factory=tuple)",
            id="bare-factory",
        ),
        pytest.param(
            _MODEL,
            "issues: Annotated[Sequence[str], Field(max_length=3)] = []",
            "issues: Annotated[Sequence[str], Field(max_length=3)] = ()",
            id="list-literal",
        ),
        pytest.param(_MODEL, "issues: Collection[str] = list()", "issues: Collection[str] = ()", id="list-call"),
        pytest.param(_MODEL, "issues: Sequence[str] = Field([])", "issues: Sequence[str] = Field(())", id="positional"),
        pytest.param(
            _MODEL,
            "issues: Sequence[str] = Field(default=[])",
            "issues: Sequence[str] = Field(default=())",
            id="keyword",
        ),
        pytest.param(
            _MODEL,
            "tags: AbstractSet[str] = Field(default_factory=set[str])",
            "tags: AbstractSet[str] = Field(default_factory=frozenset[str])",
            id="set-factory",
        ),
        pytest.param(_MODEL, "tags: AbstractSet[str] = set()", "tags: AbstractSet[str] = frozenset()", id="set-call"),
        pytest.param(
            _DATACLASS,
            "issues: Sequence[str] = field(default_factory=list[str])",
            "issues: Sequence[str] = field(default_factory=tuple[str, ...])",
            id="dataclass-list",
        ),
        pytest.param(
            _DATACLASS,
            "tags: AbstractSet[str] = field(default_factory=set)",
            "tags: AbstractSet[str] = field(default_factory=frozenset)",
            id="dataclass-set",
        ),
    ],
)
def test_suggests_an_immutable_empty_default(header: str, before: str, after: str) -> None:
    source = f"{header}    {before}\n"
    (fix,) = _fixes(source)
    assert fix.safety is AutofixPolicy.SUGGESTION
    fixed = apply_fixes(source, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert fixed == f"{header}    {after}\n"
    assert NoMutableFieldOnFrozenModel().check(_PATH, fixed) == []


def test_offers_no_fix_it_cannot_prove(subtests: pytest.Subtests) -> None:
    for case, header, field in [
        ("list-with-items", _MODEL, 'issues: Sequence[str] = ["late"]'),
        ("set-with-items", _MODEL, 'tags: AbstractSet[str] = {"late"}'),
        ("comment-in-the-list", _MODEL, "issues: Sequence[str] = [\n        # none yet\n    ]"),
        ("mutable-annotation", _MODEL, "issues: list[str] = Field(default_factory=list)"),
        ("qualified", f"import builtins\n{_MODEL}", "issues: Sequence[str] = Field(default_factory=builtins.list)"),
        (
            "imported-tuple",
            f"from app.shapes import tuple\n{_MODEL}",
            "issues: Sequence[str] = Field(default_factory=list)",
        ),
        ("tuple-is-a-field", _MODEL, "tuple: int\n    issues: Sequence[str] = Field(default_factory=list)"),
        ("nested-mutable-items", _MODEL, "issues: Sequence[list[str]] = []"),
        ("nested-factory", _DATACLASS, "issues: Sequence[list[str]] = field(default_factory=list[list[str]])"),
        (
            "tuple-is-a-type-parameter",
            _MODEL.replace("class Report(", "class Report[tuple]("),
            "issues: Sequence[str] = Field(default_factory=list)",
        ),
        (
            "tuple-is-a-type-variable-tuple",
            _MODEL.replace("class Report(", "class Report[*tuple]("),
            "issues: Sequence[str] = Field(default_factory=list)",
        ),
        (
            "tuple-is-a-parameter-specification",
            _MODEL.replace("class Report(", "class Report[**tuple]("),
            "issues: Sequence[str] = Field(default_factory=list)",
        ),
        (
            "list-imported-as-set",
            f"from builtins import list as set\n{_MODEL}",
            "issues: Sequence[str] = Field(default_factory=set)",
        ),
        ("set-imported-as-list", f"from builtins import set as list\n{_MODEL}", "tags: AbstractSet[str] = list()"),
        (
            "mapping",
            _DATACLASS.replace("import Sequence", "import Mapping"),
            "counts: Mapping[str, int] = field(default_factory=dict)",
        ),
    ]:
        with subtests.test(case):
            assert _fixes(f"{header}    {field}\n") == ()


def test_bulk_fix_never_applies_the_suggestion() -> None:
    source = f"{_MODEL}    issues: Sequence[str] = Field(default_factory=list[str])\n"
    assert fix_source(_PATH, source, rule_ids=(NoMutableFieldOnFrozenModel.id,)) == source
