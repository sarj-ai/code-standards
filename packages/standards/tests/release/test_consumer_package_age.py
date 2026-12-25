from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest


if TYPE_CHECKING:
    from collections.abc import Mapping

_SCRIPT = Path(__file__).resolve().parents[4] / ".github/scripts/ci-consumer-package-age.sh"
_PEERS = Path("packages/standards/src/sarj_standards/configs/typescript.peers.json")
_PLUGIN = Path("packages/typescript/package.json")
_PEERS_BEFORE = {
    "@sarj/eslint-plugin": "1.0.0",
    "linter": "1.0.0",
    "compiler": "npm:@scope/compiler@6.0.0",
}
_PUBLISHED = {
    "linter@1.0.0": {"ignore": "^6.0.0"},
    "@scope/compiler@6.0.0": {},
    "extra@1.0.0": {"ignore": "^6.0.0", "linter": "1.0.0"},
    "linter@2.0.0": {"ignore": "^7.0.0"},
    "linter@2.0.1": {"ignore": "^6.0.0"},
    "@scope/compiler@7.0.0": {"native": "7.0.0"},
}
_NPM = r"""
from datetime import UTC, datetime, timedelta
import json
import os
import sys

args = sys.argv[1:]
if args[0] == "view" and args[2] == "time":
    print(json.dumps({"0.9.0": "2026-01-01T00:00:00Z", "1.0.0": "2026-02-01T00:00:00Z", "2.0.0": "2026-03-01T00:00:00Z"}))
elif args[0] == "view":
    name, _, version = args[1].rpartition("@")
    published = json.loads(os.environ["PUBLISHED"])
    if args[1] not in published:
        sys.exit("npm error code E404")
    dependencies = published[args[1]]
    manifest = {"name": name, "version": version} | ({"dependencies": dependencies} if dependencies else {})
    print(json.dumps(manifest if {"name", "version", "dependencies"} <= set(args) else name))
else:
    assert {"--package-lock-only", "--ignore-scripts", "--legacy-peer-deps"} <= set(args)
    before = next(item.removeprefix("--before=") for item in args if item.startswith("--before="))
    age = datetime.now(UTC) - datetime.fromisoformat(before)
    assert timedelta(days=14) <= age < timedelta(days=14, minutes=5)
    if "REGISTRY_ERROR" in os.environ:
        sys.exit(os.environ["REGISTRY_ERROR"])
    young = json.loads(os.environ.get("YOUNG", "{}")).get(args[-1])
    if young:
        print("npm error code ETARGET", file=sys.stderr)
        sys.exit(f"npm error notarget No matching version found for {young} with a date before 12/11/2026.")
"""


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(["git", *arguments], cwd=root, check=True)


def _commit(root: Path, *, peers: Mapping[str, str], dependencies: Mapping[str, str]) -> None:
    for path, document in ((_PEERS, {"peers": peers}), (_PLUGIN, {"dependencies": dependencies})):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(json.dumps(document), encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "--allow-empty", "-m", "change")


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repository"
    root.mkdir()
    _git(root, "init", "--quiet")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.com")
    npm = tmp_path / "bin/npm"
    npm.parent.mkdir()
    npm.write_text(f"#!{sys.executable}\n{_NPM}", encoding="utf-8")
    npm.chmod(0o755)
    monkeypatch.setenv("PATH", str(npm.parent), prepend=os.pathsep)
    monkeypatch.setenv("PUBLISHED", json.dumps(_PUBLISHED))
    _commit(root, peers=_PEERS_BEFORE, dependencies={"parser": "1.0.0"})
    return root


def _check(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(_SCRIPT), "HEAD^1"], cwd=root, check=False, capture_output=True, text=True, timeout=20
    )


@pytest.mark.parametrize(
    ("change", "requirement", "young"),
    [
        ({"parser": "2.0.0"}, "parser@2.0.0", "parser@2.0.0"),
        ({"linter": "2.0.0"}, "ignore@^7.0.0", "ignore@^7.0.0"),
        ({"compiler": "npm:@scope/compiler@7.0.0"}, "native@7.0.0", "native@7.0.0"),
        ({"parser": "2.0.0"}, "parser@2.0.0", "parser-binding@^2.0.0"),
    ],
    ids=["plugin-dependency", "managed-package", "aliased-package", "nested-dependency"],
)
def test_a_change_may_not_make_consumers_install_a_young_package(
    repository: Path, monkeypatch: pytest.MonkeyPatch, change: Mapping[str, str], requirement: str, young: str
) -> None:
    versions = {**_PEERS_BEFORE, "parser": "1.0.0", **change}
    _commit(repository, dependencies={"parser": versions.pop("parser")}, peers=versions)

    accepted = _check(repository)
    monkeypatch.setenv("YOUNG", json.dumps({requirement: young}))
    refused = _check(repository)

    assert (accepted.returncode, accepted.stdout) == (0, f"{requirement}: consumers can install it\n")
    assert (refused.returncode, f"need {requirement}, but no version of {young} is" in refused.stdout) == (1, True)


def test_a_change_is_not_blamed_for_young_packages_that_consumers_already_need(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _commit(
        repository,
        peers={**_PEERS_BEFORE, "@sarj/eslint-plugin": "2.0.0", "linter": "2.0.1"},
        dependencies={"parser": "1.0.0"},
    )
    monkeypatch.setenv("YOUNG", json.dumps({"parser@1.0.0": "parser@1.0.0", "ignore@^6.0.0": "ignore@^6.0.0"}))

    completed = _check(repository)

    assert (completed.returncode, completed.stdout) == (0, "")


def test_an_unavailable_registry_is_not_reported_as_a_young_package(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _commit(repository, peers=_PEERS_BEFORE, dependencies={"parser": "2.0.0"})
    monkeypatch.setenv("REGISTRY_ERROR", "npm error code E503")

    completed = _check(repository)

    assert (completed.returncode, completed.stdout, "E503" in completed.stderr) == (1, "", True)


def test_a_new_package_may_share_what_unchanged_managed_packages_already_need(
    repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _commit(repository, peers={**_PEERS_BEFORE, "extra": "1.0.0"}, dependencies={"parser": "1.0.0"})
    monkeypatch.setenv("YOUNG", json.dumps({"ignore@^6.0.0": "ignore@^6.0.0", "linter@1.0.0": "linter@1.0.0"}))

    completed = _check(repository)

    assert (completed.returncode, completed.stdout) == (0, "")


def test_a_pin_may_move_back_to_a_version_published_earlier(repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _commit(repository, peers=_PEERS_BEFORE, dependencies={"parser": "0.9.0"})
    monkeypatch.setenv("YOUNG", json.dumps({"parser@0.9.0": "parser@0.9.0"}))

    completed = _check(repository)

    assert (completed.returncode, completed.stdout) == (0, "parser@0.9.0: published before the version it replaces\n")


def test_a_package_without_any_old_version_is_explained(repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _commit(repository, peers=_PEERS_BEFORE, dependencies={"brand-new": "1.0.0"})
    monkeypatch.setenv("REGISTRY_ERROR", "npm error code ENOVERSIONS")

    completed = _check(repository)

    assert (completed.returncode, "::error::Consumers would need brand-new@1.0.0" in completed.stdout) == (1, True)
