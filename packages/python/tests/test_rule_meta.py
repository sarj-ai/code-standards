from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import re
import subprocess
from typing import TYPE_CHECKING
import warnings

import pytest
from sarj_rule_contracts import relative_path
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, ExampleOutcome, Rule, RuleExample, Severity
from sarj_python_lint.rules import REGISTRY


if TYPE_CHECKING:
    from sarj_rule_contracts import RuleId


_REPO_ROOT = Path(__file__).resolve().parents[3]

_CODE_RE = re.compile(r"^SARJ\d{3}$")

_CODE_IN_TEXT_RE = re.compile(r"SARJ\d{3}")

_LEDGER_PATH = Path(__file__).parent / "code_ledger.json"

_RULES_DIR = "packages/python/src/sarj_python_lint/rules"

_AUTHORED_EXAMPLES = tuple(
    (rule_id, example_id, example)
    for rule_id, rule in sorted(REGISTRY.items())
    for documentation in (rule.documentation,)
    if documentation is not None
    for example_id, example in documentation.examples.items()
)

_PUBLIC_MATCH_SEVERITIES: dict[tuple[str, str], Severity] = {
    ("no-nullable-tenant-scope", "tenant-filter-dropped-for-empty-list"): Severity.WARNING,
    ("no-unnecessary-docstring", "fixture-hands-over-class"): Severity.WARNING,
    ("no-state-dependent-nullable", "repeated-presence-guard"): Severity.WARNING,
    ("prefer-model-validate-json", "request-json-uncaught-decode-error"): Severity.WARNING,
    ("no-permissive-pydantic-input-config", "imported-body-model"): Severity.WARNING,
    ("require-constrained-api-integer", "history-limit-without-maximum"): Severity.WARNING,
    ("no-state-dependent-nullable", "repeated-accessor"): Severity.WARNING,
    ("no-vague-suppression-description", "edit-story-reason"): Severity.WARNING,
    ("no-nullable-collaborator", "function-always-passed"): Severity.WARNING,
    ("no-unobserved-task-exception", "gathered-without-reading"): Severity.WARNING,
    ("no-unobserved-task-exception", "shielded-inline-coroutine"): Severity.WARNING,
    ("no-invalid-pydantic-bypass", "unchecked-mapping-payloads"): Severity.WARNING,
    ("no-discarded-validation-result", "discarded-flag"): Severity.WARNING,
    ("no-discarded-validation-result", "result-nobody-reads"): Severity.WARNING,
    ("no-discarded-validation-result", "same-result-on-every-path"): Severity.WARNING,
    ("store-get-delegates-to-bulk-read", "duplicate-named-query"): Severity.WARNING,
    ("no-repeated-structured-string-literal", "repeated-sql-across-modules"): Severity.WARNING,
    ("no-repeated-structured-string-literal", "repeated-sql-with-other-spacing"): Severity.WARNING,
    ("no-redeclared-shared-constant", "copied-regex"): Severity.WARNING,
    ("no-redeclared-shared-constant", "copied-table"): Severity.WARNING,
    ("require-total-enum-mapping", "str-keyed-refusals"): Severity.WARNING,
    ("duplicate-module-helper", "copied-price-label"): Severity.WARNING,
    ("prefer-injected-service", "constructs-contract-implementation"): Severity.WARNING,
    ("no-raising-abc-method-without-abstractmethod", "stand-in-body"): Severity.WARNING,
    ("prefer-nominal-route-parameter", "repeated-uuid-rendering"): Severity.WARNING,
    ("store-get-delegates-to-bulk-read", "duplicate-insert"): Severity.WARNING,
    ("prefer-module-level-constant", "pattern-looked-up-in-loop"): Severity.WARNING,
    ("prefer-match-value-dispatch", "finite-format-partition"): Severity.WARNING,
    ("prefer-nominal-id-types", "established-string-domain"): Severity.WARNING,
    ("pytest-test-size-budget", "branching-on-a-parameter"): Severity.WARNING,
    ("pytest-test-size-budget", "loop-hides-later-cases"): Severity.WARNING,
    ("pytest-test-size-budget", "suppressed-assertion"): Severity.WARNING,
    ("prefer-nominal-id-types", "consensus-field-type"): Severity.WARNING,
    ("prefer-match-type-dispatch", "reuse-or-construct-normalization"): Severity.WARNING,
    ("prefer-match-type-dispatch", "single-optional-update-match"): Severity.WARNING,
    ("prefer-match-type-dispatch", "single-type-checks"): Severity.WARNING,
    ("prefer-or-pattern", "separated-match-arms"): Severity.WARNING,
    ("prefer-str-enum", "compared-record-field"): Severity.WARNING,
    ("prefer-typed-settings-field", "enum-default-erased"): Severity.WARNING,
    ("prefer-typed-settings-field", "unbounded-model-measurement"): Severity.WARNING,
    ("prefer-typed-settings-field", "raw-token-default"): Severity.WARNING,
    ("prefer-typed-settings-field", "raw-dataclass-token-default"): Severity.WARNING,
    ("prefer-typed-settings-field", "function-lifetime-domain-missing"): Severity.WARNING,
    ("prefer-semantic-temporal-types", "numeric-settings-instant"): Severity.WARNING,
    ("prefer-semantic-temporal-types", "constant-hides-its-unit"): Severity.WARNING,
    ("prefer-semantic-temporal-types", "sleep-parameter-hides-unit"): Severity.WARNING,
    ("prefer-semantic-temporal-types", "attribute-drops-the-unit"): Severity.WARNING,
    ("prefer-semantic-temporal-types", "result-hides-its-unit"): Severity.WARNING,
    ("prefer-semantic-temporal-types", "parameter-becomes-timedelta"): Severity.WARNING,
    ("prefer-semantic-temporal-types", "deadline-is-a-duration"): Severity.WARNING,
    ("require-pydantic-for-mapping-shape", "sdk-metadata-condition"): Severity.WARNING,
    ("require-pydantic-for-mapping-shape", "http-header-coercion"): Severity.WARNING,
    ("require-pydantic-for-mapping-shape", "opaque-get"): Severity.WARNING,
    ("require-pydantic-for-mapping-shape", "per-key-decode"): Severity.WARNING,
    ("require-pydantic-for-mapping-shape", "unchecked-json"): Severity.WARNING,
    ("require-pydantic-for-mapping-shape", "imported-parser-contract"): Severity.WARNING,
    ("require-pydantic-for-mapping-shape", "opaque-json-field-shape"): Severity.WARNING,
    ("require-pydantic-for-mapping-shape", "manual-mapping-shape"): Severity.WARNING,
    ("require-pydantic-for-mapping-shape", "iterated-environment-fields"): Severity.WARNING,
    ("require-pydantic-for-mapping-shape", "iterated-connection-options"): Severity.WARNING,
    ("fastapi-explicit-openapi-contract", "missing-operation-metadata"): Severity.WARNING,
    ("fastapi-explicit-openapi-contract", "schema-erasing-response"): Severity.WARNING,
    ("fastapi-explicit-openapi-contract", "unannotated-record-response"): Severity.WARNING,
    ("fastapi-explicit-openapi-contract", "duplicate-operation-id"): Severity.WARNING,
    ("no-none-passthrough-parameter", "returns-on-none"): Severity.WARNING,
    ("no-transport-error-text-in-log", "wraps-websocket-error-text"): Severity.WARNING,
    ("prefer-pytest-dependency-fixtures", "repeated-service-subject"): Severity.WARNING,
    ("prefer-pytest-dependency-fixtures", "bypassed-probe-factory"): Severity.WARNING,
    ("prefer-pytest-dependency-fixtures", "helper-function-collaborator"): Severity.WARNING,
    ("prefer-pytest-dependency-fixtures", "duplicate-supplied-store"): Severity.WARNING,
    ("prefer-pytest-dependency-fixtures", "constructed-collaborator"): Severity.WARNING,
    ("prefer-pytest-dependency-fixtures", "unrequested-plugin-collaborator"): Severity.WARNING,
    ("no-validation-error-text-in-log", "logs-error-text"): Severity.WARNING,
    ("prefer-required-constructor-parameters", "defaulted-choice"): Severity.WARNING,
    ("prefer-required-constructor-parameters", "nullable-constructed-fallback"): Severity.WARNING,
    ("prefer-pydantic-model-assertion", "identity-fields"): Severity.WARNING,
    ("prefer-collection-comprehension", "boolean-flag-search-loop"): Severity.WARNING,
    ("prefer-collection-comprehension", "counting-accumulator-loop"): Severity.WARNING,
    ("prefer-defaultdict", "manual-frequency-counter"): Severity.WARNING,
    ("prefer-defaultdict", "set-grouping"): Severity.WARNING,
    ("require-explicit-service-contract", "postgres-pool-without-contract"): Severity.WARNING,
}

