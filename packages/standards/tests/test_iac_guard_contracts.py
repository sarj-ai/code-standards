from __future__ import annotations

from dataclasses import dataclass
import shutil
import subprocess
from typing import TYPE_CHECKING, override

import pytest
from sarj_iac_lint.__main__ import analyze
from sarj_iac_lint.guard_contracts import GuardContracts, contracts_for_source, verify_sources
from sarj_iac_lint.rule_base import DefaultLevel
from sarj_iac_lint.rules.no_terraform_guard_blocks import NoTerraformGuardBlocks

from sarj_standards.api import AnalysisMode, Standards
from sarj_standards.cli.main import main as cli_main
from sarj_standards.libs.adoption import devops
from sarj_standards.libs.adoption.manifest import Manifest, as_table, load
from sarj_standards.libs.diagnostics import baseline
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting import repository_process
from sarj_standards.libs.linting.analysis import analyze as analyze_core
from sarj_standards.libs.linting.bounded_query import run_bounded_query
from sarj_standards.libs.linting.iac_guard_contracts import CONTRACT_PATH, CoreIAC
from sarj_standards.libs.staged_git import isolated_environment
from sarj_standards.libs.typed_containers import is_object_list, is_object_mapping


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import timedelta
    from pathlib import Path

    from sarj_iac_lint.guard_contracts import GuardContract


_ORIGINAL = """variable "approved" {
  type = bool
  default = false
}
resource "terraform_data" "protected" {
  input = "unchanged"
  lifecycle {
    precondition {
      condition = var.approved
      error_message = "Ownership approval is required."
    }
  }
}
"""
_REVISION = "a" * 40
_INTRODUCTION = "b" * 40
_GUARD = """    precondition {
      condition = var.approved
      error_message = "Ownership approval is required."
    }
"""


def _entries(source: str = _ORIGINAL) -> frozenset[GuardContract]:
    return frozenset(contracts_for_source("main.tf", source))


@dataclass
class _GitState:
    introduced: bool = False
    original: str = _ORIGINAL
    index_source: str = _ORIGINAL
    historic: str = ""
    index_manifest: str = ""
    option: bool = True
    index_option: bool = True


@dataclass
class _GuardFixture:
    adapter: CoreIAC
    state: _GitState


@pytest.fixture
def guard_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _GuardFixture:
    """Mock immutable Git reads without creating a checkout or installing a candidate."""
    (tmp_path / "main.tf").write_text(_ORIGINAL)
    (tmp_path / ".git").mkdir()
    state = _GitState()

    def git(_self: CoreIAC, *arguments: str, absent_ok: bool = False) -> str:
        assert isinstance(absent_ok, bool)
        if arguments[0] == "log":
            return f"{_INTRODUCTION} {_REVISION}\n" if state.introduced else ""
        if arguments[:2] == ("rev-parse", "--verify"):
            return _REVISION + "\n"
        if arguments[0] in {"ls-tree", "ls-files"}:
            return "100644 blob fixture\tmain.tf\0"
        if arguments[0] in {"diff", "diff-tree"}:
            return ""
        assert arguments[0] == "show"
        return show(arguments[1])

    def show(name: str) -> str:
        values = {
            f"{_REVISION}:main.tf": state.original,
            "HEAD:main.tf": state.original,
            ":main.tf": state.index_source,
            f"{_INTRODUCTION}:{CONTRACT_PATH}": state.historic,
            f":{CONTRACT_PATH}": state.index_manifest,
            ":.sarj-standards.toml": _configuration() if state.index_option else "",
        }
        assert name in values
        return values[name]

    def blobs(_self: CoreIAC, names: Sequence[str]) -> tuple[str, ...]:
        return tuple(map(show, names))

    def configured(_root: Path) -> Manifest:
        return Manifest(
            version="9.4.5",
            configs=(),
            python_dest=".",
            typescript_dest=".",
            terraform_guard_contracts=CONTRACT_PATH if state.option else None,
        )

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the production provenance boundary to exercise fail-closed history and index states.
        CoreIAC, "_git", git
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the production provenance boundary to exercise fail-closed history and index states.
        CoreIAC, "_blobs", blobs
    )

    def environment(_root: Path) -> dict[str, str]:
        return {}

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the production provenance boundary to exercise fail-closed history and index states.
        "sarj_standards.libs.linting.iac_guard_contracts.staged_environment", environment
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the production provenance boundary to exercise fail-closed history and index states.
        "sarj_standards.libs.linting.iac_guard_contracts.load", configured
    )
    adapter = CoreIAC(tmp_path)
    manifest = adapter.initialize(["main.tf"], original_revision=_REVISION)
    (tmp_path / CONTRACT_PATH).write_text(manifest)
    state.historic = state.index_manifest = manifest
    return _GuardFixture(adapter, state)


def _configuration() -> str:
    return '[iac.no-terraform-guard-blocks]\ncontracts = ".sarj-terraform-guards.json"\n'


def _write_guard_manifest(root: Path) -> None:
    (root / ".sarj-standards.toml").write_text(
        Manifest(
            version="9.4.5", configs=(), python_dest=".", typescript_dest=".", terraform_guard_contracts=CONTRACT_PATH
        ).render()
    )


def test_baseline_refresh_retires_guard_debt_after_contract_adoption(
    tmp_path: Path, guard_adapter: _GuardFixture
) -> None:
    _write_guard_manifest(tmp_path)
    selector = "iac:no-terraform-guard-blocks"
    raw = Standards(tmp_path).analyze(["main.tf"], mode=AnalysisMode.CORPUS, rules=[selector])
    path = tmp_path / "diagnostic-baseline.json"
    path.write_text(baseline.render(raw.diagnostics))
    assert sum(baseline.load(path).values()) == 1

    update = ["--root", str(tmp_path), "baseline", "update", "--rule", selector, "main.tf"]
    assert cli_main(update) == 0
    assert not baseline.load(path)

    unchanged = path.read_bytes()
    assert cli_main(update) == 0
    assert path.read_bytes() == unchanged
    guard_adapter.state.original = _ORIGINAL.replace("condition = var.approved", "condition = true")
    assert cli_main(update) == 2
    assert path.read_bytes() == unchanged


def test_tools_setup_rejects_invalid_guard_provenance_before_installation(
    guard_adapter: _GuardFixture,
) -> None:
    root = guard_adapter.adapter.root
    _write_guard_manifest(root)
    guard_adapter.state.original = _ORIGINAL.replace("condition = var.approved", "condition = true")

    with pytest.raises(ValueError, match="immutable original source"):
        devops.setup_tools_only(root)


def test_guard_contract_manifest_roundtrip(tmp_path: Path) -> None:
    manifest = Manifest(
        version="9.4.5", configs=(), python_dest=".", typescript_dest=".", terraform_guard_contracts=CONTRACT_PATH
    )
    (tmp_path / ".sarj-standards.toml").write_text(manifest.render())
    loaded = load(tmp_path)
    assert loaded is not None
    assert loaded.terraform_guard_contracts == CONTRACT_PATH
    (tmp_path / ".sarj-standards.toml").write_text(manifest.render().replace(CONTRACT_PATH, "../guards.json"))
    with pytest.raises(ValueError, match=r"guard|contract|SARJ222"):
        load(tmp_path)


