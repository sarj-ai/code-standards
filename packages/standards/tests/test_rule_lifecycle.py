from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_standards.libs.adoption import transaction
from sarj_standards.libs.adoption.manifest import as_table, list_field
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting import textlint
from sarj_standards.libs.repository import (
    config_generation,
    python_rule_descriptors,
    rule_catalog_artifact,
    rule_examples,
    rule_inventory_artifact,
    rule_level_source,
    rule_lifecycle,
    rule_maintenance,
)
from sarj_standards.libs.rules import DefaultLevel, RuleCatalogDocument, RuleEngine, RuleId, RuleSelector, RuleSpec


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from pydantic import JsonValue


_SELECTOR = RuleSelector(RuleEngine.PYTHON, RuleId("new-rule"))
_SOURCE = "packages/python/src/sarj_python_lint/rules/new_rule.py"


@dataclass(frozen=True, slots=True)
class _SyncResult:
    status: int


def _files(root: Path) -> tuple[Path, ...]:
    relative = (
        _SOURCE,
        "packages/standards/src/sarj_standards/configs/rule-inventory.v1.json",
        "packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json",
        "packages/standards/src/sarj_standards/configs/rule-ledger.json",
        "packages/typescript/src/index.ts",
        "packages/standards/src/sarj_standards/configs/oxlint.strict.mts",
    )
    paths = tuple(root / item for item in relative)
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(
                "from sarj_python_lint.rule_base import (\n    RuleDocumentation,\n)\n"
                "documentation = RuleDocumentation(\n    summary='example',\n)\n"
                if path == paths[0]
                else '{"schemaVersion":1,"rules":[]}\n',
                encoding="utf-8",
            )
    return paths


def _mock_builders(monkeypatch: pytest.MonkeyPatch, *, fail_catalog_sync: bool = False) -> None:
    def build_inventory(_root: Path) -> dict[str, JsonValue]:
        return {
            "schemaVersion": 1,
            "rules": [{"family": "python", "id": "new-rule", "code": "SARJ999", "source": _SOURCE, "test": "y"}],
        }

    def build_catalog(_root: Path) -> RuleCatalogDocument:
        return RuleCatalogDocument.from_rules(())

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- lifecycle orchestration interception is the behavior under test.
        rule_inventory_artifact,
        "build",
        build_inventory,
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- lifecycle orchestration interception is the behavior under test.
        rule_catalog_artifact, "build", build_catalog
    )

    def typescript_specs(_root: Path) -> tuple[()]:
        return ()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept live engine registries and catalog dispatch under test.
        rule_catalog_artifact, "typescript_specs", typescript_specs
    )

    def sync_warning_levels(
        _root: Path,
        *,
        check: bool,  # ruff: ignore[unused-function-parameter] -- Warning synchronization fixes this keyword.
        writer: Callable[[Path, str], None] | None = None,
    ) -> bool:
        if writer is not None:
            writer(_root / "packages/standards/src/sarj_standards/configs/oxlint.strict.mts", "export {};\n")
        return True

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- lifecycle orchestration interception is the behavior under test.
        config_generation,
        "sync_warning_levels",
        sync_warning_levels,
    )

    def sync_to(relative: str, *, fail: bool = False) -> Callable[..., _SyncResult]:
        def sync(
            root: Path,
            *,
            check: bool,
            levels: Mapping[str, DefaultLevel] | None = None,  # ruff: ignore[unused-function-parameter] -- Catalog synchronization fixes this keyword.
            typescript: tuple[RuleSpec, ...] | None = None,  # ruff: ignore[unused-function-parameter] -- Catalog synchronization fixes this keyword.
            writer: Callable[[Path, str], None] | None = None,
        ) -> _SyncResult:
            if check:
                status = 0 if (root / relative).read_text(encoding="utf-8") == '{"updated":true}\n' else 1
                return _SyncResult(status)
            if fail:
                msg = "catalog generation failed"
                raise RuntimeError(msg)
            if writer is None:
                transaction.atomic_write_text(root, root / relative, '{"updated":true}\n')
            else:
                writer(root / relative, '{"updated":true}\n')
            return _SyncResult(0)

        return sync

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- lifecycle orchestration interception is the behavior under test.
        rule_inventory_artifact,
        "sync",
        sync_to("packages/standards/src/sarj_standards/configs/rule-inventory.v1.json"),
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- lifecycle orchestration interception is the behavior under test.
        rule_maintenance,
        "sync_ledger",
        sync_to("packages/standards/src/sarj_standards/configs/rule-ledger.json"),
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- lifecycle orchestration interception is the behavior under test.
        rule_catalog_artifact,
        "sync",
        sync_to(
            "packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json",
            fail=fail_catalog_sync,
        ),
    )


