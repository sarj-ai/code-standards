from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.prefer_package_for_module_family import PreferPackageForModuleFamily


_RULE = PreferPackageForModuleFamily.id
_MODEL = "class SyncOrder:\n    label: str\n"
_FAMILY = {
    "order_sync_model.py": _MODEL,
    "order_sync_input.py": "from . import order_sync_model\n",
    "order_sync_result.py": "import app.order_sync_input\n",
}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "fixture"\nversion = "0"\n', encoding="utf-8")
    directory = tmp_path / "app"
    directory.mkdir()
    return directory


def _write_modules(directory: Path, sources: dict[str, str]) -> list[Path]:
    paths: list[Path] = []
    for name, source in sources.items():
        path = directory / name
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return paths


def test_reports_every_connected_sibling_at_line_one(project: Path) -> None:
    paths = _write_modules(project, _FAMILY)
    findings = analyze([_RULE], paths)
    assert {finding.path for finding in findings} == set(paths)
    assert all((finding.line, finding.code, finding.severity) == (1, "SARJ722", Severity.ERROR) for finding in findings)
    assert all(all(path.name in finding.message for path in paths) for finding in findings)
    assert all("`order_syncs/`" in finding.message and not finding.fixes for finding in findings)
    documentation = PreferPackageForModuleFamily.documentation
    assert documentation is not None
    assert documentation.autofix is AutofixPolicy.NONE


@pytest.mark.parametrize(
    "link",
    [
        "with redirect_stdout(sys.stderr):\n    from app.order_sync_input import order_sync_model\n",
        "try:\n    from .order_sync_input import order_sync_model\nexcept ImportError:\n    pass\n",
        "def load() -> None:\n    from . import order_sync_input\n",
        "from ..app import order_sync_input\n",
    ],
)
def test_counts_imports_below_the_module_top_level(project: Path, link: str) -> None:
    paths = _write_modules(project, {**_FAMILY, "order_sync_result.py": link})
    assert {finding.path for finding in analyze([_RULE], paths)} == set(paths)


@pytest.mark.parametrize("connected", [1, 2, 3, 4])
def test_requires_two_thirds_connected_and_at_least_three(project: Path, connected: int) -> None:
    total = 3 if connected <= 2 else 6
    paths = _write_modules(
        project,
        {
            f"order_sync_{index}.py": "from .order_sync_0 import SyncOrder\n" if 0 < index < connected else _MODEL
            for index in range(total)
        },
    )
    findings = analyze([_RULE], paths)
    assert {finding.path for finding in findings} == (set(paths) if connected == 4 else set())


def test_counts_exact_prefix_module_and_explains_its_role(project: Path) -> None:
    paths = _write_modules(
        project,
        {
            "order_sync.py": _MODEL,
            "order_sync_input.py": "from .order_sync import SyncOrder\n",
            "order_sync_result.py": "from .order_sync_input import SyncOrder\n",
        },
    )
    findings = analyze([_RULE], paths)
    assert len(findings) == 3
    assert all("`order_sync.py` becomes the package's main module." in finding.message for finding in findings)
    assert analyze([_RULE], [paths[0]])[0].path == paths[0]
    paths[2].unlink()
    assert analyze([_RULE], paths[:2]) == []


@pytest.mark.parametrize("package", ["order_sync", "order_syncs"])
def test_existing_namespace_package_exempts_the_family(project: Path, package: str) -> None:
    paths = _write_modules(project, _FAMILY)
    (project / package).mkdir()
    assert analyze([_RULE], paths) == []


def test_ignores_a_one_token_family(project: Path) -> None:
    paths = _write_modules(
        project,
        {
            name.replace("order_sync_", "order_"): source.replace("order_sync_", "order_")
            for name, source in _FAMILY.items()
        },
    )
    assert analyze([_RULE], paths) == []


@pytest.mark.parametrize("directory", ["tests", "testing", "generated"])
def test_ignores_nonproduction_families(project: Path, directory: str) -> None:
    nested = project / directory
    nested.mkdir()
    paths = _write_modules(
        nested,
        {**_FAMILY, "order_sync_result.py": "from .order_sync_input import order_sync_model\n"},
    )
    assert analyze([_RULE], paths) == []


@pytest.mark.parametrize("deeper_prefix", ["order_sync_retry", "order_sync_retry_policy"])
def test_longest_prefix_wins_for_each_member(project: Path, deeper_prefix: str) -> None:
    paths = _write_modules(
        project,
        {
            "order_sync_jobs.py": f"from .{deeper_prefix}_model import SyncOrder\n",
            "order_sync_task.py": "from .order_sync_jobs import SyncOrder\n",
            f"{deeper_prefix}_model.py": _MODEL,
            f"{deeper_prefix}_plan.py": f"from .{deeper_prefix}_model import SyncOrder\n",
            f"{deeper_prefix}_queue.py": f"from .{deeper_prefix}_plan import SyncOrder\n",
        },
    )
    findings = analyze([_RULE], paths)
    assert len(findings) == len(paths)
    for finding in findings:
        prefix = deeper_prefix if finding.path.stem.startswith(deeper_prefix) else "order_sync"
        assert f"`{prefix}_*`" in finding.message


def test_project_index_finds_unselected_members(project: Path) -> None:
    _, _, selected = _write_modules(project, _FAMILY)
    [finding] = analyze([_RULE], [selected])
    assert finding.path == selected
    assert "`order_sync_model.py`" in finding.message


def test_suppression_only_applies_to_its_member(project: Path) -> None:
    paths = _write_modules(
        project,
        {**_FAMILY, "order_sync_model.py": "# sarj-noqa: SARJ722 -- kept for module users.\n" + _MODEL},
    )
    assert {finding.path for finding in analyze([_RULE], paths)} == set(paths[1:])


def test_one_selected_module_finds_siblings_in_another_encoding(project: Path) -> None:
    names = ["café_menu_models", "café_menu_player", "café_menu_worker"]
    paths = [project / f"{name}.py" for name in names]
    paths[0].write_text("class Menu:\n    label: str\n", encoding="utf-8")
    for path, imported in zip(paths[1:], names, strict=False):
        path.write_text(f"# -*- coding: latin-1 -*-\nfrom . import {imported}\n", encoding="latin-1")

    assert [item.path for item in analyze([_RULE], [paths[0]])] == [paths[0]]


def test_finds_siblings_with_a_dot_in_the_file_name(project: Path) -> None:
    paths = _write_modules(
        project,
        {
            "order_sync_model.v1.py": _MODEL,
            "order_sync_input.v1.py": "from app.order_sync_model import v1\n",
            "order_sync_result.v1.py": "from app.order_sync_input import v1\n",
        },
    )

    assert {item.path for item in analyze([_RULE], paths)} == set(paths)