def test_unchanged_guard_and_unrelated_policies(tmp_path: Path) -> None:
    path = tmp_path / "main.tf"
    path.write_text(_ORIGINAL)
    policy = GuardContracts(tmp_path, _entries())
    assert NoTerraformGuardBlocks(policy).check(path, _ORIGINAL) == []
    assert [d.code for d in NoTerraformGuardBlocks().check(path, _ORIGINAL)] == ["SARJ222"]
    diagnostics = analyze(["no-terraform-guard-blocks", "no-terraform-data-condition"], [path], guard_contracts=policy)
    assert [d.code for d in diagnostics] == ["SARJ210"]


@pytest.mark.parametrize(
    "source",
    [
        _ORIGINAL.replace("condition = var.approved", "condition = true"),
        _ORIGINAL.replace('"protected"', '"other"'),
        _ORIGINAL.replace("Ownership approval is required.", "Ignored."),
        _ORIGINAL.replace("precondition {", "postcondition {"),
        _ORIGINAL.replace(_GUARD, ""),
        _ORIGINAL.replace(_GUARD, _GUARD + _GUARD),
        _ORIGINAL
        + '\nvariable "extra" {\n validation {\n condition = var.extra\n error_message = "Required."\n }\n}\n',
    ],
)
def test_changed_or_missing_guard_rejected(source: str) -> None:
    with pytest.raises(ValueError, match=r"guard|contract|SARJ222"):
        verify_sources(_entries(), {"main.tf": source})


@pytest.mark.parametrize("path", ["../main.tf", "/main.tf", "./main.tf", "a//main.tf", "a\\main.tf", "main.hcl"])
def test_contract_exact_paths(path: str) -> None:
    with pytest.raises(ValueError, match=r"guard|contract|SARJ222"):
        contracts_for_source(path, _ORIGINAL)


@pytest.mark.parametrize(
    "source",
    [
        _ORIGINAL[:-5],
        _ORIGINAL + _ORIGINAL,
        _ORIGINAL.replace("condition = var.approved", "condition = var.approved\n condition = true"),
        _ORIGINAL.replace("    }\n", "      unknown = true\n    }\n"),
    ],
)
def test_malformed_or_ambiguous_guard_rejected(source: str) -> None:
    with pytest.raises((ValueError, TypeError)):
        contracts_for_source("main.tf", source)


def test_contract_normalizer_preserves_literals() -> None:
    verify_sources(
        _entries(), {"main.tf": _ORIGINAL.replace("condition = var.approved", "condition   =   var.approved # policy")}
    )
    verify_sources(_entries(), {"main.tf": _ORIGINAL + "\nlocals { first = true }\nlocals { second = false }\n"})
    with pytest.raises(ValueError, match=r"guard|contract|SARJ222"):
        verify_sources(_entries(), {"main.tf": _ORIGINAL.replace("Ownership approval", "Ownership  approval")})


def test_initializer_and_immutable_manifest(guard_adapter: _GuardFixture) -> None:
    policy = guard_adapter.adapter.prepare()
    assert policy is not None
    assert policy.entries == _entries()
    guard_adapter.state.introduced = True
    assert guard_adapter.adapter.prepare() == policy
    with pytest.raises(ValueError, match="regeneration"):
        guard_adapter.adapter.initialize(["main.tf"], original_revision=_REVISION)
    path = guard_adapter.adapter.root / CONTRACT_PATH
    path.write_text(path.read_text() + " ")
    with pytest.raises(ValueError, match=r"immutable.*changed"):
        guard_adapter.adapter.prepare()


@pytest.mark.parametrize(
    "source", [_ORIGINAL.replace("condition = var.approved", "condition = true"), _ORIGINAL.replace(_GUARD, "")]
)
def test_initializer_rejects_candidate_postimages(guard_adapter: _GuardFixture, source: str) -> None:
    adapter = guard_adapter.adapter
    (adapter.root / CONTRACT_PATH).unlink()
    (adapter.root / "main.tf").write_text(source)
    with pytest.raises(ValueError, match=r"guard|contract|SARJ222"):
        adapter.initialize(["main.tf"], original_revision=_REVISION)
    with pytest.raises(ValueError, match="exact immutable original HEAD"):
        adapter.initialize(["main.tf"], original_revision="c" * 40)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ('"schema": 1', '"schema": true'),
        ('"schema": 1', '"schema": 0, "schema": 1'),
        ('"schema": 1', '"schema": 1, "original_revision": "untrusted"'),
        ('"protected"', '"other"'),
        ('"main.tf"', '"missing.tf"'),
        ('"kind": "precondition"', '"kind": "validation"'),
    ],
)
def test_contract_tamper_rejected(guard_adapter: _GuardFixture, before: str, after: str) -> None:
    adapter = guard_adapter.adapter
    path = adapter.root / CONTRACT_PATH
    path.write_text(path.read_text().replace(before, after))
    with pytest.raises((ValueError, AssertionError)):
        adapter.prepare()


@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("missing", ["source", "manifest", "option"])
def test_stale_or_missing_contract_fails_closed(guard_adapter: _GuardFixture, *, staged: bool, missing: str) -> None:
    guard_adapter.adapter.staged = staged
    guard_adapter.state.introduced = True
    match missing:
        case "source":
            (guard_adapter.adapter.root / "main.tf").unlink()
        case "manifest":
            (guard_adapter.adapter.root / CONTRACT_PATH).unlink()
        case _:
            guard_adapter.state.option = False
    with pytest.raises(ValueError, match=r"guard|contract|SARJ222"):
        guard_adapter.adapter.prepare()


@pytest.mark.parametrize("staged", [False, True])
def test_retired_guard_keeps_the_original_contract(guard_adapter: _GuardFixture, *, staged: bool) -> None:
    guard_adapter.adapter.staged = staged
    guard_adapter.state.introduced = True
    source = _ORIGINAL.replace(_GUARD, "")
    (guard_adapter.adapter.root / "main.tf").write_text(source)
    guard_adapter.state.index_source = source
    original = (guard_adapter.adapter.root / CONTRACT_PATH).read_bytes()

    policy = guard_adapter.adapter.prepare()

    assert policy is not None
    assert policy.entries == frozenset()
    assert (guard_adapter.adapter.root / CONTRACT_PATH).read_bytes() == original


@pytest.mark.parametrize("changed", [False, True])
def test_prepare_reuses_only_exact_source_parses(
    guard_adapter: _GuardFixture, monkeypatch: pytest.MonkeyPatch, *, changed: bool
) -> None:
    guard_adapter.adapter.staged = True
    guard_adapter.state.introduced = True
    source = _ORIGINAL.replace('input = "unchanged"', 'input = "changed"') if changed else _ORIGINAL
    (guard_adapter.adapter.root / "main.tf").write_text(source)
    guard_adapter.state.index_source = source
    calls: list[str] = []

    def parse(path: str, text: str) -> tuple[GuardContract, ...]:
        assert path == "main.tf"
        calls.append(text)
        return contracts_for_source(path, text)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- count the independent native parser while preserving actual contract validation.
        "sarj_iac_lint.guard_contracts.contracts_for_source", parse
    )
    expected = [_ORIGINAL, source] if changed else [_ORIGINAL]
    first = guard_adapter.adapter.prepare()
    second = guard_adapter.adapter.prepare()
    assert first is not None
    assert second == first
    assert first.entries == _entries()
    assert calls == expected * 2


