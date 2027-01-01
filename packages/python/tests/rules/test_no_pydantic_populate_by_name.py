from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rules.no_pydantic_populate_by_name import NoPydanticPopulateByName


if TYPE_CHECKING:
    from pathlib import Path


_MODEL = "from pydantic import ConfigDict\nconfig = ConfigDict(populate_by_name=True)\n"


def _project(root: Path, *dependencies: str) -> None:
    root.mkdir(exist_ok=True)
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "example"\nversion = "0.1"\ndependencies = {list(dependencies)}\n'
    )


def _lock(root: Path, *versions: str) -> None:
    (root / "uv.lock").write_text(
        "version = 1\n" + "".join(f'\n[[package]]\nname = "pydantic"\nversion = "{version}"\n' for version in versions)
    )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_MODEL, id="direct"),
        pytest.param("import pydantic\nconfig = pydantic.ConfigDict(populate_by_name=True)\n", id="module"),
        pytest.param("from pydantic import ConfigDict as C\nconfig = C(populate_by_name=True)\n", id="alias"),
        pytest.param(
            "from pydantic_settings import SettingsConfigDict\nconfig = SettingsConfigDict(populate_by_name=True)\n",
            id="settings",
        ),
        pytest.param(
            "from pydantic import ConfigDict\nconfig = ConfigDict(populate_by_name=True, validate_by_alias=False)\n",
            id="ignored-alias-option",
        ),
        pytest.param(
            "from pydantic import ConfigDict, create_model\n"
            "def build():\n    return create_model('M', __config__=ConfigDict(populate_by_name=True))\n",
            id="nested-call",
        ),
    ],
)
def test_reports_the_old_option(tmp_path: Path, source: str) -> None:
    _project(tmp_path, "pydantic>=2.11,<3")
    (finding,) = NoPydanticPopulateByName().check(tmp_path / "models.py", source)
    line = source.splitlines()[finding.line - 1]
    assert line[finding.col - 1 :].startswith("populate_by_name=True")


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from pydantic import ConfigDict\nconfig = ConfigDict(validate_by_name=True, validate_by_alias=True)\n",
            id="split-options",
        ),
        pytest.param(
            "from pydantic import ConfigDict\nconfig = ConfigDict(populate_by_name=True, validate_by_name=True)\n",
            id="supports-both-versions",
        ),
        pytest.param("from pydantic import ConfigDict\nconfig = ConfigDict(populate_by_name=False)\n", id="off"),
        pytest.param("from pydantic import ConfigDict\nconfig = ConfigDict(populate_by_name=flag)\n", id="dynamic"),
        pytest.param("from other import ConfigDict\nconfig = ConfigDict(populate_by_name=True)\n", id="lookalike"),
        pytest.param(
            "from pydantic import ConfigDict\nconfig = ConfigDict(populate_by_name=True)  # sarj-noqa: SARJ863 - reason\n",
            id="suppressed",
        ),
        pytest.param("# @generated\n" + _MODEL, id="generated"),
    ],
)
def test_accepts_other_configuration(tmp_path: Path, source: str) -> None:
    _project(tmp_path, "pydantic>=2.11")
    assert not NoPydanticPopulateByName().check(tmp_path / "models.py", source)


@pytest.mark.parametrize(
    ("dependencies", "locked", "count"),
    [
        pytest.param(["pydantic>=2.10", "fastapi"], ["2.14.4"], 0, id="project-range-wins-over-lock"),
        pytest.param(["pydantic"], ["2.14.4"], 0, id="unbounded"),
        pytest.param(["pydantic>=2.11", "pydantic>=2"], [], 0, id="one-range-too-wide"),
        pytest.param(["pydantic==2.14.4"], [], 1, id="pinned"),
        pytest.param(["fastapi"], ["2.14.4"], 1, id="locked"),
        pytest.param(["fastapi"], ["2.10.6", "2.14.4"], 0, id="locked-fork"),
        pytest.param(["pydantic-settings>=2.16"], [], 0, id="unknown"),
    ],
)
def test_needs_a_version_with_the_split_options(
    tmp_path: Path, dependencies: list[str], locked: list[str], count: int
) -> None:
    member = tmp_path / "member"
    _project(member, *dependencies)
    _lock(tmp_path, *locked)
    assert len(NoPydanticPopulateByName().check(member / "models.py", _MODEL)) == count
