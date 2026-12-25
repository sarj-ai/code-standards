from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
import subprocess

import pytest

from sarj_standards.cli.main import main
from sarj_standards.libs.adoption import manifest, transaction
from sarj_standards.libs.linting import autofix
from sarj_standards.libs.linting.iac_guard_contracts import CoreIAC
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.staged_git import isolated_environment


def _git(root: Path, *arguments: str) -> bytes:
    return subprocess.check_output(("git", "-C", str(root), *arguments), env=isolated_environment(), timeout=10)


@dataclass(frozen=True, slots=True)
class _Fixture:
    source: Path
    target: Path


def _repository(root: Path) -> _Fixture:
    _git(root, "init", "--quiet", "--template=")
    _git(root, "config", "core.hooksPath", str(root / ".git/hooks"))
    _git(root, "config", "user.name", "Private fixture")
    _git(root, "config", "user.email", "fixture@example.invalid")
    (root / "retained.tf").write_text('locals { retained = "owned" }\n')
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "-m", "fixture")
    source = root / "service.tf"
    target = root / "variables.tf"
    source.write_text('variable "region" { type = string }\nresource "terraform_data" "this" { input = var.region }\n')
    target.write_text('variable "project" { type = string }\n')
    _git(root, "add", ".")
    return _Fixture(source, target)


@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("prefix", [b"", b"\xef\xbb\xbf"])
def test_project_fixes_use_one_transaction_preserve_bytes_and_converge(
    tmp_path: Path, *, staged: bool, prefix: bytes
) -> None:
    fixture = _repository(tmp_path)
    for path in (fixture.source, fixture.target):
        path.write_bytes(prefix + path.read_bytes().replace(b"\n", b"\r\n"))
        path.chmod(0o640)
    _git(tmp_path, "add", ".")
    index_before = _git(tmp_path, "write-tree")

    assert set(autofix.fix_paths(tmp_path, (str(fixture.source), str(fixture.target)), staged=staged)) == {
        fixture.source,
        fixture.target,
    }
    assert fixture.source.read_bytes() == prefix + b'resource "terraform_data" "this" { input = var.region }\r\n'
    assert fixture.target.read_bytes().startswith(prefix)
    assert b'variable "region"' in fixture.target.read_bytes()
    assert all(path.stat().st_mode & 0o777 == 0o640 for path in (fixture.source, fixture.target))
    assert _git(tmp_path, "write-tree") == index_before
    _git(tmp_path, "add", ".")
    assert autofix.fix_paths(tmp_path, (str(fixture.source), str(fixture.target)), staged=staged) == ()


def test_policy_exclusion_or_unselected_destination_refuses_movement(tmp_path: Path) -> None:
    fixture = _repository(tmp_path)
    original = fixture.source.read_bytes(), fixture.target.read_bytes()
    adopted = manifest.Manifest(
        manifest.adopted_version(), (), ".", ".", excluded_rules=("iac:canonical-terraform-declarations",)
    )
    policy = Policy.from_manifest(tmp_path, adopted)

    assert autofix.fix_paths(tmp_path, (str(fixture.source), str(fixture.target)), policy=policy) == ()
    assert autofix.fix_paths(tmp_path, (str(fixture.source),)) == ()
    assert (fixture.source.read_bytes(), fixture.target.read_bytes()) == original


def test_unstaged_module_context_cannot_qualify_a_staged_move(tmp_path: Path) -> None:
    fixture = _repository(tmp_path)
    (tmp_path / "retained.tf").write_text('locals { retained = "unstaged" }\n')
    original = fixture.source.read_bytes(), fixture.target.read_bytes()

    with pytest.raises(ValueError, match="module context differs"):
        autofix.fix_paths(tmp_path, (str(fixture.source), str(fixture.target)), staged=True)
    assert (fixture.source.read_bytes(), fixture.target.read_bytes()) == original