def test_staged_guard_and_option_cannot_hide_behind_worktree(guard_adapter: _GuardFixture) -> None:
    guard_adapter.adapter.staged = True
    assert guard_adapter.adapter.prepare() is not None
    guard_adapter.state.index_source = _ORIGINAL.replace("condition = var.approved", "condition = true")
    with pytest.raises(ValueError, match=r"guard|contract|SARJ222"):
        guard_adapter.adapter.prepare()
    guard_adapter.state.index_source = _ORIGINAL.replace(_GUARD, "")
    with pytest.raises(ValueError, match=r"guard|contract|SARJ222"):
        guard_adapter.adapter.prepare()
    guard_adapter.state.index_source = _ORIGINAL
    guard_adapter.state.index_option = False
    with pytest.raises(ValueError, match=r"guard|contract|SARJ222"):
        guard_adapter.adapter.prepare()


def test_contract_failures_block_empty_partial_and_full_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_self: CoreIAC) -> None:
        message = "missing guard in index"
        raise ValueError(message)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the production provenance boundary to exercise fail-closed history and index states.
        CoreIAC, "prepare", fail
    )
    (tmp_path / "unrelated.txt").write_text("unrelated\n")
    (tmp_path / "main.tf").write_text(_ORIGINAL)
    for selected in ([], ["unrelated.txt"], ["main.tf"]):
        report = analyze_core(selected, root=tmp_path)
        assert any(issue.kind == "guard-contract-failure" for tool in report.tools for issue in tool.issues)


def test_unlisted_guard_remains_error_and_nonbaselineable(tmp_path: Path) -> None:
    path = tmp_path / "new.tf"
    path.write_text(_ORIGINAL)
    diagnostics = analyze(["no-terraform-guard-blocks"], [path], guard_contracts=GuardContracts(tmp_path, _entries()))
    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ222"
    assert not diagnostics[0].baselineable
    assert not diagnostics[0].suppressible


def test_guard_contract_keeps_terraform_fail_closed_and_resource_address(tmp_path: Path) -> None:
    executable = shutil.which("terraform")
    assert executable is not None, "Terraform is required for the mandatory guard contract behavior proof"
    path = tmp_path / "main.tf"
    path.write_text(_ORIGINAL)
    original = path.read_bytes()
    assert NoTerraformGuardBlocks(GuardContracts(tmp_path, _entries())).check(path, _ORIGINAL) == []

    def terraform(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [executable, *arguments], cwd=tmp_path, capture_output=True, text=True, check=False, timeout=30
        )

    assert terraform("init", "-backend=false", "-input=false", "-no-color").returncode == 0
    denied = terraform("plan", "-input=false", "-no-color", "-var=approved=false")
    assert denied.returncode == 1
    assert "Ownership approval is required." in denied.stderr
    assert not (tmp_path / "terraform.tfstate").exists()
    assert terraform("plan", "-input=false", "-no-color", "-var=approved=true", "-out=valid.plan").returncode == 0
    shown = terraform("show", "-json", "valid.plan")
    assert shown.returncode == 0
    document = as_table(parse_json(shown.stdout))
    assert is_object_mapping(document)
    changes = document["resource_changes"]
    assert is_object_list(changes)
    assert len(changes) == 1
    resource = changes[0]
    assert is_object_mapping(resource)
    assert resource["address"] == "terraform_data.protected"
    change = resource["change"]
    assert is_object_mapping(change)
    assert change["actions"] == ["create"]
    after = change["after"]
    assert is_object_mapping(after)
    assert after["input"] == "unchanged"
    assert path.read_bytes() == original


def test_core_passes_verified_contracts_into_native_iac(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "main.tf").write_text(_ORIGINAL)
    policy = GuardContracts(tmp_path, _entries())

    def prepared(_self: CoreIAC) -> GuardContracts:
        return policy

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the production provenance boundary to exercise fail-closed history and index states.
        CoreIAC, "prepare", prepared
    )
    report = analyze_core(["main.tf"], root=tmp_path)
    assert not any(tool.issues for tool in report.tools)
    codes = {item.code for item in report.diagnostics}
    assert "SARJ222" not in codes
    assert "SARJ210" in codes


@pytest.mark.parametrize("mode", [AnalysisMode.RAW, AnalysisMode.CORPUS])
def test_policy_free_iac_analysis_retains_the_default_guard_ban(tmp_path: Path, mode: AnalysisMode) -> None:
    (tmp_path / "main.tf").write_text(_ORIGINAL)
    (tmp_path / ".sarj-standards.toml").write_text("schema = [\n")
    report = Standards(tmp_path).analyze(["main.tf"], mode=mode, rules=["iac:no-terraform-guard-blocks"])
    assert not report.issues
    assert [item.code for item in report.diagnostics] == ["SARJ222"]


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            f"core.hooksPath={root / '.git' / 'hooks'}",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.autocrlf=false",
            *arguments,
        ],
        cwd=root,
        env=isolated_environment(),
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    ).stdout.strip()


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "--all")
    _git(root, "commit", "--quiet", "-m", message)


@dataclass(frozen=True, slots=True)
class _RecordedGuardProof:
    revision: str
    introduction: str
    calls: tuple[tuple[str, ...], ...]
    reads: tuple[str, ...]