def test_stage_warning_updates_all_artifacts_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source, *_ = _files(tmp_path)
    _mock_builders(monkeypatch)

    first = rule_lifecycle.stage_warning(tmp_path, _SELECTOR)
    after_first = tuple(path.read_bytes() for path in _files(tmp_path))
    second = rule_lifecycle.stage_warning(tmp_path, _SELECTOR)

    assert first.status == 0
    assert first.changed
    assert second.status == 0
    assert not second.changed
    assert tuple(path.read_bytes() for path in _files(tmp_path)) == after_first
    assert "default_level=Severity.WARNING" in source.read_text(encoding="utf-8")


def test_promote_error_removes_warning_and_updates_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source, *_ = _files(tmp_path)
    _mock_builders(monkeypatch)
    rule_lifecycle.stage_warning(tmp_path, _SELECTOR)

    result = rule_lifecycle.promote_error(tmp_path, _SELECTOR)

    assert result.status == 0
    assert result.changed
    assert "default_level=Severity.WARNING" not in source.read_text(encoding="utf-8")


def test_stage_warning_resynchronizes_derived_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, *_ = _files(tmp_path)
    _mock_builders(monkeypatch)
    rule_lifecycle.stage_warning(tmp_path, _SELECTOR)
    (tmp_path / "packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json").write_text("stale\n")

    check = rule_lifecycle.stage_warning(tmp_path, _SELECTOR, check=True)
    result = rule_lifecycle.stage_warning(tmp_path, _SELECTOR)
    rerun = rule_lifecycle.stage_warning(tmp_path, _SELECTOR)

    assert check.status == 1
    assert not check.changed
    assert result.status == 0
    assert result.changed
    assert rerun.status == 0
    assert not rerun.changed
    assert "default_level=Severity.WARNING" in source.read_text(encoding="utf-8")


def test_stage_warning_rolls_back_every_artifact_on_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _files(tmp_path)
    before = tuple(path.read_bytes() for path in paths)
    _mock_builders(monkeypatch, fail_catalog_sync=True)

    with pytest.raises(RuntimeError, match="catalog generation failed"):
        rule_lifecycle.stage_warning(tmp_path, _SELECTOR)

    assert tuple(path.read_bytes() for path in paths) == before


@pytest.mark.parametrize("fail_after_writes", [False, True])
def test_lifecycle_tracks_created_declarations_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_after_writes: bool
) -> None:
    paths = _files(tmp_path)
    declarations = tuple(
        tmp_path / "packages/standards/src/sarj_standards/configs" / name for name in ("oxlint.strict.mts",)
    )
    for path in declarations:
        path.unlink(missing_ok=True)
    before = {path: path.read_bytes() if path.exists() else None for path in (*paths, *declarations)}
    _mock_builders(monkeypatch)

    def synchronize(_root: Path, *, check: bool, writer: Callable[[Path, str], None] | None = None) -> bool:
        assert not check
        assert writer is not None
        for path in declarations:
            writer(path, "generated declaration\n")
        if fail_after_writes:
            msg = "declaration generation failed"
            raise RuntimeError(msg)
        return True

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Exercise the lifecycle transaction's real declaration writes and rollback.
        config_generation, "sync_warning_levels", synchronize
    )
    if fail_after_writes:
        with pytest.raises(RuntimeError, match="declaration generation failed"):
            rule_lifecycle.stage_warning(tmp_path, _SELECTOR)
        assert {path: path.read_bytes() if path.exists() else None for path in before} == before
    else:
        result = rule_lifecycle.stage_warning(tmp_path, _SELECTOR)
        assert result.status == 0
        assert result.changed
        assert all(path.read_text(encoding="utf-8") == "generated declaration\n" for path in declarations)


