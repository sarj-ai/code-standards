from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.no_duplicate_type_alias import NoDuplicateTypeAlias


_NON_EMPTY = "from typing import Annotated\nfrom pydantic import StringConstraints\nNonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n"


def test_documented_examples() -> None:
    verify_native_rule(NoDuplicateTypeAlias, analyze)


def _project(root: Path, files: dict[str, str]) -> list[tuple[str, int, Severity]]:
    return sorted(
        (item.path.relative_to(root).as_posix(), item.line, item.severity) for item in _diagnostics(root, files)
    )


def _diagnostics(root: Path, files: dict[str, str]) -> list[Diagnostic]:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return list(analyze([NoDuplicateTypeAlias.id], paths))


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


def test_names_the_copy_another_copy_already_imports_from(tmp_path: Path) -> None:
    files = {
        "app/a_case.py": f"from app.b_base import Result\n{_NON_EMPTY}",
        "app/b_base.py": f"{_NON_EMPTY}Result = str\n",
    }
    assert _project(tmp_path, files) == [("app/a_case.py", 4, Severity.ERROR)]


def test_names_a_package_module_before_a_script(tmp_path: Path) -> None:
    files = {"app/scripts/load.py": _NON_EMPTY, "app/scripts/save.py": _NON_EMPTY, "app/verifier.py": _NON_EMPTY}
    assert _project(tmp_path, files) == [
        ("app/scripts/load.py", 3, Severity.ERROR),
        ("app/scripts/save.py", 3, Severity.ERROR),
    ]


_USE = "def verify(token: NonEmptyStr) -> None: ...\n"


@pytest.mark.parametrize(
    "copy",
    [
        f"{_NON_EMPTY}{_USE}",
        f"{_NON_EMPTY}from app.types import Name\n{_USE}",
        f"if True:\n    from app.types import Name\n{_NON_EMPTY}{_USE}",
        f"from app.types import Name\n{_NON_EMPTY}",
        f"from app.types import Name\n{_NON_EMPTY}{_USE}".replace("NonEmptyStr =", "# Tokens.\nNonEmptyStr ="),
        f"from app.types import Name\n{_NON_EMPTY}{_USE}".replace("NonEmptyStr =", "type NonEmptyStr ="),
        f"from app.types import Name\n{_NON_EMPTY}{_USE}".replace("NonEmptyStr =", "size = 1; NonEmptyStr ="),
    ],
    ids=["no-import", "import-below", "nested-import", "unused", "comment", "other-statement-kind", "shared-line"],
)
def test_offers_no_fix_when_the_import_may_not_replace_the_copy(tmp_path: Path, copy: str) -> None:
    findings = _diagnostics(tmp_path, {"app/types.py": f"{_NON_EMPTY}Name = str\n", "app/verifier.py": copy})
    assert [item.fixes for item in findings] == [()]


@pytest.mark.parametrize(
    ("shared", "copy"),
    [
        ("LOW, HIGH = 1, 5\n", "LOW, HIGH = 2, 9\n"),
        ("from app.first import *\n", "from app.second import *\n"),
        ("from .first import LOW, HIGH\n", "from .second import LOW, HIGH\n"),
        ("class LOW: ...\nHIGH = 5\n", "class LOW: ...\nHIGH = 5\n"),
    ],
    ids=["unpacked", "wildcard", "relative", "class"],
)
def test_offers_no_fix_when_the_alias_uses_a_module_name(tmp_path: Path, shared: str, copy: str) -> None:
    alias = (
        "from typing import Annotated\nfrom pydantic import StringConstraints\n{}"
        "Size = Annotated[str, StringConstraints(min_length=LOW, max_length=HIGH)]\n"
    )
    files = {
        "app/types.py": f"{alias.format(shared)}Name = str\n",
        "app/verifier.py": f"from app.types import Name\n{alias.format(copy)}def verify(size: Size) -> None: ...\n",
    }
    assert [item.fixes for item in _diagnostics(tmp_path, files)] == [()]


def test_offers_no_fix_when_the_shared_module_imports_the_copy(tmp_path: Path) -> None:
    files = {
        "app/types.py": f"Name = str\nfrom app.verifier import verify\n{_NON_EMPTY}",
        "app/verifier.py": f"from app.types import Name\n{_NON_EMPTY}{_USE}",
    }
    assert [item.fixes for item in _diagnostics(tmp_path, files)] == [()]


def test_never_names_a_home_that_imports_the_copy(tmp_path: Path) -> None:
    files = {
        "app/a.py": f"{_NON_EMPTY}X = str\n",
        "app/b.py": f"from app.a import X\n{_NON_EMPTY}Y = str\n",
        "app/c.py": f"from app.b import Y\n{_NON_EMPTY}",
        "app/d.py": f"from app.b import Y\n{_NON_EMPTY}",
    }
    assert [path for path, _, _ in _project(tmp_path, files)] == ["app/b.py", "app/c.py", "app/d.py"]


def test_reports_each_copy_along_a_chain_of_distributions(tmp_path: Path) -> None:
    for name, dependency in (("aleaf", "'mid'"), ("mid", "'zbase'"), ("zbase", "")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\ndependencies = [{dependency}]\n', encoding="utf-8"
        )
    files = {f"{name}/{name}/types.py": _NON_EMPTY for name in ("aleaf", "mid", "zbase")}
    assert [path for path, _, _ in _project(tmp_path, files)] == ["aleaf/aleaf/types.py", "mid/mid/types.py"]