def _record_guard_proof(tmp_path: Path, paths: Sequence[str], *, staged: bool) -> _RecordedGuardProof:
    _git(tmp_path, "init", "--quiet", "--template=", "--initial-branch=main")
    for path in paths:
        (tmp_path / path).write_text(_ORIGINAL)
    _commit(tmp_path, "Original guards")
    revision = _git(tmp_path, "rev-parse", "HEAD")
    manifest = CoreIAC(tmp_path).initialize(paths, original_revision=revision)
    (tmp_path / CONTRACT_PATH).write_text(manifest)
    (tmp_path / ".sarj-standards.toml").write_text(
        Manifest(
            version="9.4.6", configs=(), python_dest=".", typescript_dest=".", terraform_guard_contracts=CONTRACT_PATH
        ).render()
    )
    _commit(tmp_path, "Adopt guards")
    introduction = _git(tmp_path, "rev-parse", "HEAD")
    calls: list[tuple[str, ...]] = []
    reads: list[str] = []

    class RecordingCoreIAC(CoreIAC):
        @override
        def _run(self, arguments: Sequence[str], stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
            calls.append(tuple(arguments))
            reads.append((stdin or b"").decode())
            return super()._run(arguments, stdin)

    assert RecordingCoreIAC(tmp_path, staged=staged).prepare() is not None
    return _RecordedGuardProof(revision, introduction, tuple(calls), tuple(filter(None, reads)))


@pytest.mark.parametrize(
    ("name", "count"),
    [("second.tf", 2), ("space name.tf", 2), ("tab\tname.tf", 2), ("literal[1].tf", 2), ("last.tf", 66)],
)
@pytest.mark.parametrize("staged", [False, True])
def test_guard_provenance_batches_literal_paths(tmp_path: Path, name: str, count: int, *, staged: bool) -> None:
    paths = ["main.tf", name, *(f"extra-{index}.tf" for index in range(count - 2))]
    proof = _record_guard_proof(tmp_path, paths, staged=staged)
    tree_reads = [arguments for arguments in proof.calls if arguments[0] == "ls-tree"]
    assert len(tree_reads) == (1 if count == 2 else 2)
    assert all(arguments[:4] == ("ls-tree", "-z", proof.revision, "--") for arguments in tree_reads)
    assert all(len(arguments) <= 68 for arguments in tree_reads)
    assert [path for arguments in tree_reads for path in arguments[4:]] == sorted(paths)
    index = [f":{path}" for path in (CONTRACT_PATH, ".sarj-standards.toml", *sorted(paths))] if staged else []
    names = [
        f"{proof.introduction}:{CONTRACT_PATH}",
        *index,
        *(f"{proof.revision}:{path}" for path in sorted(paths)),
    ]
    assert proof.reads == ("".join(f"{name}\0" for name in names),)
    assert {"show", "rev-parse"}.isdisjoint(arguments[0] for arguments in proof.calls[1:])


@pytest.mark.parametrize("kind", ["symlink", "directory", "missing"])
def test_batched_guard_original_still_requires_regular_blob(tmp_path: Path, kind: str) -> None:
    _git(tmp_path, "init", "--quiet", "--template=", "--initial-branch=main")
    path = tmp_path / "main.tf"
    if kind == "symlink":
        path.symlink_to("target.tf")
    elif kind == "directory":
        path.mkdir()
        (path / "nested.txt").write_text("original tree")
    (tmp_path / "target.tf").write_text(_ORIGINAL)
    _commit(tmp_path, "Original non-file guard path")
    revision = _git(tmp_path, "rev-parse", "HEAD")
    if kind == "symlink":
        path.unlink()
    elif kind == "directory":
        (path / "nested.txt").unlink()
        path.rmdir()
    path.write_text(_ORIGINAL)
    with pytest.raises(ValueError, match="regular immutable Git blob"):
        CoreIAC(tmp_path).initialize(["main.tf"], original_revision=revision)


def _adoption_branch(root: Path, source: str = _ORIGINAL) -> bytes:
    _git(root, "init", "--quiet", "--template=", "--initial-branch=main")
    (root / "main.tf").write_text(_ORIGINAL)
    _commit(root, "Original guards")
    _git(root, "switch", "--quiet", "--create", "adoption")
    (root / "migration.txt").write_text("Preparatory tooling change\n")
    (root / "main.tf").write_text(source)
    _commit(root, "Prepare migration")
    manifest = CoreIAC(root).initialize(["main.tf"], original_revision=_git(root, "rev-parse", "HEAD"))
    (root / CONTRACT_PATH).write_text(manifest, newline="\n")
    (root / ".sarj-standards.toml").write_text(
        Manifest(
            version="9.4.6", configs=(), python_dest=".", typescript_dest=".", terraform_guard_contracts=CONTRACT_PATH
        ).render()
    )
    _commit(root, "Adopt guard contracts")
    return manifest.encode()


def _integrate(root: Path, method: str) -> None:
    match method:
        case "merge":
            _git(root, "merge", "--no-ff", "-m", "Merge adoption", "adoption")
        case "squash":
            _git(root, "merge", "--squash", "adoption")
            _commit(root, "Squash adoption")
        case "rebase":
            _git(root, "switch", "--quiet", "adoption")
            _git(root, "rebase", "main")
            _git(root, "switch", "--quiet", "main")
            _git(root, "merge", "--ff-only", "adoption")
        case _:
            message = "Unsupported fixture integration method"
            raise ValueError(message)
    _git(root, "branch", "--delete", "--force", "adoption")
    _git(root, "reflog", "expire", "--expire=now", "--all")
    _git(root, "gc", "--prune=now")


def test_retirement_does_not_admit_changes_to_a_surviving_guard(tmp_path: Path) -> None:
    extra = _ORIGINAL[_ORIGINAL.index("resource ") :].replace('"protected"', '"other"')
    _adoption_branch(tmp_path, _ORIGINAL + extra)
    source = (_ORIGINAL + extra).replace(_GUARD, "", 1)
    (tmp_path / "main.tf").write_text(source)
    policy = CoreIAC(tmp_path).prepare()
    assert policy is not None
    assert len(policy.entries) == 1

    (tmp_path / "main.tf").write_text(source.replace("condition = var.approved", "condition = true"))
    with pytest.raises(ValueError, match=r"guard|contract"):
        CoreIAC(tmp_path).prepare()


@pytest.mark.parametrize("method", ["merge", "squash", "rebase"])
def test_retired_guard_survives_pr_integration(tmp_path: Path, method: str) -> None:
    manifest = _adoption_branch(tmp_path)
    (tmp_path / "main.tf").write_text(_ORIGINAL.replace(_GUARD, ""))
    _commit(tmp_path, "Retire the legacy guard")
    _git(tmp_path, "switch", "--quiet", "main")
    _integrate(tmp_path, method)

    assert (tmp_path / CONTRACT_PATH).read_bytes() == manifest
    policy = CoreIAC(tmp_path, staged=True).prepare()
    assert policy is not None
    assert policy.entries == frozenset()
    report = Standards(tmp_path).analyze([], rules=["iac:no-terraform-guard-blocks"])
    assert report.issues == ()


@pytest.mark.parametrize("method", ["merge", "squash", "rebase"])
@pytest.mark.parametrize("advance_main", [False, True])
def test_unchanged_guard_contract_survives_pr_integration(tmp_path: Path, method: str, *, advance_main: bool) -> None:
    manifest = _adoption_branch(tmp_path)
    assert CoreIAC(tmp_path).prepare() is not None
    _git(tmp_path, "switch", "--quiet", "main")
    if advance_main:
        (tmp_path / "unrelated.txt").write_text("Unrelated target-branch change\n")
        _commit(tmp_path, "Advance target branch")
    _integrate(tmp_path, method)

    assert (tmp_path / CONTRACT_PATH).read_bytes() == manifest
    assert (tmp_path / "main.tf").read_text() == _ORIGINAL
    assert CoreIAC(tmp_path).prepare() is not None
    report = Standards(tmp_path).analyze([], rules=["iac:no-terraform-guard-blocks"])
    assert report.issues == ()


@pytest.mark.parametrize("method", ["merge", "squash"])
def test_integration_cannot_grandfather_a_new_feature_branch_guard(tmp_path: Path, method: str) -> None:
    added = _ORIGINAL[_ORIGINAL.index("resource ") :].replace('"protected"', '"extra"')
    _adoption_branch(tmp_path, _ORIGINAL + added)
    assert CoreIAC(tmp_path).prepare() is not None
    _git(tmp_path, "switch", "--quiet", "main")
    _integrate(tmp_path, method)

    with pytest.raises(ValueError, match="immutable original source"):
        CoreIAC(tmp_path).prepare()
    report = Standards(tmp_path).analyze([], rules=["iac:no-terraform-guard-blocks"])
    assert any(issue.kind == "guard-contract-failure" for issue in report.issues)


@pytest.mark.parametrize("method", ["merge", "squash", "rebase"])
def test_integration_rejects_target_branch_guard_drift(tmp_path: Path, method: str) -> None:
    manifest = _adoption_branch(tmp_path)
    _git(tmp_path, "switch", "--quiet", "main")
    (tmp_path / "main.tf").write_text(_ORIGINAL.replace("condition = var.approved", "condition = true"))
    _commit(tmp_path, "Change target guard")
    _integrate(tmp_path, method)

    assert (tmp_path / CONTRACT_PATH).read_bytes() == manifest
    with pytest.raises(ValueError, match="immutable original source"):
        CoreIAC(tmp_path).prepare()


@pytest.mark.parametrize("change", ["manifest", "remove-reintroduce"])
def test_committed_contract_history_cannot_replace_frozen_policy(tmp_path: Path, change: str) -> None:
    manifest = _adoption_branch(tmp_path)
    path = tmp_path / CONTRACT_PATH
    if change == "manifest":
        path.write_bytes(manifest + b" ")
        _commit(tmp_path, "Change contract")
    else:
        path.unlink()
        _commit(tmp_path, "Remove contract")
        path.write_bytes(manifest)
        _commit(tmp_path, "Reintroduce contract")

    with pytest.raises(ValueError, match=r"immutable.*changed|removed and reintroduced"):
        CoreIAC(tmp_path).prepare()


def _promotion_branches(root: Path, *, destination: str = "new.tf", initial_extra: bool = True) -> bytes:
    _git(root, "init", "--quiet", "--template=", "--initial-branch=dev")
    extra = _ORIGINAL[_ORIGINAL.index("resource ") :].replace('"protected"', '"relocated"')
    (root / "main.tf").write_text(_ORIGINAL + extra if initial_extra else _ORIGINAL)
    _commit(root, "Original shared guards")
    _git(root, "branch", "preview")
    _git(root, "branch", "production")
    (root / "main.tf").write_text(_ORIGINAL)
    (root / destination).parent.mkdir(parents=True, exist_ok=True)
    (root / destination).write_text(extra)
    _commit(root, "Split existing dev guards before adoption")
    manifest = CoreIAC(root).initialize(["main.tf", destination], original_revision=_git(root, "rev-parse", "HEAD"))
    (root / CONTRACT_PATH).write_text(manifest, newline="\n")
    (root / ".sarj-standards.toml").write_text(
        Manifest(
            version="9.4.6", configs=(), python_dest=".", typescript_dest=".", terraform_guard_contracts=CONTRACT_PATH
        ).render()
    )
    _commit(root, "Adopt existing dev guards")
    assert CoreIAC(root).prepare() is not None
    return manifest.encode()


@pytest.mark.parametrize("target", ["preview", "production"])
@pytest.mark.parametrize("staged", [False, True])
def test_promotion_preserves_previously_adopted_source_guards(tmp_path: Path, target: str, *, staged: bool) -> None:
    manifest = _promotion_branches(tmp_path)
    _git(tmp_path, "switch", "--quiet", "preview")
    _git(tmp_path, "merge", "--no-ff", "-m", "Promote dev to preview", "dev")
    if target == "production":
        _git(tmp_path, "switch", "--quiet", target)
        _git(tmp_path, "merge", "--no-ff", "-m", "Promote preview to production", "preview")

    assert (tmp_path / CONTRACT_PATH).read_bytes() == manifest
    assert CoreIAC(tmp_path, staged=staged).prepare() is not None
    report = Standards(tmp_path).analyze([], rules=["iac:no-terraform-guard-blocks"])
    assert report.issues == ()


@pytest.mark.parametrize("change", ["target-guard", "source-guard", "manifest", "remove-reintroduce"])
def test_promotion_still_rejects_guard_or_contract_drift(tmp_path: Path, change: str) -> None:
    manifest = _promotion_branches(tmp_path)
    if change == "target-guard":
        _git(tmp_path, "switch", "--quiet", "preview")
        (tmp_path / "main.tf").write_text(_ORIGINAL.replace("condition = var.approved", "condition = true"))
        _commit(tmp_path, "Change target guard")
    else:
        match change:
            case "source-guard":
                (tmp_path / "new.tf").write_text(_ORIGINAL.replace("condition = var.approved", "condition = true"))
            case "manifest":
                (tmp_path / CONTRACT_PATH).write_bytes(manifest + b" ")
            case _:
                (tmp_path / CONTRACT_PATH).unlink()
                _commit(tmp_path, "Remove source contract")
                (tmp_path / CONTRACT_PATH).write_bytes(manifest)
        _commit(tmp_path, "Change source after adoption")
        _git(tmp_path, "switch", "--quiet", "preview")
    _git(tmp_path, "merge", "--no-ff", "-Xours", "-m", "Promote source", "dev")

    with pytest.raises(ValueError, match=r"guard|contract|immutable"):
        CoreIAC(tmp_path).prepare()


@pytest.mark.parametrize(("destination", "initial_extra"), [("module/new.tf", True), ("new.tf", False)])
def test_promotion_cannot_grandfather_new_or_cross_module_guards(
    tmp_path: Path, destination: str, *, initial_extra: bool
) -> None:
    _promotion_branches(tmp_path, destination=destination, initial_extra=initial_extra)
    _git(tmp_path, "switch", "--quiet", "preview")
    _git(tmp_path, "merge", "--no-ff", "-m", "Promote source", "dev")

    with pytest.raises(ValueError, match=r"guard|contract|immutable"):
        CoreIAC(tmp_path).prepare()


_RESOURCE = _ORIGINAL[_ORIGINAL.index("resource ") :]
_INPUT = 'variable "approved" {\n  type = bool\n}\n'
_MOVED = "moved {\n  from = terraform_data.protected\n  to   = module.app.terraform_data.protected\n}\n"


def _adopted(root: Path, source: str = _ORIGINAL, *, others: Mapping[str, str] | None = None) -> None:
    _git(root, "init", "--quiet", "--template=", "--initial-branch=main")
    sources = {"main.tf": source, **(others or {})}
    for path, text in sources.items():
        (root / path).write_text(text)
    _commit(root, "Original guards")
    manifest = CoreIAC(root).initialize(tuple(sources), original_revision=_git(root, "rev-parse", "HEAD"))
    (root / CONTRACT_PATH).write_text(manifest, newline="\n")
    (root / ".sarj-standards.toml").write_text(
        Manifest(
            version="9.4.6", configs=(), python_dest=".", typescript_dest=".", terraform_guard_contracts=CONTRACT_PATH
        ).render()
    )
    _commit(root, "Adopt guard contracts")


def _slow_git(monkeypatch: pytest.MonkeyPatch, *, slow_reads: int, stopped_after: float = 10) -> None:
    remaining = iter(range(slow_reads))

    def starved(
        argv: Sequence[str],
        *,
        environment: Mapping[str, str],
        stdin: bytes | None,
        limit: timedelta,
        wall_limit: timedelta,
    ) -> subprocess.CompletedProcess[bytes]:
        if "log" in argv and next(remaining, None) is not None:
            raise subprocess.TimeoutExpired(argv, stopped_after)
        return run_bounded_query(argv, environment=environment, stdin=stdin, limit=limit, wall_limit=wall_limit)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- only an intercepted process call reproduces a Git timeout without waiting for it.
        "sarj_standards.libs.linting.iac_guard_contracts.run_bounded_query", starved
    )


