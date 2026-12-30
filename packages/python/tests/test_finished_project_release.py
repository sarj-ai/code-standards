from __future__ import annotations

import gc
from typing import TYPE_CHECKING
import weakref

import pytest
from sarj_rule_contracts.source import SourceCatalog

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._collector import analysis
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules._project_index import ProjectIndexSet


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping
    from pathlib import Path


_FILES = {
    "pyproject.toml": '[project]\nname = "example"\nversion = "1"\n',
    "app/__init__.py": "",
    "app/errors.py": (
        "class OrderMissingError(ValueError):\n"
        "    pass\n\n\n"
        "def find_order(order_id: str) -> str:\n"
        "    if not order_id:\n"
        '        raise ValueError("missing")\n'
        "    return order_id\n"
    ),
    "app/orders.py": (
        "from app.errors import find_order\n\n\n"
        "def describe(order_id: str) -> str:\n"
        "    try:\n"
        "        return find_order(order_id)\n"
        "    except ValueError:\n"
        '        return "unknown"\n'
    ),
}
_MANY_FILES = {**_FILES, **{f"app/region_{number}.py": "NAME = 'region'\n" for number in range(40)}}


@pytest.fixture(name="automatic_collection_off")
def _automatic_collection_off() -> Iterator[None]:
    gc.collect()
    gc.disable()
    yield
    gc.enable()


def _live_objects() -> list[object]:
    return gc.get_objects()


def _write(root: Path, files: Mapping[str, str]) -> None:
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")


@pytest.mark.usefixtures("automatic_collection_off")
@pytest.mark.parametrize(
    "rules",
    [
        pytest.param(("no-custom-control-flow-exception",), id="exception-classes"),
        pytest.param(("prefer-result-over-caught-builtin-error",), id="caught-builtin-errors"),
        pytest.param(tuple(sorted(DEFAULT_REGISTRY)), id="every-default-rule"),
    ],
)
def test_a_second_analysis_starts_without_the_first_project(tmp_path: Path, rules: tuple[str, ...]) -> None:
    _write(tmp_path, _MANY_FILES)
    paths = [tmp_path / "app/errors.py"]

    first = analyze(rules, paths, baseline=None, root=tmp_path, sources=SourceCatalog())
    finished = [weakref.ref(item) for item in _live_objects() if isinstance(item, ProjectIndexSet)]
    alive_before = [project for project in finished if project() is not None]
    with analysis():
        alive_after = [project for project in finished if project() is not None]

    assert first
    assert alive_before
    assert alive_after == []
    assert analyze(rules, paths, baseline=None, root=tmp_path, sources=SourceCatalog()) == first


@pytest.mark.usefixtures("automatic_collection_off")
def test_small_finished_projects_are_freed_together(tmp_path: Path) -> None:
    _write(tmp_path, _FILES)
    paths = [tmp_path / "app/errors.py"]

    kept: list[int] = []
    for _ in range(33):
        assert analyze(["no-custom-control-flow-exception"], paths, root=tmp_path)
        kept.append(sum(isinstance(item, ProjectIndexSet) for item in _live_objects()))

    assert max(kept) == 17


@pytest.mark.usefixtures("automatic_collection_off")
def test_a_small_analysis_inside_a_large_one_does_not_keep_the_large_project(tmp_path: Path) -> None:
    rules = ["no-custom-control-flow-exception"]
    _write(tmp_path / "large", _MANY_FILES)
    _write(tmp_path / "small", _FILES)

    with analysis():
        assert analyze(rules, [tmp_path / "large/app/errors.py"], root=tmp_path / "large")
        assert analyze(rules, [tmp_path / "small/app/errors.py"], root=tmp_path / "small")
    with analysis():
        assert not [item for item in _live_objects() if isinstance(item, ProjectIndexSet)]
