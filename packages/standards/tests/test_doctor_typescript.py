from __future__ import annotations

import json
import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.adoption import doctor, manifest


if TYPE_CHECKING:
    from pathlib import Path


_ENTRYPOINT = 'import { createConfig } from "./oxlint.strict.mts";\n\nexport default { extends: [createConfig()] };\n'
_OXFMT = 'import { createConfig } from "./oxfmt.strict.mts";\n\nexport default createConfig({});\n'


def _adopt(root: Path, *, scripts: dict[str, str] | None = None) -> None:
    adopted = manifest.Manifest(
        version=manifest.adopted_version(),
        configs=("typescript",),
        python_dest=".",
        typescript_dest=".",
        hook_manager="none",
    )
    (root / manifest.MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    package = {"name": "fixture", "devDependencies": manifest.typescript_peers(), "scripts": scripts or {}}
    (root / "package.json").write_text(json.dumps(package), encoding="utf-8")
    (root / "oxlint.config.mts").write_text(_ENTRYPOINT, encoding="utf-8")
    (root / "oxlint.strict.mts").write_text("export function createConfig() {}\n", encoding="utf-8")
    (root / "oxfmt.config.mts").write_text(_OXFMT, encoding="utf-8")


def _findings(root: Path, finding_id: str) -> list[tuple[doctor.Level, str]]:
    return [
        (finding.level, finding.where) for finding in doctor.diagnose_adoption_health(root) if finding.id == finding_id
    ]


def test_an_entrypoint_extending_the_managed_preset_is_wired(tmp_path: Path) -> None:
    _adopt(tmp_path)

    assert _findings(tmp_path, "doctor.typescript.wiring") == [(doctor.Level.OK, "oxlint.config.mts")]
    assert not _findings(tmp_path, "doctor.typescript.peer")
    assert _findings(tmp_path, "doctor.typescript.oxfmt-config") == [(doctor.Level.OK, "oxfmt.config.mts")]


@pytest.mark.parametrize(
    ("name", "contents", "finding_id", "where"),
    [
        pytest.param(
            "oxlint.config.mts", "export default {};\n", "doctor.typescript.wiring", "oxlint.config.mts", id="unwired"
        ),
        pytest.param(".oxlintrc.json", "{}\n", "doctor.typescript.ambiguous-config", ".", id="ambiguous"),
        pytest.param(
            "eslint.config.mts",
            "export default [];\n",
            "doctor.typescript.legacy-eslint-config",
            "eslint.config.mts",
            id="kept-eslint-config",
        ),
    ],
)
def test_root_lint_config_drift(tmp_path: Path, name: str, contents: str, finding_id: str, where: str) -> None:
    _adopt(tmp_path)
    (tmp_path / name).write_text(contents, encoding="utf-8")

    assert _findings(tmp_path, finding_id) == [(doctor.Level.DRIFT, where)]


def test_a_nested_config_outside_the_preset_shadows_the_policy(tmp_path: Path) -> None:
    _adopt(tmp_path)
    wired = tmp_path / "packages" / "wired"
    wired.mkdir(parents=True)
    (wired / "oxlint.config.mts").write_text(
        'import { createConfig } from "../../oxlint.strict.mts";\nexport default createConfig();\n', encoding="utf-8"
    )
    shadow = tmp_path / "packages" / "shadow"
    shadow.mkdir()
    (shadow / ".oxlintrc.json").write_text("{}\n", encoding="utf-8")

    findings = [
        finding
        for finding in doctor.diagnose_adoption_health(tmp_path)
        if finding.id == "doctor.typescript.shadowed-config"
    ]

    assert len(findings) == 1
    assert "packages/shadow/.oxlintrc.json" in findings[0].detail
    assert "packages/wired" not in findings[0].detail


@pytest.fixture
def config_discovery_root(tmp_path: Path, git_checkout: bool) -> Path:
    _adopt(tmp_path)
    nested = tmp_path / "packages" / "nested"
    nested.mkdir(parents=True)
    unrelated = nested / "irrelevant.ts"
    unrelated.write_text("export const value = 1;\n", encoding="utf-8")
    (nested / ".oxlintrc.json").write_text("{}\n", encoding="utf-8")
    (nested / "eslint.config.mts").write_text("export default [];\n", encoding="utf-8")
    (nested / "package.json").write_text('{"scripts":{"typecheck":"tsc --noEmit"}}', encoding="utf-8")
    (nested / "tsconfig.über.json").write_text('{"compilerOptions":{"baseUrl":"."}}', encoding="utf-8")
    if git_checkout:
        subprocess.run(("git", "init", "--quiet", "--template="), cwd=tmp_path, check=True)
        subprocess.run(("git", "add", "."), cwd=tmp_path, check=True)
    (nested / "next.config.mts").write_text("export default {};\n", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("git_checkout", [True, False])
def test_config_discovery_skips_unrelated_file_metadata(
    config_discovery_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unrelated = config_discovery_root / "packages" / "nested" / "irrelevant.ts"
    original = os.lstat
    unrelated_calls: list[str] = []

    def record(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes], *, dir_fd: int | None = None
    ) -> os.stat_result:
        if str(path) == str(unrelated):
            unrelated_calls.append(str(path))
        return original(path, dir_fd=dir_fd)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Count real filesystem metadata calls through the original discovery path.
        os, "lstat", record
    )
    findings = doctor.diagnose_adoption_health(config_discovery_root)
    locations = {(finding.id, finding.where) for finding in findings}
    assert {
        ("doctor.typescript.shadowed-config", "."),
        ("doctor.typescript.legacy-eslint-config", "packages/nested/eslint.config.mts"),
        ("doctor.typescript.tsc", "packages/nested/package.json: scripts.typecheck"),
        ("doctor.typescript.tsc", "packages/nested/next.config.mts"),
        ("doctor.typescript.tsconfig", "packages/nested/tsconfig.über.json"),
    }.issubset(locations)
    assert not unrelated_calls
    with doctor.reuse_walk(config_discovery_root):
        assert doctor.diagnose_adoption_health(config_discovery_root) == findings


def test_a_missing_oxfmt_config_is_install_remediable_drift(tmp_path: Path) -> None:
    _adopt(tmp_path)
    (tmp_path / "oxfmt.config.mts").unlink()

    assert _findings(tmp_path, "doctor.typescript.oxfmt-config") == [(doctor.Level.DRIFT, "oxfmt.config.mts")]


def test_an_unpinned_peer_is_drift(tmp_path: Path) -> None:
    _adopt(tmp_path)
    peers = {**manifest.typescript_peers(), "oxlint": "^1.0.0"}
    (tmp_path / "package.json").write_text(json.dumps({"devDependencies": peers}), encoding="utf-8")

    assert _findings(tmp_path, "doctor.typescript.peer") == [(doctor.Level.DRIFT, "package.json: oxlint")]


@pytest.mark.parametrize(
    ("yarnrc", "reported"),
    [
        pytest.param("enableScripts: false\n", True, id="default-pnp"),
        pytest.param("nodeLinker: pnp\n", True, id="explicit-pnp"),
        pytest.param("nodeLinker: node-modules\n", False, id="node-modules"),
    ],
)
def test_yarn_plug_n_play_is_rejected(tmp_path: Path, yarnrc: str, *, reported: bool) -> None:
    _adopt(tmp_path)
    package = {"packageManager": "yarn@4.18.1", "devDependencies": manifest.typescript_peers()}
    (tmp_path / "package.json").write_text(json.dumps(package), encoding="utf-8")
    (tmp_path / ".yarnrc.yml").write_text(yarnrc, encoding="utf-8")

    expected = [(doctor.Level.DRIFT, ".yarnrc.yml")] if reported else []
    assert _findings(tmp_path, "doctor.typescript.node-linker") == expected


@pytest.mark.parametrize("command", ["oxlint --deny-warnings", "oxlint . --max-warnings 0", "oxlint --max-warnings=0"])
def test_failing_oxlint_on_warnings_is_drift(tmp_path: Path, command: str) -> None:
    _adopt(tmp_path, scripts={"lint": command})

    assert _findings(tmp_path, "doctor.typescript.warning-exit") == [(doctor.Level.DRIFT, "package.json: scripts.lint")]


def test_warning_budgets_of_other_tools_are_not_oxlint_policy(tmp_path: Path) -> None:
    _adopt(tmp_path, scripts={"lint": "oxlint", "other": "echo oxlint-config && eslint --max-warnings 0"})

    assert not _findings(tmp_path, "doctor.typescript.warning-exit")


@pytest.mark.parametrize(
    ("name", "command", "reported"),
    [
        pytest.param("typecheck", "tsc --noEmit", True, id="tsc-no-emit"),
        pytest.param("verify", "tsc -p tsconfig.app.json --noEmit", True, id="no-emit-flag"),
        pytest.param(
            "check:tooling", "node node_modules/@typescript/native/bin/tsc --project x.json", True, id="native"
        ),
        pytest.param("types", "tsc6 -p .", True, id="tsc6"),
        pytest.param("build", "tsc -b", False, id="build"),
        pytest.param("typecheck", "tsrs --noEmit", False, id="tsrs"),
        pytest.param("typecheck", "vue-tsc --noEmit", False, id="framework-checker"),
        pytest.param("check", "astro check", False, id="astro"),
        pytest.param("versions", "tsc --version", False, id="version"),
    ],
)
def test_remaining_tsc_type_checks_are_reported(tmp_path: Path, name: str, command: str, *, reported: bool) -> None:
    _adopt(tmp_path, scripts={name: command})

    expected = [(doctor.Level.WARN, f"package.json: scripts.{name}")] if reported else []
    assert _findings(tmp_path, "doctor.typescript.tsc") == expected


@pytest.mark.parametrize(
    ("config", "reported"),
    [
        pytest.param("export default {};\n", True, id="default"),
        pytest.param("export default { typescript: { ignoreBuildErrors: true } };\n", False, id="ignored"),
    ],
)
def test_next_builds_that_rerun_the_type_check_are_reported(tmp_path: Path, config: str, *, reported: bool) -> None:
    _adopt(tmp_path)
    app = tmp_path / "apps" / "web"
    app.mkdir(parents=True)
    (app / "next.config.mjs").write_text(config, encoding="utf-8")

    expected = [(doctor.Level.WARN, "apps/web/next.config.mjs")] if reported else []
    assert _findings(tmp_path, "doctor.typescript.tsc") == expected


def test_tsconfig_options_typescript_7_rejects_are_drift(tmp_path: Path) -> None:
    _adopt(tmp_path)
    (tmp_path / "tsconfig.json").write_text(
        "{\n  // JSONC comments and trailing commas are valid tsconfig syntax.\n"
        '  "compilerOptions": {"strict": true, "baseUrl": ".", "paths": {"@/*": ["src/*"]},},\n'
        '  "references": [{"path": "./packages/catalog"}],\n}\n',
        encoding="utf-8",
    )
    catalog = tmp_path / "packages" / "catalog"
    catalog.mkdir(parents=True)
    (catalog / "tsconfig.json").write_text(
        '{"compilerOptions": {"strict": true, "allowImportingTsExtensions": true}, "include": ["src"]}\n',
        encoding="utf-8",
    )

    findings = [
        (finding.level, finding.where, finding.detail.split(";")[0])
        for finding in doctor.diagnose_adoption_health(tmp_path)
        if finding.id == "doctor.typescript.tsconfig"
    ]

    assert findings == [
        (
            doctor.Level.DRIFT,
            "packages/catalog/tsconfig.json",
            "`allowImportingTsExtensions` requires `noEmit` or `emitDeclarationOnly`",
        ),
        (doctor.Level.DRIFT, "tsconfig.json", "TypeScript 7 removed `baseUrl`"),
    ]


def test_inherited_no_emit_satisfies_ts_extension_imports(tmp_path: Path) -> None:
    _adopt(tmp_path)
    (tmp_path / "tsconfig.base.json").write_text(
        '{"compilerOptions": {"strict": true, "noEmit": true, "allowImportingTsExtensions": true}}\n', encoding="utf-8"
    )
    (tmp_path / "tsconfig.json").write_text(
        '{"extends": "./tsconfig.base.json", "include": ["src"]}\n', encoding="utf-8"
    )

    assert not _findings(tmp_path, "doctor.typescript.tsconfig")


def test_a_project_no_tsconfig_json_references_is_reported(tmp_path: Path) -> None:
    _adopt(tmp_path)
    (tmp_path / "tsconfig.json").write_text(
        '{"files": [], "references": [{"path": "./tsconfig.app.json"}]}\n', encoding="utf-8"
    )
    (tmp_path / "tsconfig.app.json").write_text(
        '{"compilerOptions": {"strict": true}, "include": ["src"]}\n', encoding="utf-8"
    )
    (tmp_path / "tsconfig.tooling.json").write_text(
        '{"compilerOptions": {"strict": true}, "include": ["scripts"]}\n', encoding="utf-8"
    )
    # A build variant covers files tsconfig.json already has; `update` leaves it unreferenced too.
    (tmp_path / "tsconfig.build.json").write_text(
        '{"extends": "./tsconfig.json", "compilerOptions": {"strict": true}, "include": ["src"]}\n', encoding="utf-8"
    )

    assert _findings(tmp_path, "doctor.typescript.tsconfig") == [(doctor.Level.WARN, "tsconfig.tooling.json")]


def test_the_reference_fix_names_what_tsc_requires_of_a_referenced_project(tmp_path: Path) -> None:
    _adopt(tmp_path)
    (tmp_path / "tsconfig.json").write_text(
        '{"compilerOptions": {"strict": true}, "include": ["src"]}\n', encoding="utf-8"
    )
    (tmp_path / "tsconfig.tooling.json").write_text(
        '{"compilerOptions": {"strict": true}, "include": ["scripts"]}\n', encoding="utf-8"
    )

    (finding,) = (item for item in doctor.diagnose_adoption_health(tmp_path) if item.id == "doctor.typescript.tsconfig")

    assert "`composite: true`" in (finding.remediation or "")


@pytest.mark.parametrize(
    "flag",
    [
        "strict",
        "noImplicitAny",
        "strictNullChecks",
        "strictFunctionTypes",
        "strictBindCallApply",
        "strictPropertyInitialization",
        "useUnknownInCatchVariables",
        "noUncheckedIndexedAccess",
        "exactOptionalPropertyTypes",
        "noImplicitOverride",
        "noPropertyAccessFromIndexSignature",
    ],
)
def test_a_project_can_disable_a_managed_strict_option(tmp_path: Path, flag: str) -> None:
    _adopt(tmp_path)
    config = {"extends": "@sarj/tsconfig/strict.json", "compilerOptions": {flag: False}}
    (tmp_path / "tsconfig.json").write_text(json.dumps(config), encoding="utf-8")

    (finding,) = (item for item in doctor.diagnose_adoption_health(tmp_path) if item.id == "doctor.typescript.tsconfig")
    assert (finding.level, finding.where) == (doctor.Level.DRIFT, "tsconfig.json")
    assert f"`{flag}`" in finding.detail


@pytest.mark.parametrize(
    ("parent_options", "expected_detail"),
    [
        pytest.param({}, "does not explicitly enable strict type checking", id="missing-strict"),
        pytest.param({"strict": True, "strictNullChecks": False}, "`strictNullChecks`", id="weak-local-parent"),
    ],
)
def test_a_local_base_can_leave_a_project_without_strict_checking(
    tmp_path: Path, parent_options: dict[str, bool], expected_detail: str
) -> None:
    _adopt(tmp_path)
    (tmp_path / "tsconfig.json").write_text(
        '{"files": [], "references": [{"path": "./tsconfig.app.json"}]}\n', encoding="utf-8"
    )
    (tmp_path / "tsconfig.app.json").write_text('{"extends": "./base.json", "include": ["src"]}\n', encoding="utf-8")
    (tmp_path / "base.json").write_text(json.dumps({"compilerOptions": parent_options}), encoding="utf-8")

    (finding,) = (item for item in doctor.diagnose_adoption_health(tmp_path) if item.id == "doctor.typescript.tsconfig")
    assert (finding.level, finding.where) == (doctor.Level.DRIFT, "tsconfig.app.json")
    assert expected_detail in finding.detail


@pytest.mark.parametrize(
    "config",
    [
        pytest.param(
            '{"extends": "@sarj/tsconfig/strict.json", "compilerOptions": '
            '{"outDir": "./dist", "rootDir": "./src", "isolatedDeclarations": false}}',
            id="managed-emit-overrides",
        ),
        pytest.param(
            '{"extends": "@sarj/tsconfig/react.json", "compilerOptions": {"paths": {"@/*": ["./src/*"]}}}',
            id="managed-react-preset",
        ),
        pytest.param(
            '{"extends": "@sarj/tsconfig/next.json", "compilerOptions": {"paths": {"@/*": ["./src/*"]}}}',
            id="managed-next-preset",
        ),
        pytest.param('{"extends": "astro/tsconfigs/strict"}', id="unknown-package"),
        pytest.param('{"extends": "./absent.json"}', id="missing-relative-parent"),
        pytest.param('{"extends": "./broken.json"}', id="malformed-relative-parent"),
        pytest.param(r'{"extends": "./bad\u0000parent.json"}', id="invalid-parent-path"),
        pytest.param('{"files": [], "references": [{"path": "./project"}]}', id="solution"),
    ],
)
def test_strictness_findings_require_a_known_project_setting(tmp_path: Path, config: str) -> None:
    _adopt(tmp_path)
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    (tmp_path / "tsconfig.json").write_text(config, encoding="utf-8")

    assert not _findings(tmp_path, "doctor.typescript.tsconfig")


@pytest.mark.parametrize(
    ("config", "reported"),
    [
        pytest.param(
            '{"extends": ["./tsconfig.tools.json", "@sarj/tsconfig/base.json"]}', False, id="last-parent-wins"
        ),
        pytest.param(
            '{"extends": ["@sarj/tsconfig/base.json", "./tsconfig.tools.json"]}', True, id="last-parent-weakens"
        ),
        pytest.param(
            '{"extends": "./tsconfig.tools.json", "compilerOptions": {"strictNullChecks": true}}',
            False,
            id="child-override-wins",
        ),
        pytest.param('{"extends": ["./tsconfig.tools.json", "other/base"]}', False, id="unknown-last-parent"),
    ],
)
def test_strictness_uses_resolved_options_on_the_project(tmp_path: Path, config: str, *, reported: bool) -> None:
    _adopt(tmp_path)
    (tmp_path / "tsconfig.tools.json").write_text(
        '{"compilerOptions": {"strict": true, "strictNullChecks": false}, "include": ["tools"]}\n',
        encoding="utf-8",
    )
    (tmp_path / "tsconfig.json").write_text(config, encoding="utf-8")

    expected = [(doctor.Level.DRIFT, "tsconfig.json")] if reported else []
    assert _findings(tmp_path, "doctor.typescript.tsconfig") == expected


@pytest.mark.parametrize(
    ("pnpm", "workspace", "reported"),
    [
        pytest.param("11.24.0", "minimumReleaseAge: 20160\n", True, id="age-gate"),
        pytest.param("12.15.0", "trustPolicy: no-downgrade\n", True, id="trust-policy"),
        pytest.param("12.15.0", "minimumReleaseAge: 20160\ntrustLockfile: true\n", False, id="trusted-lockfile"),
        pytest.param("12.15.0", "packages:\n  - apps/*\n", False, id="no-gates"),
        pytest.param("10.33.0", "minimumReleaseAge: 20160\n", False, id="pnpm-10"),
    ],
)
def test_pnpm_gates_without_a_trusted_lockfile_warn_about_frozen_installs(
    tmp_path: Path, pnpm: str, workspace: str, *, reported: bool
) -> None:
    _adopt(tmp_path)
    package = {"packageManager": f"pnpm@{pnpm}", "devDependencies": manifest.typescript_peers()}
    (tmp_path / "package.json").write_text(json.dumps(package), encoding="utf-8")
    (tmp_path / "pnpm-workspace.yaml").write_text(workspace, encoding="utf-8")

    expected = [(doctor.Level.WARN, "pnpm-workspace.yaml")] if reported else []
    assert _findings(tmp_path, "doctor.typescript.pnpm-trust-lockfile") == expected
