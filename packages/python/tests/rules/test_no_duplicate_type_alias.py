from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_duplicate_type_alias import NoDuplicateTypeAlias


_NON_EMPTY = "from typing import Annotated\nfrom pydantic import StringConstraints\nNonEmptyStr = Annotated[str, StringConstraints(min_length=1)]\n"


def test_documented_examples() -> None:
    verify_native_rule(NoDuplicateTypeAlias, analyze)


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
    ) == [("app/jwt_verifier.py", 3, Severity.WARNING), ("app/provision.py", 3, Severity.WARNING)]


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
