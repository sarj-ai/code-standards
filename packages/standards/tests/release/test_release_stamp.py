from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tomllib
from typing import TYPE_CHECKING, Protocol

import pytest

from sarj_standards.libs.diagnostics.baseline import catalog_digest
from sarj_standards.libs.release.process import run_process


if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType


class Stamp(Protocol):
    @property
    def old(self) -> str: ...

    @property
    def new(self) -> str: ...


class ReleaseStamp(Protocol):
    def stamp_versions(self, root: Path, *, published: Callable[[Path, str], bool]) -> dict[str, Stamp]: ...

    def next_version(self, current: str, tags: frozenset[str], target: str) -> str: ...

    def stamp_provenance(self, root: Path) -> None: ...


_POLICY = """bundle = "2.0.0"

[repository.versions]
sql = ["packages/sql/pyproject.toml"]
standards = ["packages/standards/pyproject.toml"]

[[repository.version_references]]
path = "packages/standards/pyproject.toml"
format = "exact-pin"
version = "sql"
selector = "sarj-sql-lint"

[repository.version_coverage]
manifests = ["packages/sql/pyproject.toml", "packages/standards/pyproject.toml"]
locks = []
"""


def _git(root: Path, *args: str) -> str:
    return run_process(
        (
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            *args,
        ),
        cwd=root,
        capture_output=True,
    ).stdout.strip()


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _published_nowhere(_root: Path, _target: str) -> bool:
    return False


def _sql_published(_root: Path, target: str) -> bool:
    return target == "sql"


@pytest.fixture
def stamp(monkeypatch: pytest.MonkeyPatch) -> ReleaseStamp:
    path = Path(__file__).resolve().parents[4] / ".github/scripts/release_stamp.py"
    spec = importlib.util.spec_from_file_location("release_stamp_test", path)
    assert spec is not None
    assert spec.loader is not None
    module: ModuleType = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module  # pyright: ignore[reportReturnType] -- the loaded script satisfies the ReleaseStamp protocol.


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    origin = tmp_path / "origin.git"
    root = tmp_path / "work"
    root.mkdir()
    _git(tmp_path, "init", "--quiet", "--bare", str(origin))
    _git(root, "init", "--quiet", "--initial-branch=main")
    _write(root, ".sarj-standards.toml", _POLICY)
    _write(root, "packages/sql/pyproject.toml", '[project]\nname = "sarj-sql-lint"\nversion = "1.0.0"\n')
    _write(root, "packages/sql/src/sarj_sql_lint/rule.py", "VALUE = 0\n")
    _write(
        root,
        "packages/standards/pyproject.toml",
        '[project]\nname = "code-standards"\nversion = "2.0.0"\ndependencies = ["sarj-sql-lint==1.0.0"]\n',
    )
    _write(root, "packages/standards/src/sarj_standards/api.py", "VALUE = 0\n")
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "-m", "released")
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "tag", "sql-v1.0.0")
    _git(root, "tag", "standards-v2.0.0")
    _git(root, "push", "--quiet", "origin", "main", "--tags")
    return root


def _stamped(
    stamp: ReleaseStamp, root: Path, *, published: Callable[[Path, str], bool] = _published_nowhere
) -> dict[str, str]:
    stamped = stamp.stamp_versions(root, published=published)
    return {target: f"{result.old} -> {result.new}" for target, result in stamped.items()}


def _toml(path: Path) -> dict[str, object]:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _change_sql_rule(root: Path) -> None:
    _write(root, "packages/sql/src/sarj_sql_lint/rule.py", "VALUE = 1\n")
    _git(root, "commit", "--quiet", "-am", "feature")


def test_unchanged_tagged_targets_need_no_stamp(stamp: ReleaseStamp, repository: Path) -> None:
    assert _stamped(stamp, repository) == {}


def test_changed_target_and_its_exact_pin_dependents_are_stamped(stamp: ReleaseStamp, repository: Path) -> None:
    _change_sql_rule(repository)

    assert _stamped(stamp, repository) == {"sql": "1.0.0 -> 1.1.0", "standards": "2.0.0 -> 2.1.0"}
    assert _toml(repository / "packages/standards/pyproject.toml")["project"] == {
        "name": "code-standards",
        "version": "2.1.0",
        "dependencies": ["sarj-sql-lint==1.1.0"],
    }
    assert _toml(repository / ".sarj-standards.toml")["bundle"] == "2.1.0"


def test_untagged_pending_version_absorbs_dependency_changes(stamp: ReleaseStamp, repository: Path) -> None:
    _git(repository, "push", "--quiet", "origin", ":refs/tags/standards-v2.0.0")
    _change_sql_rule(repository)

    assert _stamped(stamp, repository) == {"sql": "1.0.0 -> 1.1.0"}
    assert _toml(repository / "packages/standards/pyproject.toml")["project"] == {
        "name": "code-standards",
        "version": "2.0.0",
        "dependencies": ["sarj-sql-lint==1.1.0"],
    }


def test_published_untagged_version_with_later_changes_is_stamped(stamp: ReleaseStamp, repository: Path) -> None:
    _git(repository, "push", "--quiet", "origin", ":refs/tags/sql-v1.0.0")
    _change_sql_rule(repository)

    assert _stamped(stamp, repository, published=_sql_published) == {
        "sql": "1.0.0 -> 1.1.0",
        "standards": "2.0.0 -> 2.1.0",
    }


def test_the_stamp_writes_the_digest_that_no_pull_request_edits(stamp: ReleaseStamp, repository: Path) -> None:
    configs = repository / "packages/standards/src/sarj_standards/configs"
    _write(configs, "ruff.toml", 'select = ["ALL"]\n')
    _write(
        repository,
        "diagnostic-baseline.json",
        f'{{\n    "bundleVersion": "1.9.0",\n    "catalogDigest": "{"e" * 64}"\n}}\n',
    )

    stamp.stamp_provenance(repository)

    assert json.loads((repository / "diagnostic-baseline.json").read_text(encoding="utf-8")) == {
        "bundleVersion": "2.0.0",
        "catalogDigest": catalog_digest(configs),
    }


def test_next_version_skips_every_claimed_tag(stamp: ReleaseStamp) -> None:
    claimed = frozenset({"sql-v1.1.0", "sql-v1.2.0", "python-v1.3.0"})
    assert stamp.next_version("1.0.0", claimed, "sql") == "1.3.0"
