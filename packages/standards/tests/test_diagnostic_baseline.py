from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import timedelta
from functools import partial
import json
import multiprocessing
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING, Unpack

import pytest
from sarj_python_lint.rules import REGISTRY as PYTHON_RULES
from sarj_python_lint.rules.excessive_commentary import ExcessiveCommentary

from sarj_standards import api
from sarj_standards._meta import CONFIGS_DIR
from sarj_standards.cli import main as cli
from sarj_standards.cli.main import main as cli_main
from sarj_standards.libs.adoption.manifest import (
    ALL_CAPABILITIES,
    MANIFEST_NAME,
    ExclusionOverride,
    Manifest,
    as_table,
    load as load_manifest,
)
from sarj_standards.libs.diagnostics import (
    AnalysisReport,
    Completion,
    Conclusion,
    CoverageNotice,
    Diagnostic,
    ExecutionIssue,
    Location,
    Position,
    Region,
    Severity,
    ToolReport,
    baseline,
    diagnostic_fingerprint,
)
from sarj_standards.libs.diagnostics.serialize import to_github, to_sarif, to_text
from sarj_standards.libs.diagnostics.unfinished import has_findings_to_fix, unfinished_steps_text
from sarj_standards.libs.json_boundary import parse_unique_json
from sarj_standards.libs.linting import autofix, external
from sarj_standards.libs.linting.analysis import analyze, native_metadata, normalize_native, report_from_tools
from sarj_standards.libs.linting.policy import Policy
from sarj_standards.libs.rules import oxlint_ids
from tests.manifests import make_manifest


if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from pydantic import JsonValue
    from sarj_python_lint.rule_base import Diagnostic as PythonDiagnostic

    from tests.call_contracts import ExternalAnalyzeOptions, StandardsAnalyzeOptions


@dataclass(slots=True)
class _CallbackState:
    checks: int = 0


def _manifest(
    path: str | None = None,
    *,
    verify_paths: tuple[str, ...] = (".",),
) -> Manifest:
    return replace(
        make_manifest(api.__version__), hook_manager="none", verify_paths=verify_paths, diagnostic_baseline=path
    )


def _policy_baseline(diagnostics: tuple[Diagnostic, ...]) -> str:
    return baseline.render(
        diagnostics,
        bundle_version=api.__version__,
        consumer_base_sha="0" * 40,
        catalog_digest=baseline.bundled_catalog_digest(),
    )


_COVERED_SOURCE = "# ========\nvalue = 10000000\n"
_COMMENT_RULE = "python:no-comment-cruft"


@pytest.fixture
def baselined_fix_workspace(git_root: Path) -> Path:
    selected = git_root / "batch"
    selected.mkdir()
    for path in (selected / "covered.py", selected / "new.py", git_root / "outside.py"):
        path.write_text(_COVERED_SOURCE, encoding="utf-8")

    terraform_test = git_root / "module.tftest.hcl"
    terraform_test.write_text('run "example" {}\n', encoding="utf-8")
    subprocess.run(("git", "add", terraform_test.name), cwd=git_root, check=True)
    initial = api.Standards(git_root).analyze(
        ["batch/covered.py", "outside.py"],
        mode=api.AnalysisMode.RAW,
        rules=[_COMMENT_RULE, "python:numeric-literal-separators"],
    )
    ledger = git_root / "diagnostic-baseline.json"
    ledger.write_text(_policy_baseline(initial.diagnostics), encoding="utf-8")
    (git_root / MANIFEST_NAME).write_text(_manifest(ledger.name).render(), encoding="utf-8")
    return git_root


