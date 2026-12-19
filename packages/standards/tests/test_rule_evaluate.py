from __future__ import annotations

from dataclasses import replace
import json
from typing import TYPE_CHECKING, NamedTuple, TypeGuard, Unpack

from pydantic import JsonValue
import pytest

from sarj_standards import __version__, api
from sarj_standards.cli.main import main
from sarj_standards.libs.adoption.manifest import MANIFEST_NAME, Manifest
from sarj_standards.libs.corpus import CorpusKind, CorpusSource, snapshot
from sarj_standards.libs.diagnostics import (
    AnalysisReport,
    Completion,
    Diagnostic,
    Location,
    Position,
    Severity,
    ToolReport,
)
from sarj_standards.libs.linting import policy as lint_policy
from sarj_standards.libs.rules import RuleSelector
from sarj_standards.libs.typed_containers import is_object_mapping
from tests.manifests import make_manifest


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from tests.call_contracts import StandardsAnalyzeOptions


_SELECTOR = "python:no-string-concat-in-loop"
_ERROR_SELECTOR = "python:no-cors-wildcard-with-credentials"


class _EvaluationResult(NamedTuple):
    status: int
    payload: dict[str, JsonValue]


def _source(root: Path) -> Path:
    path = root / "app" / "render.py"
    path.parent.mkdir(parents=True)
    path.write_text(
        'def render(items):\n    result = ""\n    for item in items:\n        result += f"{item}\\n"\n    return result\n',
        encoding="utf-8",
    )
    return path


def _manifest(*, excluded: bool = False, baseline: str | None = None) -> Manifest:
    return replace(
        make_manifest(__version__),
        configs=("ruff", "pyright"),
        excluded_rules=(_SELECTOR,) if excluded else (),
        diagnostic_baseline=baseline,
    )


def _evaluate(root: Path, scope: str, capsys: pytest.CaptureFixture[str]) -> _EvaluationResult:
    status = main(
        [
            "--root",
            str(root),
            "maintain",
            "rules",
            "evaluate",
            "--rule",
            _SELECTOR,
            "--scope",
            scope,
            "--format",
            "json",
            "app/render.py",
        ]
    )
    payload: dict[str, JsonValue] = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    return _EvaluationResult(status, payload)


def _diagnostic(value: object) -> TypeGuard[dict[str, object]]:
    return is_object_mapping(value) and all(isinstance(key, str) for key in value)