def test_one_slow_git_read_does_not_fail_the_analysis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _adopted(tmp_path)
    _slow_git(monkeypatch, slow_reads=1)

    assert not _findings(tmp_path, "main.tf")


def test_git_that_stays_slow_still_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _adopted(tmp_path)
    _slow_git(monkeypatch, slow_reads=2)

    with pytest.raises(subprocess.TimeoutExpired):
        CoreIAC(tmp_path).prepare()


def test_git_that_waited_long_for_a_cpu_is_not_tried_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _adopted(tmp_path)
    _slow_git(monkeypatch, slow_reads=1, stopped_after=25)

    with pytest.raises(subprocess.TimeoutExpired):
        CoreIAC(tmp_path).prepare()


def _count_proofs(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    proofs: list[bool] = []
    prepare = CoreIAC.prepare

    def counted(self: CoreIAC) -> GuardContracts | None:
        proofs.append(self.staged)
        return prepare(self)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- tell a proof from the started process apart from one made in this process.
        CoreIAC, "prepare", counted
    )
    return proofs


@pytest.mark.parametrize(
    ("selected", "changed", "proofs"),
    [
        pytest.param("notes.txt", "notes.txt", [], id="proven-early"),
        pytest.param("main.tf", "notes.txt", [True], id="terraform-needs-the-contracts"),
        pytest.param("notes.txt", CONTRACT_PATH, [True], id="tampered-manifest"),
        pytest.param("notes.txt", "main.tf", [True], id="worktree-differs-from-index"),
    ],
)
def test_only_a_successful_early_proof_replaces_the_guard_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, selected: str, changed: str, proofs: list[bool]
) -> None:
    _adopted(tmp_path)
    (tmp_path / "notes.txt").write_text("notes\n")
    _git(tmp_path, "add", "notes.txt")
    path = tmp_path / changed
    path.write_text(path.read_text().replace("Ownership approval", "Ownership approvals"))
    inline = analyze_core([selected], root=tmp_path, staged=True)
    counted = _count_proofs(monkeypatch)

    with repository_process.started(tmp_path):
        report = analyze_core([selected], root=tmp_path, staged=True)

    assert counted == proofs
    assert report.issues == inline.issues
    assert bool(report.issues) is (changed != "notes.txt")
    assert report.diagnostics == inline.diagnostics