@pytest.mark.parametrize("failure", ["catalog", "concurrent-descriptor"])
def test_stage_warning_restores_descriptor_or_preserves_its_concurrent_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    paths = _files(tmp_path)
    before = tuple(path.read_bytes() for path in paths)
    registry = tmp_path / "packages/python/src/sarj_python_lint/rules/_registry.py"
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(
        "from types import MappingProxyType\n_AUTHORING_REGISTRY = MappingProxyType({})\n", encoding="utf-8"
    )
    destination = tmp_path / python_rule_descriptors.DESCRIPTOR_PATH
    destination.write_text("old descriptors\n", encoding="utf-8")
    _mock_builders(monkeypatch, fail_catalog_sync=failure == "catalog")

    def projection(_root: Path) -> str:
        if failure == "concurrent-descriptor":
            destination.write_text("concurrent owner\n", encoding="utf-8")
        return "SCHEMA_VERSION = 1\n"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- descriptor source rendering and concurrent-owner changes exercise lifecycle rollback.
        python_rule_descriptors, "render", projection
    )
    with pytest.raises((RuntimeError, OSError), match=r"catalog generation failed|changed concurrently"):
        rule_lifecycle.stage_warning(tmp_path, _SELECTOR)
    assert tuple(path.read_bytes() for path in paths) == before
    expected = "old descriptors\n" if failure == "catalog" else "concurrent owner\n"
    assert destination.read_text(encoding="utf-8") == expected


def test_stage_warning_checks_and_synchronizes_descriptor_idempotently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _files(tmp_path)
    registry = tmp_path / "packages/python/src/sarj_python_lint/rules/_registry.py"
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(
        "from types import MappingProxyType\n_AUTHORING_REGISTRY = MappingProxyType({})\n", encoding="utf-8"
    )
    destination = tmp_path / python_rule_descriptors.DESCRIPTOR_PATH
    destination.write_text("old descriptors\n", encoding="utf-8")
    _mock_builders(monkeypatch)

    def projection(_root: Path) -> str:
        return "SCHEMA_VERSION = 1\n"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- use a stable descriptor projection to verify lifecycle synchronization and check mode.
        python_rule_descriptors, "render", projection
    )
    assert rule_lifecycle.stage_warning(tmp_path, _SELECTOR, check=True).status == 1
    assert destination.read_text(encoding="utf-8") == "old descriptors\n"
    assert rule_lifecycle.stage_warning(tmp_path, _SELECTOR).changed
    assert destination.read_text(encoding="utf-8") == "SCHEMA_VERSION = 1\n"
    assert not rule_lifecycle.stage_warning(tmp_path, _SELECTOR).changed


def test_stage_warning_check_and_unknown_rule_never_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _files(tmp_path)
    before = tuple(path.read_bytes() for path in paths)
    _mock_builders(monkeypatch)

    result = rule_lifecycle.stage_warning(tmp_path, _SELECTOR, check=True)
    assert result.status == 1
    assert not result.changed
    assert tuple(path.read_bytes() for path in paths) == before
    with pytest.raises(ValueError, match="unknown live rule selector"):
        rule_lifecycle.stage_warning(
            tmp_path,
            RuleSelector(RuleEngine.PYTHON, RuleId("missing")),
        )
    assert tuple(path.read_bytes() for path in paths) == before


