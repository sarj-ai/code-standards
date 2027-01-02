from __future__ import annotations

from dataclasses import dataclass
import hashlib
from importlib.resources import files
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from sarj_standards.cli.main import main
from sarj_standards.libs.release.process import (
    ProcessBinaryResult,
    ProcessFailureError,
    ProcessResult,
    run_binary_process,
    run_input_process,
    run_process,
)
from sarj_standards.libs.repository import immutable_git, rule_changes, rule_dependencies
from sarj_standards.libs.rules import DefaultLevel


if TYPE_CHECKING:
    from pydantic import JsonValue


_INVENTORY = Path("packages/standards/src/sarj_standards/configs/rule-inventory.v1.json")
_CATALOG = Path("packages/standards/src/sarj_standards/schemas/rule-catalog.v1.json")


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ("git", *args),
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _rule(rule_id: str, *, level: str = "warning", summary: str = "Summary") -> dict[str, JsonValue]:
    return {
        "key": f"python:{rule_id}",
        "engine": "python",
        "id": rule_id,
        "code": "SARJ999",
        "summary": summary,
        "rationale": "Rationale",
        "remediation": "Remediation",
        "category": "correctness",
        "languages": ["python"],
        "defaultLevel": level,
        "autofix": "none",
        "status": "active",
        "aliases": [],
        "limitations": [],
        "filePatterns": ["**/*.py"],
        "messageIds": ["problem"],
        "optionsSchema": None,
        "references": [],
        "since": "1.0.0",
        "source": f"packages/python/src/rules/{rule_id}.py",
        "test": f"packages/python/tests/rules/test_{rule_id.replace('-', '_')}.py",
        "examples": [],
    }


def _oxlint_rule(source_suffix: str, test_suffix: str) -> dict[str, JsonValue]:
    entry = _rule("alpha")
    entry.update(
        key="oxlint:alpha",
        engine="oxlint",
        source=f"packages/typescript/src/alpha{source_suffix}",
        test=f"packages/typescript/tests/alpha.test{test_suffix}",
    )
    return entry


def _write_rule_files(repository: Path, entry: dict[str, JsonValue], text: str) -> None:
    for field in ("source", "test"):
        _write(repository / str(entry[field]), text)


def _commit(repository: Path, path: str, message: str) -> str:
    _git(repository, "add", path)
    _git(repository, "commit", "-m", message)
    return _git(repository, "rev-parse", "HEAD")


def _observe(repository: Path, command: tuple[str, ...]) -> str:
    return subprocess.run(command, cwd=repository, check=True, capture_output=True, text=True).stdout.strip()


def _assert_repeatable_selectors(repository: Path, before: str, after: str, expected: list[str]) -> None:
    result = rule_changes.compare(repository, before=before, after=after)
    assert result["changedSelectors"] == expected
    assert rule_changes.compare(repository, before=before, after=after) == result


def _write_revision(root: Path, rules: list[dict[str, JsonValue]], message: str) -> str:
    inventory_rules = [
        {
            "family": "typescript" if rule["engine"] in {"eslint", "oxlint"} else rule["engine"],
            "id": rule["id"],
            "code": rule["code"],
            "source": rule["source"],
            "test": rule["test"],
        }
        for rule in rules
    ]
    inventory = {"schemaVersion": 1, "rules": inventory_rules}
    catalog = {"schemaVersion": 1, "rules": rules}
    for path, payload in ((_INVENTORY, inventory), (_CATALOG, catalog)):
        _write(root / path, json.dumps(payload, sort_keys=True) + "\n")
    for rule in rules:
        for field in ("source", "test"):
            destination = root / str(rule[field])
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists():
                _write(destination, f"# {field} for {rule['id']}\n")
    _git(root, "add", ".")
    _git(root, "commit", "-m", message)
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "Standards test")
    _git(tmp_path, "config", "user.email", "standards@example.invalid")
    return tmp_path


def test_changes_reports_sorted_additions_and_resolved_shas(repository: Path) -> None:
    before = _write_revision(repository, [_rule("existing")], "base")
    after = _write_revision(repository, [_rule("a-new"), _rule("existing"), _rule("z-new")], "candidate")

    result = rule_changes.compare(repository, before=before, after=after)

    assert result["schemaVersion"] == 1
    assert result["beforeSha"] == before
    assert result["afterSha"] == after
    assert [(item["kind"], item["key"]) for item in result["changes"]] == [
        ("added", "python:a-new"),
        ("added", "python:z-new"),
    ]
    added = result["changes"][0]["after"]
    assert added is not None
    assert added["releaseTarget"] == "python"
    assert [item["releaseTarget"] for item in result["changes"]] == ["python", "python"]


def test_added_level_gate_reports_only_rules_outside_required_stage(repository: Path) -> None:
    before = _write_revision(repository, [_rule("existing")], "base")
    after = _write_revision(
        repository,
        [_rule("existing"), _rule("error-first", level="error"), _rule("warning-first")],
        "candidate",
    )

    result = rule_changes.compare(repository, before=before, after=after)

    assert rule_changes.added_rules_at_other_levels(result, required="warning") == ["python:error-first"]


def test_changes_rejects_unknown_catalog_level(repository: Path) -> None:
    before = _write_revision(repository, [_rule("existing")], "base")
    after = _write_revision(repository, [_rule("existing"), _rule("new", level="fatal")], "candidate")

    with pytest.raises(ValueError, match="rule catalog python:new has invalid defaultLevel 'fatal'"):
        rule_changes.compare(repository, before=before, after=after)


def test_changes_accepts_off_catalog_level(repository: Path) -> None:
    before = _write_revision(repository, [], "base")
    after = _write_revision(repository, [_rule("disabled", level="off")], "candidate")

    result = rule_changes.compare(repository, before=before, after=after)

    added = result["changes"][0]["after"]
    assert added is not None
    assert added["defaultLevel"] is DefaultLevel.OFF


def test_changes_routes_removals_without_consumer_side_descriptor_branching(repository: Path) -> None:
    before = _write_revision(repository, [_rule("removed")], "base")
    after = _write_revision(repository, [], "candidate")

    result = rule_changes.compare(repository, before=before, after=after)

    assert result["changes"] == [
        {
            "kind": "removed",
            "key": "python:removed",
            "releaseTarget": "python",
            "before": {
                "key": "python:removed",
                "engine": "python",
                "family": "python",
                "id": "removed",
                "code": "SARJ999",
                "defaultLevel": "warning",
                "releaseTarget": "python",
                "source": "packages/python/src/rules/removed.py",
                "test": "packages/python/tests/rules/test_removed.py",
            },
            "after": None,
        }
    ]


def test_changes_distinguishes_policy_and_implementation_changes(repository: Path) -> None:
    before = _write_revision(repository, [_rule("sample")], "base")
    changed = _rule("sample", level="error", summary="Changed summary")
    after = _write_revision(repository, [changed], "candidate")

    result = rule_changes.compare(repository, before=before, after=after)

    assert [(item["kind"], item["key"]) for item in result["changes"]] == [
        ("implementation-changed", "python:sample"),
        ("policy-changed", "python:sample"),
    ]
    assert result["changedSelectors"] == ["python:sample"]
    identity = {key: value for key, value in result.items() if key != "changeSetDigest"}
    expected_digest = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    assert result["changeSetDigest"] == expected_digest


def test_change_set_digest_is_stable_for_repeated_comparisons(repository: Path) -> None:
    before = _write_revision(repository, [_rule("existing")], "base")
    after = _write_revision(repository, [_rule("a-new"), _rule("existing")], "candidate")

    first = rule_changes.compare(repository, before=before, after=after)
    second = rule_changes.compare(repository, before=before, after=after)

    assert first["changeSetDigest"] == second["changeSetDigest"]
    assert len(first["changeSetDigest"]) == 64


def test_changes_reads_eslint_era_catalog_keys_as_oxlint_selectors(repository: Path) -> None:
    def typescript_rule(engine: str) -> dict[str, JsonValue]:
        return {**_rule("sample"), "key": f"{engine}:sample", "engine": engine}

    before = _write_revision(repository, [typescript_rule("eslint")], "eslint-era catalog")
    after = _write_revision(repository, [typescript_rule("oxlint")], "oxlint catalog")

    result = rule_changes.compare(repository, before=before, after=after)

    assert result["changes"] == []
    edited = _write_revision(repository, [{**typescript_rule("oxlint"), "summary": "Changed"}], "edit")
    changed = rule_changes.compare(repository, before=before, after=edited)
    assert [(item["kind"], item["key"]) for item in changed["changes"]] == [("implementation-changed", "oxlint:sample")]
    assert changed["changes"][0]["releaseTarget"] == "typescript"


def test_changes_detects_source_only_implementation_change(repository: Path) -> None:
    before = _write_revision(repository, [_rule("sample")], "base")
    _write(repository / "packages/python/src/rules/sample.py", "# changed implementation\n")
    after = _commit(repository, ".", "change implementation")

    result = rule_changes.compare(repository, before=before, after=after)

    assert [(item["kind"], item["key"]) for item in result["changes"]] == [("implementation-changed", "python:sample")]