def test_real_staged_cli_fixes_both_files_and_requires_review_without_staging(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fixture = _repository(tmp_path)
    before = _git(tmp_path, "write-tree")

    assert main(["--root", str(tmp_path), "check", "--staged", "--fix", "--trust-repository-code"]) == 1

    assert "Safe fixes applied" in capsys.readouterr().err
    assert 'variable "region"' not in fixture.source.read_text()
    assert 'variable "region"' in fixture.target.read_text()
    assert _git(tmp_path, "write-tree") == before
    _git(tmp_path, "add", ".")
    assert autofix.fix_paths(tmp_path, (str(fixture.source), str(fixture.target)), staged=True) == ()


@pytest.mark.parametrize("change", ["source", "membership", "index"])
def test_stale_module_preconditions_fail_before_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    fixture = _repository(tmp_path)
    original = fixture.source.read_bytes(), fixture.target.read_bytes()
    capture = transaction.FileTransaction.capture

    def concurrent_capture(
        root: Path, paths: tuple[Path, ...], *, mode: transaction.CaptureMode
    ) -> transaction.FileTransaction:
        match change:
            case "source":
                (root / "retained.tf").write_text('locals { retained = "concurrent" }\n')
            case "membership":
                (root / "new.tf").write_text("locals {}\n")
            case _:
                (root / "unrelated.txt").write_text("new staged content\n")
                _git(root, "add", "unrelated.txt")
        return capture(root, paths, mode=mode)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- inject a real concurrent edit at capture; retain real planning, validation and file writes.
        transaction.FileTransaction, "capture", concurrent_capture
    )
    with pytest.raises((OSError, ValueError), match="changed"):
        autofix.fix_paths(tmp_path, (str(fixture.source), str(fixture.target)), staged=True)
    assert (fixture.source.read_bytes(), fixture.target.read_bytes()) == original
    if change == "source":
        assert "concurrent" in (tmp_path / "retained.tf").read_text()


def test_a_failed_second_write_rolls_back_the_first_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = _repository(tmp_path)
    original = fixture.source.read_bytes(), fixture.target.read_bytes()
    write = transaction.FileTransaction.write_bytes
    calls: list[Path] = []

    def fail_second(self: transaction.FileTransaction, path: Path, contents: bytes) -> None:
        calls.append(path)
        if len(calls) == 2:
            message = "injected second write failure"
            raise OSError(message)
        write(self, path, contents)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- fail the actual second transaction write after the first has published; exercise real rollback.
        transaction.FileTransaction, "write_bytes", fail_second
    )
    with pytest.raises(OSError, match="second write"):
        autofix.fix_paths(tmp_path, (str(fixture.source), str(fixture.target)))
    assert (fixture.source.read_bytes(), fixture.target.read_bytes()) == original


def test_the_staged_cli_says_why_a_declaration_stays(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fixture = _repository(tmp_path)
    _git(tmp_path, "commit", "--quiet", "-m", "both files")
    fixture.source.write_text(fixture.source.read_text() + '\nvariable "zone" { type = string }\n')
    _git(tmp_path, "add", ".")
    before = fixture.source.read_bytes()

    main(["--root", str(tmp_path), "check", "--staged", "--fix", "--trust-repository-code"])

    assert (
        "not moved (SARJ224): service.tf: variable zone: variables.tf is not among the files to fix"
        in capsys.readouterr().err
    )
    assert fixture.source.read_bytes() == before


def test_a_repository_with_guard_contracts_keeps_validations_in_their_file(tmp_path: Path) -> None:
    fixture = _repository(tmp_path)
    guard = 'variable "value" {\n  type = string\n  validation {\n    condition     = var.value != ""\n    error_message = "Required."\n  }\n}\n'
    (tmp_path / "guarded.tf").write_text(guard)
    _guard_contract(tmp_path, "guarded.tf")
    (tmp_path / "guarded.tf").write_text(f'{guard}\nvariable "zone" {{ type = string }}\n')
    _git(tmp_path, "add", ".")

    plan = autofix.apply_native_fixes(tmp_path, (str(tmp_path / "guarded.tf"), str(fixture.target)), staged=True)

    assert (tmp_path / "guarded.tf").read_text() == guard
    assert fixture.target.read_text().endswith('\n\nvariable "zone" { type = string }\n')
    assert [(kept.path.name, kept.name) for kept in plan.kept_declarations] == [("guarded.tf", "variable value")]


def _guard_contract(root: Path, *paths: str) -> None:
    adopted = manifest.Manifest(manifest.adopted_version(), (), ".", ".")
    (root / manifest.MANIFEST_NAME).write_text(adopted.render())
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "-m", "guard baseline")
    revision = _git(root, "rev-parse", "HEAD").decode().strip()
    content = CoreIAC(root).initialize(paths, original_revision=revision)
    (root / ".sarj-terraform-guards.json").write_text(content)
    (root / manifest.MANIFEST_NAME).write_text(
        replace(adopted, terraform_guard_contracts=".sarj-terraform-guards.json").render()
    )
    _git(root, "add", ".")
    _git(root, "commit", "--quiet", "-m", "existing guard contract")