def test_lifecycle_rollback_preserves_unwritten_and_unrelated_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _files(tmp_path)
    before = {path: path.read_bytes() for path in paths}
    unrelated = tmp_path / "package.json"
    unrelated.write_text("original\n", encoding="utf-8")
    _mock_builders(monkeypatch)
    catalog_path = paths[2]

    def fail_catalog(
        _root: Path,
        *,
        check: bool,  # ruff: ignore[unused-function-parameter] -- Catalog synchronization fixes this keyword.
        levels: Mapping[str, DefaultLevel] | None = None,  # ruff: ignore[unused-function-parameter] -- Catalog synchronization fixes this keyword.
        typescript: tuple[RuleSpec, ...] | None = None,  # ruff: ignore[unused-function-parameter] -- Catalog synchronization fixes this keyword.
        writer: Callable[[Path, str], None] | None = None,  # ruff: ignore[unused-function-parameter] -- Catalog synchronization fixes this keyword.
    ) -> None:
        catalog_path.write_text("concurrent catalog\n", encoding="utf-8")
        unrelated.write_text("concurrent package\n", encoding="utf-8")
        msg = "injected catalog failure"
        raise RuntimeError(msg)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- concurrent source writes are the behavior under test.
        rule_catalog_artifact, "sync", fail_catalog
    )
    with pytest.raises(RuntimeError, match="injected catalog failure"):
        rule_lifecycle.stage_warning(tmp_path, _SELECTOR)

    assert unrelated.read_text(encoding="utf-8") == "concurrent package\n"
    assert catalog_path.read_text(encoding="utf-8") == "concurrent catalog\n"
    assert all(path.read_bytes() == value for path, value in before.items() if path != catalog_path)


def test_lifecycle_rolls_back_partial_config_generation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _files(tmp_path)
    before = tuple(path.read_bytes() for path in paths)
    _mock_builders(monkeypatch)

    def fail_configs(_root: Path, *, check: bool, writer: Callable[[Path, str], None] | None = None) -> bool:
        assert not check
        assert writer is not None
        writer(paths[4], "partial generated config\n")
        msg = "injected config failure"
        raise RuntimeError(msg)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- partial artifact generation is the behavior under test.
        config_generation, "sync_warning_levels", fail_configs
    )
    with pytest.raises(RuntimeError, match="injected config failure"):
        rule_lifecycle.stage_warning(tmp_path, _SELECTOR)

    assert tuple(path.read_bytes() for path in paths) == before


@pytest.mark.parametrize("phase", ["success", "after-declarations"])
def test_lifecycle_tracks_generated_declarations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str) -> None:
    paths = _files(tmp_path)
    before = tuple(path.read_bytes() for path in paths)
    native_sync = config_generation.sync_warning_levels
    _mock_builders(monkeypatch)
    declarations = {
        tmp_path / "packages/standards/src/sarj_standards/configs/oxlint.strict.mts": "export default {};\n",
        tmp_path / "packages/typescript/src/index.ts": "export {};\n",
    }

    def artifacts(_root: Path) -> Mapping[Path, str]:
        return declarations

    def sync_declarations(root: Path, *, check: bool, writer: Callable[[Path, str], None] | None = None) -> bool:
        result = native_sync(root, check=check, writer=writer)
        if phase == "after-declarations":
            msg = "injected declaration failure"
            raise RuntimeError(msg)
        return result

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- declaration output is controlled while the native writer and lifecycle transaction remain real.
        config_generation, "warning_level_artifacts", artifacts
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- fail after native declaration writes to exercise rollback of every emitted declaration.
        config_generation, "sync_warning_levels", sync_declarations
    )
    if phase == "after-declarations":
        with pytest.raises(RuntimeError, match="injected declaration failure"):
            rule_lifecycle.stage_warning(tmp_path, _SELECTOR)
        assert tuple(path.read_bytes() for path in paths) == before
    else:
        assert rule_lifecycle.stage_warning(tmp_path, _SELECTOR).status == 0
        assert all(path.read_text(encoding="utf-8") == source for path, source in declarations.items())