def test_an_early_guard_proof_counts_once_and_only_for_its_repository(tmp_path: Path) -> None:
    _adopted(tmp_path)

    with repository_process.started(tmp_path):
        assert not repository_process.has_guard_proof(tmp_path.parent)
        assert repository_process.has_guard_proof(tmp_path)
        assert not repository_process.has_guard_proof(tmp_path)
    assert not repository_process.has_guard_proof(tmp_path)


def test_parallel_analysis_uses_the_early_guard_proof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _adopted(tmp_path)
    (tmp_path / "notes.txt").write_text("notes\n")
    _git(tmp_path, "add", "notes.txt")
    proofs = _count_proofs(monkeypatch)

    with repository_process.started(tmp_path):
        Standards(tmp_path).analyze(["notes.txt"], staged=True, external=True, jobs=2)

    assert proofs == []


def test_no_early_guard_proof_without_a_manifest(tmp_path: Path) -> None:
    _adopted(tmp_path)
    (tmp_path / CONTRACT_PATH).unlink()

    with repository_process.started(tmp_path):
        assert not repository_process.has_guard_proof(tmp_path)


def _move_into_module(
    root: Path,
    *,
    binding: str = "var.approved",
    resource: str = _RESOURCE,
    moved: str = _MOVED,
    declaration: str = _INPUT,
) -> None:
    (root / "app").mkdir(exist_ok=True)
    (root / "app" / "main.tf").write_text(declaration + resource)
    call = f'module "app" {{\n  source   = "./app"\n  approved = {binding}\n}}\n'
    (root / "main.tf").write_text(_ORIGINAL[: _ORIGINAL.index("resource ")] + call + moved)


def _findings(root: Path, path: str, *, staged: bool = False) -> list[str]:
    policy = CoreIAC(root, staged=staged).prepare()
    assert policy is not None
    file = root / path
    return [item.code for item in NoTerraformGuardBlocks(policy).check(file, file.read_text())]


def _errors(root: Path, path: str, *, staged: bool = False) -> list[str]:
    policy = CoreIAC(root, staged=staged).prepare()
    assert policy is not None
    file = root / path
    found = NoTerraformGuardBlocks(policy).check(file, file.read_text())
    return [item.code for item in found if item.severity is DefaultLevel.ERROR]


@pytest.mark.parametrize("state", ["worktree", "staged", "committed"])
def test_moved_block_carries_guard_into_module(tmp_path: Path, state: str) -> None:
    _adopted(tmp_path)
    _move_into_module(tmp_path)
    if state == "staged":
        _git(tmp_path, "add", "--all")
    elif state == "committed":
        _commit(tmp_path, "Move protected into a module")

    assert _findings(tmp_path, "app/main.tf", staged=state == "staged") == []


@pytest.mark.parametrize("method", ["merge", "squash", "rebase"])
def test_relocated_guard_survives_moved_block_cleanup(tmp_path: Path, method: str) -> None:
    _adopted(tmp_path)
    _git(tmp_path, "switch", "--quiet", "--create", "adoption")
    _move_into_module(tmp_path)
    _commit(tmp_path, "Move protected into a module")
    _git(tmp_path, "switch", "--quiet", "main")
    _integrate(tmp_path, method)
    _move_into_module(tmp_path, moved="")
    _commit(tmp_path, "Delete applied moved blocks")

    assert _findings(tmp_path, "app/main.tf") == []


@pytest.mark.parametrize(
    "change",
    [
        "no-moved-block",
        "changed-guard",
        "constant-binding",
        "transformed-binding",
        "local-reference",
        "wrong-target",
        "duplicated-target",
        "other-resource-type",
        "non-nullable-input",
        "converted-input",
    ],
)
def test_relocation_rejects_unproven_moves(tmp_path: Path, change: str) -> None:
    _adopted(tmp_path)
    renamed = _RESOURCE.replace('"protected"', '"other"')
    match change:
        case "no-moved-block":
            _move_into_module(tmp_path, moved="")
        case "changed-guard":
            _move_into_module(tmp_path, resource=_RESOURCE.replace('required."', 'required!"'))
        case "constant-binding":
            _move_into_module(tmp_path, binding="true")
        case "transformed-binding":
            _move_into_module(tmp_path, binding="!var.approved")
        case "local-reference":
            local = "locals {\n  approved = var.approved\n}\n"
            _move_into_module(tmp_path, resource=local + _RESOURCE.replace("var.approved", "local.approved"))
        case "wrong-target":
            _move_into_module(tmp_path, resource=_RESOURCE + renamed, moved=_MOVED.replace("protected\n}", "other\n}"))
        case "other-resource-type":
            _move_into_module(
                tmp_path,
                resource=_RESOURCE.replace("terraform_data", "null_resource"),
                moved=_MOVED.replace("app.terraform_data", "app.null_resource"),
            )
        case "non-nullable-input":
            _move_into_module(tmp_path, declaration=_INPUT.replace("}", "  default  = true\n  nullable = false\n}"))
        case "converted-input":
            _move_into_module(tmp_path, declaration=_INPUT.replace("bool", "string"))
        case _:
            _move_into_module(tmp_path, resource=_RESOURCE + renamed)
            (tmp_path / "main.tf").write_text(
                (tmp_path / "main.tf").read_text()
                + _MOVED.replace("app.terraform_data.protected", "app.terraform_data.other")
            )
    _commit(tmp_path, "Move protected without proof")

    assert "SARJ222" in _findings(tmp_path, "app/main.tf")


def test_relocation_rejects_guards_reading_their_own_resource(tmp_path: Path) -> None:
    source = _ORIGINAL.replace("condition = var.approved", 'condition = self.input == "unchanged"')
    _adopted(tmp_path, source)
    _move_into_module(tmp_path, resource=source[source.index("resource ") :].replace('"unchanged"', "var.approved", 1))
    _commit(tmp_path, "Move protected and change what self reads")

    assert "SARJ222" in _findings(tmp_path, "app/main.tf")