_RENAMED_RULES = {
    "defect-xfail-requires-explicit-strict": (
        "SARJ046",
        ("xfail-requires-strict", "defect-xfail-requires-strict"),
    ),
    "fastapi-explicit-openapi-contract": ("SARJ094", ("fastapi-openapi-contract",)),
    "no-generic-single-export-module": ("SARJ022", ("single-public-export",)),
    "named-record-at-boundaries": (
        "SARJ008",
        ("named-fixed-record-return", "pydantic-at-boundaries"),
    ),
    "no-any-mapping-types": ("SARJ447", ("no-vague-annotations",)),
    "no-analytical-aggregation-in-postgres-store": ("SARJ020", ("no-aggregation-in-store-query",)),
    "no-copied-inherited-docstring": ("SARJ084", ("duplicated-override-docstring",)),
    "no-delete-statement": ("SARJ442", ("no-deleted-only-override-parameter",)),
    "no-positional-tuple-record": ("SARJ026", ("prefer-namedtuple-over-tuple-return",)),
    "no-positional-psycopg-row-escape": ("SARJ414", ("require-validated-row-factory",)),
    "no-psycopg-execution-outside-injected-owner": ("SARJ415", ("sql-requires-injected-pool-owner",)),
    "no-raw-source-text-test-oracle": ("SARJ402", ("source-coupled-test",)),
    "no-repeated-test-body": ("SARJ066", ("duplicate-test-body",)),
    "no-repeated-structured-string-literal": ("SARJ024", ("no-repeated-string-literal",)),
    "no-restated-closed-domain-description": ("SARJ423", ("no-redundant-literal-description",)),
    "no-string-concat-in-loop": ("SARJ002", ("inefficient-string-concat-in-loop",)),
    "opaque-parametrize-case-needs-id": ("SARJ042", ("parametrize-case-needs-id",)),
    "prefer-match-none-check": ("SARJ589", ("prefer-walrus-none-guard",)),
    "pytest-fixture-returns-bare-tuple": ("SARJ044", ("fixture-returns-bare-tuple",)),
    "repeated-kwarg-heavy-call-in-test": ("SARJ045", ("kwarg-heavy-construction-in-test",)),
    "store-get-delegates-to-bulk-read": ("SARJ421", ("get-delegates-to-get-many",)),
    "require-keyword-only-swap-prone-params": ("SARJ034", ("kwonly-same-type-params",)),
    "timestamp-order-requires-tiebreaker": ("SARJ407", ("created-at-order-requires-tiebreaker",)),
}


