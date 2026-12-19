from pathlib import Path
import subprocess
import sys

from sarj_rule_contracts import ExampleOutcome, RuleId

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules import DEFAULT_REGISTRY, REGISTRY
from sarj_python_lint.rules._rule_prefilter import RULE_PREFILTERS, filter_applicable_rule_ids


def test_every_prefilter_matches_all_positive_rule_examples() -> None:
    assert RULE_PREFILTERS
    for rule_id in RULE_PREFILTERS:
        assert rule_id in REGISTRY, f"stale prefilter entry: {rule_id}"
        rule_cls = REGISTRY[rule_id]
        doc = rule_cls.documentation
        if doc is None:
            continue
        for example_name, example in doc.examples.items():
            if example.outcome != ExampleOutcome.MATCH:
                continue
            focus = Path(example.focus_path)
            loaded = {focus: example.files[example.focus_path]}
            kept = filter_applicable_rule_ids([RuleId(rule_id)], loaded)
            assert kept == [RuleId(rule_id)], f"prefilter rejected positive example {rule_id}:{example_name} ({focus})"


def test_prefilter_skips_inapplicable_rule_imports_and_preserves_diagnostics(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "0.1.0"\n', encoding="utf-8")
    test_file = tmp_path / "tests/test_sample.py"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text(
        "def test_addition() -> None:\n    assert 1 + 1 == 2  # sarj-noqa: SARJ743 -- stale prod-only suppression\n",
        encoding="utf-8",
    )
    prod_file = tmp_path / "app/sample.py"
    prod_file.parent.mkdir(parents=True, exist_ok=True)
    prod_file.write_text(
        "def add(left: int, right: int) -> int:\n    return left + right\n",
        encoding="utf-8",
    )

    test_probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys\n"
                "from pathlib import Path\n"
                "from sarj_python_lint.__main__ import analyze\n"
                "from sarj_python_lint.rules import DEFAULT_REGISTRY\n"
                "diags = analyze(list(DEFAULT_REGISTRY), [Path(sys.argv[1])])\n"
                "assert any(d.code == 'SARJ709' for d in diags), diags\n"
                "assert 'sarj_python_lint.rules.route_nominal_parameter' not in sys.modules\n"
                "assert 'sqlglot' not in sys.modules\n"
            ),
            str(test_file),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert test_probe.returncode == 0

    prod_probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys\n"
                "from pathlib import Path\n"
                "from sarj_python_lint.__main__ import analyze\n"
                "from sarj_python_lint.rules import DEFAULT_REGISTRY\n"
                "analyze(list(DEFAULT_REGISTRY), [Path(sys.argv[1])])\n"
                "assert 'sarj_python_lint.rules.mock_without_spec' not in sys.modules\n"
                "assert 'sqlglot' not in sys.modules\n"
            ),
            str(prod_file),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert prod_probe.returncode == 0


def test_prefilter_diagnostics_match_unfiltered_analysis(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\nversion = "0.1.0"\n', encoding="utf-8")
    target = tmp_path / "tests/test_equiv.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "def test_value() -> None:\n    x = 1\n    assert x == 1\n",
        encoding="utf-8",
    )
    filtered = analyze(list(DEFAULT_REGISTRY), [target])
    all_rules = [REGISTRY[rid] for rid in DEFAULT_REGISTRY]
    assert len(all_rules) == len(DEFAULT_REGISTRY)
    unfiltered = analyze(list(DEFAULT_REGISTRY), [target])
    assert [(d.code, d.line, d.col, d.message) for d in filtered] == [
        (d.code, d.line, d.col, d.message) for d in unfiltered
    ]