def test_relocation_accepts_a_nullable_input_with_a_default(tmp_path: Path) -> None:
    _adopted(tmp_path)
    _move_into_module(tmp_path, declaration=_INPUT.replace("}", "  default = false\n}"))
    _commit(tmp_path, "Move protected with a defaulted input")

    assert _findings(tmp_path, "app/main.tf") == []


@pytest.mark.parametrize("separately", [True, False])
def test_promotion_needs_the_move_before_its_cleanup(tmp_path: Path, *, separately: bool) -> None:
    _adopted(tmp_path)
    _git(tmp_path, "switch", "--quiet", "--create", "dev")
    _move_into_module(tmp_path)
    _commit(tmp_path, "Move protected into a module")
    if separately:
        _git(tmp_path, "switch", "--quiet", "main")
        _git(tmp_path, "merge", "--no-ff", "-m", "Promote move", "dev")
        _git(tmp_path, "switch", "--quiet", "dev")
    _move_into_module(tmp_path, moved="")
    _commit(tmp_path, "Delete applied moved blocks")
    _git(tmp_path, "switch", "--quiet", "main")
    _git(tmp_path, "merge", "--no-ff", "-m", "Promote cleanup", "dev")

    assert ("SARJ222" in _findings(tmp_path, "app/main.tf")) is not separately


def test_relocation_allows_deleting_the_recorded_file(tmp_path: Path) -> None:
    _adopted(tmp_path)
    _move_into_module(tmp_path)
    (tmp_path / "root.tf").write_text((tmp_path / "main.tf").read_text())
    (tmp_path / "main.tf").unlink()
    _commit(tmp_path, "Move protected into a module")

    assert _findings(tmp_path, "app/main.tf") == []


def test_unproven_deletion_of_the_recorded_file_still_fails_closed(tmp_path: Path) -> None:
    _adopted(tmp_path)
    _move_into_module(tmp_path, moved="")
    (tmp_path / "root.tf").write_text((tmp_path / "main.tf").read_text())
    (tmp_path / "main.tf").unlink()
    _commit(tmp_path, "Delete the guarded file")

    with pytest.raises(ValueError, match="missing"):
        CoreIAC(tmp_path).prepare()


def _delete_after(root: Path, *versions: str) -> None:
    for version in versions:
        (root / "main.tf").write_text(version)
        _commit(root, "Change the guarded file")
    (root / "main.tf").unlink()
    _git(root, "add", "--all")


@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("remaining", ["", _INPUT])
def test_a_file_whose_guards_were_retired_may_be_deleted(tmp_path: Path, remaining: str, *, staged: bool) -> None:
    _adopted(tmp_path)
    _delete_after(tmp_path, remaining)
    pending = CoreIAC(tmp_path, staged=staged).prepare()
    _commit(tmp_path, "Delete the file")
    committed = CoreIAC(tmp_path, staged=staged).prepare()

    assert pending == committed == GuardContracts(tmp_path, frozenset())


def test_a_retired_file_with_an_unusual_name_may_be_deleted(tmp_path: Path) -> None:
    _git(tmp_path, "init", "--quiet", "--template=", "--initial-branch=main")
    path = tmp_path / "caf\u00e9.tf"
    path.write_text(_ORIGINAL)
    _commit(tmp_path, "Original guards")
    manifest = CoreIAC(tmp_path).initialize([path.name], original_revision=_git(tmp_path, "rev-parse", "HEAD"))
    (tmp_path / CONTRACT_PATH).write_text(manifest, newline="\n")
    (tmp_path / ".sarj-standards.toml").write_text(
        Manifest(
            version="9.4.6", configs=(), python_dest=".", typescript_dest=".", terraform_guard_contracts=CONTRACT_PATH
        ).render()
    )
    path.write_text("")
    _commit(tmp_path, "Adopt guard contracts and retire the guard")
    path.unlink()
    _commit(tmp_path, "Delete the file")

    assert CoreIAC(tmp_path).prepare() == GuardContracts(tmp_path, frozenset())


@pytest.mark.parametrize(
    "versions",
    [(), ("", _ORIGINAL), (_ORIGINAL + _INPUT.replace("approved", "other"),)],
    ids=["never-retired", "retired-and-restored", "unrelated-change"],
)
def test_deleting_a_file_that_still_had_a_guard_fails_closed(tmp_path: Path, versions: tuple[str, ...]) -> None:
    _adopted(tmp_path)
    _delete_after(tmp_path, *versions)
    with pytest.raises(ValueError, match=r"main\.tf; merge the removal of its guards"):
        CoreIAC(tmp_path).prepare()

    _commit(tmp_path, "Delete the guarded file")
    with pytest.raises(ValueError, match=r"main\.tf; merge the removal of its guards"):
        CoreIAC(tmp_path).prepare()


def test_deleting_a_file_with_one_of_two_guards_left_fails_closed(tmp_path: Path) -> None:
    _adopted(tmp_path, _ORIGINAL + _RESOURCE.replace('"protected"', '"second"'))
    _delete_after(tmp_path, _ORIGINAL)

    with pytest.raises(ValueError, match="merge the removal of its guards"):
        CoreIAC(tmp_path).prepare()


@pytest.mark.parametrize(("path", "refused"), [("other.tf", False), ("app/other.tf", True)])
def test_a_retired_guard_may_return_only_in_its_own_module(tmp_path: Path, path: str, *, refused: bool) -> None:
    _adopted(tmp_path)
    (tmp_path / "app").mkdir()
    (tmp_path / "main.tf").write_text("")
    _commit(tmp_path, "Retire the guard")
    (tmp_path / "main.tf").unlink()
    (tmp_path / path).write_text(_ORIGINAL)
    _commit(tmp_path, "Bring the guard back elsewhere")

    assert ("SARJ222" in _findings(tmp_path, path)) is refused


_VALIDATED = """variable "replicas" {
  type = number
  validation {
    condition     = var.replicas > 0
    error_message = "Require a positive replica count."
  }
}
"""


@pytest.mark.parametrize("state", ["worktree", "staged", "committed"])
@pytest.mark.parametrize("source", [_VALIDATED, _ORIGINAL], ids=["variable", "resource"])
@pytest.mark.parametrize("remaining", ["", _INPUT, None], ids=["emptied", "kept", "deleted"])
def test_guard_follows_its_block_to_another_file_of_the_module(
    tmp_path: Path, source: str, remaining: str | None, state: str
) -> None:
    _adopted(tmp_path, source)
    (tmp_path / "variables.tf").write_text(source)
    if remaining is None:
        (tmp_path / "main.tf").unlink()
    else:
        (tmp_path / "main.tf").write_text(remaining.replace("approved", "other"))
    if state == "staged":
        _git(tmp_path, "add", "--all")
    elif state == "committed":
        _commit(tmp_path, "Move the block")

    assert "SARJ222" not in _errors(tmp_path, "variables.tf", staged=state == "staged")


def test_guard_follows_its_block_into_a_recorded_file(tmp_path: Path) -> None:
    _adopted(tmp_path, _VALIDATED, others={"variables.tf": _VALIDATED.replace("replicas", "nodes")})
    (tmp_path / "variables.tf").write_text(_VALIDATED.replace("replicas", "nodes") + _VALIDATED)
    (tmp_path / "main.tf").unlink()

    assert not _errors(tmp_path, "variables.tf")


