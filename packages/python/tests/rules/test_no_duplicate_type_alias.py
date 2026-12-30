from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_duplicate_type_alias import NoDuplicateTypeAlias


_NON_EMPTY = "from typing import Annotated\nfrom pydantic import StringConstraints\nNonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n"


def _project(root: Path, files: dict[str, str]) -> list[tuple[str, int, Severity]]:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted(
        (item.path.relative_to(root).as_posix(), item.line, item.severity)
        for item in analyze([NoDuplicateTypeAlias.id], paths)
    )


@pytest.mark.parametrize(
    "copy",
    [
        _NON_EMPTY,
        "from typing import Annotated\nimport pydantic\nNonEmptyStr = Annotated[str, pydantic.StringConstraints(min_length=1)]\n",
        "from typing import Annotated, TypeAlias\nfrom pydantic.types import StringConstraints\nNonEmptyStr: TypeAlias = Annotated[str, StringConstraints(min_length=1)]\n",
        "from typing import Annotated\nfrom pydantic import StringConstraints\ntype NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n",
    ],
    ids=["same-spelling", "module-import", "type-alias-annotation", "type-statement"],
)
def test_reports_every_copy_after_the_first_module(tmp_path: Path, copy: str) -> None:
    assert _project(
        tmp_path, {"app/a_types.py": _NON_EMPTY, "app/jwt_verifier.py": copy, "app/provision.py": copy}
    ) == [("app/jwt_verifier.py", 3, Severity.ERROR), ("app/provision.py", 3, Severity.ERROR)]


@pytest.mark.parametrize(
    "other",
    [
        "from typing import Annotated\nfrom pydantic import StringConstraints\nInputName = Annotated[str, StringConstraints(min_length=1)]\n",
        "from typing import Annotated\nfrom pydantic import StringConstraints\nNonEmptyStr = Annotated[str, StringConstraints(min_length=1, max_length=9)]\n",
        "from typing import Literal\nNonEmptyStr = Literal['a', 'b']\n",
    ],
    ids=["different-name", "different-structure", "literal-alias"],
)
def test_accepts_distinct_domains(tmp_path: Path, other: str) -> None:
    literal = "from typing import Literal\nNonEmptyStr = Literal['a', 'b']\n"
    first = literal if "Literal" in other else _NON_EMPTY
    assert _project(tmp_path, {"app/a_types.py": first, "app/other.py": other}) == []


def test_test_modules_are_ignored(tmp_path: Path) -> None:
    assert _project(tmp_path, {"app/a_types.py": _NON_EMPTY, "tests/test_types.py": _NON_EMPTY}) == []


_VALIDATED = (
    "from typing import Annotated\nfrom pydantic import BeforeValidator\n"
    "def _text(value: object) -> str | None:\n    return {body}\n"
    "CallId = Annotated[str, BeforeValidator(_text)]\n"
)


@pytest.mark.parametrize(
    ("body", "expected"),
    [("str(value) if value else None", [("app/b.py", 5, Severity.ERROR)]), ("str(value).lower()", [])],
    ids=["same-validator", "different-validator"],
)
def test_compares_the_local_validator_an_alias_names(
    tmp_path: Path, body: str, expected: list[tuple[str, int, Severity]]
) -> None:
    files = {
        "app/a.py": _VALIDATED.format(body="str(value) if value else None"),
        "app/b.py": _VALIDATED.format(body=body),
    }
    assert _project(tmp_path, files) == expected


@pytest.mark.parametrize(
    ("alpha", "beta", "expected"),
    [("", "", []), ("", "alpha", ["beta"]), ("beta", "", ["alpha"])],
    ids=["unrelated", "second-depends-on-first", "first-depends-on-second"],
)
def test_reports_only_a_copy_that_can_import_the_shared_one(
    tmp_path: Path, alpha: str, beta: str, expected: list[str]
) -> None:
    for name, dependency in (("alpha", alpha), ("beta", beta)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\ndependencies = [{f"{dependency!r}" if dependency else ""}]\n',
            encoding="utf-8",
        )
    files = {f"{name}/{name}/types.py": _NON_EMPTY for name in ("alpha", "beta")}
    assert _project(tmp_path, files) == [(f"{name}/{name}/types.py", 3, Severity.ERROR) for name in expected]


def test_reports_each_copy_along_a_chain_of_distributions(tmp_path: Path) -> None:
    for name, dependency in (("aleaf", "'mid'"), ("mid", "'zbase'"), ("zbase", "")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\ndependencies = [{dependency}]\n', encoding="utf-8"
        )
    files = {f"{name}/{name}/types.py": _NON_EMPTY for name in ("aleaf", "mid", "zbase")}
    assert [path for path, _, _ in _project(tmp_path, files)] == ["aleaf/aleaf/types.py", "mid/mid/types.py"]


def test_tells_apart_distributions_that_share_a_module_name(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "pyproject.toml").write_text(f'[project]\nname = "{name}"\n', encoding="utf-8")
    files = {"a/main.py": _NON_EMPTY, "b/main.py": _NON_EMPTY, "b/config.py": _NON_EMPTY}
    expected = [("b/main.py", 3, Severity.ERROR)]
    assert _project(tmp_path, files) == expected
    assert _project(tmp_path, dict(reversed(files.items()))) == expected


def test_follows_a_local_validator_when_another_distribution_reuses_the_module_name(tmp_path: Path) -> None:
    for name in ("billing", "orders"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "pyproject.toml").write_text(f'[project]\nname = "{name}"\n', encoding="utf-8")
    copy = _VALIDATED.format(body="str(value)")
    files = {"billing/main.py": "class Settings: ...\n", "orders/config.py": copy, "orders/main.py": copy}
    assert _project(tmp_path, files) == [("orders/main.py", 5, Severity.ERROR)]


@pytest.mark.parametrize(
    ("manifest", "source", "expected"),
    [
        pytest.param(
            "setup.py",
            "def setup() -> None: ...\n",
            [("shop/web/copy.py", 3, Severity.ERROR)],
            id="module-named-setup",
        ),
        pytest.param("setup.py", "from setuptools import setup\nsetup(name='web')\n", [], id="setuptools-project"),
        pytest.param("pyproject.toml", "[tool.poetry]\nname = 'web'\n", [], id="poetry-project"),
    ],
)
def test_tells_a_module_named_setup_from_a_project(
    tmp_path: Path, manifest: str, source: str, expected: list[tuple[str, int, Severity]]
) -> None:
    files = {"library/a_types.py": _NON_EMPTY, "shop/web/copy.py": _NON_EMPTY}
    (tmp_path / "shop/web").mkdir(parents=True)
    (tmp_path / "shop/web" / manifest).write_text(source, encoding="utf-8")
    for name, dependencies in (("library", "[]"), ("shop", '["library"]')):
        (tmp_path / name).mkdir(exist_ok=True)
        (tmp_path / name / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\ndependencies = {dependencies}\n', encoding="utf-8"
        )

    assert _project(tmp_path, files) == expected