def test_existing_immutable_guard_contracts_refuse_redundant_validation_deletion(tmp_path: Path) -> None:
    _repository(tmp_path)
    guarded = tmp_path / "guarded.tf"
    guarded.write_text(
        'variable "value" {\n type = string\n nullable = false\n validation {\n condition = var.value != null\n error_message = "Preserve the existing contract."\n }\n}\n'
    )
    _guard_contract(tmp_path, "guarded.tf")
    original = guarded.read_bytes()

    assert autofix.fix_paths(tmp_path, (str(guarded),), staged=True) == ()
    assert guarded.read_bytes() == original


@pytest.mark.parametrize("override", ["override.tf", "nullable_override.tf.json"])
@pytest.mark.parametrize("staged", [False, True])
def test_module_overrides_refuse_guard_removal_without_silencing_its_diagnostic(
    tmp_path: Path, override: str, *, staged: bool
) -> None:
    _repository(tmp_path)
    path = tmp_path / "variables.tf"
    source = 'variable "value" {\n  type = string\n  nullable = false\n  validation {\n    condition = var.value != null\n    error_message = "Required."\n  }\n}\n'
    path.write_text(source)
    (tmp_path / override).write_text(
        '{"variable":{"value":{"nullable":true}}}'
        if override.endswith(".json")
        else 'variable "value" { nullable = true }\n'
    )
    _git(tmp_path, "add", ".")

    assert autofix.fix_paths(tmp_path, (str(path),), staged=staged) == ()
    assert path.read_text() == source


def test_namespace_reference_fix_reads_sibling_and_edits_only_selected_file(tmp_path: Path) -> None:
    _repository(tmp_path)
    namespace_tf = tmp_path / "namespace.tf"
    service_tf = tmp_path / "service.tf"
    namespace_source = 'resource "kubernetes_namespace_v1" "app" {\n  metadata {\n    name = "app"\n  }\n}\n'
    service_source = (
        'resource "kubernetes_service_v1" "api" {\n'
        "  metadata {\n"
        '    name      = "api"\n'
        '    namespace = "app"\n'
        "  }\n"
        "  depends_on = [kubernetes_namespace_v1.app]\n"
        "}\n"
    )
    namespace_tf.write_text(namespace_source)
    service_tf.write_text(service_source)
    _git(tmp_path, "add", ".")

    assert autofix.fix_paths(tmp_path, (str(service_tf),), staged=True) == (service_tf,)
    assert namespace_tf.read_text() == namespace_source
    assert "namespace = kubernetes_namespace_v1.app.metadata[0].name" in service_tf.read_text()
    assert "depends_on" not in service_tf.read_text()


def test_compliant_file_mentioning_namespace_does_not_require_staged_module_proof(tmp_path: Path) -> None:
    _repository(tmp_path)
    compliant_tf = tmp_path / "compliant.tf"
    compliant_tf.write_text(
        "# namespace comment\n"
        'locals {\n  namespace = "app"\n}\n'
        'resource "kubernetes_service_v1" "api" {\n'
        "  metadata {\n"
        "    namespace = kubernetes_namespace_v1.app.metadata[0].name\n"
        "  }\n"
        "}\n"
    )
    _git(tmp_path, "add", ".")
    (tmp_path / "retained.tf").write_text('locals { retained = "unstaged" }\n')

    assert autofix.fix_paths(tmp_path, (str(compliant_tf),), staged=True) == ()


def test_namespace_reference_fix_reports_observed_source_module_refusal(tmp_path: Path) -> None:
    _repository(tmp_path)
    module_tf = tmp_path / "observed.tf"
    source = (
        "locals {\n  raw = file(var.template_path)\n}\n"
        'resource "kubernetes_namespace_v1" "app" {\n'
        "  metadata {\n"
        '    name = "app"\n'
        "  }\n"
        "}\n"
        'resource "kubernetes_service_v1" "api" {\n'
        "  metadata {\n"
        '    name      = "api"\n'
        '    namespace = "app"\n'
        "  }\n"
        "}\n"
    )
    module_tf.write_text(source)
    _git(tmp_path, "add", ".")

    result = autofix.apply_native_fixes(tmp_path, (str(module_tf),))
    assert result.changed == ()
    assert result.refused_modules == (tmp_path,)
    assert module_tf.read_text() == source
