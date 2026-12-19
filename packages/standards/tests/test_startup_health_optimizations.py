from __future__ import annotations

import importlib.metadata
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING

import pytest

from sarj_standards import __version__
from sarj_standards.libs.adoption import devops, manifest
from sarj_standards.libs.linting import devops_tools, oxlint
from sarj_standards.libs.linting.external import LocalProcessExecutor, ProcessOutput
from sarj_standards.libs.repository import rule_catalog_artifact
from sarj_standards.schemas import RULE_CATALOG


if TYPE_CHECKING:
    from sarj_standards.libs.linting.process import ProcessRequest


def test_meta_import_does_not_eagerly_import_importlib_metadata() -> None:
    probe = (
        "import sys, sarj_standards._meta as m; assert 'importlib.metadata' not in sys.modules; print(m.__version__)"
    )
    completed = subprocess.run([sys.executable, "-c", probe], check=True, capture_output=True, text=True)
    assert completed.stdout.strip() == __version__
    assert completed.stdout.strip() == importlib.metadata.version("code-standards")


def test_rule_catalog_disk_cache_matches_uncached_parse_and_recovers_from_corruption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    rule_catalog_artifact._cached_warning_selectors.cache_clear()  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- ensure cold start writes the isolated disk cache.
    rule_catalog_artifact._cached_selector_index.cache_clear()  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- ensure cold start writes the isolated disk cache.
    expected_warnings = rule_catalog_artifact.warning_selectors(RULE_CATALOG)
    expected_index = rule_catalog_artifact.selector_index(RULE_CATALOG)

    cache_file = tmp_path / "cache" / "sarj-standards" / "rule-catalog-index-v1.json"
    assert cache_file.is_file()

    rule_catalog_artifact._cached_warning_selectors.cache_clear()  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise disk cache hit path directly.
    rule_catalog_artifact._cached_selector_index.cache_clear()  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise disk cache hit path directly.

    def fail_load(path: Path = RULE_CATALOG) -> dict[str, object]:
        msg = f"unexpected cold parse of {path}"
        raise AssertionError(msg)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- assert warm catalog lookup reuses disk index without calling load.
        rule_catalog_artifact, "load", fail_load
    )
    assert rule_catalog_artifact.warning_selectors(RULE_CATALOG) == expected_warnings
    assert rule_catalog_artifact.selector_index(RULE_CATALOG) == expected_index

    monkeypatch.undo()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    cache_file.write_text("{corrupt", encoding="utf-8")
    rule_catalog_artifact._cached_warning_selectors.cache_clear()  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise corrupt cache fallback.
    rule_catalog_artifact._cached_selector_index.cache_clear()  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise corrupt cache fallback.
    assert rule_catalog_artifact.warning_selectors(RULE_CATALOG) == expected_warnings