def _ledger() -> dict[str, tuple[str, ...] | None]:
    raw: object = json.loads(  # pyright: ignore[reportAny] — json.loads is an untyped boundary; narrowed below
        _LEDGER_PATH.read_text(encoding="utf-8")
    )
    assert isinstance(raw, dict), (
        "code_ledger.json must map SARJ### to null, one rule id, or an ordered rule-id history"
    )
    entries: dict[str, tuple[str, ...] | None] = {}
    raw_items: list[tuple[object, object]] = list(raw.items())  # pyright: ignore[reportUnknownArgumentType] -- inspect dynamically loaded registry entries before validating their metadata.
    for code, value in raw_items:
        assert isinstance(code, str), f"ledger key {code!r} is not a string"
        assert _CODE_RE.match(code), f"ledger key {code!r} is not a SARJ### code"
        if value is None:
            entries[code] = None
            continue
        if isinstance(value, str):
            entries[code] = (value,)
            continue
        assert isinstance(value, list), f"ledger[{code}] rename history must be an array"
        assert value, f"ledger[{code}] rename history must not be empty"
        history_items: list[str] = []
        for rule_id in value:  # pyright: ignore[reportUnknownVariableType] -- inspect dynamically loaded registry entries before validating their metadata.
            assert isinstance(rule_id, str), f"ledger[{code}] rename history must contain rule ids"
            assert rule_id, f"ledger[{code}] rename history must not contain empty ids"
            history_items.append(rule_id)
        history = tuple(history_items)
        assert len(history) == len(set(history)), f"ledger[{code}] rename history repeats an id"
        entries[code] = history
    return entries