@pytest.mark.parametrize("outcome", ["complete", "fail"])
def test_lifecycle_tracks_generated_typescript_configs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    paths = _files(tmp_path)
    strict = tmp_path / "packages/standards/src/sarj_standards/configs/oxlint.strict.mts"
    entrypoint = tmp_path / "packages/typescript/src/index.ts"
    strict.write_text("original config\n", encoding="utf-8")
    entrypoint.unlink()
    before = {path: path.read_bytes() for path in paths if path.exists()}
    artifacts = {strict: "updated strict config\n", entrypoint: "updated entrypoint\n"}
    real_sync = config_generation.sync_warning_levels
    _mock_builders(monkeypatch)

    def projection(_root: Path) -> dict[Path, str]:
        return artifacts

    def sync_configs(root: Path, *, check: bool, writer: Callable[[Path, str], None] | None = None) -> bool:
        result = real_sync(root, check=check, writer=writer)
        if outcome == "fail" and not check:
            msg = "injected declaration failure"
            raise RuntimeError(msg)
        return result

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Exercise native transaction writes for existing and newly generated declarations.
        config_generation, "warning_level_artifacts", projection
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Inject failure after the native synchronizer writes both declarations.
        config_generation, "sync_warning_levels", sync_configs
    )
    if outcome == "fail":
        with pytest.raises(RuntimeError, match="injected declaration failure"):
            rule_lifecycle.stage_warning(tmp_path, _SELECTOR)
        assert strict.read_text(encoding="utf-8") == "original config\n"
        assert not entrypoint.exists()
        assert {path: path.read_bytes() for path in before} == before
    else:
        assert rule_lifecycle.stage_warning(tmp_path, _SELECTOR).status == 0
        assert {path: path.read_text(encoding="utf-8") for path in artifacts} == artifacts


