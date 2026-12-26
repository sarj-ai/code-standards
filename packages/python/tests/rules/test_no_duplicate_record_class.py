from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_duplicate_record_class import NoDuplicateRecordClass


_ORIGINAL = """\
import typing

import pydantic


class _RedactedIssue(pydantic.BaseModel):
    \"\"\"An issue without the submitted secret.\"\"\"

    model_config: typing.ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(extra="ignore")

    kind: str
    location: tuple[str | int, ...]
    text: str
"""
_LEAD = """\
from typing import NamedTuple

from app.ids import LeadId, RunId


class _Lead(NamedTuple):
    id: LeadId
    expected_run: RunId | None
"""
_PROBE = """\
from typing import Protocol, runtime_checkable


@runtime_checkable
class _SessionOptions(Protocol):
    intra_threads: int
    inter_threads: int

    def add_entry(self, key: str, value: str, /) -> None: ...
"""
_IMPORTED = (
    "from app.auth_routes import _RedactedIssue as RedactedIssue\n\n\ndef issues() -> list[RedactedIssue]:\n"
    "    return []\n"
)


def _project(root: Path, copy: str, original: str = _ORIGINAL) -> list[str]:
    files = {
        "pyproject.toml": '[project]\nname = "example"\n',
        "app/__init__.py": '"""Application."""\n',
        "app/ids.py": "from typing import NewType\nLeadId = NewType('LeadId', str)\nRunId = NewType('RunId', str)\n",
        "app/auth_routes.py": original,
        "app/connector_routes.py": copy,
    }
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted(item.path.relative_to(root).as_posix() for item in analyze([NoDuplicateRecordClass.id], paths))


@pytest.mark.parametrize(
    ("original", "copy"),
    [
        (_ORIGINAL, _ORIGINAL.replace("An issue without the submitted secret.", "Issue minus input.")),
        (_ORIGINAL, _ORIGINAL.replace("import pydantic\n", "import pydantic\nfrom pydantic import BaseModel\n")),
        (_LEAD, _LEAD),
        (_PROBE, _PROBE),
    ],
    ids=["docstring-differs", "same-model", "named-tuple", "protocol"],
)
def test_reports_a_class_repeated_in_another_module(tmp_path: Path, original: str, copy: str) -> None:
    assert _project(tmp_path, copy, original) == ["app/connector_routes.py"]


@pytest.mark.parametrize(
    "copy",
    [
        _ORIGINAL.replace("    text: str\n", "    text: str\n    hint: str | None = None\n"),
        _ORIGINAL.replace("text: str", "text: bytes"),
        _ORIGINAL.replace("_RedactedIssue", "_SafeIssue"),
        _ORIGINAL.replace('extra="ignore"', 'extra="forbid"'),
        _ORIGINAL.replace("pydantic.BaseModel", "pydantic.BaseModel, frozen=True"),
        _IMPORTED,
        "from app.auth_routes import TIMEOUT\n" + _ORIGINAL,
    ],
    ids=["extra-field", "annotation-differs", "name-differs", "config-differs", "class-keyword", "imported", "mirror"],
)
def test_keeps_classes_that_are_not_copies(tmp_path: Path, copy: str) -> None:
    assert _project(tmp_path, copy) == []


_TERMS = """\
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field

LIMIT = 100
type Tenor = Literal[30, 60]
Label = Annotated[str, Field(max_length=LIMIT)]


class _Wire:
    strict = True


@dataclass(frozen=True, slots=True)
class Terms(_Wire):
    tenor: Tenor
    label: Label

    def text(self) -> str:
        \"\"\"Render the terms.\"\"\"
        return f"{self.label} {self.tenor}"
"""
_KEYWORD = _ORIGINAL.replace("pydantic.BaseModel", "pydantic.BaseModel, frozen=True, strict=True")
_GENERIC = "from typing import NamedTuple\n\n\nclass Page[T](NamedTuple):\n    items: list[T]\n    total: int\n"