def test_baseline_fix_names_a_refused_module_and_fixes_the_rest(
    git_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rule = "iac:conditional-resource-presence"
    counted = 'resource "terraform_data" "this" {\n  count = true ? 2 : 0\n}\n'
    hashed = counted + 'locals { fingerprint = filesha256("${path.module}/main.tf") }\n'
    sources = {"hashed/main.tf": hashed.encode(), "plain/main.tf": counted.encode()}
    for name, source in sources.items():
        (git_root / name).parent.mkdir()
        (git_root / name).write_bytes(source)
    initial = api.Standards(git_root).analyze(["hashed", "plain"], mode=api.AnalysisMode.RAW, rules=[rule])
    ledger = git_root / "diagnostic-baseline.json"
    ledger.write_text(_policy_baseline(initial.diagnostics), encoding="utf-8")
    (git_root / MANIFEST_NAME).write_text(_manifest(ledger.name).render(), encoding="utf-8")

    assert cli_main(["--root", str(git_root), "baseline", "fix", "--rule", rule, "hashed", "plain"]) == 1

    output = capsys.readouterr()
    assert "Fixed 1 file(s) and removed 1 accepted diagnostic(s)." in output.out
    assert "not fixed: Terraform module hashed" in output.err
    assert [name for name, source in sources.items() if (git_root / name).read_bytes() != source] == ["plain/main.tf"]


_DECLARATIONS = "iac:canonical-terraform-declarations"
_ZONE = 'variable "zone" {\n  type = string\n}\n'
_OPTION = 'output "size" {\n  value = lookup(var.sizes, "small", null)\n}\n'
_SIZES = 'variable "sizes" {\n  type = map(any)\n}\n'


def _accept_module(root: Path, files: Mapping[str, str], *, others: tuple[Diagnostic, ...] = ()) -> Path:
    (root / "app").mkdir()
    for name, source in files.items():
        (root / "app" / name).write_text(source, encoding="utf-8")
    initial = api.Standards(root).analyze(["app"], mode=api.AnalysisMode.RAW)
    ledger = root / "diagnostic-baseline.json"
    ledger.write_text(_policy_baseline((*initial.diagnostics, *others)), encoding="utf-8")
    (root / MANIFEST_NAME).write_text(_manifest(ledger.name).render(), encoding="utf-8")
    _commit(root)
    return root / "app"


def _commit(root: Path) -> None:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
    subprocess.run(("git", "add", "--all"), cwd=root, check=True)
    subprocess.run(("git", *identity, "commit", "--quiet", "--message", "module"), cwd=root, check=True)


def _texts(module: Path) -> dict[str, str]:
    return {path.name: path.read_bytes().decode() for path in module.iterdir()}


def test_baseline_fix_moves_only_declarations_without_another_finding(
    git_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = {"main.tf": f"{_OPTION}\n{_ZONE}", "variables.tf": _SIZES, "outputs.tf": ""}
    module = _accept_module(git_root, files)
    command = ["--root", str(git_root), "baseline", "fix", "--rule", _DECLARATIONS, "app"]

    assert cli_main(command) == 0

    output = capsys.readouterr()
    assert "Fixed 2 file(s) and removed 1 accepted diagnostic(s)." in output.out
    assert "not moved (SARJ224): app/main.tf: output size: it or its file has another accepted finding" in output.err
    moved = {"main.tf": _OPTION, "variables.tf": f"{_SIZES}\n{_ZONE}", "outputs.tf": ""}
    assert _texts(module) == moved
    assert not api.Standards(git_root).analyze(["app"]).diagnostics
    assert cli_main(command) == 0
    assert _texts(module) == moved


def test_baseline_fix_keeps_declarations_of_a_file_with_an_accepted_finding_of_another_tool(
    git_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = {"main.tf": _ZONE, "variables.tf": ""}
    unformatted = Diagnostic(
        "fmt",
        "Run terraform fmt",
        Severity.ERROR,
        "terraform",
        Location("app/main.tf"),
        rule_id="fmt",
        fingerprint="f" * 64,
    )
    module = _accept_module(git_root, files, others=(unformatted,))

    assert cli_main(["--root", str(git_root), "baseline", "fix", "--rule", _DECLARATIONS, "app"]) == 0

    assert "app/main.tf: variable zone: it or its file has another accepted finding" in capsys.readouterr().err
    assert _texts(module) == files


def test_baseline_fix_moves_nothing_while_a_module_file_differs_from_the_last_commit(
    git_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _accept_module(git_root, {"main.tf": _ZONE, "variables.tf": "", "other.tf": ""})
    (module / "other.tf").write_text("locals {}\n", encoding="utf-8")
    edited = _texts(module)
    command = ["--root", str(git_root), "baseline", "fix", "--rule", _DECLARATIONS, "app"]

    assert cli_main(command) == 2

    assert "commit or undo these changes first: app/other.tf" in capsys.readouterr().err
    assert _texts(module) == edited
    _commit(git_root)
    assert cli_main(command) == 0
    assert _texts(module) == {"main.tf": "", "variables.tf": _ZONE, "other.tf": "locals {}\n"}


def test_baseline_fix_undoes_a_move_that_brings_another_finding_to_a_file(git_root: Path) -> None:
    files = {"main.tf": _OPTION, "variables.tf": _SIZES, "outputs.tf": ""}
    module = _accept_module(git_root, files)
    accepted = baseline.load(git_root / "diagnostic-baseline.json")
    standards = api.Standards(git_root)
    reports = iter([report_from_tools(git_root, ())])

    def analyze_after_an_empty_first_report(paths: Sequence[str], rules: tuple[str, ...] | None) -> AnalysisReport:
        return next(reports, None) or standards.analyze(paths, mode=api.AnalysisMode.CORPUS, rules=rules)

    with pytest.raises(ValueError, match=r"1 new finding\(s\) \(app/outputs\.tf: no-literal-key-option-bag\)"):
        autofix.fix_baselined(
            git_root,
            [str(module)],
            selector=_DECLARATIONS,
            source="sarj-iac-lint",
            analyze=analyze_after_an_empty_first_report,
        )

    assert _texts(module) == files
    assert baseline.load(git_root / "diagnostic-baseline.json") == accepted


def test_baseline_fix_limits_edits_and_pruning(baselined_fix_workspace: Path) -> None:
    root = baselined_fix_workspace
    ledger = root / "diagnostic-baseline.json"
    original_budget = baseline.load(ledger)
    accepted = api.Standards(root).analyze(["batch/covered.py"], mode=api.AnalysisMode.RAW, rules=[_COMMENT_RULE])
    fingerprint = accepted.diagnostics[0].fingerprint
    assert fingerprint is not None
    assert fingerprint in original_budget
    expected = {key: count for key, count in original_budget.items() if key != fingerprint}

    command = ["--root", str(root), "baseline", "fix", "--rule", _COMMENT_RULE, "batch"]
    assert cli_main(command) == 0
    remaining = api.Standards(root).analyze(
        ["batch", "outside.py"], mode=api.AnalysisMode.RAW, rules=[_COMMENT_RULE, "python:numeric-literal-separators"]
    )
    assert {item.location.path for item in remaining.diagnostics if item.rule_id == "no-comment-cruft"} == {
        "batch/new.py",
        "outside.py",
    }
    assert {item.location.path for item in remaining.diagnostics if item.rule_id == "numeric-literal-separators"} == {
        "batch/covered.py",
        "batch/new.py",
        "outside.py",
    }
    assert cli_main(command) == 0
    assert baseline.load(ledger) == expected


def test_check_fix_applies_only_the_selected_rule_outside_accepted_files(baselined_fix_workspace: Path) -> None:
    root = baselined_fix_workspace
    selector = "python:numeric-literal-separators"
    assert cli_main(["--root", str(root), "check", "--fix", "--rule", selector, "batch"]) == 0
    assert (root / "batch/new.py").read_text(encoding="utf-8") == "# ========\nvalue = 10_000_000\n"
    assert (root / "batch/covered.py").read_text(encoding="utf-8") == _COVERED_SOURCE
    assert cli_main(["--root", str(root), "check", "--fix", "--rule", "python:no-dynamic-builtins", "batch"]) == 2


def test_baseline_fix_refuses_a_rule_without_a_safe_fix(baselined_fix_workspace: Path) -> None:
    root = baselined_fix_workspace
    ledger = root / "diagnostic-baseline.json"
    original = baseline.load(ledger)
    assert cli_main(["--root", str(root), "baseline", "fix", "--rule", "python:no-dynamic-builtins", "batch"]) == 2
    remaining = api.Standards(root).analyze(["batch/covered.py"], mode=api.AnalysisMode.RAW, rules=[_COMMENT_RULE])
    assert len(remaining.diagnostics) == 1
    assert baseline.load(ledger) == original


_LOCAL = "python:inline-single-use-local"
_CHAIN = (
    "def remember(index, key, item, value):\n"
    "    bucket = index.setdefault(key, {})\n"
    "    stored = bucket.setdefault(item, value)\n"
    "    report(stored)\n"
)
_SINGLE = "def show(value):\n    stored = str(value)\n    print(stored)\n"


def _accept_locals(root: Path) -> dict[str, int]:
    (root / "batch").mkdir()
    (root / "batch/chain.py").write_text(_CHAIN, encoding="utf-8")
    (root / "batch/single.py").write_text(_SINGLE, encoding="utf-8")
    initial = api.Standards(root).analyze(["batch"], mode=api.AnalysisMode.RAW, rules=[_LOCAL])
    ledger = root / "diagnostic-baseline.json"
    ledger.write_text(_policy_baseline(initial.diagnostics), encoding="utf-8")
    (root / MANIFEST_NAME).write_text(_manifest(ledger.name).render(), encoding="utf-8")
    return {item.fingerprint or "": 1 for item in initial.diagnostics if item.location.path == "batch/chain.py"}


def test_baseline_fix_leaves_only_the_file_whose_fix_creates_an_unaccepted_finding(
    git_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    kept = _accept_locals(git_root)

    assert cli_main(["--root", str(git_root), "baseline", "fix", "--rule", _LOCAL, "batch"]) == 1

    output = capsys.readouterr()
    assert "Fixed 1 file(s) and removed 1 accepted diagnostic(s)." in output.out
    assert "not fixed: batch/chain.py: the fix would leave a new finding" in output.err
    assert _texts(git_root / "batch") == {
        "chain.py": _CHAIN,
        "single.py": "def show(value):\n    print(str(value))\n",
    }
    assert len(kept) == 2
    assert baseline.load(git_root / "diagnostic-baseline.json") == kept


_WALRUS_BEFORE_GUARD = (
    "async def show(store, value):\n"
    "    if value is None:\n"
    "        return None\n"
    "    row = await store.get(value)\n"
    "    if row is None:\n"
    "        return None\n"
    "    return row.name\n"
    "\n\n"
    "def pick(first, second):\n"
    "    if first is None:\n"
    "        return None\n"
    "    if second is None:\n"
    "        return None\n"
    "    return first.name + second.name\n"
)


def _accept_python(root: Path, source: str) -> Path:
    (root / "batch").mkdir()
    module = root / "batch/module.py"
    module.write_text(source, encoding="utf-8")
    _accept_batch(root)
    return module


def _accept_batch(root: Path) -> None:
    initial = api.Standards(root).analyze(["batch"], mode=api.AnalysisMode.RAW)
    ledger = root / "diagnostic-baseline.json"
    ledger.write_text(_policy_baseline(initial.diagnostics), encoding="utf-8")
    (root / MANIFEST_NAME).write_text(_manifest(ledger.name).render(), encoding="utf-8")


def _accepted_rules(root: Path) -> set[str]:
    rows = baseline.matching_rows(root / "diagnostic-baseline.json", selectors=frozenset(), paths=frozenset())
    return {row.rule_id for row in rows}


def test_baseline_fix_leaves_an_edit_on_the_line_of_another_accepted_error(
    git_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    held = '    return getattr(value, "limit", 3000000)\n'
    module = _accept_python(git_root, f"def limit(value):\n    wait(1000000)\n{held}")
    command = ["--root", str(git_root), "baseline", "fix", "--rule", "python:numeric-literal-separators", "batch"]

    assert cli_main(command) == 0

    output = capsys.readouterr()
    assert "Fixed 1 file(s) and removed 1 accepted diagnostic(s)." in output.out
    assert "not fixed: batch/module.py: an edit would touch a line with another accepted error" in output.err
    assert module.read_text(encoding="utf-8") == f"def limit(value):\n    wait(1_000_000)\n{held}"
    assert _accepted_rules(git_root) == {"no-dynamic-builtins", "numeric-literal-separators"}


_RUFF_SOURCE = (
    "import os\n\n\ndef limit(enabled: bool, size: int = 1000000) -> int:\n    return size if enabled else 2000000\n"
)
_RUFF_CONFIG = 'lint.select = ["FBT001", "F401"]\n'


def _accept_ruff(
    root: Path, source: str = _RUFF_SOURCE, rule: str = "numeric-literal-separators", config: str = _RUFF_CONFIG
) -> list[str]:
    module = root / "module.py"
    module.write_text(source, encoding="utf-8")
    (root / "ruff.toml").write_text(config, encoding="utf-8")
    initial = api.Standards(root).analyze(
        [module.name], mode=api.AnalysisMode.RAW, external=True, python_type_check=False
    )
    ledger = root / "diagnostic-baseline.json"
    selected = tuple(item for item in initial.diagnostics if item.source == "ruff" or item.rule_id == rule)
    ledger.write_text(_policy_baseline(selected), encoding="utf-8")
    manifest = replace(_manifest(ledger.name), configs=("ruff",))
    (root / MANIFEST_NAME).write_text(manifest.render(), encoding="utf-8")
    return ["--root", str(root), "baseline", "fix", "--rule", f"python:{rule}", module.name]


def test_baseline_fix_leaves_accepted_ruff_errors_and_fixes_an_independent_line(
    git_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    command = _accept_ruff(git_root)
    assert _accepted_rules(git_root) == {"FBT001", "F401", "numeric-literal-separators"}
    (git_root / "ruff.toml").write_text("fix = true\nfix-only = true\n" + _RUFF_CONFIG, encoding="utf-8")
    assert cli_main(command) == 0
    output = capsys.readouterr()
    assert "Fixed 1 file(s) and removed 1 accepted diagnostic(s)." in output.out
    assert "not fixed: module.py: an edit would touch a line with another accepted error" in output.err
    expected = _RUFF_SOURCE.replace("2000000", "2_000_000")
    assert (git_root / "module.py").read_text(encoding="utf-8") == expected
    ledger = git_root / "diagnostic-baseline.json"
    remaining = ledger.read_bytes()
    assert cli_main(command) == 0
    assert (git_root / "module.py").read_text(encoding="utf-8") == expected
    assert ledger.read_bytes() == remaining


@pytest.mark.parametrize(
    ("source", "code"),
    [
        pytest.param(
            "import re\n\n\n"
            "def outer(items: list[str]) -> int:\n    return inner(items, enabled=True)\n\n\n"
            "def inner(items: list[str], enabled: bool) -> int:\n    return len(items) if enabled else 0\n",
            "FBT001",
            id="forwarding-to-a-held-parameter",
        ),
        pytest.param(
            "import sys\nimport os\n\n\ndef count(items: list[str]) -> int:\n    return len(items)\n",
            "I001",
            id="insertion-before-an-unsorted-block",
        ),
    ],
)
def test_baseline_fix_keeps_dependent_parameter_edits_together(
    git_root: Path, source: str, code: str, capsys: pytest.CaptureFixture[str]
) -> None:
    rule = "prefer-read-only-container-parameter"
    command = _accept_ruff(git_root, source, rule, f'lint.select = ["{code}"]\n')
    assert _accepted_rules(git_root) == {code, rule}
    ledger = git_root / "diagnostic-baseline.json"
    original = ledger.read_bytes()
    assert cli_main(command) == 0
    assert "not fixed: module.py: an edit would touch a line with another accepted error" in capsys.readouterr().err
    assert (git_root / "module.py").read_text(encoding="utf-8") == source
    assert ledger.read_bytes() == original


_PARTIAL = "def count(rows: list[dict], flags: list[bool]) -> int:\n    return len(rows) + len(flags)\n"
_SEPARATE = (
    "def size(rows: list[dict]) -> int:\n    return len(rows)\n\n\n"
    "def total(left: list[int], right: list[int]) -> int:\n    return len(left) + len(right)\n"
)
_PARAMETER_RULE = "prefer-read-only-container-parameter"


def _accept_parameters(root: Path) -> list[str]:
    batch = root / "batch"
    batch.mkdir()
    (batch / "partial.py").write_text(_PARTIAL, encoding="utf-8")
    (batch / "separate.py").write_text(_SEPARATE, encoding="utf-8")
    _accept_batch(root)
    return ["--root", str(root), "baseline", "fix", "--rule", f"python:{_PARAMETER_RULE}", "batch"]


def test_baseline_fix_keeps_a_parameter_line_with_one_unfixable_error(
    git_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    command = _accept_parameters(git_root)
    assert cli_main(command) == 0
    output = capsys.readouterr()
    assert "Fixed 1 file(s) and removed 2 accepted diagnostic(s)." in output.out
    assert "not fixed: batch/partial.py: an edit would touch a line with another accepted error" in output.err
    fixed = "from collections.abc import Sequence\n\n\n" + _SEPARATE.replace("list[int]", "Sequence[int]")
    expected = {"partial.py": _PARTIAL, "separate.py": fixed}
    assert _texts(git_root / "batch") == expected
    ledger = git_root / "diagnostic-baseline.json"
    rows = baseline.matching_rows(ledger, selectors=frozenset(), paths=frozenset())
    assert sorted(row.path for row in rows if row.rule_id == _PARAMETER_RULE) == [
        "batch/partial.py",
        "batch/partial.py",
        "batch/separate.py",
    ]
    remaining = ledger.read_bytes()
    assert cli_main(command) == 0
    assert _texts(git_root / "batch") == expected
    assert ledger.read_bytes() == remaining


def test_baseline_fix_ignores_an_excluded_ruff_error(git_root: Path) -> None:
    command = _accept_ruff(git_root)
    manifest = replace(_manifest("diagnostic-baseline.json"), configs=("ruff",), excluded_rules=("ruff:FBT001",))
    (git_root / MANIFEST_NAME).write_text(manifest.render(), encoding="utf-8")
    assert cli_main(command) == 0
    assert (git_root / "module.py").read_text(encoding="utf-8") == _RUFF_SOURCE.replace("000000", "_000_000")


def test_baseline_fix_stops_before_writing_when_ruff_fails(git_root: Path) -> None:
    command = _accept_ruff(git_root)
    ledger = git_root / "diagnostic-baseline.json"
    original = ledger.read_bytes()
    (git_root / "ruff.toml").write_text("unknown-option = true\n", encoding="utf-8")
    assert cli_main(command) == 2
    assert (git_root / "module.py").read_text(encoding="utf-8") == _RUFF_SOURCE
    assert ledger.read_bytes() == original


def test_baseline_fix_changes_nothing_when_the_accepted_errors_cannot_be_read(git_root: Path) -> None:
    source = 'def limit(value):\n    return getattr(value, "limit", 3000000)\n'
    module = _accept_python(git_root, source)
    failed = ToolReport(
        "sarj-python-lint",
        Completion.FAILED,
        issues=(ExecutionIssue("sarj-python-lint", "killed", "the linter stopped"),),
    )
    standards = api.Standards(git_root)
    reports = iter([report_from_tools(git_root, (failed,))])

    def analyze_after_a_failure(paths: Sequence[str], rules: tuple[str, ...] | None) -> AnalysisReport:
        return next(reports, None) or standards.analyze(paths, mode=api.AnalysisMode.CORPUS, rules=rules)

    with pytest.raises(ValueError, match="the linter stopped"):
        autofix.fix_baselined(
            git_root,
            [str(module)],
            selector="python:numeric-literal-separators",
            source="sarj-python-lint",
            analyze=analyze_after_a_failure,
        )

    assert module.read_text(encoding="utf-8") == source


def test_baseline_fix_ignores_errors_of_a_rule_the_repository_turned_off(git_root: Path) -> None:
    module = _accept_python(git_root, 'def limit(value):\n    return getattr(value, "limit", 3000000)\n')
    manifest = replace(
        _manifest("diagnostic-baseline.json"),
        exclusion_overrides=(ExclusionOverride(("batch/**",), ("python:no-dynamic-builtins",), "Reads plugins."),),
    )
    (git_root / MANIFEST_NAME).write_text(manifest.render(), encoding="utf-8")
    rule = "python:numeric-literal-separators"

    assert cli_main(["--root", str(git_root), "baseline", "fix", "--rule", rule, "batch"]) == 0

    assert module.read_text(encoding="utf-8") == 'def limit(value):\n    return getattr(value, "limit", 3_000_000)\n'


def test_baseline_fix_refuses_a_file_whose_fix_adds_an_error_of_another_accepted_rule(
    git_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = _WALRUS_BEFORE_GUARD
    module = _accept_python(git_root, source)
    rule = "python:prefer-walrus-awaited-none-guard"

    assert cli_main(["--root", str(git_root), "baseline", "fix", "--rule", rule, "batch"]) == 1

    assert "not fixed: batch/module.py: the fix would leave a new finding" in capsys.readouterr().err
    assert module.read_text(encoding="utf-8") == source


def test_baseline_fix_goes_on_after_a_fix_makes_two_modules_alike(git_root: Path) -> None:
    head = "from dataclasses import dataclass\n\n\n@dataclass(frozen=True, slots=True)\n"
    fields = "    name: str\n    size: int\n\n    def show(self, value: int) -> None:\n"
    direct = "        print(str(value))\n"
    local = "        stored = str(value)\n        print(stored)\n"
    sources = {
        "alpha": f"{head}class Row:\n{fields}{local}",
        "beta": f"{head}class Row:\n{fields}{direct}\n\n{_SINGLE}",
        "gamma": f"{head}class Cell:\n{fields}{direct}",
        "kappa": f"{head}class Cell:\n{fields}{direct}\n\n{_SINGLE}",
    }
    (git_root / "batch").mkdir()
    (git_root / "batch/__init__.py").touch()
    for name, source in sources.items():
        (git_root / f"batch/{name}.py").write_text(source, encoding="utf-8")
    _accept_batch(git_root)
    assert "no-duplicate-record-class" in _accepted_rules(git_root)

    assert cli_main(["--root", str(git_root), "baseline", "fix", "--rule", _LOCAL, "batch"]) == 0

    assert "inline-single-use-local" not in _accepted_rules(git_root)


def test_baseline_fix_keeps_an_accepted_error_whose_message_names_moved_lines(git_root: Path) -> None:
    branches = "".join(f"    if value == {index}:\n        value += 1\n" for index in range(21))
    module = _accept_python(git_root, f"{_SINGLE}\n\ndef score(value):\n{branches}")

    assert cli_main(["--root", str(git_root), "baseline", "fix", "--rule", _LOCAL, "batch"]) == 0

    assert module.read_text(encoding="utf-8").startswith("def show(value):\n    print(str(value))\n")
    assert "no-excessive-cognitive-complexity" in (rules := _accepted_rules(git_root))
    assert "inline-single-use-local" not in rules


def test_baseline_fix_keeps_accepted_rows_when_a_skipped_file_changes_during_the_run(git_root: Path) -> None:
    _accept_locals(git_root)
    accepted = baseline.load(git_root / "diagnostic-baseline.json")
    standards = api.Standards(git_root)
    edits = iter(["", "", "edited = True\n"])

    def analyze_while_someone_edits(paths: Sequence[str], rules: tuple[str, ...] | None) -> AnalysisReport:
        if edit := next(edits):
            (git_root / "batch/chain.py").write_text(edit, encoding="utf-8")
        return standards.analyze(paths, mode=api.AnalysisMode.CORPUS, rules=rules)

    with pytest.raises(OSError, match=r"chain\.py"):
        autofix.fix_baselined(
            git_root,
            [str(git_root / "batch/chain.py"), str(git_root / "batch/single.py")],
            selector=_LOCAL,
            source="sarj-python-lint",
            analyze=analyze_while_someone_edits,
        )

    assert _texts(git_root / "batch") == {"chain.py": "edited = True\n", "single.py": _SINGLE}
    assert baseline.load(git_root / "diagnostic-baseline.json") == accepted


@pytest.mark.parametrize("operation", ["merge", "remove"])
def test_baseline_updates_use_the_validated_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    path = tmp_path / "baseline.json"
    finding = Diagnostic("X", "existing", Severity.ERROR, "ruff", Location("app.py"), fingerprint="a" * 64)
    original = baseline.render((finding,))
    path.write_text(original, encoding="utf-8")
    invalid = original.replace('"count": 1', '"count": 0')

    def replace_after_parsing(text: str) -> JsonValue:
        document = parse_unique_json(text)
        path.write_text(invalid, encoding="utf-8")
        return document

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- replace the file between parsing and later reads to exercise the public update's snapshot contract.
        "sarj_standards.libs.diagnostics.baseline.parse_unique_json", replace_after_parsing
    )
    if operation == "merge":
        updated = baseline.merge_scoped(
            path,
            (),
            selectors=("eslint:other",),
            bundle_version=api.__version__,
            consumer_base_sha="b" * 40,
            catalog_digest="c" * 64,
        )
    else:
        removal = baseline.remove_rules(
            path,
            selectors=("eslint:other",),
            bundle_version=api.__version__,
            consumer_base_sha="b" * 40,
            catalog_digest="c" * 64,
        )
        assert removal.removed == 0
        updated = removal.contents
    path.write_text(updated, encoding="utf-8")

    assert baseline.load(path) == {"a" * 64: 1}


def test_large_monorepo_baseline_loads_without_losing_fingerprints(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    entries = [
        {
            "fingerprint": f"{index:064x}",
            "source": "oxlint",
            "ruleId": "@sarj/no-frontend-comments",
            "path": f"src/components/ui/forms/validation/shared/field-{index}.tsx",
            "count": 1,
        }
        for index in range(70_000)
    ]
    payload = as_table(parse_unique_json(_policy_baseline(())))
    payload["diagnostics"] = entries
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    assert path.stat().st_size > 16 * 1024 * 1024
    assert baseline.load(path, require_v2=True) == {entry["fingerprint"]: 1 for entry in entries}


def test_baseline_larger_than_the_monorepo_limit_is_rejected_before_reading(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    with path.open("wb") as stream:
        stream.truncate(64 * 1024 * 1024 + 1)

    with pytest.raises(ValueError, match="exceeds 67108864 bytes"):
        baseline.load(path)


def test_baseline_read_remains_bounded_when_the_file_grows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "baseline.json"
    path.write_text('{"schemaVersion":1,"diagnostics":[]}', encoding="utf-8")
    limit = 128
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the internal limit to exercise the production read boundary with a small fixture.
        baseline, "_MAX_BYTES", limit
    )
    oversized = json.dumps({"schemaVersion": 1, "diagnostics": [], "padding": "x" * limit})
    original_stat = Path.stat
    callback_state = _CallbackState(checks=0)

    def grow_after_stat(candidate: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        metadata = original_stat(candidate, follow_symlinks=follow_symlinks)
        if candidate == path and follow_symlinks:
            callback_state.checks += 1
            if callback_state.checks == 1:
                path.write_text(oversized, encoding="utf-8")
        return metadata

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- grow the real file after its metadata check; injection would bypass the filesystem race under test.
        Path, "stat", grow_after_stat
    )
    with pytest.raises(ValueError, match="exceeds"):
        baseline.load(path)


def test_makefile_guard_cannot_be_captured_or_hidden_by_a_diagnostic_baseline(tmp_path: Path) -> None:
    guarded = Diagnostic(
        "repository/artifacts/makefile-growth",
        "Makefile grew",
        Severity.WARNING,
        "repo-standards",
        Location("Makefile"),
        rule_id="repository/artifacts/makefile-growth",
        fingerprint="a" * 64,
    )
    unrelated = replace(guarded, source="another-engine", fingerprint="b" * 64)
    rendered: dict[str, object] = json.loads(  # pyright: ignore[reportAny] -- stdlib JSON boundary.
        _policy_baseline((guarded, unrelated))
    )
    raw = report_from_tools(tmp_path, (ToolReport("repo-standards", Completion.COMPLETE, diagnostics=(guarded,)),))

    visible = api._without_baselined_diagnostics(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _without_baselined_diagnostics contract directly with controlled fixture data.
        raw, {"a" * 64: 100}
    )

    assert not baseline.is_baselineable(guarded)
    assert baseline.is_baselineable(unrelated)
    assert rendered["diagnostics"] == [
        {
            "count": 1,
            "fingerprint": "b" * 64,
            "path": "Makefile",
            "ruleId": "repository/artifacts/makefile-growth",
            "source": "another-engine",
        }
    ]
    assert visible.diagnostics == (guarded,)
    assert visible.tools[0].baselined_count == 0


@pytest.mark.parametrize(
    ("source", "rule_id", "severity"),
    [
        pytest.param("oxlint", "tsc/tsconfig-error", Severity.ERROR, id="tsconfig-error"),
        pytest.param("oxfmt", "format", Severity.ERROR, id="oxfmt-format"),
    ],
)
def test_configuration_and_whole_file_format_errors_are_never_baselineable(
    source: str, rule_id: str, severity: Severity
) -> None:
    # A baselined tsconfig error would switch type checking off; a baselined format finding a whole file.
    blocked = Diagnostic(rule_id, "blocked", severity, source, Location("tsconfig.json"), rule_id=rule_id)

    assert not baseline.is_baselineable(blocked)
    assert baseline.is_baselineable(replace(blocked, rule_id="tsc/TS2322", code="TS2322"))


def test_hiding_the_last_baselined_finding_preserves_failed_input_coverage(tmp_path: Path) -> None:
    diagnostic = Diagnostic(
        "F401", "unused import", Severity.ERROR, "ruff", Location("example.py"), fingerprint="a" * 64
    )
    coverage = (CoverageNotice("sql", "requested input unavailable", 1),)
    report = report_from_tools(tmp_path, (ToolReport("ruff", Completion.COMPLETE, (diagnostic,)),), coverage=coverage)

    visible = api._without_baselined_diagnostics(report, {"a" * 64: 1})  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- baseline removal must not erase independent failed input coverage.

    assert visible.diagnostics == ()
    assert visible.tools[0].baselined_count == 1
    assert visible.coverage == coverage
    assert visible.completion is Completion.PARTIAL
    assert visible.conclusion is Conclusion.INCONCLUSIVE
    assert visible.exit_code == 2


def test_policy_analysis_hides_only_exact_baselined_diagnostics(tmp_path: Path) -> None:
    selected = tmp_path / "selected.py"
    selected.write_text("logger.info('request', token=token)\n", encoding="utf-8")
    other = tmp_path / "other.py"
    other.write_text("logger.info('request', token=token)\n", encoding="utf-8")
    raw = api.Standards(tmp_path).analyze([str(selected)], mode=api.AnalysisMode.RAW)
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(_policy_baseline(raw.diagnostics), encoding="utf-8")
    (tmp_path / MANIFEST_NAME).write_text(_manifest(baseline_path.name).render(), encoding="utf-8")

    policy = api.Standards(tmp_path).analyze([str(selected), str(other)])
    raw_again = api.Standards(tmp_path).analyze([str(selected)], mode=api.AnalysisMode.RAW)

    assert [item.location.path for item in policy.diagnostics if item.code == "SARJ012"] == ["other.py"]
    assert [item.code for item in raw_again.diagnostics] == ["SARJ012"]
    assert sum(tool.baselined_count for tool in policy.tools) == 1
    assert sum(tool.baselined_count for tool in raw_again.tools) == 0
    assert any(tool.get("baselinedDiagnosticCount") == 1 for tool in policy.as_dict()["tools"])
    assert "1 existing finding(s) accepted by central diagnostic baseline" in to_text(policy)
    assert "1 existing finding(s) accepted by central diagnostic baseline" in to_github(policy)
    assert "baseline-notice" in to_sarif(policy)


@pytest.mark.parametrize("staged", [False, True], ids=("file-check", "staged-check"))
@pytest.mark.parametrize(
    ("selector", "filename", "source", "published_fingerprint"),
    [
        (
            "python:no-magic-arithmetic",
            "audio.py",
            "def normalize(sample):\n    return sample / 32768\n",
            "62788041d9a76370b12bf159ca8581690f2bf73bc203b14b18bcfb65fae51939",
        ),
        (
            "python:no-create-verb-in-post-path",
            "api.py",
            (
                "from fastapi import APIRouter\nrouter = APIRouter()\n"
                "@router.post('/tickets/create')\nasync def create_ticket(): pass\n"
            ),
            "f345fe99837af06fc8b801e7993f44e404fc3b11b6239f7ad7e51d0d18511670",
        ),
        (
            "python:prefer-exception-propagation",
            "errors.py",
            "try:\n    send()\nexcept Exception as error:\n    raise RuntimeError(str(error)) from error\n",
            "c074045223a3d44fcbe390a22b883c837e3b1fb66448fb566c162af083911302",
        ),
        (
            "python:no-pydantic-validator-decorator",
            "response_model.py",
            (
                "from pydantic import BaseModel, field_validator\n"
                "class Response(BaseModel):\n"
                "    body: str\n"
                "    @field_validator('body')\n"
                "    @classmethod\n"
                "    def _nonempty(cls, value: str) -> str:\n"
                "        if not value.strip():\n"
                "            raise ValueError('response is required')\n"
                "        return value\n"
            ),
            "0a493b0010ee8e19db16865abded99473b8d0e7c42b6bb9d4a9d5fbdc16639c0",
        ),
        (
            "python:prefer-defaultdict",
            "group.py",
            "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n    return dict(groups)\n",
            "822077fb1420c61b60e79d3eee89c3e90208c375312c8c7588d327966fd7ba35",
        ),
        (
            "python:prefer-direct-import-module",
            "loader.py",
            "import importlib\nplugin = importlib.import_module('plugins.billing')\n",
            "3b0b26ade6c27b3a6c419cb264a7c70e202c8bc0ac9399627be2f2912f985b57",
        ),
        (
            "python:no-redundant-attribute-unpacking",
            "attributes.py",
            "def use(seed):\n    scenario, current = seed.scenario, seed.current\n    return scenario.id == current.id\n",
            "b122580f8fc8e03739c248b05387e26b269c9dd38f8bdb44a5a4a9072c911ab6",
        ),
        (
            "python:duplicate-pytest-fixture-params",
            "tests/fixture_params.py",
            "import pytest\n\n@pytest.fixture(params=('empty', 'empty'))\ndef payload(request):\n    return request.param\n",
            "fdb2738aed74d19428fdef3d9d6b4e7a7b91845200585fadef08d351ea591637",
        ),
        (
            "python:pytest-fixture-returns-closed-resource",
            "tests/fixture_resource.py",
            "from io import StringIO\nimport pytest\n\n@pytest.fixture\ndef stream():\n    with StringIO('payload') as handle:\n        return handle\n",
            "1574f8ddaefc1ece3b461b207dd91d5d29f5ba42cae8834371bed683d342cba2",
        ),
        (
            "iac:canonical-terraform-declarations",
            "service.tf",
            'variable "region" { type = string }\n',
            "94117e162f3b6ad014f94e663ebaf7e5d1bb972d1aea58f0a0b8faf3d8a7eef2",
        ),
    ],
)
def test_promotions_preserve_published_warning_debt_without_accepting_new_findings(
    git_root: Path,
    *,
    selector: str,
    filename: str,
    source: str,
    published_fingerprint: str,
    staged: bool,
) -> None:
    (git_root / filename).parent.mkdir(parents=True, exist_ok=True)
    (git_root / filename).write_text(source)
    standards = api.Standards(git_root)
    raw = standards.analyze([filename], mode=api.AnalysisMode.RAW, rules=[selector])
    assert raw.exit_code == 1
    [finding] = raw.diagnostics
    assert finding.fingerprint == published_fingerprint
    assert finding.severity is Severity.ERROR
    baseline_path = git_root / "diagnostic-baseline.json"
    document = _policy_baseline((replace(finding, severity=Severity.WARNING),))
    baseline_path.write_text(document)
    (git_root / MANIFEST_NAME).write_text(_manifest(baseline_path.name).render())
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "accepted warning debt"), cwd=git_root, check=True)

    policy = standards.analyze([filename], staged=staged, rules=[selector])
    assert policy.exit_code == 0
    assert sum(tool.baselined_count for tool in policy.tools) == 1
    selection = ["--staged"] if staged else [filename]
    assert cli_main(["--root", str(git_root), "check", "--rule", selector, *selection]) == 0
    new_filename = str(Path(filename).with_name(f"new_{Path(filename).name}"))
    (git_root / new_filename).write_text(source)
    subprocess.run(("git", "add", new_filename), cwd=git_root, check=True)
    changed = standards.analyze([filename, new_filename], staged=staged, rules=[selector])

    assert changed.exit_code == 1
    assert [(item.location.path, item.severity) for item in changed.diagnostics] == [(new_filename, Severity.ERROR)]
    selection = ["--staged"] if staged else [filename, new_filename]
    assert cli_main(["--root", str(git_root), "check", "--rule", selector, *selection]) == 1
    assert baseline_path.read_text() == document


def test_line_references_do_not_change_fingerprints_or_drop_published_debt(git_root: Path) -> None:
    source = (
        "import pytest\n\n@pytest.fixture(params=('empty', 'empty'))\ndef payload(request):\n    return request.param\n"
    )
    path = git_root / "tests" / "fixture_params.py"
    path.parent.mkdir()
    rules = ["python:duplicate-pytest-fixture-params"]
    standards = api.Standards(git_root)
    path.write_text("\n\n" + source)
    moved = standards.analyze([str(path)], mode=api.AnalysisMode.RAW, rules=rules).diagnostics[0]
    path.write_text(source)
    finding = standards.analyze([str(path)], mode=api.AnalysisMode.RAW, rules=rules).diagnostics[0]
    assert (moved.message != finding.message, moved.fingerprint) == (True, finding.fingerprint)
    published = replace(finding, fingerprint=diagnostic_fingerprint(finding, anchor=finding.message))
    (git_root / "diagnostic-baseline.json").write_text(_policy_baseline((published,)))
    (git_root / MANIFEST_NAME).write_text(_manifest("diagnostic-baseline.json").render())

    policy = standards.analyze([str(path)], rules=rules)

    assert (policy.diagnostics, sum(tool.baselined_count for tool in policy.tools)) == ((), 1)


def test_iterated_secret_guidance_preserves_the_published_fingerprint(git_root: Path) -> None:
    path = git_root / "main.tf"
    path.write_text(
        'resource "google_secret_manager_secret_version" "v" {\n'
        "  for_each = { slot = google_storage_hmac_key.key.secret }\n"
        "  secret_data = each.value\n"
        "}\n"
    )

    (finding,) = (
        api.Standards(git_root)
        .analyze([str(path)], mode=api.AnalysisMode.RAW, rules=["iac:prefer-write-only-secret"])
        .diagnostics
    )
    legacy_message = "secret_data saves the secret in Terraform state; write it with secret_data_wo and secret_data_wo_version instead"

    assert "provider-computed" in finding.message
    assert finding.fingerprint == diagnostic_fingerprint(finding, anchor=legacy_message)


def test_generator_warning_keeps_its_former_fingerprint(git_root: Path) -> None:
    path = git_root / "main.tf"
    path.write_text('resource "random_password" "db" {\n  length = 32\n}\n', encoding="utf-8")

    (finding,) = (
        api.Standards(git_root)
        .analyze([str(path)], mode=api.AnalysisMode.RAW, rules=["iac:prefer-write-only-secret"])
        .diagnostics
    )
    former_message = (
        'random_password.db saves its result in Terraform state; declare it as ephemeral "random_password" and pass the '
        "result to a write-only argument such as secret_data_wo"
    )

    assert "to keep a secret in use" in finding.message
    assert finding.fingerprint == diagnostic_fingerprint(finding, anchor=former_message)


def test_authoritative_iam_warning_keeps_its_former_fingerprint(git_root: Path) -> None:
    path = git_root / "main.tf"
    path.write_text('resource "google_storage_bucket_iam_binding" "readers" {\n  members = []\n}\n', encoding="utf-8")

    (finding,) = (
        api.Standards(git_root)
        .analyze([str(path)], mode=api.AnalysisMode.RAW, rules=["iac:no-authoritative-iam"])
        .diagnostics
    )
    former_message = (
        "google_storage_bucket_iam_binding is authoritative and deletes grants made elsewhere on each apply; grant each "
        "member with google_storage_bucket_iam_member"
    )

    assert "a removed block that sets destroy = false" in finding.message
    assert finding.fingerprint == diagnostic_fingerprint(finding, anchor=former_message)


def test_ignored_declared_map_warning_keeps_its_former_fingerprint(git_root: Path) -> None:
    path = git_root / "main.tf"
    path.write_text(
        'resource "r" "x" {\n  labels = { app = "api" }\n  lifecycle {\n    ignore_changes = [labels]\n  }\n}\n',
        encoding="utf-8",
    )

    (finding,) = (
        api.Standards(git_root)
        .analyze([str(path)], mode=api.AnalysisMode.RAW, rules=["iac:no-ignored-declared-attribute"])
        .diagnostics
    )
    former_message = (
        "ignore_changes covers labels, which this resource declares; the declared value is never enforced after create, "
        "so ignore only the keys another owner writes"
    )

    assert "Read the plan before you apply" in finding.message
    assert finding.fingerprint == diagnostic_fingerprint(finding, anchor=former_message)


@pytest.mark.parametrize(
    ("source", "former_message"),
    [
        (
            'variable "host" {\n  type    = string\n  default = ""\n}\nlocals {\n  on = var.host != ""\n}\n',
            (
                'Variable "host" uses "" to mean absent and its readers test for it; declare default = null and test != null '
                "instead."
            ),
        ),
        (
            'locals {\n  host = var.on ? "api" : ""\n  set  = local.host != ""\n}\n',
            (
                'Local "host" uses "" to mean absent and its readers test for it; produce null in that arm (one(res[*].attr) '
                "for a counted resource) and test != null instead."
            ),
        ),
    ],
)
def test_string_absence_warning_keeps_its_former_fingerprint(git_root: Path, source: str, former_message: str) -> None:
    path = git_root / "main.tf"
    path.write_text(source, encoding="utf-8")

    (finding,) = (
        api.Standards(git_root)
        .analyze([str(path)], mode=api.AnalysisMode.RAW, rules=["iac:no-string-absence-sentinel"])
        .diagnostics
    )

    assert "Change every caller and reader together" in finding.message
    assert finding.fingerprint == diagnostic_fingerprint(finding, anchor=former_message)


@pytest.mark.parametrize(
    ("settings", "former_message"),
    [
        ("", 'has no settings.ip_configuration ssl_mode; set ssl_mode = "ENCRYPTED_ONLY"'),
        ("settings {\n ip_configuration {\n }\n }\n", 'has no ssl_mode; set ssl_mode = "ENCRYPTED_ONLY"'),
        (
            'settings {\n ip_configuration {\n ssl_mode = "ENCRYPTED_ONLY"\n ipv4_enabled = true\n }\n }\n',
            "hard-codes a public IPv4 address; drive ipv4_enabled from a variable that defaults to false",
        ),
    ],
)
def test_cloud_sql_error_keeps_its_former_fingerprint(git_root: Path, settings: str, former_message: str) -> None:
    path = git_root / "main.tf"
    path.write_text(f'resource "google_sql_database_instance" "main" {{\n{settings}}}\n', encoding="utf-8")

    (finding,) = (
        api.Standards(git_root)
        .analyze([str(path)], mode=api.AnalysisMode.RAW, rules=["iac:require-cloud-sql-encrypted-connections"])
        .diagnostics
    )

    assert ". First " in finding.message
    assert finding.fingerprint == diagnostic_fingerprint(
        finding, anchor=f'google_sql_database_instance "main" {former_message}'
    )


def test_namespace_level_warning_keeps_its_former_fingerprint(git_root: Path) -> None:
    path = git_root / "main.tf"
    path.write_text(
        'resource "kubernetes_namespace_v1" "jobs" {\n  metadata {\n    name = "jobs"\n  }\n}\n', encoding="utf-8"
    )

    (finding,) = (
        api.Standards(git_root)
        .analyze([str(path)], mode=api.AnalysisMode.RAW, rules=["iac:require-namespace-pod-security-level"])
        .diagnostics
    )

    assert ". If pods already run there, " in finding.message
    assert finding.fingerprint == diagnostic_fingerprint(
        finding,
        anchor=(
            "kubernetes_namespace_v1.jobs has no pod-security.kubernetes.io/enforce label; add it to metadata.labels "
            'with "restricted", or "baseline" when a pod needs more'
        ),
    )


def test_mocked_terraform_test_can_be_ratcheted_without_hiding_new_files(tmp_path: Path) -> None:
    test_source = """override_module {
  target = module.fixture
  outputs = { arn = "fixture-arn" }
}
run "routing" {
  assert {
    condition = module.fixture.arn == "fixture-arn"
    error_message = "ARN mismatch"
  }
}
"""
    source = tmp_path / "routing.tftest.hcl"
    source.write_text(test_source, encoding="utf-8")
    raw = api.Standards(tmp_path).analyze([str(source)], mode=api.AnalysisMode.RAW)
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(_policy_baseline(raw.diagnostics), encoding="utf-8")
    (tmp_path / MANIFEST_NAME).write_text(_manifest(baseline_path.name).render(), encoding="utf-8")

    new_source = tmp_path / "new-routing.tftest.hcl"
    new_source.write_text(test_source, encoding="utf-8")
    policy = api.Standards(tmp_path).analyze([str(source), str(new_source)])

    assert [item.location.path for item in policy.diagnostics] == ["new-routing.tftest.hcl"]


def test_missing_diagnostic_baseline_is_an_execution_failure(tmp_path: Path) -> None:
    (tmp_path / MANIFEST_NAME).write_text(_manifest("missing.json").render(), encoding="utf-8")

    report = api.Standards(tmp_path).analyze()

    assert report.exit_code == 2
    assert report.issues[0].kind == "baseline-failure"


def _planted_beside_an_accepted_finding(
    root: Path, *, digest: str, name: str = "diagnostic-baseline.json"
) -> list[str]:
    accepted, planted = root / "accepted.py", root / "planted.py"
    accepted.write_text("logger.info('request', token=token)\n", encoding="utf-8")
    raw = api.Standards(root).analyze([str(accepted)], mode=api.AnalysisMode.RAW)
    rendered = _policy_baseline(raw.diagnostics).replace(baseline.bundled_catalog_digest(), digest)
    (root / name).write_text(rendered, encoding="utf-8")
    (root / MANIFEST_NAME).write_text(_manifest(name).render(), encoding="utf-8")
    planted.write_text("logger.info('answer', token=token)\n", encoding="utf-8")
    return [str(accepted), str(planted)]


@pytest.mark.parametrize("external", [False, True])
def test_a_stale_baseline_digest_fails_without_hiding_a_finding(tmp_path: Path, *, external: bool) -> None:
    selected = _planted_beside_an_accepted_finding(tmp_path, digest="e" * 64)

    report = api.Standards(tmp_path).analyze(selected, external=external)

    assert report.exit_code == 2
    assert {item.location.path for item in report.diagnostics if item.source == "sarj-python-lint"} == {"planted.py"}
    [issue] = [issue for issue in report.issues if issue.kind == "stale-baseline-digest"]
    assert "baseline update --budget diagnostic-baseline.json --output diagnostic-baseline.json`" in issue.message
    assert "Fix the findings above too." in unfinished_steps_text(report)
    assert "policy digest does not match" in issue.message


def test_a_stale_baseline_digest_fails_even_when_the_code_is_clean(tmp_path: Path) -> None:
    accepted, _planted = _planted_beside_an_accepted_finding(tmp_path, digest="e" * 64)

    report = api.Standards(tmp_path).analyze([accepted])

    assert not report.diagnostics
    assert (report.exit_code, [issue.kind for issue in report.issues]) == (2, ["stale-baseline-digest"])


@pytest.mark.parametrize("external", [False, True])
def test_code_standards_itself_leaves_the_digest_to_the_release_stamp(tmp_path: Path, *, external: bool) -> None:
    selected = _planted_beside_an_accepted_finding(tmp_path, digest="e" * 64)
    own_source = tmp_path / "packages/standards/src/sarj_standards"
    own_source.parent.mkdir(parents=True)
    own_source.symlink_to(Path(baseline.__file__).parents[2], target_is_directory=True)

    report = api.Standards(tmp_path).analyze(selected, external=external)

    assert "stale-baseline-digest" not in {issue.kind for issue in report.issues}
    assert {item.location.path for item in report.diagnostics if item.source == "sarj-python-lint"} == {"planted.py"}
    assert report.exit_code != 0


def test_standards_installed_inside_a_repository_still_checks_its_digest(tmp_path: Path) -> None:
    accepted, _planted = _planted_beside_an_accepted_finding(tmp_path, digest="e" * 64)
    installed = tmp_path / ".venv/lib/python3.14/site-packages/sarj_standards"
    installed.parent.mkdir(parents=True)
    installed.symlink_to(Path(baseline.__file__).parents[2], target_is_directory=True)

    report = api.Standards(tmp_path).analyze([accepted])

    assert [issue.kind for issue in report.issues] == ["stale-baseline-digest"]


def test_the_advised_command_repairs_the_digest_without_accepting_a_new_finding(
    git_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    selected = _planted_beside_an_accepted_finding(git_root, digest="e" * 64, name="accepted.json")
    subprocess.run(("git", "add", "--all"), cwd=git_root, check=True)
    subprocess.run(
        ("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "base"),
        cwd=git_root,
        check=True,
    )
    monkeypatch.chdir(git_root)

    [advice] = [
        issue.message for issue in api.Standards(git_root).analyze(selected).issues if "--budget" in issue.message
    ]
    command = advice.split("`")[1]

    assert cli_main(["--root", str(git_root), *shlex.split(command)[1:]]) == 0

    report = api.Standards(git_root).analyze(selected)
    assert "stale-baseline-digest" not in {issue.kind for issue in report.issues}
    assert {item.location.path for item in report.diagnostics if item.source == "sarj-python-lint"} == {"planted.py"}


def test_a_current_baseline_digest_reports_only_the_planted_finding(tmp_path: Path) -> None:
    selected = _planted_beside_an_accepted_finding(tmp_path, digest=baseline.bundled_catalog_digest())

    report = api.Standards(tmp_path).analyze(selected)

    assert report.exit_code == 1
    assert {item.location.path for item in report.diagnostics} == {"planted.py"}
    assert not report.issues


def test_diagnostic_baseline_exposes_fingerprint_count_growth(tmp_path: Path) -> None:
    source = tmp_path / "service.py"
    source.write_text("logger.info('request', token=token)\n", encoding="utf-8")
    raw = api.Standards(tmp_path).analyze([str(source)], mode=api.AnalysisMode.RAW)
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(_policy_baseline(raw.diagnostics), encoding="utf-8")
    (tmp_path / MANIFEST_NAME).write_text(_manifest(baseline_path.name).render(), encoding="utf-8")
    source.write_text(
        "logger.info('request', token=token)\nlogger.info('request', password=password)\n",
        encoding="utf-8",
    )

    policy = api.Standards(tmp_path).analyze([str(source)])

    assert [item.code for item in policy.diagnostics] == ["SARJ012"]


def _repeated_client_tests(count: int) -> str:
    return "from httpx import ASGITransport, AsyncClient\n\n" + "\n".join(
        f"async def test_response_{index}(app):\n"
        "    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:\n"
        f"        response = await client.get('/items/{index}')\n"
        "    assert response.status_code == 200\n"
        for index in range(count)
    )


def test_repeated_composition_baseline_does_not_absorb_another_test(tmp_path: Path) -> None:
    source = tmp_path / "test_endpoints.py"
    source.write_text(_repeated_client_tests(3), encoding="utf-8")
    standards = api.Standards(tmp_path)
    selectors = ["python:repeated-test-composition"]
    raw = standards.analyze([str(source)], rules=selectors, mode=api.AnalysisMode.RAW)
    assert raw.exit_code == 1
    assert len(raw.diagnostics) == 3
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(_policy_baseline(raw.diagnostics), encoding="utf-8")
    (tmp_path / MANIFEST_NAME).write_text(_manifest(baseline_path.name).render(), encoding="utf-8")

    unchanged = standards.analyze([str(source)], rules=selectors)
    assert unchanged.exit_code == 0
    assert unchanged.diagnostics == ()

    source.write_text(_repeated_client_tests(4), encoding="utf-8")
    changed = standards.analyze([str(source)], rules=selectors)
    assert changed.exit_code == 1
    assert [item.code for item in changed.diagnostics] == ["SARJ457"]


def test_manifest_round_trips_diagnostic_baseline(tmp_path: Path) -> None:
    (tmp_path / MANIFEST_NAME).write_text(_manifest("quality/diagnostics.json").render(), encoding="utf-8")

    adopted = load_manifest(tmp_path)

    assert adopted is not None
    assert adopted.diagnostic_baseline == "quality/diagnostics.json"


@pytest.mark.parametrize("path", ["../outside.json", "baseline.toml"])
def test_manifest_rejects_unsafe_diagnostic_baseline_paths(tmp_path: Path, path: str) -> None:
    rendered = _manifest().render() + f"\n[baseline]\ndiagnostics = {json.dumps(path)}\n"
    (tmp_path / MANIFEST_NAME).write_text(rendered, encoding="utf-8")

    with pytest.raises(ValueError, match=r"repository-relative JSON path|escapes"):
        load_manifest(tmp_path)


def test_diagnostic_baseline_rejects_duplicate_fingerprints(tmp_path: Path) -> None:
    fingerprint = "a" * 64
    entry = {"fingerprint": fingerprint, "source": "ruff", "ruleId": "E501", "path": "app.py", "count": 1}
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps({"schemaVersion": 1, "diagnostics": [entry, entry]}), encoding="utf-8")

    with pytest.raises(ValueError, match="repeats fingerprint"):
        baseline.load(path)


@pytest.mark.parametrize(
    "version", [True, 1.0, 2.0, [], {}], ids=("boolean", "legacy-float", "current-float", "array", "object")
)
def test_diagnostic_baseline_schema_version_requires_an_integer(tmp_path: Path, version: JsonValue) -> None:
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps({"schemaVersion": version, "diagnostics": []}), encoding="utf-8")

    with pytest.raises(ValueError, match="schemaVersion"):
        baseline.load(path)


@pytest.mark.parametrize(
    "contents",
    [
        '{"schemaVersion": 1, "schemaVersion": 1, "diagnostics": []}',
        '{"schemaVersion": 1, "diagnostics": [{"count": 2, "count": 1}]}',
        '{"schemaVersion": 1, "diagnostics": [], "extra": NaN}',
        '{"schemaVersion": 1, "diagnostics": [], "extra": Infinity}',
    ],
    ids=("schema-key", "nested-count-key", "nan", "infinity"),
)
def test_diagnostic_baseline_rejects_ambiguous_json(tmp_path: Path, contents: str) -> None:
    path = tmp_path / "baseline.json"
    path.write_text(contents, encoding="utf-8")

    with pytest.raises(ValueError, match="cannot read diagnostic baseline"):
        baseline.load(path)


@pytest.fixture
def shipped_configs(tmp_path: Path) -> Path:
    (tmp_path / "ruff.strict.toml").write_text("line-length = 120\n", encoding="utf-8")
    return tmp_path


def test_catalog_digest_ignores_installed_node_dependencies(shipped_configs: Path) -> None:
    shipped = baseline.catalog_digest(shipped_configs)
    installed = shipped_configs / "action-parser" / "node_modules" / "yaml"
    installed.mkdir(parents=True)
    (installed / "package.json").write_text("{}\n", encoding="utf-8")

    assert baseline.catalog_digest(shipped_configs) == shipped


def test_catalog_digest_tracks_shipped_policy_changes(shipped_configs: Path) -> None:
    shipped = baseline.catalog_digest(shipped_configs)
    (shipped_configs / "action-parser").mkdir()
    (shipped_configs / "action-parser" / "package.json").write_text("{}\n", encoding="utf-8")

    assert baseline.catalog_digest(shipped_configs) != shipped


@pytest.mark.parametrize(
    "document", ["cli-reference.v1.json", "rule-calibration-campaign.v1.json", "rule-inventory.v1.json"]
)
def test_catalog_digest_ignores_documents_that_no_check_reads(shipped_configs: Path, document: str) -> None:
    assert (CONFIGS_DIR / document).is_file()
    shipped = baseline.catalog_digest(shipped_configs)
    (shipped_configs / document).write_text("{}\n", encoding="utf-8")

    assert baseline.catalog_digest(shipped_configs) == shipped


def test_catalog_digest_covers_retired_rules_but_not_the_list_of_live_ones(shipped_configs: Path) -> None:
    ledger = shipped_configs / "rule-ledger.json"
    live: dict[str, JsonValue] = {"rules": {"python": ["first"]}, "codes": {"python": ["SARJ001"]}, "retired": []}
    ledger.write_text(json.dumps(live), encoding="utf-8")
    shipped = baseline.catalog_digest(shipped_configs)

    added: dict[str, JsonValue] = {
        "rules": {"python": ["first", "second"]},
        "codes": {"python": ["SARJ001", "SARJ002"]},
        "retired": [],
    }
    ledger.write_text(json.dumps(added), encoding="utf-8")
    assert baseline.catalog_digest(shipped_configs) == shipped

    ledger.write_text(json.dumps({**live, "retired": [{"id": "first"}]}), encoding="utf-8")
    assert baseline.catalog_digest(shipped_configs) != shipped


def test_v2_baseline_records_and_validates_provenance(tmp_path: Path) -> None:
    rendered = baseline.render(
        (),
        bundle_version="9.0.0",
        consumer_base_sha="a" * 40,
        catalog_digest="b" * 64,
    )
    path = tmp_path / "baseline.json"
    path.write_text(rendered, encoding="utf-8")

    assert baseline.load(path) == {}
    assert json.loads(rendered)["provenance"] == {
        "bundleVersion": "9.0.0",
        "consumerBaseSha": "a" * 40,
        "catalogDigest": "b" * 64,
    }


@pytest.mark.parametrize("operation", ["render", "merge"])
@pytest.mark.parametrize("fingerprint", ["stable-fingerprint", "A" * 64], ids=["custom-text", "uppercase-hex"])
def test_baseline_writers_reject_fingerprints_the_reader_cannot_load(
    tmp_path: Path, operation: str, fingerprint: str
) -> None:
    finding = Diagnostic("F401", "unused import", Severity.ERROR, "ruff", Location("app.py"), fingerprint=fingerprint)
    path = tmp_path / "baseline.json"
    original = baseline.render(())
    path.write_text(original, encoding="utf-8")

    assert finding.fingerprint == fingerprint
    if operation == "render":
        with pytest.raises(ValueError, match="invalid fingerprint"):
            baseline.render((finding,), bundle_version="9.0.0", consumer_base_sha="a" * 40, catalog_digest="b" * 64)
    else:
        with pytest.raises(ValueError, match="invalid fingerprint"):
            baseline.merge_scoped(
                path,
                (finding,),
                selectors=("ruff:F401",),
                bundle_version="9.0.0",
                consumer_base_sha="a" * 40,
                catalog_digest="b" * 64,
            )
    assert path.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("operation", ["render", "merge"])
@pytest.mark.parametrize("budgeted", [False, True], ids=["all-findings", "existing-budget"])
def test_baseline_writers_round_trip_valid_fingerprints_and_counts(
    tmp_path: Path, operation: str, *, budgeted: bool
) -> None:
    fingerprint = "c" * 64
    finding = Diagnostic("F401", "unused import", Severity.ERROR, "ruff", Location("app.py"), fingerprint=fingerprint)
    new_finding = replace(finding, fingerprint="e" * 64, location=Location("new.py"))
    existing = Diagnostic("F841", "unused local", Severity.WARNING, "ruff", Location("old.py"), fingerprint="d" * 64)
    path = tmp_path / "baseline.json"
    path.write_text(baseline.render((existing,)), encoding="utf-8")
    candidates = (finding, finding, new_finding)
    expected = {fingerprint: 1 if budgeted else 2}
    if budgeted:
        candidates = baseline.within_budget(candidates, baseline.Budget({fingerprint: 1, "f" * 64: 3}, None))
    else:
        expected["e" * 64] = 1

    if operation == "render":
        rendered = baseline.render(
            candidates, bundle_version="9.0.0", consumer_base_sha="a" * 40, catalog_digest="b" * 64
        )
    else:
        rendered = baseline.merge_scoped(
            path,
            candidates,
            selectors=("ruff:F401",),
            bundle_version="9.0.0",
            consumer_base_sha="a" * 40,
            catalog_digest="b" * 64,
        )
        expected["d" * 64] = 1
    path.write_text(rendered, encoding="utf-8")

    assert (
        baseline.load(path, require_v2=True, expected_bundle_version="9.0.0", expected_catalog_digest="b" * 64)
        == expected
    )
    assert json.loads(rendered)["provenance"] == {
        "bundleVersion": "9.0.0",
        "consumerBaseSha": "a" * 40,
        "catalogDigest": "b" * 64,
    }


def test_scoped_merge_keeps_unselected_custom_fingerprints_out_of_the_baseline(tmp_path: Path) -> None:
    existing = Diagnostic("F841", "unused local", Severity.WARNING, "ruff", Location("old.py"), fingerprint="d" * 64)
    unselected = Diagnostic(
        "F401", "unused import", Severity.ERROR, "ruff", Location("app.py"), fingerprint="stable-fingerprint"
    )
    path = tmp_path / "baseline.json"
    path.write_text(baseline.render((existing,)), encoding="utf-8")

    rendered = baseline.merge_scoped(
        path,
        (unselected,),
        selectors=("ruff:OTHER",),
        bundle_version="9.0.0",
        consumer_base_sha="a" * 40,
        catalog_digest="b" * 64,
    )
    path.write_text(rendered, encoding="utf-8")

    assert baseline.load(path) == {"d" * 64: 1}


def test_legacy_baseline_render_rejects_a_fingerprint_the_reader_cannot_load() -> None:
    finding = Diagnostic(
        "F401", "unused import", Severity.ERROR, "ruff", Location("app.py"), fingerprint="stable-fingerprint"
    )

    with pytest.raises(ValueError, match="invalid fingerprint"):
        baseline.render((finding,))


@pytest.mark.parametrize("operation", ["render", "merge"])
def test_baseline_writers_validate_provenance_before_invalid_fingerprints(tmp_path: Path, operation: str) -> None:
    finding = Diagnostic(
        "F401", "unused import", Severity.ERROR, "ruff", Location("app.py"), fingerprint="stable-fingerprint"
    )
    path = tmp_path / "baseline.json"
    path.write_text(baseline.render(()), encoding="utf-8")

    if operation == "render":
        with pytest.raises(ValueError, match="provenance requires SHA-256-shaped base and catalog digests"):
            baseline.render(
                (finding,), bundle_version="9.0.0", consumer_base_sha="a" * 40, catalog_digest="invalid-digest"
            )
    else:
        with pytest.raises(ValueError, match="provenance requires SHA-256-shaped base and catalog digests"):
            baseline.merge_scoped(
                path,
                (finding,),
                selectors=("ruff:F401",),
                bundle_version="9.0.0",
                consumer_base_sha="a" * 40,
                catalog_digest="invalid-digest",
            )


def test_policy_mode_rejects_legacy_or_stale_baseline_provenance(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy.json"
    legacy.write_text(baseline.render(()), encoding="utf-8")
    with pytest.raises(ValueError, match="schemaVersion 2"):
        baseline.load(legacy, require_v2=True)

    stale = tmp_path / "stale.json"
    stale.write_text(
        baseline.render((), bundle_version="0.0.0", consumer_base_sha="0" * 40, catalog_digest="f" * 64),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="bundle version"):
        baseline.load(stale, require_v2=True, expected_bundle_version=api.__version__)


def test_scoped_merge_preserves_unrelated_debt(tmp_path: Path) -> None:
    old = Diagnostic("OLD", "old", Severity.ERROR, "ruff", Location("old.py"), rule_id="OLD", fingerprint="a" * 64)
    promoted = Diagnostic("NEW", "new", Severity.ERROR, "ruff", Location("new.py"), rule_id="NEW", fingerprint="b" * 64)
    path = tmp_path / "baseline.json"
    path.write_text(baseline.render((old, promoted)), encoding="utf-8")
    replacement = Diagnostic(
        "NEW", "replacement", Severity.ERROR, "ruff", Location("next.py"), rule_id="NEW", fingerprint="c" * 64
    )

    merged = baseline.merge_scoped(
        path,
        (replacement,),
        selectors=("ruff:NEW",),
        bundle_version="9.0.0",
        consumer_base_sha="d" * 40,
        catalog_digest="e" * 64,
    )

    assert merged.count('"fingerprint":') == 2
    assert f'"fingerprint": "{"a" * 64}"' in merged
    assert f'"fingerprint": "{"c" * 64}"' in merged


def test_scoped_merge_preserves_existing_tab_indentation(tmp_path: Path) -> None:
    old = Diagnostic("OLD", "old", Severity.ERROR, "ruff", Location("old.py"), rule_id="OLD", fingerprint="a" * 64)
    replacement = Diagnostic(
        "OLD", "replacement", Severity.ERROR, "ruff", Location("next.py"), rule_id="OLD", fingerprint="b" * 64
    )
    path = tmp_path / "baseline.json"
    path.write_text(baseline.render((old,)).replace("  ", "\t"), encoding="utf-8")

    merged = baseline.merge_scoped(
        path,
        (replacement,),
        selectors=("ruff:OLD",),
        bundle_version="9.0.0",
        consumer_base_sha="d" * 40,
        catalog_digest="e" * 64,
    )

    assert '\n\t"schemaVersion"' in merged
    assert '\n  "schemaVersion"' not in merged
    assert json.loads(merged)["diagnostics"][0]["fingerprint"] == "b" * 64


@pytest.fixture
def git_root(tmp_path: Path) -> Path:
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True)
    subprocess.run(("git", "config", "user.name", "Standards Test"), cwd=tmp_path, check=True)
    subprocess.run(("git", "config", "user.email", "standards@example.com"), cwd=tmp_path, check=True)
    return tmp_path


@pytest.mark.parametrize(
    ("selected", "expected"),
    [(["changed.py"], [{"changed.py": b"value = 1\n"}]), (["changed.py", "same.py"], []), (["same.py"], [])],
)
def test_base_speculation_runs_only_for_a_changed_file_selection(
    git_root: Path, monkeypatch: pytest.MonkeyPatch, selected: list[str], expected: list[dict[str, bytes]]
) -> None:
    for name in ("changed.py", "same.py"):
        (git_root / name).write_text("value = 1\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    base = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=git_root, text=True).strip()
    (git_root / "changed.py").write_text("value = 2\n", encoding="utf-8")
    subprocess.run(("git", "commit", "-qam", "head"), cwd=git_root, check=True)
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base)
    started: list[dict[str, bytes]] = []

    def capture(_root: Path, _analysis: object, blobs: dict[str, bytes]) -> None:
        started.append(dict(blobs))

    speculation = api._Speculation  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- the speculation boundary has no public seam.
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- capture the speculated sources instead of spawning a full analysis process.
        speculation, "start", capture
    )
    base_analysis = api._BaseAnalysis  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- start() selects the speculated sources.
    files = [str(git_root / name) for name in selected]
    base_analysis.start(git_root, partial(analyze, root=git_root), files, staged=False, parallel=True, baselined=True)
    assert started == expected


def test_staged_base_analysis_waits_for_a_request_and_reads_the_committed_source(git_root: Path) -> None:
    source = git_root / "app.py"
    original = b"value = 1\n"
    source.write_bytes(original)
    subprocess.run(("git", "add", "app.py"), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    source.write_bytes(b"value = 2\n")
    subprocess.run(("git", "add", "app.py"), cwd=git_root, check=True)

    seen: list[Mapping[Path, bytes]] = []

    def inspect(
        paths: Sequence[str], /, *, revision: Mapping[Path, bytes], root: Path = git_root
    ) -> api.AnalysisReport:
        assert paths == ["app.py"]
        seen.append(revision)
        return report_from_tools(root, ())

    base_analysis = api._BaseAnalysis  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- the worker is observable only at its scheduling boundary.
    base = base_analysis.start(git_root, inspect, [str(source)], staged=True, parallel=True, baselined=True)

    assert base.speculation is None
    assert not seen
    assert base.report(frozenset({"app.py"})) is not None
    assert seen == [{source: original}]


def test_baseline_load_cache_reuses_and_invalidates_by_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = tmp_path / "diagnostic-baseline.json"
    first = Diagnostic("R1", "first", Severity.ERROR, "ruff", Location("a.py"), fingerprint="a" * 64)
    second = Diagnostic("R1", "second", Severity.ERROR, "ruff", Location("b.py"), fingerprint="b" * 64)
    ledger.write_text(baseline.render((first,)), encoding="utf-8")
    parse_calls: list[int] = []
    original_parse = baseline.parse_unique_json  # pyright: ignore[reportPrivateLocalImportUsage] -- wrap the exact parser binding imported by baseline.py.

    def counting_parse(text: str) -> JsonValue:
        parse_calls.append(1)
        return original_parse(text)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- count JSON parses across cached baseline reads.
        baseline, "parse_unique_json", counting_parse
    )
    baseline._parse_baseline_cached.cache_clear()  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- start from a cold cache for deterministic hit counting.
    baseline._baseline_index_cached.cache_clear()  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- start from a cold cache for deterministic hit counting.

    assert baseline.historical_paths(ledger) == frozenset({"a.py"})
    assert baseline.load_budget(ledger).paths == frozenset({"a.py"})
    assert len(parse_calls) == 1

    ledger.write_text(baseline.render((second,)), encoding="utf-8")
    assert baseline.historical_paths(ledger) == frozenset({"b.py"})
    assert baseline.load_budget(ledger).paths == frozenset({"b.py"})
    assert len(parse_calls) == 2

    bad_v1 = json.dumps({"schemaVersion": 1, "diagnostics": [{"invalid": True}]})
    ledger.write_text(bad_v1, encoding="utf-8")
    with pytest.raises(ValueError, match="schemaVersion 2"):
        baseline.load(ledger, require_v2=True)


def test_analysis_changed_scope_reuses_and_narrows_precomputed_scope(
    git_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_scope(_root: Path, *, staged: bool, paths: Iterable[str] | None = None) -> None:
        pytest.fail(f"precomputed scope should avoid a second Git diff: staged={staged}, paths={paths}")

    format_calls: list[frozenset[str]] = []

    def record_format_only(_root: Path, paths: frozenset[str], *, staged: bool) -> frozenset[str]:
        assert staged is True
        format_calls.append(paths)
        return frozenset()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- prove precomputed scope avoids a second Git diff.
        baseline, "changed_line_scope", unexpected_scope
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- prove multi-file narrowed scopes run format-only only on reported paths.
        api, "_format_only_paths", record_format_only
    )
    finding = Diagnostic(
        "rule", "existing", Severity.ERROR, "oxlint", Location("reported.ts", Position(0, 0, 0)), fingerprint="a" * 64
    )
    report = report_from_tools(git_root, (ToolReport("oxlint", Completion.COMPLETE, diagnostics=(finding,)),))
    empty = report_from_tools(git_root, (ToolReport("oxlint", Completion.COMPLETE),))
    exact_scope = baseline.KnownChangedLines(frozenset({"reported.ts"}), {"reported.ts": frozenset({3})})
    wider_scope = baseline.KnownChangedLines(
        frozenset({"reported.ts", "other.ts"}),
        {"reported.ts": frozenset({3}), "other.ts": frozenset({9})},
    )
    budget = baseline.Budget({"a" * 64: 1}, None, frozenset({"reported.ts", "other.ts"}))

    assert (
        api._analysis_changed_scope(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- verify helper seam directly.
            git_root,
            empty,
            budget,
            staged=True,
            trusted=True,
            precomputed=exact_scope,
            precomputed_paths=frozenset({"reported.ts"}),
            precomputed_format_checked=True,
        )
        is None
    )
    assert (
        api._analysis_changed_scope(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- verify helper seam directly.
            git_root,
            report,
            budget,
            staged=True,
            trusted=True,
            precomputed=exact_scope,
            precomputed_paths=frozenset({"reported.ts"}),
            precomputed_format_checked=True,
        )
        == exact_scope
    )
    assert format_calls == []
    assert (
        api._analysis_changed_scope(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- verify helper seam directly.
            git_root,
            report,
            budget,
            staged=True,
            trusted=True,
            precomputed=wider_scope,
            precomputed_paths=frozenset({"reported.ts", "other.ts"}),
            precomputed_format_checked=False,
        )
        == exact_scope
    )
    assert format_calls == [frozenset({"reported.ts"})]
    assert (
        api._staged_scope_candidates(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- verify only baselined staged sources trigger early scope prep.
            git_root, [str(git_root / "README.md")], budget, staged=True
        )
        == frozenset()
    )
    assert api._staged_scope_candidates(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- verify baselined staged sources are selected for early scope prep.
        git_root, [str(git_root / "README.md"), str(git_root / "reported.ts")], budget, staged=True
    ) == frozenset({"reported.ts"})


def _large_revision_report(paths: Sequence[str], *, revision: Mapping[Path, bytes]) -> api.AnalysisReport:
    tools = tuple(ToolReport(f"tool-{index}", Completion.COMPLETE) for index in range(_PIPE_OVERFLOW_TOOLS))
    return report_from_tools(next(iter(revision)).parent, tools[: len(paths) * _PIPE_OVERFLOW_TOOLS])


_PIPE_OVERFLOW_TOOLS = 20_000


def test_base_speculation_exits_once_its_report_is_sent(tmp_path: Path) -> None:
    speculation_type = api._Speculation  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- the speculation boundary has no public seam.
    blobs = {"changed.py": b"value = 1\n"}
    speculation = speculation_type.start(tmp_path, _large_revision_report, blobs)
    speculation.process.join(timeout=60)
    assert speculation.process.exitcode == 0
    report = speculation.take(blobs)
    assert report is not None
    assert len(report.tools) == _PIPE_OVERFLOW_TOOLS


def _killed_while_sending(sent: bytes) -> api.AnalysisReport | None:
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    os.write(sender.fileno(), sent)
    sender.close()
    speculation_type = api._Speculation  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- the speculation boundary has no public seam.
    process = context.Process(target=print)
    process.start()
    return speculation_type({}, process, receiver.recv).take({})


@pytest.mark.parametrize("sent", [b"", b"\x00\x00", b"\x00\x00\x03\xe8partial"], ids=["nothing", "header", "body"])
def test_a_base_speculation_killed_while_sending_leaves_the_work_to_the_check(sent: bytes) -> None:
    assert _killed_while_sending(sent) is None


def _score_report(paths: Sequence[str], *, revision: Mapping[Path, bytes]) -> api.AnalysisReport:
    score = Path("/proc/self/oom_score_adj").read_text(encoding="ascii").strip()
    return report_from_tools(next(iter(revision)).parent, [ToolReport(score, Completion.COMPLETE) for _ in paths])


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux lets a process offer its memory first")
def test_base_speculation_is_killed_before_the_check_when_memory_runs_out(tmp_path: Path) -> None:
    own = Path("/proc/self/oom_score_adj")
    before = own.read_text(encoding="ascii")
    speculation_type = api._Speculation  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- the speculation boundary has no public seam.
    blobs = {"changed.py": b"value = 1\n"}
    report = speculation_type.start(tmp_path, _score_report, blobs).take(blobs)
    assert report is not None
    assert [tool.name for tool in report.tools] == ["1000"]
    assert own.read_text(encoding="ascii") == before


def test_staged_changed_lines_cannot_consume_baseline_allowance(git_root: Path) -> None:
    source = git_root / "app.py"
    source.write_text("old\n", encoding="utf-8")
    subprocess.run(("git", "add", "app.py"), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    source.write_text("old\nnew\n", encoding="utf-8")
    subprocess.run(("git", "add", "app.py"), cwd=git_root, check=True)

    scope = baseline.changed_line_scope(git_root, staged=True)
    old = Diagnostic("X", "old", Severity.ERROR, "ruff", Location("app.py", position=Position(0, 0, 0)))
    new = Diagnostic("X", "new", Severity.ERROR, "ruff", Location("app.py", position=Position(1, 0, 4)))

    assert not baseline.touches_changed_lines(old, scope)
    assert baseline.touches_changed_lines(new, scope)


def test_changed_scope_ignores_reported_paths_that_are_not_staged(git_root: Path) -> None:
    for name in ("app.py", "other.py"):
        (git_root / name).write_text("old\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    (git_root / "app.py").write_text("old\nnew\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)

    assert baseline.changed_line_scope(git_root, staged=True, paths=("other.py",)) == baseline.KnownChangedLines(
        frozenset(), {}
    )
    assert baseline.changed_line_scope(
        git_root, staged=True, paths=("app.py", "other.py")
    ) == baseline.KnownChangedLines(frozenset({"app.py"}), {"app.py": frozenset({2})})


@pytest.mark.parametrize("unreadable", ["../outside.py", "package"])
def test_changed_scope_reads_the_patch_again_when_a_reported_path_is_not_a_file_in_the_repository(
    git_root: Path, unreadable: str
) -> None:
    (git_root.parent / "outside.py").write_text("outside\n", encoding="utf-8")
    (git_root / "package").mkdir()
    for name in ("app.py", "package/other.py"):
        (git_root / name).write_text("old\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    for name in ("app.py", "package/other.py"):
        (git_root / name).write_text("old\nnew\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)

    assert baseline.changed_line_scope(
        git_root, staged=True, paths=("app.py", unreadable)
    ) == baseline.KnownChangedLines(frozenset({"app.py"}), {"app.py": frozenset({2})})


def test_changed_scope_ignores_a_rename_that_only_the_reported_paths_reveal(git_root: Path) -> None:
    lines = [f"line {number}\n" for number in range(20)]
    (git_root / "old.py").write_text("".join(lines), encoding="utf-8")
    for number in range(3):
        (git_root / f"before-{number}").write_text(f"before {number}\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    subprocess.run(("git", "config", "diff.renameLimit", "2"), cwd=git_root, check=True)
    (git_root / "new.py").write_text("".join((*lines, "added\n")), encoding="utf-8")
    for number in range(3):
        (git_root / f"before-{number}").unlink()
        (git_root / f"after-{number}").write_text(f"unrelated {number}\n", encoding="utf-8")
    subprocess.run(("git", "add", "--all"), cwd=git_root, check=True)
    subprocess.run(("git", "rm", "-q", "--cached", "old.py"), cwd=git_root, check=True)

    scope = baseline.changed_line_scope(git_root, staged=True, paths=("new.py", "old.py"))

    assert scope == baseline.KnownChangedLines(frozenset({"new.py"}), {"new.py": frozenset(range(1, 22))})


def test_changed_scope_is_unavailable_when_a_changed_source_object_is_missing(git_root: Path) -> None:
    (git_root / "app.py").write_text("old\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    blob = subprocess.run(
        ("git", "rev-parse", "HEAD:app.py"), cwd=git_root, check=True, capture_output=True, text=True
    ).stdout.strip()
    (git_root / "app.py").write_text("new\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    (git_root / ".git" / "objects" / blob[:2] / blob[2:]).unlink()

    scope = baseline.changed_line_scope(git_root, staged=True, paths=("app.py",))

    assert isinstance(scope, baseline.UnavailableChangedLines)


@pytest.mark.parametrize("mode", list(api.AnalysisMode))
def test_analysis_without_a_baseline_skips_changed_line_queries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: api.AnalysisMode
) -> None:
    source = tmp_path / "app.py"
    source.write_text("logger.info('request', token=token)\n", encoding="utf-8")

    def unexpected_scope(_root: Path, *, staged: bool, paths: Iterable[str] | None = None) -> None:
        pytest.fail(f"analysis without baseline consumers must not query Git diffs: staged={staged}, paths={paths}")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- prove public analysis skips the Git-diff boundary when no consumer needs it.
        baseline, "changed_line_scope", unexpected_scope
    )

    report = api.Standards(tmp_path).analyze(["app.py"], staged=True, mode=mode, rules=["python:no-secret-in-log"])

    assert [item.code for item in report.diagnostics] == ["SARJ012"]
    assert report.issues == ()


@pytest.mark.parametrize(("output_format", "hinted"), [("text", True), ("json", False), ("github", False)])
def test_text_analysis_names_the_command_that_lists_accepted_findings(
    git_root: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    *,
    output_format: str,
    hinted: bool,
) -> None:
    (git_root / "app.py").write_text("logger.info('request', token=token)\n", encoding="utf-8")
    command = [
        "--root",
        str(git_root),
        "analyze",
        "--format",
        output_format,
        "app.py",
    ]
    hint = f"run `code-standards --root {git_root} baseline show [PATH...]`"
    assert cli_main(command) == 1
    assert hint not in capsys.readouterr().out
    raw = api.Standards(git_root).analyze(["app.py"], mode=api.AnalysisMode.RAW)
    (git_root / "diagnostic-baseline.json").write_text(_policy_baseline(raw.diagnostics), encoding="utf-8")
    (git_root / MANIFEST_NAME).write_text(_manifest("diagnostic-baseline.json").render(), encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)

    cli_main(command)
    assert (hint in capsys.readouterr().out) is hinted
    monkeypatch.chdir(git_root)
    cli_main(command)
    assert ("run `code-standards baseline show [PATH...]`" in capsys.readouterr().out) is hinted


def test_policy_analysis_keeps_a_changed_baselined_finding_active(git_root: Path) -> None:
    source = git_root / "app.py"
    source.write_text("logger.info('request', token=token)\n", encoding="utf-8")
    standards = api.Standards(git_root)
    selectors = ["python:no-secret-in-log"]
    raw = standards.analyze(["app.py"], mode=api.AnalysisMode.RAW, rules=selectors)
    baseline_path = git_root / "diagnostic-baseline.json"
    baseline_path.write_text(_policy_baseline(raw.diagnostics), encoding="utf-8")
    (git_root / MANIFEST_NAME).write_text(_manifest(baseline_path.name).render(), encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    unchanged = standards.analyze(["app.py"], staged=True, rules=selectors)
    source.write_text("logger.info('changed', token=token)\n", encoding="utf-8")
    subprocess.run(("git", "add", "app.py"), cwd=git_root, check=True)

    changed = standards.analyze(["app.py"], staged=True, rules=selectors)

    assert unchanged.diagnostics == ()
    assert [item.code for item in changed.diagnostics] == ["SARJ012"]
    assert changed.diagnostics[0].fingerprint == raw.diagnostics[0].fingerprint


_GUARDED_VARIABLES = (
    'variable "replicas" {\n  type = number\n  validation {\n    condition     = var.replicas > 0\n'
    '    error_message = "Require a positive replica count."\n  }\n}\n\nvariable "name" {\n  type = %s\n}\n'
)


@pytest.mark.parametrize(
    ("path", "rule", "before", "after", "expected"),
    [
        ("app.py", "python:excessive-commentary", "# old note\nvalue = 1\n", "# old note\nvalue = 2\n", []),
        (
            "app.py",
            "python:excessive-commentary",
            "# old note\nvalue = 1\n",
            "# old note\nvalue = 1\n\n# new note\nother = 2\n",
            [3],
        ),
        (
            "tests/test_app.py",
            "python:excessive-commentary",
            "# one\n# two\ndef test_app():\n    assert True\n",
            "# one\n# two\n# three\ndef test_app():\n    assert True\n",
            [0],
        ),
        (
            "app.py",
            "python:excessive-commentary",
            "def load():\n    # old note\n    value = read()\n    return value\n",
            "def load(other):\n    # old note\n    value = read()\n    return value + other\n",
            [],
        ),
        (
            "app.py",
            "python:excessive-commentary",
            "def load():\n    # old note\n    value = read()\n    return value\n",
            "def load():\n    # old note\n    value = read()\n    # new note\n    return value\n",
            [3],
        ),
        (
            "app.py",
            "python:excessive-commentary",
            "def load():\n    # old note\n    value = read()\n    return value\n",
            "# old  note\n\n\ndef load(other):\n    value = read()\n    return value + other\n",
            [],
        ),
        (
            "app.py",
            "python:excessive-commentary",
            "def load():\n    # old note\n    value = read()\n    return value\n",
            "# old note, edited\n\n\ndef load(other):\n    value = read()\n    return value + other\n",
            [0],
        ),
        ("main.tf", "iac:no-terraform-guard-blocks", _GUARDED_VARIABLES % "string", _GUARDED_VARIABLES % "any", []),
    ],
    ids=(
        "old-untouched",
        "new-touched",
        "new-untouched",
        "old-in-touched-function",
        "new-in-touched-function",
        "old-moved-to-module",
        "edited-on-move",
        "old-terraform-guard",
    ),
)
@pytest.mark.parametrize("staged", [True, False], ids=("staged", "committed"))
def test_changed_files_report_only_findings_new_against_the_base(
    git_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    path: str,
    rule: str,
    before: str,
    after: str,
    expected: list[int],
    staged: bool,
) -> None:
    (git_root / "tests").mkdir()
    for name, source in (("other.py", "# accepted\n"), (path, before)):
        (git_root / name).write_text(source, encoding="utf-8")
    standards = api.Standards(git_root)
    accepted = standards.analyze(["other.py"], mode=api.AnalysisMode.RAW, rules=["python:excessive-commentary"])
    (git_root / "diagnostic-baseline.json").write_text(_policy_baseline(accepted.diagnostics), encoding="utf-8")
    (git_root / MANIFEST_NAME).write_text(_manifest("diagnostic-baseline.json").render(), encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    base = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=git_root, text=True).strip()
    (git_root / path).write_text(after, encoding="utf-8")
    subprocess.run(("git", "add", path), cwd=git_root, check=True)
    if not staged:
        subprocess.run(("git", "commit", "-qm", "head"), cwd=git_root, check=True)
        monkeypatch.setenv("SARJ_STANDARDS_BASE", base)

    report = standards.analyze([path], staged=staged, rules=[rule])

    assert report.issues == ()
    assert [_start_line(item) for item in report.diagnostics] == expected


_IDENTIFIED_MODEL = (
    "from pydantic import BaseModel\n\n\n"
    "class Address(BaseModel):\n    id: str\n    email_address: str\n    label: str%s\n"
)
_NOMINAL_EMAIL = 'from typing import NewType\n\n\nEmailAddress = NewType("EmailAddress", str)\n'


def _commit_all(root: Path) -> str:
    subprocess.run(("git", "add", "."), cwd=root, check=True)
    subprocess.run(("git", "commit", "-qm", "change"), cwd=root, check=True)
    return subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=root, text=True).strip()


def _identified_package(root: Path, types_at_base: str) -> Path:
    package = root / "service" / "app"
    package.mkdir(parents=True)
    (root / "service" / "pyproject.toml").write_text('[project]\nname = "app"\nversion = "1"\n', encoding="utf-8")
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "types.py").write_text(types_at_base, encoding="utf-8")
    (package / "models.py").write_text(_IDENTIFIED_MODEL % "", encoding="utf-8")
    (root / "other.py").write_text("# accepted\n", encoding="utf-8")
    accepted = api.Standards(root).analyze(
        ["other.py"], mode=api.AnalysisMode.RAW, rules=["python:excessive-commentary"]
    )
    (root / "diagnostic-baseline.json").write_text(_policy_baseline(accepted.diagnostics), encoding="utf-8")
    (root / MANIFEST_NAME).write_text(_manifest("diagnostic-baseline.json").render(), encoding="utf-8")
    return package


def _identifier_errors(root: Path, *, staged: bool = False) -> list[int]:
    report = api.Standards(root).analyze(
        ["service/app/models.py"], staged=staged, rules=["python:prefer-nominal-id-types"]
    )
    assert report.issues == ()
    return [_start_line(item) for item in report.diagnostics if item.severity is Severity.ERROR]


@pytest.mark.parametrize("below", ["", "nested"], ids=("git-root", "below-the-git-root"))
@pytest.mark.parametrize(
    ("types_at_base", "expected"),
    [("", [4, 5]), (_NOMINAL_EMAIL, [])],
    ids=("caused-by-another-changed-file", "already-at-the-base"),
)
def test_an_error_on_an_unchanged_line_counts_as_old_only_when_the_whole_base_has_it(
    git_root: Path, monkeypatch: pytest.MonkeyPatch, types_at_base: str, expected: list[int], below: str
) -> None:
    root = git_root / below
    package = _identified_package(root, types_at_base)
    monkeypatch.setenv("SARJ_STANDARDS_BASE", _commit_all(git_root))
    (package / "types.py").write_text(_NOMINAL_EMAIL, encoding="utf-8")
    (package / "models.py").write_text(_IDENTIFIED_MODEL % ' = ""', encoding="utf-8")
    _commit_all(git_root)
    index = (git_root / ".git" / "index").read_bytes()

    assert _identifier_errors(root) == expected
    assert (git_root / ".git" / "index").read_bytes() == index


@pytest.mark.parametrize("staged", [True, False], ids=("staged", "committed"))
@pytest.mark.parametrize("tracked", [True, False], ids=("unstaged-edit", "untracked-file"))
def test_an_uncommitted_edit_elsewhere_does_not_make_an_old_error_new(
    git_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    staged: bool,
    tracked: bool,
) -> None:
    package = _identified_package(git_root, "")
    monkeypatch.setenv("SARJ_STANDARDS_BASE", _commit_all(git_root))
    (package / "models.py").write_text(_IDENTIFIED_MODEL % ' = ""', encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    if not staged:
        _commit_all(git_root)
    (package / ("types.py" if tracked else "emails.py")).write_text(_NOMINAL_EMAIL, encoding="utf-8")

    assert _identifier_errors(git_root, staged=staged) == []
    assert ("source files have changes that are not committed" in capsys.readouterr().err) is not staged


def test_an_untracked_file_above_the_root_does_not_make_an_old_error_new(
    git_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = git_root / "nested"
    package = _identified_package(root, "")
    (root / "service" / "pyproject.toml").rename(git_root / "pyproject.toml")
    monkeypatch.setenv("SARJ_STANDARDS_BASE", _commit_all(git_root))
    (package / "models.py").write_text(_IDENTIFIED_MODEL % ' = ""', encoding="utf-8")
    _commit_all(git_root)
    subprocess.run(("git", "config", "status.showUntrackedFiles", "no"), cwd=git_root, check=True)
    (git_root / "common").mkdir()
    (git_root / "common" / "emails.py").write_text(_NOMINAL_EMAIL, encoding="utf-8")

    assert _identifier_errors(root) == []
    assert "source files have changes that are not committed" in capsys.readouterr().err


def test_an_unreadable_base_keeps_old_errors_and_says_so(
    git_root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (git_root / "lost.txt").write_text("only at the base\n", encoding="utf-8")
    package = _identified_package(git_root, _NOMINAL_EMAIL)
    monkeypatch.setenv("SARJ_STANDARDS_BASE", _commit_all(git_root))
    lost = subprocess.check_output(("git", "rev-parse", "HEAD:lost.txt"), cwd=git_root, text=True).strip()
    (git_root / "lost.txt").unlink()
    (package / "models.py").write_text(_IDENTIFIED_MODEL % ' = ""', encoding="utf-8")
    _commit_all(git_root)
    (git_root / ".git" / "objects" / lost[:2] / lost[2:]).unlink()

    assert _identifier_errors(git_root) == []
    assert "could not use the base commit" in capsys.readouterr().err


def _start_line(diagnostic: Diagnostic) -> int:
    location = diagnostic.location
    position = location.region.start if location.region is not None else location.position
    assert position is not None
    return position.line


def test_full_external_scan_requires_only_changed_shell_formatting(
    git_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("changed.sh", "legacy.sh"):
        (git_root / name).write_text("#!/bin/bash\nif true; then\necho ok\nfi\n", encoding="utf-8")
    adopted = replace(_manifest(), disabled_capabilities=tuple(name for name in ALL_CAPABILITIES if name != "shfmt"))
    (git_root / MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    base = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=git_root, text=True).strip()
    with (git_root / "changed.sh").open("a", encoding="utf-8") as source:
        source.write("# changed\n")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "head"), cwd=git_root, check=True)
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base)

    standards = api.Standards(git_root)
    full = standards.analyze(external=True)
    staged = standards.analyze(["legacy.sh"], external=True, staged=True)

    assert {item.location.path: item.severity for item in full.diagnostics if item.source == "shfmt"} == {
        "changed.sh": Severity.ERROR,
        "legacy.sh": Severity.WARNING,
    }
    assert [item.severity for item in staged.diagnostics if item.source == "shfmt"] == [Severity.ERROR]


def test_embedded_shell_formatting_requires_only_changed_blocks(
    git_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    makefile = git_root / "Makefile"
    makefile.write_text("first:\n\techo  one\n\nsecond:\n\techo  two\n", encoding="utf-8")
    adopted = replace(_manifest(), disabled_capabilities=tuple(name for name in ALL_CAPABILITIES if name != "shfmt"))
    (git_root / MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    base = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=git_root, text=True).strip()
    makefile.write_text("first:\n\techo  one\n\nsecond:\n\techo  changed\n", encoding="utf-8")
    subprocess.run(("git", "commit", "-qam", "head"), cwd=git_root, check=True)
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base)

    full = api.Standards(git_root).analyze(external=True)

    assert sorted(
        (item.location.region.start.line, item.severity)
        for item in full.diagnostics
        if item.source == "shfmt" and item.location.region is not None
    ) == [(1, Severity.WARNING), (4, Severity.ERROR)]


@pytest.mark.parametrize("staged", [True, False], ids=("staged", "committed"))
@pytest.mark.parametrize("oversized", [False, True], ids=("scoped", "argv-fallback"))
def test_changed_line_query_handles_literal_paths_and_oversized_scope(
    git_root: Path, monkeypatch: pytest.MonkeyPatch, *, staged: bool, oversized: bool
) -> None:
    filename = "app[1].py"
    for name in (filename, "app1.py", "unrelated.txt"):
        (git_root / name).write_text("old\nkeep\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    base = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=git_root, text=True).strip()
    for name in (filename, "app1.py", "unrelated.txt"):
        (git_root / name).write_text("old\nchanged\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    if not staged:
        subprocess.run(("git", "commit", "-qm", "head"), cwd=git_root, check=True)
        monkeypatch.setenv("SARJ_STANDARDS_BASE", base)

    paths = (filename, *(f"missing/{index:04d}/" + "x" * 100 for index in range(700))) if oversized else (filename,)
    scope = baseline.changed_line_scope(git_root, staged=staged, paths=paths)

    assert isinstance(scope, baseline.KnownChangedLines)
    expected = frozenset({filename, "app1.py", "unrelated.txt"}) if oversized else frozenset({filename})
    assert scope.paths == expected
    assert scope.lines == dict.fromkeys(expected, frozenset({2}))


@pytest.mark.parametrize("staged", [True, False], ids=("staged", "committed"))
@pytest.mark.parametrize("edit", [True, False], ids=("edited", "identical"))
def test_scoped_changed_lines_preserve_distant_baselines_after_a_rename(
    git_root: Path, monkeypatch: pytest.MonkeyPatch, *, staged: bool, edit: bool
) -> None:
    lines = [f"value{index} = {index}\n" for index in range(100)]
    (git_root / "old.py").write_text("".join(lines), encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    base = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=git_root, text=True).strip()
    subprocess.run(("git", "mv", "old.py", "new.py"), cwd=git_root, check=True)
    if edit:
        lines[90] = "value90 = 100\n"
        (git_root / "new.py").write_text("".join(lines), encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    if not staged:
        subprocess.run(("git", "commit", "-qm", "head"), cwd=git_root, check=True)
        monkeypatch.setenv("SARJ_STANDARDS_BASE", base)

    scope = baseline.changed_line_scope(git_root, staged=staged, paths=("new.py",))
    distant = Diagnostic("X", "old", Severity.ERROR, "ruff", Location("new.py", position=Position(1, 0, 10)))
    edited = replace(distant, location=Location("new.py", position=Position(90, 0, 1000)))

    assert isinstance(scope, baseline.KnownChangedLines)
    assert not baseline.touches_changed_lines(distant, scope)
    assert baseline.touches_changed_lines(edited, scope) is edit


def test_rename_with_an_executable_mode_change_keeps_the_finding_active(git_root: Path) -> None:
    (git_root / "old.sh").write_text("echo hello\n", encoding="utf-8")
    subprocess.run(("git", "add", "old.sh"), cwd=git_root, check=True)
    subprocess.run(("git", "update-index", "--chmod=-x", "old.sh"), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    subprocess.run(("git", "mv", "old.sh", "new.sh"), cwd=git_root, check=True)
    subprocess.run(("git", "update-index", "--chmod=+x", "new.sh"), cwd=git_root, check=True)

    scope = baseline.changed_line_scope(git_root, staged=True)
    finding = Diagnostic("X", "old", Severity.ERROR, "shellcheck", Location("new.sh", position=Position(0, 0, 0)))

    assert baseline.touches_changed_lines(finding, scope)


def test_changed_line_timeout_keeps_findings_active(git_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def expire(
        arguments: Sequence[str],
        *,
        cwd: Path,
        environment: Mapping[str, str],
        stdin: bytes | None,
        limit: timedelta,
        wall_limit: timedelta,
    ) -> subprocess.CompletedProcess[bytes]:
        assert cwd == git_root
        assert {name for name in environment if name.startswith("GIT_")} == {"GIT_OPTIONAL_LOCKS"}
        assert environment["GIT_OPTIONAL_LOCKS"] == "0"
        assert stdin is None
        assert limit < wall_limit
        raise subprocess.TimeoutExpired(arguments, limit.total_seconds())

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- force a process timeout that fixture data cannot produce reliably.
        baseline, "run_bounded_query", expire
    )

    scope = baseline.changed_line_scope(git_root, staged=True, paths=("app.py",))
    finding = Diagnostic("X", "new", Severity.ERROR, "ruff", Location("app.py"))

    assert scope == baseline.UnavailableChangedLines("git diff timed out after 30.0 seconds")
    assert baseline.touches_changed_lines(finding, scope)


@pytest.fixture
def edited_beside_an_accepted_finding(git_root: Path) -> Path:
    accepted, planted = _planted_beside_an_accepted_finding(git_root, digest=baseline.bundled_catalog_digest())
    Path(planted).unlink()
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    source = Path(accepted)
    source.write_text(source.read_text(encoding="utf-8") + "ready = True\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    return git_root


@pytest.fixture
def failing_git_diff(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    real = shutil.which("git")
    assert real is not None
    tools = tmp_path_factory.mktemp("tools")
    fake = tools / "git"
    fake.write_text(
        f"""#!/bin/sh
case " $* " in *" diff "*"--diff-filter=ACMR"*) echo "fatal: unable to read tree" >&2; exit 128 ;; esac
exec {shlex.quote(real)} "$@"
""",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tools), prepend=os.pathsep)


@pytest.mark.usefixtures("failing_git_diff")
@pytest.mark.parametrize("external", [False, True])
def test_a_failed_line_comparison_says_that_the_errors_may_be_accepted(
    edited_beside_an_accepted_finding: Path, *, external: bool
) -> None:
    root = edited_beside_an_accepted_finding
    planted = root / "planted.py"
    planted.write_text("logger.info('answer', token=token)\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=root, check=True)

    report = api.Standards(root).analyze(
        ["accepted.py", "planted.py"], staged=True, external=external, rules=["python:no-secret-in-log"]
    )

    assert report.exit_code == 2
    assert {item.location.path for item in report.diagnostics} == {"accepted.py", "planted.py"}
    [issue] = report.issues
    assert issue.kind == "baseline-comparison-failure"
    assert "git diff failed with exit 128: fatal: unable to read tree" in issue.message
    assert "findings above may already be accepted" in unfinished_steps_text(report)
    assert not has_findings_to_fix(report)


@pytest.mark.parametrize("planted", [False, True])
def test_a_finished_line_comparison_reports_only_the_new_finding(
    edited_beside_an_accepted_finding: Path, *, planted: bool
) -> None:
    root = edited_beside_an_accepted_finding
    if planted:
        (root / "planted.py").write_text("logger.info('answer', token=token)\n", encoding="utf-8")
        subprocess.run(("git", "add", "."), cwd=root, check=True)

    report = api.Standards(root).analyze(
        ["accepted.py", "planted.py"][: 1 + planted], staged=True, rules=["python:no-secret-in-log"]
    )

    assert report.issues == ()
    assert report.exit_code == int(planted)
    assert [item.location.path for item in report.diagnostics] == ["planted.py"] * planted


@pytest.mark.parametrize(
    ("paths", "staged", "region", "kinds"),
    [
        (None, False, None, ["line-comparison-failure"]),
        (["a.sh"], False, None, []),
        (None, True, None, []),
        (["a.sh"], True, Region(Position(0, 0, 0), Position(0, 1, 1)), ["line-comparison-failure"]),
    ],
    ids=("whole-repository", "named-file", "staged-file", "staged-lines"),
)
def test_a_failed_line_comparison_without_a_baseline_names_shell_formatting(
    tmp_path: Path, paths: list[str] | None, *, staged: bool, region: Region | None, kinds: list[str]
) -> None:
    finding = Diagnostic(
        "format", "unformatted", Severity.ERROR, "shfmt", Location("a.sh", region=region), rule_id="format"
    )
    report = report_from_tools(tmp_path, (ToolReport("shfmt", Completion.COMPLETE, diagnostics=(finding,)),))
    scope = baseline.UnavailableChangedLines("git diff failed")

    checked = api._with_failed_comparison(report, baseline.Budget({}, None), scope, paths=paths, staged=staged)  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- shfmt is not installed everywhere.

    assert [issue.kind for issue in checked.issues] == kinds
    assert all("shell formatting of unchanged lines" in issue.message for issue in checked.issues)
    assert "already be accepted" not in unfinished_steps_text(checked)


def test_a_baseline_is_not_written_when_the_line_comparison_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    finding = Diagnostic("format", "unformatted", Severity.ERROR, "shfmt", Location("a.sh"), rule_id="format")
    report = report_from_tools(tmp_path, (ToolReport("shfmt", Completion.COMPLETE, diagnostics=(finding,)),))
    failed = api._with_failed_comparison(  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- shfmt is not installed everywhere.
        report, baseline.Budget({}, None), baseline.UnavailableChangedLines("git diff failed"), paths=None, staged=False
    )

    def analyze_unfinished(
        _self: api.Standards, _paths: Sequence[str] | None = None, **_options: Unpack[StandardsAnalyzeOptions]
    ) -> AnalysisReport:
        return failed

    monkeypatch.setattr(api.Standards, "analyze", analyze_unfinished)  # sarj-noqa: SARJ445 -- supply shfmt's report.
    output = tmp_path / "new-baseline.json"

    assert cli_main(["--root", str(tmp_path), "baseline", "init", "--output", str(output)]) == 2
    assert not output.exists()
    assert "line-comparison-failure: could not read which lines changed" in capsys.readouterr().err


@pytest.mark.usefixtures("failing_git_diff")
def test_a_failed_line_comparison_does_not_stop_a_check_with_only_warnings(git_root: Path) -> None:
    source = git_root / "app.py"
    source.write_text("logger.info('request', token=token)\n", encoding="utf-8")
    finding = Diagnostic("X", "old", Severity.WARNING, "ruff", Location("app.py"), fingerprint="a" * 64)
    report = report_from_tools(git_root, (ToolReport("ruff", Completion.COMPLETE, diagnostics=(finding,)),))
    budget = baseline.Budget({"a" * 64: 1}, None)
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    scope = baseline.changed_line_scope(git_root, staged=True, paths=("app.py",))

    checked = api._with_failed_comparison(report, budget, scope, paths=None, staged=True)  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- no bundled rule of a fixed level isolates a warning.

    assert isinstance(scope, baseline.UnavailableChangedLines)
    assert checked == report


def test_nonstaged_changed_scope_ignores_a_foreign_hook_repository(
    git_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = git_root / "app.py"
    source.write_text("old\nkeep\n", encoding="utf-8")
    subprocess.run(("git", "add", "app.py"), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    base = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=git_root, text=True).removesuffix("\n")
    source.write_text("old\nchanged\n", encoding="utf-8")
    subprocess.run(("git", "add", "app.py"), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "head"), cwd=git_root, check=True)
    foreign = git_root.parent / f"{git_root.name}-foreign"
    foreign.mkdir()
    subprocess.run(("git", "init", "--template=", "-q"), cwd=foreign, check=True)
    subprocess.run(("git", "config", "core.hooksPath", str(foreign / ".git/hooks")), cwd=foreign, check=True)
    subprocess.run(("git", "config", "user.name", "Fixture"), cwd=foreign, check=True)
    subprocess.run(("git", "config", "user.email", "fixture@example.invalid"), cwd=foreign, check=True)
    (foreign / "foreign.py").write_text("unrelated\n", encoding="utf-8")
    subprocess.run(("git", "add", "--all"), cwd=foreign, check=True)
    subprocess.run(("git", "commit", "-qm", "foreign"), cwd=foreign, check=True)
    before = (git_root / ".git/index").read_bytes(), (foreign / ".git/index").read_bytes()
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base)
    monkeypatch.setenv("GIT_DIR", str(foreign / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(foreign))
    monkeypatch.setenv("GIT_INDEX_FILE", str(foreign / ".git/index"))

    scope = baseline.changed_line_scope(git_root, staged=False, paths=(source.name,))

    assert isinstance(scope, baseline.KnownChangedLines)
    assert scope.paths == frozenset({"app.py"})
    assert scope.lines == {"app.py": frozenset({2})}
    assert ((git_root / ".git/index").read_bytes(), (foreign / ".git/index").read_bytes()) == before


@pytest.mark.parametrize("staged", [True, False], ids=("staged", "committed"))
@pytest.mark.parametrize(
    "filename",
    [
        "plain.py",
        "space name.py",
        "caf\u00e9.py",
        "emoji-\U0001f30d.py",
        pytest.param("trailing.py ", marks=pytest.mark.skipif(os.name == "nt", reason="Windows filename grammar")),
        pytest.param('quoted"name.py', marks=pytest.mark.skipif(os.name == "nt", reason="Windows filename grammar")),
        pytest.param("tab\tname.py", marks=pytest.mark.skipif(os.name == "nt", reason="Windows filename grammar")),
        pytest.param("line\nname.py", marks=pytest.mark.skipif(os.name == "nt", reason="Windows filename grammar")),
    ],
)
def test_changed_line_paths_preserve_baselines_with_custom_git_configuration(
    git_root: Path, monkeypatch: pytest.MonkeyPatch, filename: str, *, staged: bool
) -> None:
    source = git_root / filename
    source.write_text("old\nkeep\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    base = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=git_root, text=True).strip()
    subprocess.run(("git", "config", "core.quotePath", "false"), cwd=git_root, check=True)
    subprocess.run(("git", "config", "diff.noprefix", "true"), cwd=git_root, check=True)
    source.write_text("old\nchanged\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    if not staged:
        subprocess.run(("git", "commit", "-qm", "head"), cwd=git_root, check=True)
        monkeypatch.setenv("SARJ_STANDARDS_BASE", base)

    scope = baseline.changed_line_scope(git_root, staged=staged)
    old = Diagnostic("X", "old", Severity.ERROR, "ruff", Location(filename, position=Position(0, 0, 0)))
    changed = replace(old, location=Location(filename, position=Position(1, 0, 4)))

    assert isinstance(scope, baseline.KnownChangedLines)
    assert scope.lines == {filename: frozenset({2})}
    assert not baseline.touches_changed_lines(old, scope)
    assert baseline.touches_changed_lines(changed, scope)


def test_non_utf8_git_paths_preserve_byte_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    filename = "raw-\udcff.py"

    def git_diff(
        arguments: Sequence[str],
        *,
        cwd: Path,
        environment: Mapping[str, str],
        stdin: bytes | None,
        limit: timedelta,
        wall_limit: timedelta,
    ) -> subprocess.CompletedProcess[bytes]:
        assert cwd == tmp_path
        assert {name for name in environment if name.startswith("GIT_")} == {"GIT_OPTIONAL_LOCKS"}
        assert environment["GIT_OPTIONAL_LOCKS"] == "0"
        assert stdin is None
        assert limit < wall_limit
        output = (
            b":100644 100644 " + b"a" * 40 + b" " + b"b" * 40 + b" M\0raw-\xff.py\0"
            if "--raw" in arguments
            else b'diff --git "a/raw-\\377.py" "b/raw-\\377.py"\n'
            b'--- "a/raw-\\377.py"\n+++ "b/raw-\\377.py"\n@@ -2 +2 @@\n-old\n+changed\n'
        )
        return subprocess.CompletedProcess(arguments, 0, stdout=output, stderr=b"")

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- supply Git byte-protocol output unsupported by this filesystem.
        baseline, "run_bounded_query", git_diff
    )

    scope = baseline.changed_line_scope(tmp_path, staged=True)

    assert isinstance(scope, baseline.KnownChangedLines)
    assert scope.paths == frozenset({filename})
    assert scope.lines == {filename: frozenset({2})}


@pytest.mark.parametrize("staged", [True, False], ids=("staged", "committed"))
def test_changed_lines_are_relative_to_the_analysis_root(
    git_root: Path, monkeypatch: pytest.MonkeyPatch, *, staged: bool
) -> None:
    project = git_root / "project"
    project.mkdir()
    source = project / "app.py"
    source.write_text("old\nkeep\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    base = subprocess.check_output(("git", "rev-parse", "HEAD"), cwd=git_root, text=True).strip()
    source.write_text("old\nchanged\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    if not staged:
        subprocess.run(("git", "commit", "-qm", "head"), cwd=git_root, check=True)
        monkeypatch.setenv("SARJ_STANDARDS_BASE", base)

    scope = baseline.changed_line_scope(project, staged=staged)
    old = Diagnostic("X", "old", Severity.ERROR, "ruff", Location("app.py", position=Position(0, 0, 0)))
    changed = replace(old, location=Location("app.py", position=Position(1, 0, 4)))

    assert isinstance(scope, baseline.KnownChangedLines)
    assert scope.paths == frozenset({"app.py"})
    assert not baseline.touches_changed_lines(old, scope)
    assert baseline.touches_changed_lines(changed, scope)


@pytest.mark.parametrize(
    "source_line",
    [
        "++ b/decoy;\n",
        "value;\r+++ b/decoy;\n",
        "value;\u2028diff --git a/decoy b/decoy\u2028+++ b/decoy;\n",
    ],
    ids=("added-header", "carriage-return", "unicode-line-separator"),
)
def test_patch_like_source_cannot_hide_a_later_changed_hunk(git_root: Path, source_line: str) -> None:
    source = git_root / "app.ts"
    lines = [f"value{index};\n" for index in range(12)]
    source.write_text("".join(lines), encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    lines[1] = source_line
    lines[10] = "changed;\n"
    source.write_text("".join(lines), encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)

    scope = baseline.changed_line_scope(git_root, staged=True)
    changed = Diagnostic("X", "new", Severity.ERROR, "eslint", Location("app.ts", position=Position(10, 0, 100)))

    assert baseline.touches_changed_lines(changed, scope)


def test_changed_line_analysis_does_not_execute_text_converters(git_root: Path) -> None:
    source = git_root / "app.py"
    source.write_text("old\nkeep\n", encoding="utf-8")
    (git_root / ".gitattributes").write_text("app.py diff=fixture\n", encoding="utf-8")
    subprocess.run(("git", "add", "."), cwd=git_root, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=git_root, check=True)
    converter = git_root / "converter.py"
    converter.write_text(
        'from pathlib import Path\nPath(__file__).with_suffix(".ran").touch()\nprint("converted")\n',
        encoding="utf-8",
    )
    subprocess.run(
        ("git", "config", "diff.fixture.textconv", shlex.join((sys.executable, str(converter)))),
        cwd=git_root,
        check=True,
    )
    source.write_text("old\nchanged\n", encoding="utf-8")
    subprocess.run(("git", "add", "app.py"), cwd=git_root, check=True)

    scope = baseline.changed_line_scope(git_root, staged=True)

    assert not converter.with_suffix(".ran").exists()
    assert isinstance(scope, baseline.KnownChangedLines)
    assert scope.lines["app.py"] == frozenset({2})


@pytest.mark.parametrize(
    ("before", "after", "cuts"),
    [
        ("first\nsecond\nremove\nfourth\nfifth\n", "first\nsecond\nfourth\nfifth\n", {2}),
        ("remove\nsecond\nthird\nfourth\n", "second\nthird\nfourth\n", {0}),
        ("first\nsecond\nthird\nremove\n", "first\nsecond\nthird\n", {3}),
        (
            "first\nremove-one\nsecond\nthird\nfourth\nremove-two\nfifth\n",
            "first\nsecond\nthird\nfourth\nfifth\n",
            {1, 4},
        ),
    ],
    ids=("middle", "start", "end", "multiple"),
)
def test_deletion_hunks_preserve_baselines_away_from_surviving_boundaries(
    before: str, after: str, cuts: set[int], tmp_path: Path
) -> None:
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True)
    subprocess.run(("git", "config", "user.name", "Standards Test"), cwd=tmp_path, check=True)
    subprocess.run(("git", "config", "user.email", "standards@example.com"), cwd=tmp_path, check=True)
    source = tmp_path / "app.py"
    source.write_text(before, encoding="utf-8")
    subprocess.run(("git", "add", "app.py"), cwd=tmp_path, check=True)
    subprocess.run(("git", "commit", "-qm", "base"), cwd=tmp_path, check=True)
    source.write_text(after, encoding="utf-8")
    subprocess.run(("git", "add", "app.py"), cwd=tmp_path, check=True)

    scope = baseline.changed_line_scope(tmp_path, staged=True)
    findings = tuple(
        Diagnostic(
            "X",
            "existing",
            Severity.ERROR,
            "ruff",
            Location("app.py", position=Position(index, 0, index)),
            fingerprint=f"{index:064x}",
        )
        for index in range(len(after.splitlines()))
    )
    report = report_from_tools(tmp_path, (ToolReport("ruff", Completion.COMPLETE, findings),))
    visible = api._without_baselined_diagnostics(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _without_baselined_diagnostics contract directly with controlled fixture data.
        report,
        {finding.fingerprint: 1 for finding in findings if finding.fingerprint is not None},
        changed_scope=scope,
    )

    assert isinstance(scope, baseline.KnownChangedLines)
    assert scope.lines == {"app.py": frozenset()}
    assert scope.cuts == {"app.py": frozenset(cuts)}
    assert visible.diagnostics == ()


def test_deletion_boundaries_affect_spanning_regions_and_file_level_findings() -> None:
    scope = baseline.KnownChangedLines(frozenset({"app.py"}), {"app.py": frozenset()}, cuts={"app.py": frozenset({3})})
    distant = Diagnostic(
        "X", "old", Severity.ERROR, "ruff", Location("app.py", region=Region(Position(0, 0, 0), Position(1, 0, 1)))
    )
    neighbour = replace(distant, location=Location("app.py", region=Region(Position(3, 0, 3), Position(4, 0, 4))))
    spanning = replace(distant, location=Location("app.py", region=Region(Position(0, 0, 0), Position(4, 0, 4))))
    whole_file = replace(distant, location=Location("app.py"))

    assert not baseline.touches_changed_lines(distant, scope)
    assert not baseline.touches_changed_lines(neighbour, scope)
    assert baseline.touches_changed_lines(spanning, scope)
    assert baseline.touches_changed_lines(whole_file, scope)


@pytest.mark.parametrize(
    ("start", "end", "changed", "touches"),
    [
        (Position(0, 0, 0), Position(1, 0, 3), 2, False),
        (Position(0, 0, 0), Position(1, 1, 4), 2, True),
        (Position(0, 0, 0), Position(1, 0, 3), 1, True),
        (Position(1, 0, 3), Position(1, 0, 3), 2, True),
        (Position(1, 0, 3), Position(1, 2, 5), 1, False),
    ],
)
def test_changed_lines_use_exclusive_range_ends(start: Position, end: Position, changed: int, touches: bool) -> None:
    finding = Diagnostic("X", "existing", Severity.ERROR, "ruff", Location("app.py", region=Region(start, end)))
    scope = baseline.KnownChangedLines(frozenset({"app.py"}), {"app.py": frozenset({changed})})

    assert baseline.touches_changed_lines(finding, scope) is touches


@pytest.mark.parametrize(
    "scope",
    [
        baseline.UnavailableChangedLines("git diff failed"),
        baseline.KnownChangedLines(frozenset({"app.py"}), {}),
        baseline.KnownChangedLines(frozenset({"app.py"}), {"app.py": frozenset()}),
    ],
    ids=("failed-diff", "missing-hunks", "empty-hunks"),
)
def test_missing_or_failed_diff_information_stays_conservative(scope: baseline.ChangedLineScope) -> None:
    finding = Diagnostic("X", "existing", Severity.ERROR, "ruff", Location("app.py", position=Position(100, 0, 100)))

    assert baseline.touches_changed_lines(finding, scope)


def test_react_doctor_findings_are_baselineable_by_fingerprint() -> None:
    finding = Diagnostic(
        "react-doctor/no-array-index-as-key",
        "Do not use an array index as a key.",
        Severity.WARNING,
        "react-doctor",
        Location("app.tsx"),
        rule_id="react-doctor/no-array-index-as-key",
        fingerprint="a" * 64,
    )

    rendered: dict[str, object] = json.loads(  # pyright: ignore[reportAny] -- untyped stdlib boundary
        baseline.render((finding,))
    )
    assert rendered["diagnostics"] == [
        {
            "count": 1,
            "fingerprint": "a" * 64,
            "path": "app.tsx",
            "ruleId": "react-doctor/no-array-index-as-key",
            "source": "react-doctor",
        }
    ]


def test_existing_baseline_fingerprint_hides_only_matching_react_doctor_debt(tmp_path: Path) -> None:
    finding = Diagnostic(
        "react-doctor/no-array-index-as-key",
        "Do not use an array index as a key.",
        Severity.WARNING,
        "react-doctor",
        Location("app.tsx"),
        rule_id="react-doctor/no-array-index-as-key",
        fingerprint="a" * 64,
    )
    new_finding = replace(finding, fingerprint="b" * 64)
    report = report_from_tools(
        tmp_path,
        (ToolReport("react-doctor", Completion.COMPLETE, (finding, new_finding)),),
    )

    visible = api._without_baselined_diagnostics(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _without_baselined_diagnostics contract directly with controlled fixture data.
        report, {"a" * 64: 1}
    )

    assert visible.diagnostics == (new_finding,)
    assert visible.tools[0].baselined_count == 1


def _configure_authored_engine_baseline_fixture(root: Path, path: str | None = None) -> None:
    # These fixtures exercise authored-engine debt, without initialized native providers.
    adopted = replace(_manifest(path), disabled_capabilities=("terraform", "tflint", "jscpd"))
    (root / MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")


@pytest.fixture
def checkov_process(monkeypatch: pytest.MonkeyPatch) -> None:
    original = external._run_process  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _run_process contract directly with controlled fixture data.
    payload = json.dumps(
        {"passed": 0, "failed": 0, "skipped": 0, "parsing_errors": 0, "resource_count": 0, "checkov_version": "3.4.16"}
    )

    def run(request: external.ProcessRequest) -> external.ProcessOutput:
        argv = request.argv
        if "checkov==3.4.16" in argv:
            assert "--offline" in argv
            assert "--skip-download" in argv
            return external.ProcessOutput(0, payload, "")
        return original(request)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- replaces only Checkov's process response; CLI, parser, and baseline behavior run normally without a provisioned scanner cache.
        external, "_run_process", run
    )


@pytest.mark.usefixtures("checkov_process")
def test_baseline_init_records_todays_findings_for_every_authored_engine(tmp_path: Path) -> None:
    _configure_authored_engine_baseline_fixture(tmp_path)
    (tmp_path / "service.py").write_text("logger.info('request', token=token)\n", encoding="utf-8")
    (tmp_path / "main.tf").write_text(
        'resource "google_storage_bucket" "a" {\n  count = var.environment == "prod" ? 1 : 0\n}\n',
        encoding="utf-8",
    )

    assert cli_main(["--root", str(tmp_path), "baseline", "init"]) == 0

    raw = api.Standards(tmp_path).analyze(external=True, mode=api.AnalysisMode.CORPUS)
    recorded = baseline.load(tmp_path / "diagnostic-baseline.json")

    # One command has to cover every engine, or a consumer needs one baseline per tool.
    assert {"SARJ012", "SARJ204"} <= {item.code for item in raw.diagnostics}
    assert sum(recorded.values()) == len(raw.diagnostics)


@pytest.mark.usefixtures("checkov_process")
@pytest.mark.parametrize("scoped", [False, True], ids=["full", "scoped"])
def test_baselined_findings_stop_failing_but_a_new_one_still_does(tmp_path: Path, *, scoped: bool) -> None:
    _configure_authored_engine_baseline_fixture(tmp_path)
    source = tmp_path / "main.tf"
    source.write_text(
        'resource "google_storage_bucket" "a" {\n  count = var.environment == "prod" ? 1 : 0\n}\n',
        encoding="utf-8",
    )
    assert cli_main(["--root", str(tmp_path), "baseline", "init"]) == 0
    _configure_authored_engine_baseline_fixture(tmp_path, "diagnostic-baseline.json")
    baseline_path = tmp_path / "diagnostic-baseline.json"
    budget_path = tmp_path / "accepted-budget.json"
    budget_path.write_bytes(baseline_path.read_bytes())
    budget = baseline.load(budget_path)

    settled = api.Standards(tmp_path).analyze()
    assert [item.code for item in settled.diagnostics] == []

    source.write_text(
        source.read_text(encoding="utf-8")
        + '\nresource "google_storage_bucket" "b" {\n  count = var.environment == "dev" ? 1 : 0\n}\n',
        encoding="utf-8",
    )

    grown = api.Standards(tmp_path).analyze()
    assert "SARJ204" in [item.code for item in grown.diagnostics]

    selectors = ["--rule", "iac:conditional-resource-presence"] if scoped else []
    assert cli_main(["--root", str(tmp_path), "baseline", "update", "--budget", str(budget_path), *selectors]) == 0
    refreshed = baseline.load(baseline_path)
    assert refreshed
    assert all(count <= budget.get(fingerprint, 0) for fingerprint, count in refreshed.items())
    assert "SARJ204" in [item.code for item in api.Standards(tmp_path).analyze().diagnostics]
    assert baseline.load(budget_path) == budget


@pytest.mark.usefixtures("checkov_process")
def test_baseline_init_refuses_to_overwrite_and_update_replaces(tmp_path: Path) -> None:
    _configure_authored_engine_baseline_fixture(tmp_path)
    (tmp_path / "main.tf").write_text(
        'resource "google_storage_bucket" "a" {\n  count = var.environment == "prod" ? 1 : 0\n}\n',
        encoding="utf-8",
    )
    assert cli_main(["--root", str(tmp_path), "baseline", "init"]) == 0

    assert cli_main(["--root", str(tmp_path), "baseline", "init"]) == 2
    assert cli_main(["--root", str(tmp_path), "baseline", "update"]) == 0
    baseline_path = tmp_path / "diagnostic-baseline.json"
    original = baseline_path.read_bytes()
    assert cli_main(["--root", str(tmp_path), "baseline", "update", "--budget", str(tmp_path / "missing.json")]) == 2
    assert baseline_path.read_bytes() == original


def test_failed_baseline_write_keeps_the_previous_baseline(tmp_path: Path) -> None:
    output = tmp_path / "diagnostic-baseline.json"
    output.write_text("previous\n", encoding="utf-8")
    unencodable = "\udc80"

    status = cli._write_diagnostic_baseline(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- the write must fail without failing the analysis before it.
        tmp_path, output, unencodable, 1
    )

    assert status == 2
    assert output.read_text(encoding="utf-8") == "previous\n"
    assert [path.name for path in tmp_path.iterdir()] == ["diagnostic-baseline.json"]


@pytest.mark.parametrize(
    ("selector", "expected"),
    [
        ("eslint:@sarj/prefer-ecmascript-private-members", "oxlint:prefer-ecmascript-private-members"),
        ("eslint:prefer-ecmascript-private-members", "oxlint:prefer-ecmascript-private-members"),
        ("oxlint:@sarj/prefer-ecmascript-private-members", "oxlint:prefer-ecmascript-private-members"),
        ("oxlint:prefer-ecmascript-private-members", "oxlint:prefer-ecmascript-private-members"),
        ("sarj-iac-lint:no-restated-comment", "iac:no-restated-comment"),
        ("iac:no-restated-comment", "iac:no-restated-comment"),
        ("sarj-python-lint:no-unnecessary-docstring", "python:no-unnecessary-docstring"),
        ("python:no-unnecessary-docstring", "python:no-unnecessary-docstring"),
        ("sarj-sql-lint:no-create-trigger", "sql:no-create-trigger"),
        ("sql:no-create-trigger", "sql:no-create-trigger"),
        ("sarj-text-lint:hidden-markdown-heading", "text:hidden-markdown-heading"),
        ("text:hidden-markdown-heading", "text:hidden-markdown-heading"),
    ],
)
def test_scoped_baseline_update_normalizes_native_sarj_rule_source(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    selector: str,
    expected: str,
) -> None:
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(
        baseline.render(
            (),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    captured: list[tuple[object, object, object]] = []

    def analyze(
        _self: api.Standards,
        paths: Sequence[str] | None = None,  # ruff: ignore[unused-function-parameter] -- Standards.analyze fixes this keyword.
        **kwargs: Unpack[StandardsAnalyzeOptions],
    ) -> AnalysisReport:
        captured.append(
            (
                kwargs.get("rules"),
                kwargs.get("include_react_doctor"),
                kwargs.get("pass_on_unpruned_suppressions"),
            )
        )
        return report_from_tools(tmp_path, ())

    monkeypatch.setattr(api.Standards, "analyze", analyze)  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing

    assert (
        cli_main(
            [
                "--root",
                str(tmp_path),
                "baseline",
                "update",
                "--output",
                str(baseline_path),
                "--rule",
                selector,
            ]
        )
        == 0
    )
    assert captured == [((expected,), False, True)]


def test_scoped_baseline_update_runs_only_shellcheck_for_native_selector(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(
        baseline.render(
            (),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    source = tmp_path / "release.sh"
    source.write_text("echo $name\n", encoding="utf-8")
    finding = Diagnostic(
        "SC2086",
        "quote expansion",
        Severity.WARNING,
        "shellcheck",
        Location("release.sh"),
        rule_id="SC2086",
        fingerprint="e" * 64,
    )
    calls: list[object] = []

    def analyze_shellcheck(files: Sequence[str], **kwargs: Unpack[ExternalAnalyzeOptions]) -> tuple[ToolReport, ...]:
        calls.append((files, kwargs.get("capabilities"), kwargs.get("include_react_doctor")))
        return (ToolReport("shellcheck", Completion.COMPLETE, (finding,)),)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing
        external, "analyze_external", analyze_shellcheck
    )

    status = cli_main(
        [
            "--root",
            str(tmp_path),
            "baseline",
            "update",
            "--output",
            str(baseline_path),
            "--rule",
            "shellcheck:SC2086",
            str(source),
        ]
    )

    assert status == 0
    assert calls == [([str(source)], frozenset({"shellcheck"}), False)]
    rendered: object = json.loads(baseline_path.read_text(encoding="utf-8"))  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    diagnostics = as_table(rendered).get("diagnostics")
    assert isinstance(diagnostics, list)
    assert diagnostics == [
        {
            "fingerprint": "e" * 64,
            "source": "shellcheck",
            "ruleId": "SC2086",
            "path": "release.sh",
            "count": 1,
        }
    ]


def test_scoped_baseline_update_keeps_retired_iac_alias_invalid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(
        baseline.render(
            (),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    (tmp_path / "main.tf").write_text("terraform {}\n", encoding="utf-8")

    status = cli_main(
        [
            "--root",
            str(tmp_path),
            "baseline",
            "update",
            "--output",
            str(baseline_path),
            "--rule",
            "iac:no-terraform-test-file",
        ]
    )

    assert status == 2
    assert "unknown or invalid rule selector: iac:no-terraform-test-file" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("source", "rule_id", "selector"),
    [
        ("eslint", "@sarj/prefer-ecmascript-private-members", "eslint:prefer-ecmascript-private-members"),
        ("sarj-iac-lint", "no-restated-comment", "iac:no-restated-comment"),
        ("sarj-python-lint", "no-unnecessary-docstring", "python:no-unnecessary-docstring"),
        ("sarj-sql-lint", "no-create-trigger", "sql:no-create-trigger"),
        ("sarj-text-lint", "hidden-markdown-heading", "text:hidden-markdown-heading"),
    ],
)
def test_scoped_baseline_update_replaces_native_debt_for_canonical_selector(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    source: str,
    rule_id: str,
    selector: str,
) -> None:
    baseline_path = tmp_path / "diagnostic-baseline.json"
    old = Diagnostic(
        "OLD",
        "old",
        Severity.ERROR,
        source,
        Location("old.txt"),
        rule_id=rule_id,
        fingerprint="a" * 64,
    )
    baseline_path.write_text(
        baseline.render(
            (old,),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    replacement = Diagnostic(
        "NEW",
        "replacement",
        Severity.ERROR,
        source,
        Location("new.txt"),
        rule_id=rule_id,
        fingerprint="b" * 64,
    )

    def analyze(
        _self: api.Standards,
        paths: Sequence[str] | None = None,  # ruff: ignore[unused-function-parameter] -- Standards.analyze fixes this keyword.
        **_kwargs: Unpack[StandardsAnalyzeOptions],
    ) -> AnalysisReport:
        return report_from_tools(tmp_path, (ToolReport(source, Completion.COMPLETE, (replacement,)),))

    monkeypatch.setattr(api.Standards, "analyze", analyze)  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing

    assert (
        cli_main(
            [
                "--root",
                str(tmp_path),
                "baseline",
                "update",
                "--output",
                str(baseline_path),
                "--rule",
                selector,
            ]
        )
        == 0
    )
    updated = baseline.load(baseline_path)
    assert "a" * 64 not in updated
    assert updated == {"b" * 64: 1}


@pytest.mark.parametrize(
    ("legacy_rule_id", "selector"),
    [
        ("@sarj/prefer-ecmascript-private-members", "oxlint:prefer-ecmascript-private-members"),
        ("@sarj/prefer-ecmascript-private-members", "eslint:@sarj/prefer-ecmascript-private-members"),
        ("@typescript-eslint/no-explicit-any", "oxlint:typescript/no-explicit-any"),
        ("@typescript-eslint/no-explicit-any", "eslint:@typescript-eslint/no-explicit-any"),
    ],
)
def test_scoped_baseline_update_replaces_eslint_era_debt_with_oxlint_findings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    legacy_rule_id: str,
    selector: str,
) -> None:
    (oxlint_rule_id,) = oxlint_ids.bundled().rule_ids(legacy_rule_id)
    baseline_path = tmp_path / "diagnostic-baseline.json"
    old = Diagnostic(
        "OLD", "old", Severity.ERROR, "eslint", Location("old.ts"), rule_id=legacy_rule_id, fingerprint="a" * 64
    )
    baseline_path.write_text(
        baseline.render(
            (old,),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    replacement = Diagnostic(
        "NEW", "replacement", Severity.ERROR, "oxlint", Location("new.ts"), rule_id=oxlint_rule_id, fingerprint="b" * 64
    )

    def analyze(
        _self: api.Standards,
        paths: Sequence[str] | None = None,  # ruff: ignore[unused-function-parameter] -- Standards.analyze fixes this keyword.
        **_kwargs: Unpack[StandardsAnalyzeOptions],
    ) -> AnalysisReport:
        return report_from_tools(tmp_path, (ToolReport("oxlint", Completion.COMPLETE, (replacement,)),))

    def analyze_external(_files: Sequence[str], **_kwargs: Unpack[ExternalAnalyzeOptions]) -> tuple[ToolReport, ...]:
        return (ToolReport("oxlint", Completion.COMPLETE, (replacement,)),)

    monkeypatch.setattr(api.Standards, "analyze", analyze)  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing
        external, "analyze_external", analyze_external
    )

    assert (
        cli_main(["--root", str(tmp_path), "baseline", "update", "--output", str(baseline_path), "--rule", selector])
        == 0
    )
    assert baseline.load(baseline_path) == {"b" * 64: 1}


def test_scoped_baseline_update_replaces_debt_recorded_under_a_catalogued_alias(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    baseline_path = tmp_path / "diagnostic-baseline.json"
    old = Diagnostic(
        "OLD",
        "old",
        Severity.ERROR,
        "sarj-iac-lint",
        Location("old.tf"),
        rule_id="no-terraform-test-file",
        fingerprint="a" * 64,
    )
    baseline_path.write_text(
        baseline.render(
            (old,),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    replacement = Diagnostic(
        "NEW",
        "replacement",
        Severity.ERROR,
        "sarj-iac-lint",
        Location("new.tf"),
        rule_id="no-mocked-terraform-test-oracle",
        fingerprint="b" * 64,
    )

    def analyze(
        _self: api.Standards,
        paths: Sequence[str] | None = None,  # ruff: ignore[unused-function-parameter] -- Standards.analyze fixes this keyword.
        **_kwargs: Unpack[StandardsAnalyzeOptions],
    ) -> AnalysisReport:
        return report_from_tools(tmp_path, (ToolReport("sarj-iac-lint", Completion.COMPLETE, (replacement,)),))

    monkeypatch.setattr(api.Standards, "analyze", analyze)  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing

    assert (
        cli_main(
            [
                "--root",
                str(tmp_path),
                "baseline",
                "update",
                "--output",
                str(baseline_path),
                "--rule",
                "iac:no-mocked-terraform-test-oracle",
            ]
        )
        == 0
    )
    assert baseline.load(baseline_path) == {"b" * 64: 1}


def test_scoped_baseline_update_replaces_plugin_qualified_eslint_alias_debt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    baseline_path = tmp_path / "diagnostic-baseline.json"
    old = Diagnostic(
        "OLD",
        "old",
        Severity.ERROR,
        "eslint",
        Location("old.ts"),
        rule_id="@sarj/zod-naming-convention",
        fingerprint="a" * 64,
    )
    baseline_path.write_text(
        baseline.render(
            (old,),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    replacement = Diagnostic(
        "NEW",
        "replacement",
        Severity.ERROR,
        "eslint",
        Location("new.ts"),
        rule_id="@sarj/require-pascal-case-zod-schema-name",
        fingerprint="b" * 64,
    )

    def analyze(
        _self: api.Standards,
        paths: Sequence[str] | None = None,  # ruff: ignore[unused-function-parameter] -- Standards.analyze fixes this keyword.
        **_kwargs: Unpack[StandardsAnalyzeOptions],
    ) -> AnalysisReport:
        return report_from_tools(
            tmp_path,
            (ToolReport("eslint", Completion.COMPLETE, (replacement,)),),
        )

    monkeypatch.setattr(api.Standards, "analyze", analyze)  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing

    assert (
        cli_main(
            [
                "--root",
                str(tmp_path),
                "baseline",
                "update",
                "--output",
                str(baseline_path),
                "--rule",
                "eslint:require-pascal-case-zod-schema-name",
            ]
        )
        == 0
    )
    assert baseline.load(baseline_path) == {"b" * 64: 1}


@pytest.mark.parametrize(
    ("selector", "source", "rule_id"),
    [
        ("react-doctor:react-doctor/no-array-index-as-key", "react-doctor", "react-doctor/no-array-index-as-key"),
        ("react-doctor:no-array-index-as-key", "react-doctor", "react-doctor/no-array-index-as-key"),
        ("eslint:react-doctor/no-array-index-as-key", "react-doctor", "react-doctor/no-array-index-as-key"),
        ("eslint:react-doctor/no-array-index-as-key", "react-doctor", "no-array-index-as-key"),
        (
            "react-doctor:react-hooks-js/no-useless-custom-hooks",
            "react-doctor",
            "react-hooks-js/no-useless-custom-hooks",
        ),
        ("eslint:react-hooks-js/no-useless-custom-hooks", "react-doctor", "react-hooks-js/no-useless-custom-hooks"),
        ("eslint:react-hooks-js/no-useless-custom-hooks", "react-hooks-js", "no-useless-custom-hooks"),
        ("react-hooks-js:no-useless-custom-hooks", "react-doctor", "react-hooks-js/no-useless-custom-hooks"),
        ("react-hooks-js:no-useless-custom-hooks", "react-hooks-js", "no-useless-custom-hooks"),
    ],
)
def test_scoped_baseline_update_captures_react_doctor_and_preserves_unrelated_debt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    selector: str,
    source: str,
    rule_id: str,
) -> None:
    baseline_path = tmp_path / "diagnostic-baseline.json"
    old = Diagnostic(
        rule_id,
        "old selected debt",
        Severity.ERROR,
        source,
        Location("old.tsx"),
        rule_id=rule_id,
        fingerprint="a" * 64,
    )
    unrelated = Diagnostic(
        "react-doctor/button-has-type",
        "unrelated debt",
        Severity.ERROR,
        source,
        Location("button.tsx"),
        rule_id="react-doctor/button-has-type",
        fingerprint="c" * 64,
    )
    baseline_path.write_text(
        baseline.render(
            (old, unrelated),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    replacement = replace(old, message="replacement debt", location=Location("new.tsx"), fingerprint="b" * 64)
    calls: list[tuple[object, object, object, object]] = []

    def analyze_react_doctor(files: Sequence[str], **kwargs: Unpack[ExternalAnalyzeOptions]) -> tuple[ToolReport, ...]:
        calls.append(
            (
                files,
                kwargs.get("capabilities"),
                (kwargs.get("include_react_doctor"), kwargs.get("force_react_doctor")),
                kwargs.get("react_doctor_full_scan"),
            )
        )
        return (ToolReport("react-doctor", Completion.COMPLETE, (replacement, unrelated)),)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing
        external, "analyze_external", analyze_react_doctor
    )

    assert (
        cli_main(
            [
                "--root",
                str(tmp_path),
                "baseline",
                "update",
                "--output",
                str(baseline_path),
                "--rule",
                selector,
            ]
        )
        == 0
    )
    assert calls == [
        ([str(tmp_path)], frozenset({"react-doctor"}), (True, True), True),
    ]
    assert baseline.load(baseline_path) == {"b" * 64: 1, "c" * 64: 1}


def test_scoped_react_doctor_wildcard_replaces_every_react_doctor_rule(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    baseline_path = tmp_path / "diagnostic-baseline.json"
    old_react = Diagnostic(
        "react-doctor/old",
        "old React debt",
        Severity.ERROR,
        "react-doctor",
        Location("old.tsx"),
        rule_id="react-doctor/old",
        fingerprint="a" * 64,
    )
    unrelated = Diagnostic(
        "F401",
        "unrelated Python debt",
        Severity.ERROR,
        "ruff",
        Location("old.py"),
        rule_id="F401",
        fingerprint="c" * 64,
    )
    baseline_path.write_text(
        baseline.render(
            (old_react, unrelated),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    replacement = replace(
        old_react,
        code="react-doctor/new",
        rule_id="react-doctor/new",
        message="current React debt",
        fingerprint="b" * 64,
    )

    def analyze_react_doctor(files: Sequence[str], **kwargs: Unpack[ExternalAnalyzeOptions]) -> tuple[ToolReport, ...]:
        assert files == [str(tmp_path)]
        assert kwargs.get("react_doctor_full_scan") is True
        return (ToolReport("react-doctor", Completion.COMPLETE, (replacement,)),)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing
        external, "analyze_external", analyze_react_doctor
    )

    assert (
        cli_main(
            [
                "--root",
                str(tmp_path),
                "baseline",
                "update",
                "--output",
                str(baseline_path),
                "--rule",
                "react-doctor:*",
            ]
        )
        == 0
    )
    assert baseline.load(baseline_path) == {"b" * 64: 1, "c" * 64: 1}


def test_scoped_baseline_update_uses_manifest_verification_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(
        baseline.render(
            (),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    adopted = _manifest(baseline_path.name, verify_paths=("src", "test"))
    (tmp_path / MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    captured: list[object] = []

    def analyze_eslint(files: Sequence[str], **_kwargs: Unpack[ExternalAnalyzeOptions]) -> tuple[ToolReport, ...]:
        captured.append(files)
        return ()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing
        external, "analyze_external", analyze_eslint
    )

    assert (
        cli_main(
            [
                "--root",
                str(tmp_path),
                "baseline",
                "update",
                "--output",
                str(baseline_path),
                "--rule",
                "eslint:unicorn/prefer-at",
            ]
        )
        == 0
    )
    assert captured == [[str(tmp_path / "src"), str(tmp_path / "test")]]


def test_scoped_baseline_update_includes_tracked_terraform_tests_outside_verification_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "iac" / "bootstrap.tftest.hcl"
    source.parent.mkdir()
    source.write_text('mock_provider "aws" {}\n', encoding="utf-8")
    (tmp_path / "src").mkdir()
    subprocess.run(("git", "init", "-q"), cwd=tmp_path, check=True)
    subprocess.run(("git", "add", "iac/bootstrap.tftest.hcl"), cwd=tmp_path, check=True)
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(
        baseline.render(
            (),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    adopted = _manifest(baseline_path.name, verify_paths=("src",))
    (tmp_path / MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    finding = Diagnostic(
        "SARJ206",
        "Terraform mock provider oracle",
        Severity.WARNING,
        "sarj-iac-lint",
        Location("iac/bootstrap.tftest.hcl"),
        rule_id="no-mocked-terraform-test-oracle",
        fingerprint="d" * 64,
    )
    captured: list[object] = []

    def analyze(
        _self: api.Standards, paths: Sequence[str] | None = None, **_kwargs: Unpack[StandardsAnalyzeOptions]
    ) -> AnalysisReport:
        captured.append(paths)
        diagnostics = (finding,) if isinstance(paths, list) and str(source) in paths else ()
        return report_from_tools(tmp_path, (ToolReport("sarj-iac-lint", Completion.COMPLETE, diagnostics),))

    monkeypatch.setattr(api.Standards, "analyze", analyze)  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing

    assert (
        cli_main(
            [
                "--root",
                str(tmp_path),
                "baseline",
                "update",
                "--output",
                str(baseline_path),
                "--rule",
                "sarj-iac-lint:no-mocked-terraform-test-oracle",
            ]
        )
        == 0
    )
    assert captured == [[str(tmp_path / "src"), str(source)]]
    assert baseline.load(baseline_path) == {"d" * 64: 1}


@pytest.mark.parametrize(
    "selector",
    ["eslint:@typescript-eslint/no-explicit-any", "eslint:unicorn/prefer-at", "oxlint:typescript/no-explicit-any"],
)
def test_scoped_baseline_update_runs_only_oxlint_for_upstream_selector(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    selector: str,
) -> None:
    baseline_path = tmp_path / "diagnostic-baseline.json"
    baseline_path.write_text(
        baseline.render(
            (),
            bundle_version=api.__version__,
            consumer_base_sha="0" * 40,
            catalog_digest=baseline.bundled_catalog_digest(),
        ),
        encoding="utf-8",
    )
    adopted = replace(_manifest(baseline_path.name), excluded_paths=("generated/**",))
    (tmp_path / MANIFEST_NAME).write_text(adopted.render(), encoding="utf-8")
    captured: list[tuple[object, object]] = []

    def analyze(
        _self: api.Standards, paths: Sequence[str] | None = None, **kwargs: Unpack[StandardsAnalyzeOptions]
    ) -> AnalysisReport:
        captured.append((paths, kwargs.get("rules")))
        return report_from_tools(tmp_path, ())

    monkeypatch.setattr(api.Standards, "analyze", analyze)  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing

    external_calls: list[object] = []

    def analyze_oxlint(files: Sequence[str], **kwargs: Unpack[ExternalAnalyzeOptions]) -> tuple[ToolReport, ...]:
        policy = kwargs.get("policy")
        assert isinstance(policy, Policy)
        external_calls.append(
            (
                files,
                kwargs.get("capabilities"),
                kwargs.get("include_react_doctor"),
                kwargs.get("pass_on_unpruned_suppressions"),
                policy.allows_path(tmp_path / "generated" / "client.ts"),
            )
        )
        return ()

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercepts baseline analyzer routing
        external, "analyze_external", analyze_oxlint
    )

    assert (
        cli_main(
            [
                "--root",
                str(tmp_path),
                "baseline",
                "update",
                "--output",
                str(baseline_path),
                "--rule",
                selector,
            ]
        )
        == 0
    )
    assert captured == []
    assert external_calls == [([str(tmp_path)], frozenset({"typescript"}), False, True, False)]


def test_baseline_rejects_a_path_outside_the_repository(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text('resource "x" "y" {}\n', encoding="utf-8")

    assert cli_main(["--root", str(tmp_path), "baseline", "init", "/etc/hosts"]) == 2


def _provenance_document(bundle: str, entries: list[dict[str, int | str]], *, schema: int = 2) -> bytes:
    provenance = {"bundleVersion": bundle, "consumerBaseSha": "0" * 40, "catalogDigest": "1" * 64}
    return json.dumps({"schemaVersion": schema, "provenance": provenance, "diagnostics": entries}).encode()


_PROVENANCE_ENTRY: dict[str, int | str] = {
    "count": 1,
    "fingerprint": "a" * 64,
    "path": "a.py",
    "ruleId": "no-print",
    "source": "ruff",
}


@pytest.mark.parametrize(
    ("after", "expected"),
    [
        pytest.param(_provenance_document("9.2.3", [_PROVENANCE_ENTRY]), True, id="provenance-only"),
        pytest.param(
            _provenance_document("9.2.3", [_PROVENANCE_ENTRY, {**_PROVENANCE_ENTRY, "path": "b.py"}]),
            False,
            id="added-entry",
        ),
        pytest.param(_provenance_document("9.2.3", []), False, id="removed-entry"),
        pytest.param(_provenance_document("9.2.3", [{**_PROVENANCE_ENTRY, "count": 2}]), False, id="changed-count"),
        pytest.param(_provenance_document("9.2.3", [{**_PROVENANCE_ENTRY, "count": True}]), False, id="count-type"),
        pytest.param(_provenance_document("9.2.3", [_PROVENANCE_ENTRY], schema=1), False, id="schema"),
        pytest.param(b"not json", False, id="malformed"),
    ],
)
def test_only_a_provenance_change_with_identical_entries_is_provenance_only(after: bytes, *, expected: bool) -> None:
    before = _provenance_document("9.2.2", [_PROVENANCE_ENTRY])

    assert baseline.provenance_only_change(before, after) is expected


@pytest.mark.parametrize("relative", ["src/history.ts", "../escape.ts", "/absolute.ts"])
def test_historical_paths_share_baseline_path_validation(tmp_path: Path, relative: str) -> None:
    path = tmp_path / "baseline.json"
    finding = Diagnostic("X", "existing", Severity.ERROR, "oxlint", Location("src/history.ts"), fingerprint="a" * 64)
    path.write_text(_policy_baseline((finding,)).replace("src/history.ts", relative))

    if relative == "src/history.ts":
        assert baseline.historical_paths(path) == frozenset({relative})
        with pytest.raises(ValueError, match="policy digest"):
            baseline.load(path, expected_catalog_digest="b" * 64)
    else:
        with pytest.raises(ValueError, match="repository-relative"):
            baseline.historical_paths(path)


@pytest.mark.parametrize(("changed", "reported"), [(1, False), (2, True), (3, True), (4, False), (8, False)])
def test_function_scoped_comment_keeps_its_baseline_fingerprint(tmp_path: Path, changed: int, reported: bool) -> None:
    source = "def load():\n    # cached note\n    value = read()\n    return value\n\n\ndef other():\n    return 1\n"
    path = tmp_path / "app.py"
    path.write_text(source, encoding="utf-8")
    native = ExcessiveCommentary().check(path, source)
    metadata = native_metadata(PYTHON_RULES)

    def report(items: Iterable[PythonDiagnostic]) -> AnalysisReport:
        normalized = tuple(
            normalize_native(item, source="sarj-python-lint", root=tmp_path, metadata=metadata, documents={})
            for item in items
        )
        return report_from_tools(tmp_path, (ToolReport("sarj-python-lint", Completion.COMPLETE, normalized),))

    line_scoped = report(replace(item, end_line=None) for item in native)
    widened = report(native)
    recorded = tmp_path / "diagnostic-baseline.json"
    recorded.write_text(baseline.render(line_scoped.diagnostics), encoding="utf-8")
    scope = baseline.KnownChangedLines(frozenset({"app.py"}), {"app.py": frozenset({changed})})

    visible = api._without_baselined_diagnostics(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- apply a recorded line-scoped baseline to the widened report.
        widened, baseline.load(recorded), changed_scope=scope
    )

    assert [item.end_line for item in native] == [3]
    assert [item.fingerprint for item in widened.diagnostics] == [item.fingerprint for item in line_scoped.diagnostics]
    assert widened.diagnostics[0].location.region == Region(Position(1, 4, 16), Position(3, 0, 49))
    assert bool(visible.diagnostics) is reported