def test_changes_fails_when_inventory_and_catalog_disagree(repository: Path) -> None:
    before = _write_revision(repository, [_rule("existing")], "base")
    after = _write_revision(repository, [_rule("existing"), _rule("new")], "candidate")
    _write(repository / _INVENTORY, '{"schemaVersion":1,"rules":[]}\n')
    broken = _commit(repository, ".", "break inventory")

    with pytest.raises(ValueError, match="inventory/catalog disagreement"):
        rule_changes.compare(repository, before=before, after=broken)

    assert after != broken


@pytest.mark.parametrize("schema", [True, 1.0], ids=("boolean", "float"))
def test_changes_rejects_non_integer_schema_versions_in_the_selected_tree(
    repository: Path, schema: bool | float
) -> None:
    before = _write_revision(repository, [], "base")
    _write(repository / _INVENTORY, json.dumps({"schemaVersion": schema, "rules": []}))
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "invalid schema tag")

    with pytest.raises(ValueError, match="schemaVersion 1"):
        rule_changes.compare(repository, before=before, after="HEAD")


def test_changes_rejects_duplicate_keys_in_the_selected_tree(repository: Path) -> None:
    before = _write_revision(repository, [], "base")
    _write(repository / _INVENTORY, '{"schemaVersion":1,"rules":[],"rules":[]}')
    _git(repository, "add", ".")
    _git(repository, "commit", "-m", "ambiguous inventory")

    with pytest.raises(ValueError, match="not valid JSON"):
        rule_changes.compare(repository, before=before, after="HEAD")


@pytest.mark.parametrize("mutation", ["extra", "missing"])
def test_changes_rejects_inventory_entries_outside_exact_schema(repository: Path, mutation: str) -> None:
    before = _write_revision(repository, [_rule("existing")], "base")
    inventory_path = repository / _INVENTORY
    first: dict[str, object] = {
        "family": "python",
        "id": "existing",
        "code": "SARJ999",
        "source": "packages/python/src/rules/existing.py",
        "test": "packages/python/tests/rules/test_existing.py",
    }
    if mutation == "extra":
        first["owner"] = "standards"
    else:
        first = {key: value for key, value in first.items() if key != "test"}
    inventory: dict[str, object] = {"schemaVersion": 1, "rules": [first]}
    _write(inventory_path, json.dumps(inventory, sort_keys=True) + "\n")
    broken = _commit(repository, ".", f"inventory {mutation} field")

    with pytest.raises(ValueError, match="inventory entry 1 has unexpected or missing fields"):
        rule_changes.compare(repository, before=before, after=broken)


def _changes_cli(repository: Path, before: str, after: str, *options: str) -> int:
    return main(
        [
            "--root",
            str(repository),
            "maintain",
            "rules",
            "changes",
            "--before",
            before,
            "--after",
            after,
            *options,
        ]
    )