def test_health_findings_runs_multiple_tools_concurrently_and_preserves_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adopted = manifest.Manifest(manifest.adopted_version(), ("shellcheck",), ".", ".")
    (tmp_path / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    workflow = tmp_path / ".github" / "workflows" / "ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(
        "on: push\njobs:\n  check:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo fixture\n",
        encoding="utf-8",
    )
    barrier = threading.Barrier(3, timeout=5)

    def attest(
        name: str,
        *,
        root: Path,
        runner: object = None,
        expected_version: str | None = None,
    ) -> devops_tools.NativeTool:
        assert root == tmp_path
        assert runner is not None
        assert expected_version is None
        barrier.wait()
        return devops_tools.TOOLS[name]

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- barrier proves concurrent tool attestation inside health_findings.
        devops_tools, "checked_tool", attest
    )
    findings = devops.health_findings(tmp_path, (workflow,))
    assert [finding.where for finding in findings] == ["actionlint", "shellcheck", "shfmt"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX executable mode and symlink semantics")
def test_disk_attestation_cache_reuses_mise_owned_binary_and_invalidates_on_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installation = tmp_path / "installs" / "aqua-rhysd-actionlint" / "1.7.12"
    installation.mkdir(parents=True)
    binary = installation / "actionlint"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o755)
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    mise = tools_dir / "mise"
    mise.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    mise.chmod(0o755)

    probes: list[Path] = []

    def fake_run(_executor: LocalProcessExecutor, request: ProcessRequest) -> ProcessOutput:
        exe = Path(request.argv[0]).resolve()
        if exe == mise.resolve():
            target = installation if request.argv[4] == "where" else binary
            return ProcessOutput(0, f"{target}\n", "")
        assert exe == binary.resolve()
        probes.append(exe)
        return ProcessOutput(0, "1.7.12\n", "")

    cache_file = tmp_path / "cache" / "tool-attestations-v1.json"
    monkeypatch.setenv("PATH", str(tools_dir))
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- re-enable persistent attestation cache isolated by conftest.
        devops_tools, "_DISK_CACHE_ENABLED", True
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolate persistent attestation cache file under tmp_path.
        devops_tools, "_DISK_CACHE_PATH", cache_file
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe subprocess probes across cold and warm calls.
        LocalProcessExecutor, "run", fake_run
    )

    first = devops_tools.checked_tool("actionlint", root=tmp_path)
    assert first.executable == binary.resolve()
    assert len(probes) == 1
    assert cache_file.is_file()

    second = devops_tools.checked_tool("actionlint", root=tmp_path)
    assert second.executable == binary.resolve()
    assert len(probes) == 1

    staged = binary.with_name("actionlint.new")
    staged.write_text("#!/bin/sh\n# replaced\nexit 0\n", encoding="utf-8")
    staged.chmod(0o755)
    staged.replace(binary)
    third = devops_tools.checked_tool("actionlint", root=tmp_path)
    assert third.executable == binary.resolve()
    assert len(probes) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX executable mode semantics")
def test_managed_tool_skips_mise_shim_before_querying_mise(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mise_root = tmp_path / "mise-data"
    shims = mise_root / "shims"
    installs = mise_root / "installs" / "aqua-helm-helm" / "4.3.3"
    shims.mkdir(parents=True)
    installs.mkdir(parents=True)
    shim = shims / "helm"
    shim.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    shim.chmod(0o755)
    real_helm = installs / "helm"
    real_helm.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    real_helm.chmod(0o755)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    mise = bin_dir / "mise"
    mise.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    mise.chmod(0o755)

    invoked: list[Path] = []

    def fake_run(_executor: LocalProcessExecutor, request: ProcessRequest) -> ProcessOutput:
        exe = Path(request.argv[0]).resolve()
        invoked.append(exe)
        if exe == mise.resolve():
            target = installs if request.argv[4] == "where" else real_helm
            return ProcessOutput(0, f"{target}\n", "")
        assert exe == real_helm.resolve()
        return ProcessOutput(0, "v4.3.3\n", "")

    monkeypatch.setenv("PATH", f"{shims}:{bin_dir}")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- observe that the shim executable is never invoked when mise resolves the pinned binary.
        LocalProcessExecutor, "run", fake_run
    )

    attested = devops_tools.checked_tool("helm", root=tmp_path)
    assert attested.executable == real_helm.resolve()
    assert shim.resolve() not in invoked


def test_oxlint_adopted_root_does_not_invoke_full_manifest_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    web = tmp_path / "web"
    (web / "src").mkdir(parents=True)
    (tmp_path / manifest.MANIFEST_NAME).write_text(
        'schema = 4\nbundle = "9.0.0"\n[dest]\ntypescript = "web"\n', encoding="utf-8"
    )
    (web / "package.json").write_text(json.dumps({"name": "web"}), encoding="utf-8")
    (web / "oxlint.config.mts").write_text("export default {};\n", encoding="utf-8")
    source = web / "src" / "app.tsx"
    source.write_text("export const x = 1;\n", encoding="utf-8")

    def fail_load(root: Path) -> None:
        msg = f"oxlint selection should not call manifest.load({root})"
        raise AssertionError(msg)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- prove oxlint selection reads [dest].typescript directly.
        manifest, "load", fail_load
    )
    started = time.perf_counter()
    selection = oxlint.select_oxlint_commands(tmp_path, [str(source)])
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert len(selection.commands) == 1
    assert selection.commands[0].cwd == web
    assert elapsed_ms < 1000