@pytest.mark.parametrize(
    ("original", "copy"),
    [
        (_KEYWORD, _KEYWORD.replace("frozen=True, strict=True", "strict=True, frozen=True")),
        (_GENERIC, _GENERIC),
        (_GENERIC, _GENERIC + "\n\ndef total() -> int:\n    return 0\n"),
        (_TERMS, _TERMS.replace("Render the terms.", "Show them.")),
        (_TERMS, _TERMS.replace("max_length=LIMIT", "max_length=100").replace("type Tenor =", "Tenor =")),
        (
            _TERMS,
            _TERMS.replace("type Tenor = Literal[30, 60]\n", "").replace(
                "LIMIT = 100\n", "from app.auth_routes import Tenor\nLIMIT = 100\n"
            ),
        ),
    ],
    ids=[
        "class-keywords",
        "type-parameters",
        "field-name-is-a-function",
        "method-docstring",
        "inlined-constant",
        "imported-alias",
    ],
)
def test_follows_names_to_their_definitions(tmp_path: Path, original: str, copy: str) -> None:
    assert _project(tmp_path, copy, original) == ["app/connector_routes.py"]


@pytest.mark.parametrize(
    ("original", "copy"),
    [
        (_KEYWORD, _KEYWORD.replace("strict=True", "strict=False")),
        (_GENERIC, _GENERIC.replace("Page[T]", "Page[T: str]")),
        (_TERMS, _TERMS.replace("Literal[30, 60]", "Literal[30, 90]")),
        (_TERMS, _TERMS.replace("LIMIT = 100", "LIMIT = 200")),
        (_TERMS, _TERMS.replace("strict = True", "strict = False")),
        (_TERMS, _TERMS.replace("{self.label} ", "{self.label}: ")),
        (_TERMS, _TERMS.replace("LIMIT = 100", "LIMIT = 100.0")),
        (
            _TERMS,
            _TERMS.replace("type Tenor = Literal[30, 60]", "type Tenor = Other\ntype Other = Tenor"),
        ),
        (
            _TERMS.replace("type Tenor = Literal[30, 60]", "from decimal import Decimal as Tenor"),
            _TERMS.replace("type Tenor = Literal[30, 60]", "type Tenor = Other\ntype Other = Tenor"),
        ),
    ],
    ids=[
        "class-keyword",
        "type-bound",
        "alias",
        "constant",
        "base",
        "method",
        "constant-type",
        "cyclic-alias",
        "cyclic-alias-of-import",
    ],
)
def test_keeps_same_named_classes_whose_names_mean_different_things(tmp_path: Path, original: str, copy: str) -> None:
    assert _project(tmp_path, copy, original) == []


def test_compares_mutually_recursive_records(tmp_path: Path) -> None:
    source = (
        "from __future__ import annotations\nfrom typing import NamedTuple\n\n\n"
        "class Tree(NamedTuple):\n    leaf: Leaf | None\n    size: int\n\n\n"
        "class Leaf(NamedTuple):\n    parent: Tree\n    size: int\n"
    )
    assert _project(tmp_path, source, source) == ["app/connector_routes.py"] * 2
    assert _project(tmp_path, source.replace("parent: Tree", "owner: Tree"), source) == []


_CLIENT = "from typing import NamedTuple\n{}\n\n\nclass Record(NamedTuple):\n    client: {}\n    size: int\n"


@pytest.mark.parametrize(
    ("original", "copy"),
    [
        (_CLIENT.format("from httpx import Client", "Client"), _CLIENT.format("from redis import Client", "Client")),
        (_CLIENT.format("import httpx as api", "api"), _CLIENT.format("import redis as api", "api")),
        (_CLIENT.format("", "int"), _CLIENT.format("from numpy import int", "int")),
        (_ORIGINAL, _ORIGINAL.replace("import pydantic\n", "from pydantic import v1 as pydantic\n")),
        (
            _CLIENT.format("", "int") + "\n    def text(self, limit: int) -> int:\n        return limit\n",
            _CLIENT.format("limit = 3", "int") + "\n    def text(self, limit: int) -> int:\n        return 3\n",
        ),
    ],
    ids=["imported-type", "imported-module", "builtin", "base", "parameter"],
)
def test_keeps_classes_that_use_different_imports(tmp_path: Path, original: str, copy: str) -> None:
    assert _project(tmp_path, copy, original) == []


_TIMED = "from typing import NamedTuple\n{}\n\n\nclass Record(NamedTuple):\n    lead: {}\n    limit: object = {}\n"