def test_stage_warning_suggests_the_closest_live_selector(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _files(tmp_path)
    _mock_builders(monkeypatch)

    with pytest.raises(ValueError, match=r"did you mean python:new-rule\?"):
        rule_lifecycle.stage_warning(
            tmp_path,
            RuleSelector(RuleEngine.PYTHON, RuleId("new-rul")),
        )


def test_stage_warning_points_to_rule_discovery_when_no_selector_is_close(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _files(tmp_path)
    _mock_builders(monkeypatch)

    with pytest.raises(ValueError, match=r"maintain rules manifest"):
        rule_lifecycle.stage_warning(
            tmp_path,
            RuleSelector(RuleEngine.OXLINT, RuleId("unrelated-name")),
        )


def test_stage_warning_rejects_source_without_rule_documentation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, *_ = _files(tmp_path)
    _mock_builders(monkeypatch)
    source.write_text("class NewRule: pass\n", encoding="utf-8")

    with pytest.raises(ValueError, match="documentation declaration"):
        rule_lifecycle.stage_warning(tmp_path, _SELECTOR)


@pytest.mark.parametrize(
    ("engine", "source", "field"),
    [
        (RuleEngine.OXLINT, "const SAMPLE_DOCUMENTATION = {\n  summary: 'example',\n};\n", 'defaultLevel: "warning"'),
        (
            RuleEngine.TEXT,
            'REGISTRY = {\n        "sample": RuleMeta(\n            code="SARJ999",\n        ),\n}\n',
            "default_level=DefaultLevel.WARNING",
        ),
    ],
)
def test_source_severity_editor_round_trips_other_engines(
    tmp_path: Path,
    engine: RuleEngine,
    source: str,
    field: str,
) -> None:
    path = tmp_path / "rule.txt"
    path.write_text(source, encoding="utf-8")
    selector = RuleSelector(engine, RuleId("sample"))

    root = Path(__file__).resolve().parents[3] if engine is RuleEngine.OXLINT else tmp_path
    staged = rule_level_source.prepare(root, selector, str(path), DefaultLevel.WARNING)
    assert staged.current is DefaultLevel.ERROR
    assert field in staged.after
    path.write_text(staged.after, encoding="utf-8")
    promoted = rule_level_source.prepare(root, selector, str(path), DefaultLevel.ERROR)
    assert promoted.current is DefaultLevel.WARNING
    expected = staged.after.replace('"warning"', '"error"') if engine is RuleEngine.OXLINT else source
    assert promoted.after == expected


def test_typescript_lifecycle_edits_separate_documentation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _files(tmp_path)
    _mock_builders(monkeypatch)
    implementation = tmp_path / "packages/typescript/src/rules/sample.ts"
    documentation = tmp_path / "packages/typescript/src/docs/sample.ts"
    implementation.parent.mkdir(parents=True, exist_ok=True)
    documentation.parent.mkdir(parents=True, exist_ok=True)
    implementation.write_text("export default {};\n", encoding="utf-8")
    documentation.write_text("export const SAMPLE_DOCUMENTATION = { summary: 'sample' };\n", encoding="utf-8")

    def build_inventory(_root: Path) -> dict[str, JsonValue]:
        return {
            "schemaVersion": 1,
            "rules": [{"family": "typescript", "id": "sample", "source": str(implementation.relative_to(tmp_path))}],
        }

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolate the lifecycle to one rule with the actual split module layout.
        rule_inventory_artifact, "build", build_inventory
    )
    prepare_source = rule_level_source.prepare
    package_root = Path(__file__).resolve().parents[3]

    def prepare_documentation(
        root: Path, selector: RuleSelector, source: str, level: DefaultLevel
    ) -> rule_level_source.LevelEdit:
        return prepare_source(package_root, selector, str(root / source), level)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- use the installed parser while the candidate files live in a private fixture.
        rule_level_source, "prepare", prepare_documentation
    )
    selector = RuleSelector.parse("oxlint:sample")

    assert rule_lifecycle.stage_warning(tmp_path, selector).changed
    assert 'defaultLevel: "warning"' in documentation.read_text(encoding="utf-8")
    assert implementation.read_text(encoding="utf-8") == "export default {};\n"
    assert not rule_lifecycle.stage_warning(tmp_path, selector).changed
    assert rule_lifecycle.promote_error(tmp_path, selector).changed
    assert 'defaultLevel: "error"' in documentation.read_text(encoding="utf-8")


def test_stage_warning_projects_new_severity_after_rule_was_imported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, *_ = _files(tmp_path)
    imported = rule_examples.selected(RuleSelector.parse("python:no-dunder-all")).spec
    stale = replace(imported, rule_id=RuleId("new-rule"), code="SARJ999", default_level=DefaultLevel.ERROR)
    real_build = rule_catalog_artifact.build
    real_sync = rule_catalog_artifact.sync
    _mock_builders(monkeypatch)
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept live engine registries and catalog dispatch under test.
        rule_catalog_artifact, "build", real_build
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept live engine registries and catalog dispatch under test.
        rule_catalog_artifact, "sync", real_sync
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept live engine registries and catalog dispatch under test.
        rule_catalog_artifact, "_python_specs", lambda: (stale,)
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept live engine registries and catalog dispatch under test.
        rule_catalog_artifact, "_sql_specs", lambda: ()
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept live engine registries and catalog dispatch under test.
        rule_catalog_artifact, "_iac_specs", lambda: ()
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept live engine registries and catalog dispatch under test.
        textlint, "REGISTRY", {}
    )

    assert rule_lifecycle.stage_warning(tmp_path, _SELECTOR).status == 0
    assert stale.default_level is DefaultLevel.ERROR
    assert "default_level=Severity.WARNING" in source.read_text(encoding="utf-8")
    catalog = as_table(
        parse_json(
            (tmp_path / "packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json").read_text(
                encoding="utf-8"
            )
        )
    )
    assert as_table(list_field(catalog, "rules")[0])["defaultLevel"] == "warning"
    assert rule_lifecycle.promote_error(tmp_path, _SELECTOR).status == 0
    catalog = as_table(
        parse_json(
            (tmp_path / "packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json").read_text(
                encoding="utf-8"
            )
        )
    )
    assert as_table(list_field(catalog, "rules")[0])["defaultLevel"] == "error"