def test_corpus_evaluation_runs_only_the_selected_rule(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _source(tmp_path)

    status, payload = _evaluate(tmp_path, "corpus", capsys)

    assert status == 1
    raw_diagnostics = payload["diagnostics"]
    assert isinstance(raw_diagnostics, list)
    assert len(raw_diagnostics) == 1
    diagnostic = raw_diagnostics[0]
    assert isinstance(diagnostic, dict)
    assert diagnostic["ruleId"] == "no-string-concat-in-loop"


def test_corpus_evaluation_ignores_an_incompatible_consumer_manifest(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _source(tmp_path)
    (tmp_path / MANIFEST_NAME).write_text(
        'schema = 3\nversion = "older-consumer"\nconfigs = []\n',
        encoding="utf-8",
    )

    status, payload = _evaluate(tmp_path, "corpus", capsys)

    assert status == 1
    assert payload["completion"] == "complete"
    assert payload["diagnostics"]


def test_manifest_evaluation_isolatedly_merges_public_and_private_corpora(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    public_root = tmp_path / "public"
    private_root = tmp_path / "customer"
    _source(public_root)
    _source(private_root)

    def digest(root: Path, name: str) -> str:
        source = CorpusSource(name, root, CorpusKind.LOCAL, "sha256:" + "0" * 64, ("**/*.py",))
        return snapshot(source).digest

    public = tmp_path / "corpora.toml"
    public.write_text(
        "schema = 1\n"
        "[[corpus]]\n"
        'name = "public-app"\n'
        'root = "public"\n'
        'kind = "local"\n'
        f'digest = "{digest(public_root, "public-app")}"\n'
        'include = ["**/*.py"]\n',
        encoding="utf-8",
    )
    private = tmp_path / "private.toml"
    private.write_text(
        "schema = 1\nprivate = true\n"
        "[[corpus]]\n"
        'name = "customer-app"\n'
        f'root = "{private_root}"\n'
        'kind = "local"\n'
        f'digest = "{digest(private_root, "customer-app")}"\n'
        'include = ["**/*.py"]\n',
        encoding="utf-8",
    )
    private.chmod(0o600)

    status = main(
        [
            "--root",
            str(tmp_path),
            "maintain",
            "rules",
            "evaluate",
            "--rule",
            _SELECTOR,
            "--corpus-manifest",
            str(public),
            "--private-overlay",
            str(private),
            "--format",
            "json",
        ]
    )
    payload: dict[str, object] = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.

    assert status == 1
    assert payload["files"] == 2
    diagnostics = payload["diagnostics"]
    assert isinstance(diagnostics, list)
    rendered = json.dumps(diagnostics)
    assert "public-app/app/render.py" in rendered
    assert "<private-corpus-file>" in rendered
    assert "customer-app" not in rendered
    assert str(private_root) not in rendered


def test_private_overlay_requires_a_public_manifest(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status = main(
        [
            "--root",
            str(tmp_path),
            "maintain",
            "rules",
            "evaluate",
            "--rule",
            _SELECTOR,
            "--private-overlay",
            "private.toml",
        ]
    )

    assert status == 2
    assert "requires --corpus-manifest" in capsys.readouterr().err


def test_manifest_evaluation_isolates_linter_imports_from_corpus_packages(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    public_root = tmp_path / "pydantic-source"
    shadow = public_root / "pydantic" / "__init__.py"
    shadow.parent.mkdir(parents=True)
    shadow.write_text("raise RuntimeError('corpus package must not shadow linter dependencies')\n", encoding="utf-8")
    source = CorpusSource("pydantic-source", public_root, CorpusKind.LOCAL, "sha256:" + "0" * 64, ("**/*.py",))
    manifest = tmp_path / "corpora.toml"
    manifest.write_text(
        "schema = 1\n"
        "[[corpus]]\n"
        'name = "pydantic-source"\n'
        'root = "pydantic-source"\n'
        'kind = "local"\n'
        f'digest = "{snapshot(source).digest}"\n'
        'include = ["**/*.py"]\n',
        encoding="utf-8",
    )

    status = main(
        [
            "--root",
            str(tmp_path),
            "maintain",
            "rules",
            "evaluate",
            "--rule",
            _SELECTOR,
            "--corpus-manifest",
            str(manifest),
            "--format",
            "json",
        ]
    )

    assert status == 0
    payload: dict[str, object] = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    assert payload["files"] == 1


def test_text_evaluation_summarizes_per_rule_findings_and_next_step(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _source(tmp_path)

    status = main(
        [
            "--root",
            str(tmp_path),
            "maintain",
            "rules",
            "evaluate",
            "--rule",
            _SELECTOR,
            "--format",
            "text",
            "app/render.py",
        ]
    )
    output = capsys.readouterr().out

    assert status == 1
    assert f"  {_SELECTOR}: 1 finding" in output
    assert "next: review these findings for false positives" in output
    assert f"code-standards maintain rules stage-warning {_SELECTOR}" in output


def test_observe_rejects_a_rule_that_is_not_warning_stage(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _source(tmp_path)
    (tmp_path / MANIFEST_NAME).write_text(_manifest().render(), encoding="utf-8")

    status = main(
        [
            "--root",
            str(tmp_path),
            "observe",
            "--rule",
            _ERROR_SELECTOR,
            "--format",
            "json",
            "app/render.py",
        ]
    )
    captured = capsys.readouterr()

    assert status == 2
    assert "warning-stage rules only" in captured.err
    assert f"next: code-standards maintain rules stage-warning {_ERROR_SELECTOR}" in captured.err


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (("observe", "--help"), "findings with exit 0"),
        (("maintain", "rules", "evaluate", "--help"), "findings exit 1"),
    ],
)
def test_selected_rule_help_explains_exit_semantics(
    argv: tuple[str, ...],
    expected: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit, match="0"):
        main(list(argv))

    assert expected in capsys.readouterr().out


def test_warning_lifecycle_is_nonblocking_but_observable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _source(tmp_path)
    (tmp_path / MANIFEST_NAME).write_text(_manifest().render(), encoding="utf-8")
    configs = tmp_path / "configs"
    configs.mkdir()
    (tmp_path / "schemas").mkdir()
    (tmp_path / "schemas/rule-catalog.v1.json").write_text(
        json.dumps({"schemaVersion": 1, "rules": [{"key": _SELECTOR, "defaultLevel": "warning"}]}),
        encoding="utf-8",
    )
    lint_policy.warning_selectors.cache_clear()
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolated warning-policy lookup is the behavior under test.
        lint_policy, "CONFIGS_DIR", configs
    )
    warning_selector = RuleSelector.parse(_SELECTOR)
    assert lint_policy.warning_selectors() == frozenset({warning_selector})

    corpus_status, corpus = _evaluate(tmp_path, "corpus", capsys)
    effective_status, effective = _evaluate(tmp_path, "effective", capsys)
    observe_status = main(
        ["--root", str(tmp_path), "observe", "--rule", _SELECTOR, "--format", "json", "app/render.py"]
    )
    observed: dict[str, object] = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.

    effective_diagnostics = effective["diagnostics"]
    corpus_diagnostics = corpus["diagnostics"]
    assert isinstance(effective_diagnostics, list)
    assert isinstance(corpus_diagnostics, list)
    corpus_items: list[JsonValue] = corpus_diagnostics
    effective_items: list[JsonValue] = effective_diagnostics
    corpus_diagnostic = corpus_items[0]
    effective_diagnostic = effective_items[0]
    assert _diagnostic(corpus_diagnostic)
    assert _diagnostic(effective_diagnostic)
    assert corpus_diagnostic["severity"] == "error"
    assert corpus_status == 1
    assert effective_diagnostic["severity"] == "warning"
    assert effective_status == 0
    assert observe_status == 0
    assert isinstance(observed["diagnostics"], list)
    diagnostics: list[object] = observed["diagnostics"]  # pyright: ignore[reportUnknownVariableType] -- the fixture validates this decoded collection's runtime shape before asserting its contents.
    assert len(diagnostics) == 1
    lint_policy.warning_selectors.cache_clear()


def test_corpus_ignores_rule_exclusion_while_policy_honors_it(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _source(tmp_path)
    (tmp_path / MANIFEST_NAME).write_text(_manifest(excluded=True).render(), encoding="utf-8")

    corpus_status, corpus = _evaluate(tmp_path, "corpus", capsys)
    policy_status, policy = _evaluate(tmp_path, "effective", capsys)

    assert corpus_status == 1
    assert corpus["diagnostics"]
    assert policy_status == 0
    assert policy["diagnostics"] == []


def test_corpus_ignores_diagnostic_baseline(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _source(tmp_path)
    baseline = tmp_path / "diagnostic-baseline.json"
    baseline.write_text('{"schemaVersion":1,"diagnostics":[]}\n', encoding="utf-8")
    (tmp_path / MANIFEST_NAME).write_text(_manifest(baseline=baseline.name).render(), encoding="utf-8")

    status, payload = _evaluate(tmp_path, "corpus", capsys)

    assert status == 1
    assert payload["diagnostics"]


def test_evaluate_rejects_unknown_selector(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _source(tmp_path)

    status = main(
        [
            "--root",
            str(tmp_path),
            "maintain",
            "rules",
            "evaluate",
            "--rule",
            "python:not-real",
            "app/render.py",
        ]
    )

    assert status == 2
    payload: dict[str, object] = json.loads(capsys.readouterr().out)  # pyright: ignore[reportAny] -- inspect the stdlib decoder's untyped JSON payload before asserting the serialized contract.
    assert payload["completion"] == "failed"


@pytest.mark.parametrize(
    ("selector", "sources"),
    [
        ("python:no-print", ("python", "sarj-python-lint")),
        ("sql:no-select-star", ("sql", "sarj-sql-lint")),
        ("iac:no-comment-cruft", ("iac", "sarj-iac-lint")),
        ("text:no-comment-cruft", ("text", "sarj-text-lint")),
        ("oxlint:no-explicit-any", ("oxlint", "eslint")),
        ("checkov:CKV_AWS_20", ("checkov",)),
        ("zizmor:dangerous-triggers", ("zizmor",)),
    ],
)
def test_text_evaluation_counts_declared_engines_and_native_aliases(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    selector: str,
    sources: tuple[str, ...],
) -> None:
    selected = RuleSelector.parse(selector)
    findings = tuple(
        Diagnostic(
            source=source,
            code=selected.native_rule_id,
            rule_id=selected.native_rule_id if index else None,
            message="selected finding",
            severity=Severity.ERROR,
            location=Location("input.py", Position(index, 0, index * 12)),
        )
        for index, source in enumerate(sources)
    )
    unrelated = Diagnostic(
        source=sources[0],
        code=selected.native_rule_id,
        rule_id="unrequested-rule",
        message="unrelated finding",
        severity=Severity.ERROR,
        location=Location("input.py", Position(3, 0, 36)),
    )
    report = AnalysisReport.from_tools(
        tmp_path,
        (
            ToolReport("first", Completion.COMPLETE, diagnostics=findings[:1]),
            ToolReport("second", Completion.COMPLETE, diagnostics=(*findings[1:], unrelated)),
        ),
    )

    def analyze(
        _self: api.Standards,
        paths: Sequence[str] | None = None,  # ruff: ignore[unused-function-parameter] -- matches Standards.analyze.
        **kwargs: Unpack[StandardsAnalyzeOptions],  # ruff: ignore[unused-function-parameter] -- matches Standards.analyze.
    ) -> AnalysisReport:
        return report

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- intercept the CLI's fixed analyzer lookup to supply typed backend reports.
        api.Standards, "analyze", analyze
    )

    assert (
        main(
            [
                "--root",
                str(tmp_path),
                "maintain",
                "rules",
                "evaluate",
                "--rule",
                selector,
                "--rule",
                selector,
                "--format",
                "text",
                "input.py",
            ]
        )
        == 1
    )
    output = capsys.readouterr().out
    noun = "finding" if len(findings) == 1 else "findings"
    assert output.splitlines().count(f"  {selector}: {len(findings)} {noun}") == 1
    assert f"code-standards maintain rules stage-warning {selector}" in output


def test_rule_summary_reports_zero_counts_in_selector_order(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "input.py").write_text("value = 1\n", encoding="utf-8")

    status = main(
        [
            "--root",
            str(tmp_path),
            "maintain",
            "rules",
            "evaluate",
            "--rule",
            _SELECTOR,
            "--rule",
            _ERROR_SELECTOR,
            "--rule",
            _SELECTOR,
            "--format",
            "text",
            "input.py",
        ]
    )
    output = capsys.readouterr().out

    assert status == 0
    lines = output.splitlines()
    summary = lines.index("calibration summary:")
    assert lines[summary : summary + 3] == [
        "calibration summary:",
        f"  {_ERROR_SELECTOR}: 0 findings",
        f"  {_SELECTOR}: 0 findings",
    ]
    assert f"code-standards maintain rules stage-warning {_ERROR_SELECTOR}" in output