def test_cli_emits_versioned_json(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _write_revision(repository, [], "base")
    after = _write_revision(repository, [_rule("new-rule")], "candidate")

    status = _changes_cli(repository, before, after, "--format", "json")

    assert status == 0
    payload: dict[str, object] = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    assert payload["schemaVersion"] == 1
    assert payload["changes"]


def test_cli_added_level_gate_prints_warning_stage_command(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = _write_revision(repository, [], "base")
    after = _write_revision(repository, [_rule("error-first", level="error")], "candidate")

    status = _changes_cli(repository, before, after, "--require-added-level", "warning")

    assert status == 1
    stderr = capsys.readouterr().err
    assert "new judgment rules must enter the fleet at warning level" in stderr
    assert "maintain rules stage-warning python:error-first" in stderr


def test_cli_added_level_gate_rejects_unsupported_error_stage(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = _write_revision(repository, [], "base")
    after = _write_revision(repository, [_rule("warning-first")], "candidate")

    with pytest.raises(SystemExit, match="2"):
        _changes_cli(repository, before, after, "--require-added-level", "error")

    error = capsys.readouterr().err
    assert "--require-added-level" in error
    assert "'error'" in error
    assert "'warning'" in error


def test_cli_rejects_missing_revision(repository: Path, capsys: pytest.CaptureFixture[str]) -> None:
    current = _write_revision(repository, [], "base")

    status = _changes_cli(repository, "missing", current)

    assert status == 2
    assert "cannot compare rule revisions" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("engine", "rule_id", "level", "expected_status"),
    [
        ("oxlint", "no-reduce-accumulator-copy", "error", 0),
        ("oxlint", "no-reduce-accumulator-copy", "off", 1),
        ("python", "no-reduce-accumulator-copy", "error", 1),
        ("oxlint", "no-reduce-accumulator-copy-extra", "error", 1),
        ("oxlint", "no-known-value-widening", "error", 0),
        ("oxlint", "no-broad-return-type", "error", 0),
        ("oxlint", "no-broad-return-type", "off", 1),
        ("python", "no-broad-return-type", "error", 1),
        ("oxlint", "no-broad-return-type-extra", "error", 1),
        ("oxlint", "prefer-typed-reflection", "error", 0),
        ("oxlint", "prefer-typed-reflection", "off", 1),
        ("python", "prefer-typed-reflection", "error", 1),
        ("oxlint", "prefer-typed-reflection-extra", "error", 1),
        ("oxlint", "no-conditional-empty-object-spread", "error", 0),
        ("oxlint", "no-conditional-empty-object-spread", "off", 1),
        ("python", "no-conditional-empty-object-spread", "error", 1),
        ("oxlint", "no-conditional-empty-object-spread-extra", "error", 1),
        ("oxlint", "no-known-value-widening", "off", 1),
        ("python", "no-known-value-widening", "error", 1),
        ("oxlint", "no-known-value-widening-extra", "error", 1),
        ("python", "no-excessive-cognitive-complexity", "error", 0),
        ("oxlint", "no-excessive-cognitive-complexity", "error", 0),
        ("python", "no-excessive-cognitive-complexity", "off", 1),
        ("sql", "no-excessive-cognitive-complexity", "error", 1),
        ("python", "no-excessive-cognitive-complexity-extra", "error", 1),
        ("python", "no-blanket-suppression", "off", 1),
        ("sql", "no-analytical-queries-in-transactional-db", "error", 0),
        ("sql", "no-analytical-queries-in-transactional-db", "off", 1),
        ("python", "no-analytical-queries-in-transactional-db", "error", 1),
        ("sql", "no-analytical-queries-in-transactional-db-extra", "error", 1),
        ("python", "no-async-client-in-constructor", "error", 0),
        ("python", "no-async-client-in-constructor", "off", 1),
        ("oxlint", "no-async-client-in-constructor", "error", 1),
        ("python", "no-async-client-in-constructor-extra", "error", 1),
        ("python", "no-async-client-in-Constructor", "error", 1),
        ("python", "service-singleton-delegates-to-bulk", "error", 0),
        ("python", "service-singleton-delegates-to-bulk", "off", 1),
        ("oxlint", "service-singleton-delegates-to-bulk", "error", 1),
        ("python", "service-singleton-delegates-to-bulk-extra", "error", 1),
        ("python", "no-dynamic-builtins", "error", 0),
        ("python", "no-dynamic-builtins", "off", 1),
        ("oxlint", "no-dynamic-builtins", "error", 1),
        ("python", "no-dynamic-builtins-extra", "error", 1),
        ("python", "no-shared-mutable-default", "error", 0),
        ("python", "no-shared-mutable-default", "off", 1),
        ("oxlint", "no-shared-mutable-default", "error", 1),
        ("python", "no-shared-mutable-default-extra", "error", 1),
        ("python", "no-sys-path-mutation", "error", 0),
        ("python", "no-sys-path-mutation", "off", 1),
        ("oxlint", "no-sys-path-mutation", "error", 1),
        ("python", "no-sys-path-mutation-extra", "error", 1),
        ("python", "no-nonlocal-statement", "error", 0),
        ("python", "no-nonlocal-statement", "off", 1),
        ("oxlint", "no-nonlocal-statement", "error", 1),
        ("python", "no-nonlocal-statement-extra", "error", 1),
        ("text", "no-shell-comments", "error", 0),
        ("text", "no-shell-comments", "off", 1),
        ("python", "no-shell-comments", "error", 1),
        ("text", "no-shell-comments-extra", "error", 1),
        ("text", "no-Shell-comments", "error", 1),
        ("sql", "migration-timeout-requires-justification", "error", 1),
        ("sql", "migration-timeout-requires-justification", "off", 1),
        ("python", "migration-timeout-requires-justification", "error", 1),
        ("sql", "migration-timeout-requires-justification-extra", "error", 1),
        ("sql", "migration-timeout-requires-Justification", "error", 1),
    ],
)
def test_error_first_approval_is_exact_and_does_not_allow_disabled_rules(
    repository: Path, engine: str, rule_id: str, level: str, expected_status: int
) -> None:
    before = _write_revision(repository, [], "base")
    rule = _rule(rule_id, level=level)
    rule["key"] = f"{engine}:{rule_id}"
    rule["engine"] = engine
    after = _write_revision(repository, [rule], "candidate")
    assert _changes_cli(repository, before, after, "--require-added-level", "warning") == expected_status


@pytest.mark.parametrize(
    "selector",
    [
        "iac:no-managed-service-account-key",
        "iac:no-project-basic-privilege",
        "iac:no-hardcoded-deployment-location",
        "iac:no-unused-module-outputs",
        "text:cloudbuild-contract",
        "text:no-shell-comments",
        "python:no-interpreter-source-arguments",
        "python:no-blanket-suppression",
        "sql:new-table-inline-constraints",
        "python:no-async-client-in-constructor",
        "python:no-app-import-per-test-case",
    ],
)
def test_explicit_user_error_first_admission_preserves_exact_selector_scope(
    repository: Path, capsys: pytest.CaptureFixture[str], selector: str
) -> None:
    engine, rule_id = selector.split(":", 1)
    approved = {**_rule(rule_id, level="error"), "key": selector, "engine": engine}
    before = _write_revision(repository, [], "base")
    after = _write_revision(repository, [approved], "approved strict DevOps rule")
    assert _changes_cli(repository, before, after, "--require-added-level", "warning") == 0
    captured = capsys.readouterr()
    assert not captured.err
    assert selector in captured.out

    wrong_engine = "oxlint" if engine == "python" else "python"
    foreign_key = f"{wrong_engine}:{rule_id}"
    foreign = {**_rule(rule_id, level="error"), "key": foreign_key, "engine": wrong_engine}
    similarly_named_key = f"{engine}:{rule_id}-heuristic"
    similarly_named = {
        **_rule(f"{rule_id}-heuristic", level="error"),
        "key": similarly_named_key,
        "engine": engine,
    }
    invalid_after = _write_revision(repository, [approved, foreign, similarly_named], "unapproved neighboring rules")
    assert _changes_cli(repository, before, invalid_after, "--require-added-level", "warning") == 1
    rejected = capsys.readouterr()
    assert "new judgment rules must enter the fleet at warning level" in rejected.err
    suggested = [
        line.removeprefix("Run: code-standards --root . maintain rules stage-warning ")
        for line in rejected.err.splitlines()
        if line.startswith("Run:")
    ]
    assert sorted(suggested) == sorted([foreign_key, similarly_named_key])


@pytest.mark.parametrize(
    "case",
    [
        "parent-init",
        "unrelated-init",
        "module",
        "aliased-module",
        "utf8-bom-module",
        "latin1-module",
        "dotted-module",
        "mutated-type-guard",
        "mutated-import-function",
        "import-function",
        "builtin",
        "relative-module",
        "shadowed",
    ],
)
def test_runtime_import_ownership(repository: Path, case: str) -> None:
    entry = _rule("alpha")
    entry["source"] = "packages/python/src/engine/alpha.py"
    package = repository / "packages/python/src/engine"
    initializer = _write(package / "__init__.py", "FLAG=False\n")
    helper = _write(package / "helper.py", "def evaluate():\n return False\n")
    _write(package / "other.py", "VALUE=False\n")
    sources = {
        "parent-init": "import engine.other\nfrom engine import FLAG\ndef check():\n return FLAG\n",
        "unrelated-init": "def check():\n return False\n",
        "module": "import importlib\ndef check():\n return importlib.import_module('engine.helper').evaluate()\n",
        "mutated-type-guard": "import typing\ntyping.TYPE_CHECKING=True\nif typing.TYPE_CHECKING:\n from .helper import evaluate\ndef check():\n return evaluate()\n",
        "mutated-import-function": "import importlib as modules\nmodules.import_module=lambda name:False\ndef check():\n return modules.import_module('engine.helper')\n",
        "dotted-module": "import importlib.util\ndef check():\n return importlib.import_module('engine.helper').evaluate()\n",
        "aliased-module": "import importlib as modules\ndef check():\n return modules.import_module('engine.helper').evaluate()\n",
        "utf8-bom-module": "\ufefffrom .helper import evaluate\ndef check():\n return evaluate()\n",
        "latin1-module": "# coding: latin-1\n# café\nfrom .helper import evaluate\ndef check():\n return evaluate()\n",
        "import-function": "from importlib import import_module as load\ndef check():\n return load('engine.helper').evaluate()\n",
        "builtin": "def check():\n return __import__('engine.helper',fromlist=['evaluate']).evaluate()\n",
        "relative-module": "from importlib import import_module\ndef check():\n return import_module('.helper',package='engine').evaluate()\n",
        "shadowed": "from importlib import import_module as load\ndef load(_name):\n return False\ndef check():\n return load('engine.helper')\n",
    }
    (package / "alpha.py").write_text(sources[case], encoding="latin-1" if case == "latin1-module" else "utf-8")
    other = repository / "packages/python/src/unrelated"
    _write(other / "__init__.py", "FLAG=False\n")
    before = _write_revision(repository, [entry], "runtime baseline")
    script = _write(
        repository / "observe.py",
        "import sys\nsys.path.insert(0,'packages/python/src')\nfrom engine.alpha import check\nprint(check())\n",
    )
    before_output = _observe(repository, (sys.executable, str(script)))
    match case:
        case "parent-init":
            _write(initializer, "FLAG=True\n")
        case "unrelated-init":
            _write(other / "__init__.py", "FLAG=True\n")
        case _:
            _write(helper, "def evaluate():\n return True\n")
    after = _commit(repository, "packages", "runtime candidate")
    after_output = _observe(repository, (sys.executable, str(script)))
    positive = case not in {"unrelated-init", "shadowed", "mutated-import-function"}
    assert before_output == "False"
    assert after_output == ("True" if positive else "False")
    _assert_repeatable_selectors(repository, before, after, (["python:alpha"] if positive else []))


@pytest.mark.parametrize("case", ["invalid-header", "missing", "truncated", "trailer", "failed-status"])
def test_binary_git_boundary_rejects_invalid_snapshots(repository: Path, case: str) -> None:
    before = _write_revision(repository, [_rule("alpha")], "binary baseline")

    def runner(argv: tuple[str, ...], *, cwd: Path, input_bytes: bytes = b"") -> ProcessBinaryResult:
        result = run_binary_process(argv, cwd=cwd, input_bytes=input_bytes)
        if "cat-file" not in argv:
            return result
        oid = input_bytes.splitlines()[0]
        payloads = {
            "invalid-header": b"invalid\n",
            "missing": oid + b" missing\n",
            "truncated": oid + b" blob 10\nshort\n",
            "trailer": result.stdout + b"unexpected",
            "failed-status": result.stdout,
        }
        return ProcessBinaryResult(7 if case == "failed-status" else 0, payloads[case])

    if case == "failed-status":
        with pytest.raises(ProcessFailureError) as caught:
            rule_changes.compare(repository, before=before, after=before, binary_runner=runner)
        assert caught.value.returncode == 7
    else:
        with pytest.raises(ValueError, match="immutable Git batch"):
            rule_changes.compare(repository, before=before, after=before, binary_runner=runner)


def test_python_only_comparison_does_not_require_node(repository: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = _write_revision(repository, [_rule("alpha")], "python-only baseline")
    # Git stays available through an explicit fixed executable; Node discovery is absent.
    git = shutil.which("git")
    assert git is not None

    def git_only(argv: tuple[str, ...], *, cwd: Path, input_bytes: bytes = b"") -> ProcessBinaryResult:
        return run_binary_process((git, *argv[1:]), cwd=cwd, input_bytes=input_bytes)

    def resolve(argv: tuple[str, ...], *, cwd: Path, capture_output: bool = False) -> ProcessResult:
        return run_process((git, *argv[1:]), cwd=cwd, capture_output=capture_output)

    monkeypatch.setenv("PATH", "")
    assert (
        rule_changes.compare(repository, before=before, after=before, runner=resolve, binary_runner=git_only)["changes"]
        == []
    )
    assert shutil.which("node") is None


def test_functional_registry_keeps_called_rule_dependency(repository: Path) -> None:
    alpha = _rule("alpha")
    beta = _rule("beta")
    alpha["source"] = "packages/python/src/engine/alpha.py"
    beta["source"] = "packages/python/src/engine/beta.py"
    package = repository / "packages/python/src/engine"
    _write(package / "__init__.py", "")
    _write(package / "alpha.py", "from .registry import OBSERVED\ndef check():\n return OBSERVED\n")
    source = "class Beta:\n id='beta'\n @staticmethod\n def check():\n  return False\n"
    _write(package / "beta.py", source)
    _write(package / "registry.py", "from .beta import Beta\nREGISTRY={Beta.id:Beta}\nOBSERVED=Beta.check()\n")
    before = _write_revision(repository, [alpha, beta], "functional registry baseline")
    script = _write(
        repository / "observe.py",
        "import sys\nsys.path.insert(0,'packages/python/src')\nfrom engine.alpha import check\nprint(check())\n",
    )
    assert _observe(repository, (sys.executable, str(script))) == "False"
    _write(package / "beta.py", source.replace("False", "True"))
    after = _commit(repository, "packages", "functional registry candidate")
    assert _observe(repository, (sys.executable, str(script))) == "True"
    assert rule_changes.compare(repository, before=before, after=after)["changedSelectors"] == [
        "python:alpha",
        "python:beta",
    ]


@pytest.mark.parametrize("case", ["compiler-runtime", "compiler-package"])
def test_parser_version_pair_rejects_fully_functional_wrong_compiler(repository: Path, case: str) -> None:
    _prepare_rule_comparison_parser_metadata(repository)
    installed = Path(__file__).parents[2] / "typescript/node_modules/typescript/lib/typescript.js"
    compiler = repository / "packages/typescript/node_modules/typescript/lib/typescript.js"
    compiler.parent.mkdir(parents=True)
    pins = _rule_comparison_parser_fixture_pins(repository)
    runtime = "0.0.0" if case == "compiler-runtime" else pins.runtime
    _write(
        compiler,
        "const compiler=require("
        + json.dumps(str(installed.resolve()))
        + ");module.exports={...compiler,version:"
        + json.dumps(runtime)
        + "};\n",
    )
    _write(
        compiler.parent.parent / "package.json",
        json.dumps(
            {"name": "@typescript/typescript6", "version": "0.0.0" if case == "compiler-package" else pins.package}
        ),
    )
    entry = _oxlint_rule(".ts", ".ts")
    _write_rule_files(repository, entry, "export const valid=true;\n")
    before = _write_revision(repository, [entry], "compiler-pair baseline")
    with pytest.raises(ValueError, match=r"preinstalled Node.*compiler"):
        rule_changes.compare(repository, before=before, after=before)
    frontend = files("sarj_standards.libs.repository").joinpath("rule_imports.mts")
    invoked = subprocess.run(
        ("node", str(frontend), str(compiler), pins.node, pins.package, pins.runtime),
        cwd=repository,
        input="{}",
        text=True,
        capture_output=True,
        check=False,
    )
    assert invoked.returncode != 0
    assert "does not match documented preinstalled Node/compiler package/runtime pins" in invoked.stderr


@pytest.mark.parametrize(
    "source",
    [b"# coding: unavailable-encoding\nVALUE = 1\n", b"\xef\xbb\xbf# coding: latin-1\nVALUE = 1\n"],
    ids=("unknown-encoding", "bom-cookie-conflict"),
)
def test_invalid_native_python_encoding_fails_at_the_immutable_boundary(repository: Path, source: bytes) -> None:
    entry = _rule("alpha")
    path = repository / str(entry["source"])
    path.parent.mkdir(parents=True)
    path.write_bytes(source)
    revision = _write_revision(repository, [entry], "invalid encoding fixture")
    native = subprocess.run((sys.executable, str(path)), cwd=repository, check=False, capture_output=True, text=True)
    assert native.returncode != 0
    with pytest.raises(ValueError, match="invalid immutable Python source encoding"):
        rule_changes.compare(repository, before=revision, after=revision)


@pytest.fixture(scope="module")
def compiler_cache(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("node-compile-cache")


@pytest.fixture
def installed_rule_comparison_compiler(repository: Path, compiler_cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NODE_COMPILE_CACHE", str(compiler_cache))
    _prepare_rule_comparison_parser_metadata(repository)
    installed = Path(__file__).parents[2] / "typescript/node_modules/typescript"
    compiler = repository / "packages/typescript/node_modules/typescript"
    compiler.parent.mkdir(parents=True)
    compiler.symlink_to(installed.resolve(), target_is_directory=True)


@pytest.mark.parametrize(
    ("case", "source", "tracks_helper"),
    [
        ("literal", "module.exports=require('./helper.cjs');", True),
        ("nested", "module.exports=(()=>require('./helper.cjs'))();", True),
        (
            "separate-block-shadow",
            "{const require=()=>false;require('./helper.cjs');} module.exports=require('./helper.cjs');",
            True,
        ),
        (
            "separate-parameter-shadow",
            "function local(require){return require('./helper.cjs');} local(()=>false);module.exports=require('./helper.cjs');",
            True,
        ),
        (
            "separate-local-mutation",
            "function local(require){require=()=>false;return require('./helper.cjs');} local(()=>false);module.exports=require('./helper.cjs');",
            True,
        ),
        ("dynamic-with-shadow", "with({require:()=>false}){module.exports=require('./helper.cjs');}", False),
        ("direct-eval-mutation", "eval('require=()=>false');module.exports=require('./helper.cjs');", False),
        ("shadowed-eval", "(eval=>eval('ignored'))(()=>false);module.exports=require('./helper.cjs');", True),
        ("parameter-shadow", "module.exports=(require=>require('./helper.cjs'))(()=>false);", False),
        (
            "destructured-parameter-shadow",
            "module.exports=(({require})=>require('./helper.cjs'))({require:()=>false});",
            False,
        ),
        ("block-shadow", "{const require=()=>false;module.exports=require('./helper.cjs');}", False),
        ("catch-shadow", "try{throw ()=>false;}catch(require){module.exports=require('./helper.cjs');}", False),
        (
            "function-hoisted-var",
            "module.exports=(function(){var require=()=>false;return require('./helper.cjs');})();",
            False,
        ),
        ("function-shadow", "function require(){return false;}module.exports=require('./helper.cjs');", False),
        ("assigned-wrapper", "require=()=>false;module.exports=require('./helper.cjs');", False),
        ("destructured-assignment", "({require}={require:()=>false});module.exports=require('./helper.cjs');", False),
        ("literal-computed-abstention", "const path='./helper.cjs';module.exports=require(path);", False),
        ("comment-lookalike", "// require('./helper.cjs')\nmodule.exports=false;", False),
        ("string-lookalike", "const spelling=\"require('./helper.cjs')\";module.exports=false;", False),
        ("unicode-bom", "\ufeffmodule.exports=require('./helper.cjs');", True),
        ("hashbang", "#!/usr/bin/env node\nmodule.exports=require('./helper.cjs');", True),
    ],
)
@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_commonjs_runtime_dependency_ownership(repository: Path, case: str, source: str, tracks_helper: bool) -> None:
    entry = _oxlint_rule(".cjs", ".cjs")
    package = repository / "packages/typescript/src"
    _write(package / "alpha.cjs", source)
    _write(package / "helper.cjs", "module.exports=false;")
    _write(repository / str(entry["test"]), "")
    before = _write_revision(repository, [entry], f"CommonJS baseline {case}")
    observe = ("node", "--eval", "console.log(require('./packages/typescript/src/alpha.cjs'))")
    before_output = _observe(repository, observe)
    _write(package / "helper.cjs", "module.exports=true;")
    after = _commit(repository, "packages", "CommonJS helper counterfactual")
    after_output = _observe(repository, observe)
    runtime_changes = tracks_helper or case == "literal-computed-abstention"
    assert before_output == "false"
    assert after_output == ("true" if runtime_changes else "false")
    _assert_repeatable_selectors(repository, before, after, (["oxlint:alpha"] if tracks_helper else []))


@pytest.mark.parametrize("suffix", [".cjs", ".mjs"])
@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_javascript_extensions_use_native_parser_kind(repository: Path, suffix: str) -> None:
    entry = _oxlint_rule(suffix, ".cjs")
    source = _write(repository / str(entry["source"]), "const value = <number>1;")
    _write(repository / str(entry["test"]), "")
    revision = _write_revision(repository, [entry], "invalid native JavaScript")
    native = subprocess.run(("node", str(source)), cwd=repository, check=False, capture_output=True, text=True)
    assert native.returncode != 0
    with pytest.raises(ValueError, match="Malformed TypeScript source"):
        rule_changes.compare(repository, before=revision, after=revision)


@pytest.mark.parametrize("suffix", [".js", ".mjs", ".cjs"])
@pytest.mark.parametrize(
    ("source_bytes", "native_valid"),
    [
        (b"// \xff\nconsole.log(true);", True),
        (b"const value='\xff';console.log(true);", True),
        (b"\xef\xbb\xbfconsole.log(true);", True),
        ("console.log(true);".encode("utf-16"), False),
    ],
    ids=("replacement-comment", "replacement-string", "utf8-bom", "utf16-rejected"),
)
@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_javascript_bytes_match_native_decoding(
    repository: Path, suffix: str, source_bytes: bytes, native_valid: bool
) -> None:
    entry = _oxlint_rule(suffix, ".cjs")
    source = repository / str(entry["source"])
    source.parent.mkdir(parents=True)
    source.write_bytes(source_bytes)
    _write(repository / str(entry["test"]), "")
    before = _write_revision(repository, [entry], "native JavaScript bytes")
    native = subprocess.run(("node", str(source)), cwd=repository, check=False, capture_output=True, text=True)
    assert (native.returncode == 0) is native_valid
    if not native_valid:
        with pytest.raises(ValueError, match="Malformed TypeScript source"):
            rule_changes.compare(repository, before=before, after=before)
        return
    assert native.stdout.strip() == "true"
    assert rule_changes.compare(repository, before=before, after=before)["changes"] == []
    # Distinct invalid UTF-8 bytes may decode identically; raw Git identity still owns the fingerprint.
    source.write_bytes(
        source_bytes.replace(b"\xff", b"\xfe") if b"\xff" in source_bytes else source_bytes + b"\n// source edit"
    )
    after = _commit(repository, "packages", "immutable JavaScript byte change")
    _assert_repeatable_selectors(repository, before, after, ["oxlint:alpha"])


@pytest.mark.parametrize("owner", ["source", "test"])
@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_commonjs_literal_closure_tracks_transitive_owner(repository: Path, owner: str) -> None:
    entry = _oxlint_rule(".cjs", ".cjs")
    _write_rule_files(repository, entry, "module.exports=false;")
    _write(repository / str(entry[owner]), "module.exports=require('../../shared/src/helper.cjs');")
    helper = _write(repository / "packages/shared/src/helper.cjs", "module.exports=require('./leaf.cjs');")
    leaf = _write(helper.with_name("leaf.cjs"), "module.exports=false;")
    before = _write_revision(repository, [entry], "transitive CommonJS baseline")
    observe = ("node", "--eval", f"console.log(require('./{entry[owner]}'))")
    assert _observe(repository, observe) == "false"
    _write(leaf, "module.exports=true;")
    after = _commit(repository, "packages", "transitive CommonJS helper change")
    assert _observe(repository, observe) == "true"
    _assert_repeatable_selectors(repository, before, after, ["oxlint:alpha"])


@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_commonjs_missing_literal_dependency_fails_actual_gate(repository: Path) -> None:
    entry = _oxlint_rule(".cjs", ".cjs")
    _write_rule_files(repository, entry, "")
    source = _write(repository / str(entry["source"]), "module.exports=require('./missing.cjs');")
    revision = _write_revision(repository, [entry], "missing literal CommonJS dependency")
    native = subprocess.run(("node", str(source)), cwd=repository, check=False, capture_output=True, text=True)
    assert native.returncode != 0
    assert "MODULE_NOT_FOUND" in native.stderr
    with pytest.raises(ValueError, match="missing immutable TypeScript import"):
        rule_changes.compare(repository, before=revision, after=revision)


@pytest.mark.parametrize("changed_suffix", [".js", ".ts"])
@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_commonjs_explicit_code_target_uses_runtime_file_not_typescript_substitution(
    repository: Path, changed_suffix: str
) -> None:
    entry = _oxlint_rule(".cjs", ".cjs")
    _write_rule_files(repository, entry, "")
    package = repository / "packages/typescript/src"
    _write(package / "alpha.cjs", "module.exports=require('./helper.js');")
    _write(package / "helper.js", "module.exports=false;")
    _write(package / "helper.ts", "export default false;")
    before = _write_revision(repository, [entry], "explicit CommonJS runtime target")
    observe = ("node", "--eval", "console.log(require('./packages/typescript/src/alpha.cjs'))")
    assert _observe(repository, observe) == "false"
    helper = package / f"helper{changed_suffix}"
    _write(helper, helper.read_text().replace("false", "true"))
    after = _commit(repository, "packages", "runtime file versus unrelated type implementation")
    positive = changed_suffix == ".js"
    assert _observe(repository, observe) == ("true" if positive else "false")
    _assert_repeatable_selectors(repository, before, after, (["oxlint:alpha"] if positive else []))


@pytest.mark.parametrize("suffix", [".js", ".mjs", ".cjs", ".ts"])
@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_commonjs_supported_explicit_code_extensions_track_exact_native_target(repository: Path, suffix: str) -> None:
    entry = _oxlint_rule(".cjs", ".cjs")
    _write_rule_files(repository, entry, "")
    package = repository / "packages/typescript/src"
    _write(
        package / "alpha.cjs",
        f"module.exports=require('./helper{suffix}')" + (".default" if suffix == ".mjs" else "") + ";",
    )
    helper = package / f"helper{suffix}"
    helpers = {
        ".js": "module.exports=false;",
        ".cjs": "module.exports=false;",
        ".mjs": "export default false;",
        ".ts": "const value:boolean=false;module.exports=value;",
    }
    _write(helper, helpers[suffix])
    before = _write_revision(repository, [entry], "native code extension baseline")
    observe = ("node", "--eval", "console.log(require('./packages/typescript/src/alpha.cjs'))")
    assert _observe(repository, observe) == "false"
    _write(helper, helpers[suffix].replace("false", "true"))
    after = _commit(repository, "packages", "native exact extension helper change")
    assert _observe(repository, observe) == "true"
    _assert_repeatable_selectors(repository, before, after, ["oxlint:alpha"])


@pytest.mark.parametrize("owner", ["source", "test"])
@pytest.mark.parametrize(("suffix", "loader"), [(".cjs", "require"), (".mjs", "static"), (".mjs", "dynamic")])
@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_literal_runtime_json_dependency_tracks_immutable_leaf(
    repository: Path, suffix: str, owner: str, loader: str
) -> None:
    entry = _oxlint_rule(suffix, suffix)
    _write_rule_files(repository, entry, "")
    source = repository / str(entry[owner])
    loaders = {
        "require": "console.log(require('./helper.json'));",
        "static": "import value from './helper.json' with {type:'json'};console.log(value);",
        "dynamic": "console.log((await import('./helper.json',{with:{type:'json'}})).default);",
    }
    _write(source, loaders[loader])
    helper = _write(source.with_name("helper.json"), "false")
    before = _write_revision(repository, [entry], "native JSON dependency baseline")
    observe = ("node", str(source))
    assert _observe(repository, observe) == "false"
    _write(helper, "true")
    after = _commit(repository, "packages", "native JSON dependency counterfactual")
    assert _observe(repository, observe) == "true"
    _assert_repeatable_selectors(repository, before, after, ["oxlint:alpha"])


@pytest.mark.parametrize("leaf_count", [1, 8])
@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_reachable_json_leaves_share_bounded_immutable_batches(repository: Path, leaf_count: int) -> None:
    entry = _oxlint_rule(".cjs", ".cjs")
    _write_rule_files(repository, entry, "")
    package = repository / "packages/typescript/src"
    _write(
        package / "alpha.cjs",
        "module.exports=" + "+".join(f"require('./leaf{index}.json')" for index in range(leaf_count)) + ";",
    )
    for index in range(leaf_count):
        _write(package / f"leaf{index}.json", str(index))
    _write(package / "unowned.json", "not parsed or loaded as code")
    before = _write_revision(repository, [entry], "bounded JSON leaf baseline")
    observe = ("node", "--eval", "console.log(require('./packages/typescript/src/alpha.cjs'))")
    assert _observe(repository, observe) == str(sum(range(leaf_count)))
    for index in range(leaf_count):
        _write(package / f"leaf{index}.json", str(index + 10))
    after = _commit(repository, "packages", "bounded JSON leaf counterfactual")
    assert _observe(repository, observe) == str(sum(range(leaf_count)) + 10 * leaf_count)
    calls: list[tuple[tuple[str, ...], bytes]] = []

    def runner(argv: tuple[str, ...], *, cwd: Path, input_bytes: bytes = b"") -> ProcessBinaryResult:
        calls.append((argv, input_bytes))
        return run_binary_process(argv, cwd=cwd, input_bytes=input_bytes)

    result = rule_changes.compare(repository, before=before, after=after, binary_runner=runner)
    assert result["changedSelectors"] == ["oxlint:alpha"]
    assert rule_changes.compare(repository, before=before, after=after) == result
    batches = [payload for argv, payload in calls if "cat-file" in argv]
    assert len(batches) == 3  # One unchanged code/artifact batch, then one data-leaf batch per revision.
    assert [len(payload.splitlines()) for payload in batches[1:]] == [leaf_count, leaf_count]
    unowned_oid = _git(repository, "rev-parse", f"{after}:packages/typescript/src/unowned.json").encode()
    assert all(unowned_oid not in payload.splitlines() for payload in batches)


@pytest.mark.parametrize("case", ["absent", "nonregular", "escaping", "oversized"])
@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_exact_json_leaf_preserves_immutable_boundary_failures(repository: Path, case: str) -> None:
    entry = _oxlint_rule(".cjs", ".cjs")
    _write_rule_files(repository, entry, "")
    source = repository / str(entry["source"])
    helper = source.with_name("helper.json")
    reference = "./helper.json"
    errors = {
        "absent": "missing/nonregular immutable implementation blob",
        "nonregular": "missing/nonregular immutable implementation blob",
        "escaping": "implementation path must be repository-relative",
        "oversized": "immutable Git blob exceeds byte limit",
    }
    match case:
        case "nonregular":
            _write(helper.with_name("actual.json"), "false")
            helper.symlink_to("actual.json")
        case "escaping":
            external = _write(repository.parent / f"outside_{repository.name}.json", "false")
            reference = f"../../../../{external.name}"
        case "oversized":
            helper.write_bytes(b'"' + b"a" * (8 * 1024 * 1024) + b'"')
        case _:
            pass
    _write(source, f"console.log(typeof require('{reference}'));")
    revision = _write_revision(repository, [entry], "JSON leaf boundary fixture")
    native = subprocess.run(("node", str(source)), cwd=repository, check=False, capture_output=True, text=True)
    assert (native.returncode == 0) is (case != "absent")
    if case == "absent":
        assert "MODULE_NOT_FOUND" in native.stderr
    with pytest.raises(ValueError, match=errors[case]):
        rule_changes.compare(repository, before=revision, after=revision)


@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_json_leaf_requires_actual_immutable_byte_identity(repository: Path) -> None:
    entry = _oxlint_rule(".cjs", ".cjs")
    _write_rule_files(repository, entry, "")
    source = _write(repository / str(entry["source"]), "console.log(require('./helper.json'));")
    _write(source.with_name("helper.json"), "false")
    revision = _write_revision(repository, [entry], "JSON leaf byte identity fixture")
    assert _observe(repository, ("node", str(source))) == "false"
    leaf_oid = _git(repository, "rev-parse", f"{revision}:packages/typescript/src/helper.json").encode()
    intercepted: list[bytes] = []

    def runner(argv: tuple[str, ...], *, cwd: Path, input_bytes: bytes = b"") -> ProcessBinaryResult:
        result = run_binary_process(argv, cwd=cwd, input_bytes=input_bytes)
        if "cat-file" in argv and leaf_oid in input_bytes.splitlines():
            intercepted.append(result.stdout)
            return ProcessBinaryResult(result.returncode, result.stdout.replace(b"\nfalse\n", b"\ntrue \n"))
        return result

    with pytest.raises(ValueError, match="immutable Git batch blob identity mismatch"):
        rule_changes.compare(repository, before=revision, after=revision, binary_runner=runner)
    assert len(intercepted) == 1


def test_missing_python_module_named_json_keeps_owned_import_failure(repository: Path) -> None:
    entry = _rule("alpha")
    entry["source"] = "packages/python/src/engine/alpha.py"
    package = repository / "packages/python/src/engine"
    _write(package / "__init__.py", "")
    _write(package / "alpha.py", "import engine.json")
    revision = _write_revision(repository, [entry], "missing Python module named json")
    native = subprocess.run(
        (sys.executable, "-c", "import engine.alpha"), cwd=package.parent, check=False, capture_output=True, text=True
    )
    assert native.returncode != 0
    assert "ModuleNotFoundError" in native.stderr
    with pytest.raises(ValueError, match=r"missing immutable local import: engine\.json"):
        rule_changes.compare(repository, before=revision, after=revision)


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(b"def broken(:\n", id="syntax"),
        pytest.param(b"# coding: unknown-codec\nvalue = 1\n", id="unknown-cookie"),
        pytest.param(b"\xef\xbb\xbf# coding: latin-1\nvalue = 1\n", id="bom-conflict"),
        pytest.param(b'value = "\xff"\n', id="invalid-utf8"),
    ],
)
@pytest.mark.parametrize("owned", [False, True], ids=["unowned", "owned"])
def test_python_byte_errors_follow_immutable_import_ownership(
    repository: Path,
    payload: bytes,
    *,
    owned: bool,
) -> None:
    rule = _rule("owner")
    source = _write(repository / str(rule["source"]), "from .helper import value\n" if owned else "value = 1\n")
    helper = source.with_name("helper.py" if owned else "unowned.py")
    helper.write_bytes(b"value = 1\n")
    before = _write_revision(repository, [rule], "base")
    helper.write_bytes(payload)
    after = _write_revision(repository, [rule], "malformed unrelated or owned module")

    if owned:
        with pytest.raises(ValueError, match=r"malformed immutable Python|invalid immutable Python source encoding"):
            rule_changes.compare(repository, before=before, after=after)
    else:
        assert rule_changes.compare(repository, before=before, after=after)["changedSelectors"] == []
    blob = _git(repository, "rev-parse", f"{after}:{helper.relative_to(repository).as_posix()}")
    expected_oid = hashlib.sha1(
        b"blob " + str(len(payload)).encode("ascii") + b"\0" + payload,
        usedforsecurity=False,
    ).hexdigest()
    assert blob == expected_oid


def test_valid_python_encoded_dependency_changes_use_raw_blob_identity(repository: Path) -> None:
    rule = _rule("owner")
    source = _write(repository / str(rule["source"]), "from .helper import value\n")
    helper = source.with_name("helper.py")
    helper.write_bytes(b"# coding: latin-1\nvalue = 1\n")
    before = _write_revision(repository, [rule], "base")
    helper.write_bytes(b"# coding: latin-1\nvalue = 1  # caf\xe9\n")
    after = _write_revision(repository, [rule], "raw native-valid encoded comment changed")

    assert rule_changes.compare(repository, before=before, after=after)["changedSelectors"] == ["python:owner"]


def _prepare_rule_comparison_parser_metadata(repository: Path) -> None:
    authoring = Path(__file__).parents[3]
    (repository / ".node-version").write_bytes((authoring / ".node-version").read_bytes())
    lock = repository / "packages/typescript/package-lock.json"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_bytes((authoring / "packages/typescript/package-lock.json").read_bytes())


@dataclass(frozen=True, slots=True)
class _ParserFixturePins:
    node: str
    package: str
    runtime: str


def _rule_comparison_parser_fixture_pins(repository: Path) -> _ParserFixturePins:
    from sarj_standards.libs.json_boundary import parse_json  # ruff: ignore[import-outside-top-level] -- fixture metadata is used only by native parser controls.

    node = "v" + (repository / ".node-version").read_text().strip().removeprefix("v")
    locked = parse_json((repository / "packages/typescript/package-lock.json").read_text())
    assert isinstance(locked, dict)
    packages = locked["packages"]
    assert isinstance(packages, dict)
    wrapper = packages["node_modules/typescript"]
    runtime = packages["node_modules/@typescript/old"]
    assert isinstance(wrapper, dict)
    assert isinstance(runtime, dict)
    package_pin, runtime_pin = wrapper["version"], runtime["version"]
    assert isinstance(package_pin, str)
    assert isinstance(runtime_pin, str)
    return _ParserFixturePins(node, package_pin, runtime_pin)


@pytest.mark.usefixtures("installed_rule_comparison_compiler")
@pytest.mark.parametrize(
    "case",
    [
        "matching",
        "node",
        "package",
        "runtime",
        "package-name",
        "runtime-name",
        "missing-node",
        "missing-lock",
        "malformed-lock",
        "duplicate-lock",
        "missing-runtime",
    ],
)
def test_rule_comparison_attests_the_declared_authoring_parser(repository: Path, case: str) -> None:
    entry = _oxlint_rule(".ts", ".ts")
    _write_rule_files(repository, entry, "export const value=false;\n")
    before = _write_revision(repository, [entry], "declared parser baseline")
    _write(repository / str(entry["source"]), "export const value=true;\n")
    after = _write_revision(repository, [entry], "declared parser changed owner")
    _change_rule_comparison_parser_metadata(repository, case)
    if case == "matching":
        _assert_repeatable_selectors(repository, before, after, ["oxlint:alpha"])
    else:
        with pytest.raises(ValueError, match="rule comparison requires"):
            rule_changes.compare(repository, before=before, after=after)


def test_python_only_comparison_does_not_require_authoring_parser_metadata(repository: Path) -> None:
    before = _write_revision(repository, [_rule("alpha")], "Python-only baseline without parser setup")
    _write(repository / "packages/python/src/rules/alpha.py", "VALUE = True\n")
    after = _write_revision(repository, [_rule("alpha")], "Python-only changed owner")
    assert not (repository / ".node-version").exists()
    assert not (repository / "packages/typescript/package-lock.json").exists()

    def forbidden_parser(argv: tuple[str, ...], *, cwd: Path, input_text: str) -> ProcessResult:
        pytest.fail(f"Python-only comparison invoked Node: {argv}, cwd={cwd}, source={input_text}")

    result = rule_changes.compare(repository, before=before, after=after, parser_runner=forbidden_parser)
    assert result["changedSelectors"] == ["python:alpha"]


def test_combined_immutable_object_cache_limit_enforced_across_revisions(repository: Path) -> None:
    assert immutable_git.MAX_OBJECT_BYTES >= 256 * 1024 * 1024
    assert immutable_git.MAX_MODULES >= 8192
    _write(repository / "packages/python/src/rules/alpha.py", f"VALUE = {'1' * 4096}\n")
    before = _write_revision(repository, [_rule("alpha")], "Cache budget baseline")
    _write(repository / "packages/python/src/rules/alpha.py", f"VALUE = {'2' * 4096}\n")
    after = _write_revision(repository, [_rule("alpha")], "Cache budget updated")

    objects: dict[str, bytes] = {}
    immutable_git.ImmutableGit(repository, before, runner=run_binary_process, objects=objects)
    single_rev_bytes = sum(map(len, objects.values()))
    with pytest.raises(ValueError, match="combined immutable object cache exceeds byte limit"):
        immutable_git.ImmutableGit(
            repository, after, runner=run_binary_process, objects=objects, max_object_bytes=single_rev_bytes + 512
        )

    immutable_git.ImmutableGit(
        repository, after, runner=run_binary_process, objects=objects, max_object_bytes=single_rev_bytes + 16_384
    )
    assert len(objects) >= 2


@dataclass(frozen=True, slots=True)
class _PyCacheFixture:
    old_snap: immutable_git.ImmutableGit
    new_snap: immutable_git.ImmutableGit
    owned: frozenset[str]
    authored: frozenset[str]


def _build_py_cache_fixture(repository: Path) -> _PyCacheFixture:
    alpha, beta = _rule("alpha"), _rule("beta")
    package = repository / "packages/python/src/rules"
    _write(package / "__init__.py", "")
    _write(package / "helper.py", "HELPER_MARKER = 1\n")
    _write(package / "unrelated.py", "UNRELATED_MARKER = 1\n")
    _write(package / "alpha.py", "from .helper import HELPER_MARKER\nALPHA_MARKER = HELPER_MARKER\n")
    _write(package / "beta.py", "from .helper import HELPER_MARKER\nBETA_MARKER = HELPER_MARKER\n")
    before = _write_revision(repository, [alpha, beta], "cache baseline")
    _write(package / "beta.py", "from .helper import HELPER_MARKER\nBETA_MARKER = HELPER_MARKER + 1\n")
    after = _commit(repository, "packages", "cache beta edit")
    objects: dict[str, bytes] = {}
    return _PyCacheFixture(
        old_snap=immutable_git.ImmutableGit(repository, before, runner=run_binary_process, objects=objects),
        new_snap=immutable_git.ImmutableGit(repository, after, runner=run_binary_process, objects=objects),
        owned=frozenset(str(r[f]) for r in (alpha, beta) for f in ("source", "test")),
        authored=frozenset(str(r["source"]) for r in (alpha, beta)),
    )


def test_python_comparison_parses_only_reachable_blobs_once_per_oid(repository: Path) -> None:
    fixture = _build_py_cache_fixture(repository)
    cache = rule_dependencies.DependencyCache()
    rule_dependencies.RuleDependencies(
        fixture.old_snap, fixture.authored, parser_runner=run_input_process, owned_roots=fixture.owned, cache=cache
    )
    alpha_entry = cache.python_blobs[fixture.old_snap.oid("packages/python/src/rules/alpha.py")]
    helper_entry = cache.python_blobs[fixture.old_snap.oid("packages/python/src/rules/helper.py")]
    rule_dependencies.RuleDependencies(
        fixture.new_snap, fixture.authored, parser_runner=run_input_process, owned_roots=fixture.owned, cache=cache
    )
    assert fixture.old_snap.oid("packages/python/src/rules/unrelated.py") not in cache.python_blobs
    assert cache.python_blobs[fixture.new_snap.oid("packages/python/src/rules/alpha.py")] is alpha_entry
    assert cache.python_blobs[fixture.new_snap.oid("packages/python/src/rules/helper.py")] is helper_entry
    assert fixture.new_snap.oid("packages/python/src/rules/beta.py") in cache.python_blobs


@dataclass(frozen=True, slots=True)
class _TsCacheFixture:
    before: str
    py_only_after: str
    ts_after: str


@dataclass(frozen=True, slots=True)
class _CapturedTsCompare:
    payloads: list[dict[str, dict[str, object]]]
    result: rule_changes.RuleChangeSetV1


def _build_ts_cache_fixture(repository: Path) -> _TsCacheFixture:
    alpha, beta, pyrule = _oxlint_rule(".ts", ".ts"), _oxlint_rule(".ts", ".ts"), _rule("pyrule")
    beta.update(
        key="oxlint:beta",
        id="beta",
        source="packages/typescript/src/beta.ts",
        test="packages/typescript/tests/beta.test.ts",
    )
    ts_src = repository / "packages/typescript/src"
    _write(ts_src / "helper.ts", "export const shared = 1;\n")
    _write(ts_src / "unused.ts", "export const extra = 2;\n")
    _write(ts_src / "alpha.ts", "import { shared } from './helper.js';\nexport const a = shared;\n")
    _write(ts_src / "beta.ts", "import { shared } from './helper.js';\nexport const b = shared;\n")
    _write(repository / str(alpha["test"]), "")
    _write(repository / str(beta["test"]), "")
    before = _write_revision(repository, [alpha, beta, pyrule], "ts cache baseline")
    _write(repository / str(pyrule["source"]), "PY_CHANGED = True\n")
    py_only_after = _commit(repository, "packages", "python only edit")
    _write(
        ts_src / "beta.ts",
        "import { shared } from './helper.js';\nimport { extra } from './unused.js';\nexport const b = shared + extra;\n",
    )
    ts_after = _commit(repository, "packages", "beta imports newly reachable file")
    return _TsCacheFixture(before=before, py_only_after=py_only_after, ts_after=ts_after)


def _compare_capturing_ts_payloads(repository: Path, before: str, after: str) -> _CapturedTsCompare:
    payloads: list[dict[str, dict[str, object]]] = []

    def recording_parser(argv: tuple[str, ...], *, cwd: Path, input_text: str) -> ProcessResult:
        payloads.append(json.loads(input_text))  # pyright: ignore[reportAny] -- test inspects structured JSON payload sent to frontend
        return run_input_process(argv, cwd=cwd, input_text=input_text)

    result = rule_changes.compare(repository, before=before, after=after, parser_runner=recording_parser)
    return _CapturedTsCompare(payloads=payloads, result=result)


@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_typescript_comparison_skips_second_node_run_when_ts_snapshot_unchanged(repository: Path) -> None:
    fixture = _build_ts_cache_fixture(repository)
    captured = _compare_capturing_ts_payloads(repository, fixture.before, fixture.py_only_after)
    assert captured.result["changedSelectors"] == ["python:pyrule"]
    assert len(captured.payloads) == 1


@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_typescript_comparison_reuses_cached_blobs_on_incremental_edit(repository: Path) -> None:
    fixture = _build_ts_cache_fixture(repository)
    captured = _compare_capturing_ts_payloads(repository, fixture.py_only_after, fixture.ts_after)
    assert captured.result["changedSelectors"] == ["oxlint:beta"]
    assert len(captured.payloads) == 2
    assert "packages/typescript/src/alpha.ts" in captured.payloads[1]["cached"]
    assert "packages/typescript/src/alpha.ts" not in captured.payloads[1]["sources"]
    assert "packages/typescript/src/beta.ts" in captured.payloads[1]["sources"]


def test_cyclic_python_imports_preserve_transitive_fingerprints(repository: Path) -> None:
    alpha, beta = _rule("alpha"), _rule("beta")
    package = repository / "packages/python/src/rules"
    _write(package / "__init__.py", "")
    _write(package / "alpha.py", "from .cycle_a import value_a\nRESULT = value_a\n")
    _write(package / "beta.py", "from .cycle_b import value_b\nRESULT = value_b\n")
    _write(package / "cycle_a.py", "from .cycle_b import value_b\nvalue_a = value_b\n")
    _write(package / "cycle_b.py", "from .cycle_a import value_a\nfrom .leaf import LEAF\nvalue_b = LEAF\n")
    _write(package / "leaf.py", "LEAF = 1\n")
    before = _write_revision(repository, [alpha, beta], "cycle baseline")
    _write(package / "leaf.py", "LEAF = 2\n")
    after = _commit(repository, "packages", "cycle leaf edit")
    _assert_repeatable_selectors(repository, before, after, ["python:alpha", "python:beta"])


@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_typescript_frontend_omitting_transitive_dependency_is_rejected(repository: Path) -> None:
    alpha = _oxlint_rule(".ts", ".ts")
    ts_src = repository / "packages/typescript/src"
    _write(ts_src / "helper.ts", "export const shared = 1;\n")
    _write(ts_src / "alpha.ts", "import { shared } from './helper.js';\nexport const a = shared;\n")
    _write(repository / str(alpha["test"]), "")
    revision = _write_revision(repository, [alpha], "truncated ts report baseline")

    def truncated_parser(argv: tuple[str, ...], *, cwd: Path, input_text: str) -> ProcessResult:
        result = run_input_process(argv, cwd=cwd, input_text=input_text)
        reports: dict[str, object] = json.loads(result.stdout)  # pyright: ignore[reportAny] -- simulate incomplete frontend JSON report
        reports.pop("packages/typescript/src/helper.ts", None)
        return ProcessResult(result.returncode, json.dumps(reports), result.stderr)

    with pytest.raises(ValueError, match="TypeScript frontend returned invalid module ownership map"):
        rule_changes.compare(repository, before=revision, after=revision, parser_runner=truncated_parser)


@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_commonjs_cache_roundtrip_preserves_exact_filename_resolution(repository: Path) -> None:
    alpha, ts_src = _oxlint_rule(".cjs", ".cjs"), repository / "packages/typescript/src"
    _write(ts_src / "alpha.cjs", "module.exports = require('./helper.js');\n")
    _write(ts_src / "helper.js", "module.exports = false;\n")
    _write(ts_src / "helper.ts", "export default false;\n")
    _write(repository / str(alpha["test"]), "")
    before = _write_revision(repository, [alpha], "cjs cache baseline")
    _write(ts_src / "helper.ts", "export default true;\n")
    after_ts = _commit(repository, "packages", "edit unreferenced ts sibling")
    _write(ts_src / "helper.js", "module.exports = true;\n")
    after_js = _commit(repository, "packages", "edit exact cjs target")
    assert _compare_capturing_ts_payloads(repository, before, after_ts).result["changedSelectors"] == []
    captured_js = _compare_capturing_ts_payloads(repository, after_ts, after_js)
    assert captured_js.result["changedSelectors"] == ["oxlint:alpha"]
    assert "packages/typescript/src/alpha.cjs" in captured_js.payloads[1]["cached"]


@pytest.mark.usefixtures("installed_rule_comparison_compiler")
def test_typescript_snapshot_cache_invalidates_when_new_root_joins_inventory(repository: Path) -> None:
    alpha, beta = _oxlint_rule(".ts", ".ts"), _oxlint_rule(".ts", ".ts")
    beta.update(
        key="oxlint:beta",
        id="beta",
        source="packages/typescript/src/beta.ts",
        test="packages/typescript/tests/beta.test.ts",
    )
    ts_src = repository / "packages/typescript/src"
    _write(ts_src / "alpha.ts", "export const a = 1;\n")
    _write(ts_src / "beta.ts", "import { missing } from './missing.js';\nexport const b = missing;\n")
    _write(repository / str(alpha["test"]), "")
    _write(repository / str(beta["test"]), "")
    before = _write_revision(repository, [alpha], "beta unowned")
    after = _write_revision(repository, [alpha, beta], "beta joins inventory with broken import")
    with pytest.raises(ValueError, match="missing immutable TypeScript import"):
        rule_changes.compare(repository, before=before, after=after)


def test_cached_python_data_registry_recomputes_when_authored_sources_grow(repository: Path) -> None:
    alpha, beta = _rule("alpha"), _rule("beta")
    package = repository / "packages/python/src/engine"
    alpha["source"] = "packages/python/src/engine/alpha.py"
    beta["source"] = "packages/python/src/engine/beta.py"
    _write(package / "__init__.py", "")
    _write(package / "alpha.py", "from .registry import REGISTRY\nA = REGISTRY\n")
    _write(package / "beta.py", "class Beta:\n    id = 'beta'\n")
    _write(package / "registry.py", "from .beta import Beta\nREGISTRY = {Beta.id: Beta}\n")
    before = _write_revision(repository, [alpha], "beta not yet an authored rule")
    after = _write_revision(repository, [alpha, beta], "beta becomes an authored rule with same registry blob")
    assert rule_changes.compare(repository, before=before, after=after)["changedSelectors"] == [
        "python:alpha",
        "python:beta",
    ]


def test_inspect_reports_error_level_source_and_helper_changes(repository: Path) -> None:
    entry = _rule("strict", level="error")
    entry["source"] = "packages/python/src/rules/strict.py"
    _write(repository / "packages/python/src/rules/__init__.py", "")
    _write(repository / "packages/python/src/rules/helper.py", "LIMIT = 1\n")
    _write(repository / "packages/python/src/rules/strict.py", "from .helper import LIMIT\nVALUE = LIMIT\n")
    before = _write_revision(repository, [entry], "base")
    _write(repository / "packages/python/src/rules/helper.py", "LIMIT = 2\n")
    after = _commit(repository, "packages/python/src/rules/helper.py", "widen helper")

    inspection = rule_changes.inspect(repository, before=before, after=after)

    assert inspection.error_level_impacts == (
        rule_changes.ErrorLevelRuleImpact(
            key="python:strict",
            code="SARJ999",
            source="packages/python/src/rules/strict.py",
            reasons=("error-implementation-changed",),
        ),
    )


@pytest.mark.parametrize(
    ("before_entry", "after_entry", "expected_reasons"),
    [
        pytest.param(
            _rule("strict", level="warning"),
            _rule("strict", level="error"),
            ("promoted-to-error",),
            id="promoted-warning-to-error",
        ),
        pytest.param(
            _rule("strict", level="off"),
            _rule("strict", level="error"),
            ("promoted-to-error",),
            id="promoted-off-to-error",
        ),
        pytest.param(
            {**_rule("strict", level="error"), "optionsSchema": {"type": "object"}},
            {**_rule("strict", level="error"), "optionsSchema": {"type": "object", "required": ["mode"]}},
            ("error-options-changed",),
            id="error-options-changed",
        ),
        pytest.param(
            {**_rule("strict", level="error"), "filePatterns": ["**/*.py"]},
            {**_rule("strict", level="error"), "filePatterns": ["**/*.py", "**/*.pyi"]},
            ("error-implementation-changed",),
            id="error-file-patterns-changed",
        ),
        pytest.param(
            {**_rule("strict", level="error"), "messageIds": ["problem"]},
            {**_rule("strict", level="error"), "messageIds": ["problem", "extra"]},
            ("error-implementation-changed",),
            id="error-message-ids-changed",
        ),
        pytest.param(
            {**_rule("strict", level="warning"), "optionsSchema": None},
            {**_rule("strict", level="error"), "optionsSchema": {"type": "object"}, "status": "deprecated"},
            ("promoted-to-error", "error-options-changed", "error-implementation-changed"),
            id="combined-reasons",
        ),
    ],
)
def test_inspect_classifies_error_level_policy_and_behavior_impacts(
    repository: Path,
    before_entry: dict[str, JsonValue],
    after_entry: dict[str, JsonValue],
    expected_reasons: tuple[rule_changes.ErrorLevelImpactReason, ...],
) -> None:
    before = _write_revision(repository, [before_entry], "base")
    after = _write_revision(repository, [after_entry], "candidate")

    inspection = rule_changes.inspect(repository, before=before, after=after)

    assert [impact.reasons for impact in inspection.error_level_impacts] == [expected_reasons]


def test_inspect_ignores_test_only_and_docs_only_edits_to_error_rules(repository: Path) -> None:
    strict = _rule("strict", level="error")
    before = _write_revision(repository, [strict], "base")
    _write(repository / str(strict["test"]), "# added regression test\n")
    after_test = _commit(repository, str(strict["test"]), "test only")
    docs_edit = {
        **strict,
        "summary": "Updated summary",
        "rationale": "Updated rationale",
        "remediation": "Updated remediation",
    }
    after_docs = _write_revision(repository, [docs_edit], "docs only")

    assert rule_changes.inspect(repository, before=before, after=after_test).error_level_impacts == ()
    assert rule_changes.inspect(repository, before=before, after=after_docs).error_level_impacts == ()


def test_inspect_ignores_warning_demotion_removal_and_new_error_rules(repository: Path) -> None:
    before = _write_revision(
        repository,
        [_rule("warn-rule", level="warning"), _rule("demoted", level="error"), _rule("removed", level="error")],
        "base",
    )
    warn_rule = _rule("warn-rule", level="warning")
    _write(repository / str(warn_rule["source"]), "VALUE = 2\n")
    after = _write_revision(
        repository,
        [warn_rule, _rule("demoted", level="warning"), _rule("added-error", level="error")],
        "candidate",
    )

    assert rule_changes.inspect(repository, before=before, after=after).error_level_impacts == ()


def test_inspect_isolates_sibling_rule_edits_through_package_init(repository: Path) -> None:
    alpha, beta = _rule("alpha", level="error"), _rule("beta", level="error")
    rules_dir = repository / "packages/python/src/rules"
    _write(rules_dir / "__init__.py", "from . import alpha, beta\nRULES = (alpha, beta)\n")
    _write(rules_dir / "alpha.py", "from . import RULES\nVALUE = 1\n")
    _write(rules_dir / "beta.py", "from . import RULES\nVALUE = 1\n")
    before = _write_revision(repository, [alpha, beta], "base")
    _write(rules_dir / "alpha.py", "from . import RULES\nVALUE = 2\n")
    after = _commit(repository, "packages/python/src/rules/alpha.py", "widen alpha only")

    inspection = rule_changes.inspect(repository, before=before, after=after)

    assert [impact.key for impact in inspection.error_level_impacts] == ["python:alpha"]


def test_cli_warn_error_level_changes_is_non_blocking_and_preserves_json_stdout(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    strict = _rule("strict", level="error")
    before = _write_revision(repository, [strict], "base")
    _write(repository / str(strict["source"]), "WIDENED = True\n")
    after = _commit(repository, str(strict["source"]), "widen strict rule")

    assert _changes_cli(repository, before, after, "--format", "json") == 0
    assert not capsys.readouterr().err
    assert _changes_cli(repository, before, after, "--format", "json", "--warn-error-level-changes") == 0
    warned = capsys.readouterr()
    payload: dict[str, object] = json.loads(warned.out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    assert payload["changedSelectors"] == ["python:strict"]
    assert "python:strict (SARJ999) [error-implementation-changed]" in warned.err
    assert "::warning " not in warned.err


def test_cli_warn_error_level_changes_emits_capped_github_annotations_on_stderr(
    repository: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    rules = [_rule(f"strict-{index:02d}", level="error") for index in range(12)]
    before = _write_revision(repository, rules, "base")
    for entry in rules:
        _write(repository / str(entry["source"]), "WIDENED = True\n")
    after = _commit(repository, "packages/python/src/rules", "widen twelve rules")

    status = _changes_cli(repository, before, after, "--format", "json", "--warn-error-level-changes")
    captured = capsys.readouterr()

    assert status == 0
    payload: dict[str, object] = json.loads(captured.out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    assert payload["changedSelectors"] == [f"python:strict-{index:02d}" for index in range(12)]
    assert captured.err.count("::warning file=") == 10
    assert "2 additional error-level rule annotation(s) omitted" in captured.err


def _change_rule_comparison_parser_metadata(repository: Path, case: str) -> None:
    from sarj_standards.libs.json_boundary import parse_json  # ruff: ignore[import-outside-top-level] -- fixture metadata is used only by native parser controls.

    node = repository / ".node-version"
    lock = repository / "packages/typescript/package-lock.json"
    match case:
        case "matching":
            return
        case "node":
            _write(node, "0.0.0\n")
        case "missing-node":
            node.unlink()
        case "missing-lock":
            lock.unlink()
        case "malformed-lock":
            _write(lock, "{")
        case "duplicate-lock":
            _write(lock, '{"packages":{},"packages":{}}')
        case _:
            payload = parse_json(lock.read_text())
            assert isinstance(payload, dict)
            packages = payload["packages"]
            assert isinstance(packages, dict)
            if case == "missing-runtime":
                payload["packages"] = {
                    key: value for key, value in packages.items() if key != "node_modules/@typescript/old"
                }
            else:
                cases = {
                    "package": ("node_modules/typescript", "version", "0.0.0"),
                    "runtime": ("node_modules/@typescript/old", "version", "0.0.0"),
                    "package-name": ("node_modules/typescript", "name", "other"),
                    "runtime-name": ("node_modules/@typescript/old", "name", "other"),
                }
                key, field, value = cases[case]
                package = packages[key]
                assert isinstance(package, dict)
                package[field] = value
            _write(lock, json.dumps(payload))