@pytest.mark.parametrize(
    ("original", "copy"),
    [
        (
            _TIMED.format("from datetime import timezone", "int", "timezone.utc"),
            _TIMED.format("import datetime as dt", "int", "dt.timezone.utc"),
        ),
        (
            _TIMED.format("from app.ids import LeadId", "LeadId", "1"),
            _TIMED.format("from app import ids", "ids.LeadId", "1"),
        ),
        (
            _TIMED.format("import app.ids", "app.ids.LeadId", "1"),
            _TIMED.format("from app import ids", "ids.LeadId", "1"),
        ),
        (
            _TIMED.format("class Status:\n    ACTIVE = 1", "Status", "Status.ACTIVE"),
            _TIMED.format("from app.auth_routes import Status", "Status", "Status.ACTIVE"),
        ),
    ],
    ids=["external-attribute", "first-party-module", "dotted-module", "imported-class-attribute"],
)
def test_matches_one_definition_imported_in_different_ways(tmp_path: Path, original: str, copy: str) -> None:
    assert _project(tmp_path, copy, original) == ["app/connector_routes.py"]


@pytest.mark.parametrize(
    ("aliases", "inlined"),
    [
        ("type L = list[list[L]]", ("L", "list[L]")),
        (
            "\n".join(f"type A{level} = tuple[A{level + 1}, A{level + 1}]" for level in range(60)) + "\ntype A60 = int",
            ("A0", "tuple[A1, A1]"),
        ),
    ],
    ids=["recursive", "nested"],
)
def test_compares_aliases_inlined_at_different_depths(tmp_path: Path, aliases: str, inlined: tuple[str, str]) -> None:
    original, copy = (_TIMED.format(aliases, annotation, "1") for annotation in inlined)
    assert _project(tmp_path, copy, original) == ["app/connector_routes.py"]


def test_keeps_records_that_use_differently_named_constants(tmp_path: Path) -> None:
    original = _TIMED.format("SLOW = 30.0", "int", "SLOW")
    assert _project(tmp_path, original.replace("SLOW", "FAST"), original) == []


def test_ignores_module_names_shadowed_in_a_method(tmp_path: Path) -> None:
    source = _CLIENT.format("", "int") + (
        "\n    def text(self, label: str) -> list[str]:\n        row = label\n        return [row for item in row]\n"
    )
    copy = source.replace("\n\n\nclass", "\nlabel = 1\nrow = 2\nitem = 3\n\n\nclass")
    assert _project(tmp_path, copy, source) == ["app/connector_routes.py"]


def test_compares_long_chains_and_repeated_aliases(tmp_path: Path) -> None:
    chain = "from __future__ import annotations\nfrom typing import NamedTuple\n" + "".join(
        f"\n\nclass Link{index}(NamedTuple):\n    after: Link{index + 1}\n    size: int\n" for index in range(400)
    )
    assert len(_project(tmp_path, chain, chain)) == 400
    terms = _CLIENT.format("total = " + " + ".join(["1"] * 900), "int") + "    count: int = total\n"
    assert _project(tmp_path, terms, terms) == ["app/connector_routes.py"]
    aliases = "Text = str\nFirst = list[Text]\nSecond = list[Text]"
    record = _CLIENT.format(aliases, "First") + "    other: Second\n"
    shared = record.replace(aliases, "Both = list[str]\nFirst = Both\nSecond = Both")
    assert _project(tmp_path, shared, record) == ["app/connector_routes.py"]


def test_ignores_single_field_classes(tmp_path: Path) -> None:
    single = "import pydantic\n\n\nclass _Reply(pydantic.BaseModel):\n    text: str\n"
    assert _project(tmp_path, single, single) == []


def test_ignores_copies_in_tests(tmp_path: Path) -> None:
    files = {
        "pyproject.toml": '[project]\nname = "example"\n',
        "app/__init__.py": '"""Application."""\n',
        "app/auth_routes.py": _ORIGINAL,
        "tests/test_routes.py": _ORIGINAL,
    }
    for name, source in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(source, encoding="utf-8")
    assert analyze([NoDuplicateRecordClass.id], [tmp_path / name for name in files]) == []