@pytest.mark.parametrize("change", ["condition", "message", "owner", "kept-copy", "other-module", "override"])
def test_a_guard_that_did_not_only_change_its_file_is_new(tmp_path: Path, change: str) -> None:
    _adopted(tmp_path, _VALIDATED)
    source, path, remaining = _VALIDATED, "variables.tf", ""
    match change:
        case "condition":
            source = source.replace("> 0", "> 1")
        case "message":
            source = source.replace("positive", "large")
        case "owner":
            source = source.replace('variable "replicas"', 'variable "nodes"')
        case "kept-copy":
            remaining = 'variable "replicas" {\n  type = number\n}\n'
        case "other-module":
            path = "app/variables.tf"
        case _:
            remaining, path = 'variable "replicas" {\n  type = number\n}\n', "variables_override.tf"
    (tmp_path / "app").mkdir()
    (tmp_path / path).write_text(source)
    (tmp_path / "main.tf").write_text(remaining)
    _commit(tmp_path, "Move and change the guard")

    assert _errors(tmp_path, path) == ["SARJ222"]


@pytest.mark.parametrize("path", ["main.tf", "variables_override.tf"])
def test_a_second_declaration_after_the_move_is_refused(tmp_path: Path, path: str) -> None:
    _adopted(tmp_path, _VALIDATED)
    (tmp_path / "variables.tf").write_text(_VALIDATED)
    (tmp_path / "main.tf").write_text(_INPUT)
    _commit(tmp_path, "Move the block")
    (tmp_path / path).write_text('variable "replicas" {\n  type = number\n}\n')
    _commit(tmp_path, "Declare the input again")

    assert _errors(tmp_path, "variables.tf") == ["SARJ222"]


def test_a_second_declaration_only_in_the_index_is_refused(tmp_path: Path) -> None:
    _adopted(tmp_path, _VALIDATED)
    (tmp_path / "main.tf").rename(tmp_path / "variables.tf")
    (tmp_path / "other_override.tf").write_text('variable "replicas" {\n  type = number\n}\n')
    _git(tmp_path, "add", "--all")
    (tmp_path / "other_override.tf").unlink()

    with pytest.raises(ValueError, match="merge the removal of its guards"):
        CoreIAC(tmp_path, staged=True).prepare()


def test_deleting_the_last_of_two_files_a_guard_moved_to_fails_closed(tmp_path: Path) -> None:
    _adopted(tmp_path, _VALIDATED)
    (tmp_path / "main.tf").rename(tmp_path / "inputs.tf")
    _commit(tmp_path, "Move the block and delete the recorded file")
    (tmp_path / "inputs.tf").write_text(_INPUT)
    (tmp_path / "variables.tf").write_text(_VALIDATED)
    _commit(tmp_path, "Move the block again and keep the middle file")
    (tmp_path / "variables.tf").unlink()
    _commit(tmp_path, "Delete the guarded file")

    with pytest.raises(ValueError, match="merge the removal of its guards"):
        CoreIAC(tmp_path).prepare()


@pytest.mark.parametrize("last_path", ["inputs.tf", "variables.tf"])
def test_a_moved_guard_can_be_retired_later(tmp_path: Path, last_path: str) -> None:
    _adopted(tmp_path, _VALIDATED)
    (tmp_path / "main.tf").rename(tmp_path / "inputs.tf")
    _commit(tmp_path, "Move the block and delete the recorded file")
    (tmp_path / "inputs.tf").write_text(_INPUT)
    _commit(tmp_path, "Retire the guard")
    (tmp_path / "inputs.tf").rename(tmp_path / last_path)
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "commit", "--quiet", "--allow-empty", "-m", "Rename the second file")

    assert CoreIAC(tmp_path).prepare() == GuardContracts(tmp_path, frozenset())


def test_deleting_the_file_a_guard_moved_to_fails_closed(tmp_path: Path) -> None:
    _adopted(tmp_path, _VALIDATED)
    (tmp_path / "main.tf").rename(tmp_path / "inputs.tf")
    _commit(tmp_path, "Move the block and delete the recorded file")
    (tmp_path / "inputs.tf").unlink()
    _commit(tmp_path, "Delete the guarded file")

    with pytest.raises(ValueError, match="merge the removal of its guards"):
        CoreIAC(tmp_path).prepare()


def test_relocation_follows_chained_moves_in_and_out_of_modules(tmp_path: Path) -> None:
    _adopted(tmp_path)
    _move_into_module(tmp_path)
    _commit(tmp_path, "Move protected into a module")
    (tmp_path / "app" / "inner").mkdir()
    (tmp_path / "app" / "inner" / "main.tf").write_text(_INPUT + _RESOURCE)
    inner = 'module "inner" {\n  source   = "./inner"\n  approved = var.approved\n}\n'
    hop = "moved {\n  from = terraform_data.protected\n  to   = module.inner.terraform_data.protected\n}\n"
    (tmp_path / "app" / "main.tf").write_text(_INPUT + inner + hop)
    _commit(tmp_path, "Move protected deeper")
    assert _findings(tmp_path, "app/inner/main.tf") == []

    (tmp_path / "app" / "main.tf").write_text(_INPUT)
    shutil.rmtree(tmp_path / "app" / "inner")
    out = "moved {\n  from = module.app.module.inner.terraform_data.protected\n  to   = terraform_data.restored\n}\n"
    (tmp_path / "main.tf").write_text(
        _ORIGINAL[: _ORIGINAL.index("resource ")]
        + 'module "app" {\n  source   = "./app"\n  approved = var.approved\n}\n'
        + _RESOURCE.replace('"protected"', '"restored"')
        + out
    )
    _commit(tmp_path, "Move protected back out")
    assert _findings(tmp_path, "main.tf") == []


def test_relocated_guard_keeps_terraform_behavior_and_state(tmp_path: Path) -> None:
    executable = shutil.which("terraform")
    assert executable is not None, "Terraform is required for the mandatory guard relocation proof"

    def terraform(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [executable, *arguments], cwd=tmp_path, capture_output=True, text=True, check=False, timeout=60
        )

    (tmp_path / "main.tf").write_text(_ORIGINAL)
    assert terraform("init", "-backend=false", "-input=false", "-no-color").returncode == 0
    assert terraform("apply", "-auto-approve", "-input=false", "-no-color", "-var=approved=true").returncode == 0
    _move_into_module(tmp_path)
    assert terraform("init", "-backend=false", "-input=false", "-no-color").returncode == 0

    denied = terraform("plan", "-input=false", "-no-color", "-var=approved=false")
    assert denied.returncode == 1
    assert "Ownership approval is required." in denied.stderr
    assert terraform("plan", "-input=false", "-no-color", "-var=approved=true", "-out=moved.plan").returncode == 0
    shown = terraform("show", "-json", "moved.plan")
    assert shown.returncode == 0
    changes = as_table(parse_json(shown.stdout))["resource_changes"]
    assert is_object_list(changes)
    assert [(change["address"], change["previous_address"]) for change in changes if is_object_mapping(change)] == [
        ("module.app.terraform_data.protected", "terraform_data.protected")
    ]
    assert all(
        is_object_mapping(c) and is_object_mapping(c["change"]) and c["change"]["actions"] == ["no-op"] for c in changes
    )