def test_fresh_inventory_and_cached_catalog_disagreement_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _files(tmp_path)
    registry = tmp_path / "packages/python/src/sarj_python_lint/rules/_registry.py"
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(
        "from types import MappingProxyType\n_AUTHORING_REGISTRY = MappingProxyType({})\n", encoding="utf-8"
    )
    descriptor = tmp_path / python_rule_descriptors.DESCRIPTOR_PATH
    descriptor.write_text("old descriptors\n", encoding="utf-8")
    before = tuple(path.read_bytes() for path in (*paths, descriptor))
    real_build = rule_catalog_artifact.build
    real_sync = rule_catalog_artifact.sync
    _mock_builders(monkeypatch)

    def projection(_root: Path) -> str:
        assert "default_level=Severity.WARNING" in paths[0].read_text(encoding="utf-8")
        return "SCHEMA_VERSION = 1\nDESCRIPTORS: tuple = ()\n"

    def cached_python_specs() -> tuple[RuleSpec, ...]:
        assert descriptor.read_text(encoding="utf-8").startswith("SCHEMA_VERSION = 1\n")
        assert paths[1].read_text(encoding="utf-8") == '{"updated":true}\n'
        assert paths[3].read_text(encoding="utf-8") == '{"updated":true}\n'
        return ()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- descriptor generation must occur before the real catalog completeness failure.
        python_rule_descriptors, "render", projection
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- retain the actual completeness validator while controlling the fresh source inventory.
        rule_catalog_artifact, "build", real_build
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the actual catalog synchronization must reject cached projections missing a fresh rule.
        rule_catalog_artifact, "sync", real_sync
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- model a warm Python registry cached before this source rule was registered.
        rule_catalog_artifact, "_python_specs", cached_python_specs
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- unrelated engine projections are empty in this one-rule workspace.
        rule_catalog_artifact, "_sql_specs", lambda: ()
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- unrelated engine projections are empty in this one-rule workspace.
        rule_catalog_artifact, "_iac_specs", lambda: ()
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- unrelated engine projections are empty in this one-rule workspace.
        textlint, "REGISTRY", {}
    )

    with pytest.raises(ValueError, match="live rules missing source-owned documentation: python:new-rule"):
        rule_lifecycle.stage_warning(tmp_path, _SELECTOR, typescript=())

    assert tuple(path.read_bytes() for path in (*paths, descriptor)) == before


def test_modular_text_severity_uses_ast_independent_of_field_order(tmp_path: Path) -> None:
    source = "documentation = RuleMeta(summary='example', default_level = DefaultLevel.WARNING, code='SARJ399')\n"
    path = tmp_path / "rule.py"
    path.write_text(source, encoding="utf-8")
    selector = RuleSelector.parse("text:sample")
    promoted = rule_level_source.prepare(tmp_path, selector, "rule.py", DefaultLevel.ERROR)
    assert promoted.current is DefaultLevel.WARNING
    assert "default_level = DefaultLevel.ERROR" in promoted.after
    path.write_text(promoted.after, encoding="utf-8")
    assert rule_level_source.prepare(tmp_path, selector, "rule.py", DefaultLevel.WARNING).after == source