_ENTRY = "\n\nif __name__ == '__main__':\n    print(_RedactedIssue)\n"


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        (
            {"scripts/grade_calls/run.py": _ORIGINAL + _ENTRY, "scripts/grade_judge/run.py": _ORIGINAL + _ENTRY},
            [],
        ),
        ({"tools/audit.py": _ORIGINAL, "tools/report.py": _ORIGINAL}, ["tools/report.py"]),
        (
            {"tools/audit.py": _ORIGINAL + _ENTRY, "tools/report.py": _ORIGINAL + _ENTRY},
            ["tools/report.py"],
        ),
        (
            {
                "app/__init__.py": "",
                "app/admin_tool.py": "#!/usr/bin/env python3\n" + _ORIGINAL,
                "app/routes/__init__.py": "",
                "app/routes/issues.py": _ORIGINAL,
            },
            ["app/routes/issues.py"],
        ),
        (
            {"scripts/a/run.py": "#!/usr/bin/env python3\n" + _ORIGINAL, "scripts/b/run.py": _ORIGINAL},
            [],
        ),
        (
            {"app/__init__.py": "", "app/issues.py": _ORIGINAL, "scripts/grade_calls/run.py": _ORIGINAL + _ENTRY},
            ["scripts/grade_calls/run.py"],
        ),
        (
            {"app/__init__.py": "", "app/admin_tool.py": _ORIGINAL + _ENTRY, "app/issues.py": _ORIGINAL},
            ["app/issues.py"],
        ),
        (
            {
                "app/__init__.py": "",
                "app/issues.py": _ORIGINAL,
                "app/routes/__init__.py": "",
                "app/routes/issues.py": _ORIGINAL,
                "aaa/run.py": _ORIGINAL + _ENTRY,
            },
            ["app/routes/issues.py"],
        ),
    ],
    ids=[
        "script-entries",
        "loose-modules",
        "same-directory-entry",
        "package-shebang-source",
        "standalone-shebang-source",
        "package-source",
        "package-entry-source",
        "importable-source-after-script",
    ],
)
def test_skips_sources_a_copy_cannot_import(tmp_path: Path, files: dict[str, str], expected: list[str]) -> None:
    paths: list[Path] = []
    for name, source in {"pyproject.toml": '[project]\nname = "example"\n', **files}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(source, encoding="utf-8")
        paths.append(tmp_path / name)
    found = analyze([NoDuplicateRecordClass.id], paths)
    assert sorted(item.path.relative_to(tmp_path).as_posix() for item in found) == expected


@pytest.mark.parametrize(
    ("dependencies", "leads", "expected"),
    [
        ({}, {}, []),
        ({"worker": ["api"]}, {}, ["worker/worker/issues.py"]),
        ({"api": ["worker"]}, {}, ["worker/worker/issues.py"]),
        ({"api": ["shared"], "worker": ["shared"]}, {}, ["worker/worker/issues.py"]),
        ({}, {"worker": "import api.settings\n"}, ["worker/worker/issues.py"]),
        ({}, {"api": "import worker.settings\n"}, ["worker/worker/issues.py"]),
    ],
    ids=["unlinked", "depends", "depended-on", "shared-dependency", "copy-imports", "original-imports"],
)
def test_keeps_copies_in_unlinked_packages(
    tmp_path: Path, dependencies: dict[str, list[str]], leads: dict[str, str], expected: list[str]
) -> None:
    (tmp_path / ".git").mkdir()
    paths: list[Path] = []
    for name in ("api", "worker", "shared"):
        package = tmp_path / name / name
        package.mkdir(parents=True)
        (tmp_path / name / "pyproject.toml").write_text(
            f"[project]\nname = '{name}'\nversion = '0.1.0'\ndependencies = {dependencies.get(name, [])}\n",
            encoding="utf-8",
        )
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "settings.py").write_text("LIMIT = 1\n", encoding="utf-8")
        paths.append(package / "settings.py")
    for name in ("api", "worker"):
        paths.append(tmp_path / name / name / "issues.py")
        paths[-1].write_text(leads.get(name, "") + _ORIGINAL, encoding="utf-8")
    found = analyze([NoDuplicateRecordClass.id], paths)
    assert [item.path.relative_to(tmp_path).as_posix() for item in found] == expected
