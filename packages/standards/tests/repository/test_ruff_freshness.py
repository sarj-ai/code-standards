from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.repository.ruff_freshness import Freshness, Issue, evaluate, synchronize_issue


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


_TITLE = "[Ruff freshness] Standards is behind PyPI"
_NEWER_ISSUES = 150
_DEFAULT_LIST_LIMIT = 30


class _FakeIssues:
    def __init__(self, *issues: Issue) -> None:
        self.titles = {Issue(number, "OPEN"): "unrelated" for number in range(1000, 1000 + _NEWER_ISSUES)}
        self.titles |= dict.fromkeys(issues, _TITLE)
        self.writes: list[str] = []

    def __call__(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if argv[2] != "list":
            self.writes.append(f"{argv[2]} {argv[3]}")
            return subprocess.CompletedProcess(argv, 0, "", "")
        search = argv[argv.index("--search") + 1] if "--search" in argv else None
        limit = int(argv[argv.index("--limit") + 1]) if "--limit" in argv else _DEFAULT_LIST_LIMIT
        rows = [
            {"number": issue.number, "title": title, "state": issue.state}
            for issue, title in sorted(self.titles.items(), key=lambda item: -item[0].number)
            if search is None or f'"{title}" in:title' in search
        ]
        return subprocess.CompletedProcess(argv, 0, json.dumps(rows[:limit]), "")


def _write_manifests(root: Path, version: str) -> None:
    for relative in (
        "packages/bootstrap/pyproject.toml",
        "packages/contracts/pyproject.toml",
        "packages/python/pyproject.toml",
        "packages/sql/pyproject.toml",
        "packages/iac/pyproject.toml",
    ):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"[dependency-groups]\ndev = ['ruff>={version}']\n", encoding="utf-8")
    standards = root / "packages/standards/pyproject.toml"
    standards.parent.mkdir(parents=True, exist_ok=True)
    standards.write_text(f"[project]\ndependencies = ['ruff=={version}']\n", encoding="utf-8")


def test_evaluate_accepts_one_synchronized_latest_stable_version(tmp_path: Path) -> None:
    _write_manifests(tmp_path, "0.16.7")

    result = evaluate(tmp_path, {"info": {"version": "0.16.7"}})

    assert result.current
    assert result.latest == "0.16.7"


def test_evaluate_reports_every_stale_manifest(tmp_path: Path) -> None:
    _write_manifests(tmp_path, "0.16.5")

    result = evaluate(tmp_path, {"info": {"version": "0.16.7"}})

    assert not result.current
    assert len(result.stale) == 6


@pytest.mark.parametrize("version", ["0.17.0rc1", "0.17.0.dev1"])
def test_evaluate_rejects_pypi_prereleases(tmp_path: Path, version: str) -> None:
    _write_manifests(tmp_path, "0.16.7")

    with pytest.raises(ValueError, match="not stable"):
        evaluate(tmp_path, {"info": {"version": version}})


@pytest.mark.parametrize(
    ("stale", "issues", "writes"),
    [
        pytest.param(("behind",), [Issue(7, "OPEN")], ["edit 7"], id="updates-open"),
        pytest.param(("behind",), [Issue(9, "CLOSED"), Issue(7, "OPEN")], ["edit 7"], id="prefers-open"),
        pytest.param(
            ("behind",), [Issue(9, "CLOSED"), Issue(7, "CLOSED")], ["edit 9", "reopen 9"], id="reopens-newest"
        ),
        pytest.param(("behind",), [], ["create --repo"], id="creates-first"),
        pytest.param(
            (), [Issue(9, "OPEN"), Issue(8, "CLOSED"), Issue(7, "OPEN")], ["close 9", "close 7"], id="closes-every-copy"
        ),
    ],
)
def test_finds_its_issue_behind_many_newer_ones(
    stale: tuple[str, ...], issues: Sequence[Issue], writes: Sequence[str]
) -> None:
    github = _FakeIssues(*issues)

    synchronize_issue(Freshness("0.17.0", stale), repository="example/app", run_url="https://run.test", runner=github)

    assert github.writes == writes