def _git(*args: str) -> str:
    try:
        done = subprocess.run(
            ("git", "-C", str(_REPO_ROOT), *args),
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:  # pragma: no cover — environment, not logic
        pytest.skip(f"git history unavailable ({exc}); this gate needs a full clone")
    return done.stdout


def _deleted_rule_modules() -> dict[str, str]:
    assert _git("rev-parse", "--is-shallow-repository").strip() == "false", (
        "this gate reads deleted rule modules out of git history; check out with fetch-depth: 0"
    )

    log = _git(
        "log",
        "--no-renames",
        "--diff-filter=D",
        "--name-only",
        "--format=%x00%H",
        "HEAD",
        "--",
        _RULES_DIR,
    )
    deleted: dict[str, str] = {}
    commit = ""
    for raw_line in log.splitlines():
        line = raw_line.strip()
        if line.startswith("\x00"):
            commit = line[1:]
            continue
        stem = line.rsplit("/", maxsplit=1)[-1]
        if not line.endswith(".py") or stem.startswith("_"):
            continue
        if found := _CODE_IN_TEXT_RE.search(_git("show", f"{commit}^:{line}")):
            deleted[found.group(0)] = stem[: -len(".py")]
    return deleted


@pytest.mark.parametrize("rule_id", sorted(REGISTRY))
def test_rule_has_self_documenting_meta(rule_id: RuleId) -> None:
    cls = REGISTRY[rule_id]
    assert issubclass(cls, Rule)

    assert cls.id == rule_id, f"REGISTRY key {rule_id!r} != cls.id {cls.id!r}"
    assert cls.id, f"{rule_id}: empty id"
    assert cls.id.replace("-", "").replace("_", "").isalnum(), f"{rule_id}: id must be kebab/snake-case, got {cls.id!r}"

    assert cls.code, f"{rule_id}: missing code"
    assert _CODE_RE.match(cls.code), f"{rule_id}: code {cls.code!r} must be SARJ + exactly three digits"

    assert cls.description, f"{rule_id}: empty description"
    assert len(cls.description) >= 10, f"{rule_id}: description too short ({cls.description!r})"


@pytest.mark.parametrize("rule_id", sorted(REGISTRY))
def test_every_rule_has_an_examples_module(rule_id: RuleId) -> None:
    cls = REGISTRY[rule_id]
    examples = _REPO_ROOT / cls.examples_path()
    assert examples.is_file(), (
        f"{rule_id}: no examples module at {cls.examples_path()}. Every rule's examples live at "
        f"tests/rules/test_<module>.py, derived from the rule's module name — create it, or rename "
        f"the rule module to match its tests."
    )
    assert examples.stat().st_size > 0, f"{rule_id}: {cls.examples_path()} is empty"


def test_registry_keys_match_class_ids() -> None:
    for key, cls in REGISTRY.items():
        assert key == cls.id, f"REGISTRY[{key!r}].id = {cls.id!r} (mismatch)"


def test_renamed_rules_keep_codes_but_do_not_resolve_old_ids() -> None:
    ledger = _ledger()
    for new_id, (code, old_ids) in _RENAMED_RULES.items():
        assert new_id in REGISTRY
        assert set(old_ids).isdisjoint(REGISTRY)
        assert REGISTRY[new_id].code == code
        documentation = REGISTRY[new_id].documentation
        assert documentation is not None
        assert set(old_ids).issubset(documentation.aliases)
        assert ledger[code] == (*old_ids, new_id)


def test_every_rule_has_valid_source_owned_documentation() -> None:
    missing = sorted(rule_id for rule_id, cls in REGISTRY.items() if cls.documentation is None)
    assert not missing, f"rules missing source-owned documentation: {', '.join(missing)}"

    documented = {rule_id: cls.native_spec() for rule_id, cls in REGISTRY.items()}

    for rule_id, spec in documented.items():
        assert spec is not None
        assert spec.key == f"python:{rule_id}"
        assert spec.rule_id == rule_id
        assert spec.code == REGISTRY[rule_id].code
        assert spec.summary == REGISTRY[rule_id].description
        assert {example.outcome for example in spec.public_examples.values()} == {"match", "no-match"}

    for (rule_id, example_id), expected_severity in _PUBLIC_MATCH_SEVERITIES.items():
        spec = documented[rule_id]
        assert spec is not None
        assert spec.default_level is Severity.ERROR
        assert example_id in spec.public_examples, f"{rule_id}:{example_id}: severity oracle must name a public example"
        assert spec.public_examples[example_id].outcome is ExampleOutcome.MATCH
        assert expected_severity is Severity.WARNING


@pytest.mark.parametrize(
    ("rule_id", "example_id", "example"),
    _AUTHORED_EXAMPLES,
    ids=tuple(f"{rule_id}:{example_id}" for rule_id, example_id, _ in _AUTHORED_EXAMPLES),
)
def test_authored_example_files_compile_as_python(rule_id: RuleId, example_id: str, example: RuleExample) -> None:
    for name, source in example.files.items():
        if name.endswith(".py"):
            try:
                compile(  # sarj-noqa: SARJ557 -- Compile reviewed fixtures to validate compiler behavior and transformation equivalence.
                    source, name, "exec", dont_inherit=True
                )
            except SyntaxError as error:
                pytest.fail(f"{rule_id}:{example_id}:{name}: invalid Python example: {error}")


@pytest.mark.parametrize("rule_id", sorted(REGISTRY))
def test_all_authored_examples_execute_the_native_contract(rule_id: RuleId) -> None:
    verify_native_rule(REGISTRY[rule_id], analyze)


def _warning_python_rule_ids() -> set[str]:
    return {
        rule_id
        for rule_id, rule in REGISTRY.items()
        if rule.documentation is not None and rule.documentation.default_level is Severity.WARNING
    }


def _analyze_example(rule_id: RuleId, example: RuleExample, root: Path) -> list[Diagnostic]:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").touch(exist_ok=True)
    paths: list[Path] = []
    for name, source in example.files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
        if target.suffix == ".py":
            paths.append(target)
    focus = root / example.focus_path
    code = REGISTRY[rule_id].code
    return [
        diagnostic
        for diagnostic in analyze([rule_id], paths, root=root)
        if diagnostic.path == focus and diagnostic.code == code
    ]


@pytest.mark.parametrize("rule_id", sorted(REGISTRY))
def test_example_source_quoted_as_data_is_not_executed(rule_id: RuleId, tmp_path: Path) -> None:
    documentation = REGISTRY[rule_id].documentation
    assert documentation is not None
    for example_id, example in documentation.examples.items():
        files = {**example.files, example.focus_path: f"_source_example = {example.focus_source!r}\n"}
        quoted = replace(example, files=files, outcome=ExampleOutcome.NO_MATCH, expected_count=0)
        findings = _analyze_example(rule_id, quoted, tmp_path / example_id)
        assert findings == [], f"{rule_id}:{example_id}: example data was treated as executable source"


@pytest.mark.parametrize("rule_id", sorted(REGISTRY.keys() - _warning_python_rule_ids()))
def test_error_level_python_rules_emit_blocking_public_examples(tmp_path: Path, rule_id: RuleId) -> None:
    examples = {
        example_id: example
        for example_id, example in REGISTRY[rule_id].public_examples().items()
        if example.outcome is ExampleOutcome.MATCH
    }
    assert examples, f"{rule_id}: no published rejecting example to test severity"
    assert any((rule_id, example_id) not in _PUBLIC_MATCH_SEVERITIES for example_id in examples), (
        f"{rule_id}: no blocking public match example"
    )
    for example_id, example in examples.items():
        findings = _analyze_example(rule_id, example, tmp_path.parent / "error-examples" / rule_id / example_id)
        assert len(findings) == example.expected_count, f"{rule_id}:{example_id}"
        expected_severity = _PUBLIC_MATCH_SEVERITIES.get((rule_id, example_id), Severity.ERROR)
        assert all(diagnostic.severity is expected_severity for diagnostic in findings), (
            f"{rule_id}:{example_id}: expected {expected_severity.value} diagnostics"
        )
        if expected_severity is Severity.WARNING and not example.fixed_files:
            assert all(diagnostic.fixes == () for diagnostic in findings)


def test_rule_examples_are_private_by_default_path_aware_and_multi_file() -> None:
    example = RuleExample(
        title="Cross-module fixture",
        outcome=ExampleOutcome.NO_MATCH,
        files={"app/service.py": "from .types import Item\n", "app/types.py": "class Item: ...\n"},
        focus_path="app/service.py",
        expected_count=0,
    )

    assert example.public is False
    assert example.focus_path == "app/service.py"
    assert len(example.files) == 2


@pytest.mark.parametrize("path", ["/private/source.py", "../outside.py", "app/../../outside.py"])
def test_rule_example_files_reject_unsafe_paths(path: str) -> None:
    with pytest.raises(ValueError, match="safe relative paths"):
        relative_path(path)


def test_no_two_rules_share_a_code() -> None:
    seen: dict[str, str] = {}
    collisions: list[str] = []
    for rule_id in sorted(REGISTRY):
        code = REGISTRY[rule_id].code
        if code in seen:
            collisions.append(f"{code}: {seen[code]} and {rule_id}")
        else:
            seen[code] = rule_id
    assert not collisions, (
        "duplicate SARJ codes: "
        + "; ".join(collisions)
        + ". Two branches most likely each claimed the next free code against different bases — "
        "renumber the newer rule and check rules/_registry.py's retired-codes comment for the "
        "true high-water mark."
    )


def test_no_rule_reuses_a_retired_code() -> None:
    ledger = _ledger()
    reused: list[str] = []
    for rule_id, cls in REGISTRY.items():
        history = ledger.get(cls.code)
        if history is not None and history[-1] != rule_id:
            reused.append(f"{cls.code} last belonged to {history!r}, now claimed by {rule_id!r}")
    reused.sort()
    assert not reused, (
        "rule(s) claim a retired code:\n  "
        + "\n  ".join(reused)
        + f"\nA `# sarj-noqa: <code>` written for the old rule would silently suppress the new "
        f"one. Take the next unallocated code instead: SARJ{max(int(c[4:]) for c in ledger) + 1:03d}."
    )


def test_every_live_rule_is_in_the_code_ledger() -> None:
    ledger = _ledger()
    missing = sorted(f"{cls.code} ({rule_id})" for rule_id, cls in REGISTRY.items() if cls.code not in ledger)
    assert not missing, (
        f"rule(s) hold a code with no ledger entry: {missing}. Add "
        f'`"<code>": "<rule-id>"` to {_LEDGER_PATH.name} — it is what stops the code being '
        "recycled after the rule is deleted."
    )


def test_ledger_covers_every_deleted_rule_module() -> None:
    ledger = _ledger()
    unrecorded = sorted(
        f"{code} ({stem}) deleted from {_RULES_DIR}"
        for code, stem in _deleted_rule_modules().items()
        if code not in ledger
    )
    assert not unrecorded, (
        "git history has rule modules whose codes the ledger never recorded:\n  "
        + "\n  ".join(unrecorded)
        + f"\nAdd them to {_LEDGER_PATH.name}. A code that held a shipped rule must stay burned."
    )


def test_reports_whether_history_can_still_corroborate_the_ledger() -> None:
    deleted = _deleted_rule_modules()
    recorded = len(_ledger())

    if not deleted and recorded:
        warnings.warn(
            f"history corroborates 0 of {recorded} ledger entries: `git log --diff-filter=D` "
            f"over {_RULES_DIR} is empty at {_git('rev-parse', '--short', 'HEAD').strip()}. "
            "The subset gate still catches a NEW deletion that forgets its entry; it cannot "
            "re-derive the existing ones. Expected after a history rewrite — investigate if "
            "the history was not rewritten.",
            stacklevel=1,
        )

    assert recorded > 0, f"{_LEDGER_PATH.name} is empty, so no code is burned and any code can be reused."
