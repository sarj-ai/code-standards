from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from sarj_standards import __version__
from sarj_standards.libs.diagnostics import baseline
from sarj_standards.libs.json_boundary import parse_json
from sarj_standards.libs.linting.analysis import analyze
from sarj_standards.libs.linting.runner import GroupedPaths
from sarj_standards.libs.rules import RuleEngine, RuleId, RuleSelection, RuleSelector


_SCRIPTS = Path(__file__).resolve().parents[3] / ".github/scripts"


@pytest.mark.parametrize(
    ("failure", "expected", "output_lines"),
    [
        ("", 0, 0),
        ("", 0, 1),
        ("", 0, 50),
        ("", 0, 51),
        ("", 0, 20_000),
        ("git", 7, 1),
        ("registry", 7, 1),
        ("check", 9, 0),
        ("check", 9, 1),
        ("check", 9, 51),
        ("check", 9, 20_000),
        ("check", 37, 20_000),
        ("check", 141, 20_000),
    ],
)
@pytest.mark.parametrize("jobs", ["1", "4"])
def test_python_dogfood_keeps_literal_paths_and_rejects_partial_inventory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    jobs: str,
    failure: str,
    expected: int,
    output_lines: int,
) -> None:
    source = "packages/python/src/with space\nand newline.py"
    path = tmp_path / source
    path.parent.mkdir(parents=True)
    path.write_text("pass\n", encoding="utf-8")
    tools = tmp_path / "tools"
    tools.mkdir()
    git = tools / "git"
    git.write_text(
        f"#!{sys.executable}\nimport os, sys\nsys.stdout.write({json.dumps(source + chr(0))})\n"
        "sys.exit(7 if os.environ['FAILURE'] == 'git' else 0)\n",
        encoding="utf-8",
    )
    git.chmod(0o755)
    uv = tools / "uv"
    uv.write_text(
        f"#!{sys.executable}\nimport json, os, sys\nfrom pathlib import Path\n"
        "if sys.argv[-1] == 'list-rules':\n"
        "    print('SARJ001 first-rule\\nSARJ002 second-rule')\n"
        "    sys.exit(7 if os.environ['FAILURE'] == 'registry' else 0)\n"
        "Path('arguments.json').write_text(json.dumps(sys.argv[1:]))\n"
        "for number in range(int(os.environ['OUTPUT_LINES'])):\n"
        "    print(f'native diagnostic {number}', file=sys.stderr if number % 2 else sys.stdout, flush=True)\n"
        "sys.exit(int(os.environ['CHECK_STATUS']) if os.environ['FAILURE'] == 'check' else 0)\n",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(tools), prepend=os.pathsep)
    monkeypatch.setenv("FAILURE", failure)
    monkeypatch.setenv("OUTPUT_LINES", str(output_lines))
    monkeypatch.setenv("CHECK_STATUS", str(expected))
    result = subprocess.run(
        ("bash", str(_SCRIPTS / "make-dogfood-python.sh"), jobs),
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == expected
    assert not result.stderr
    arguments = tmp_path / "arguments.json"
    if failure in {"git", "registry"}:
        assert not arguments.exists()
    else:
        argv = parse_json(arguments.read_text(encoding="utf-8"))
        assert isinstance(argv, list)
        assert list(argv[-6:]) == ["--rule", "first-rule", "--rule", "second-rule", "--", source]
        assert list(argv[argv.index("--jobs") + 1 : argv.index("--jobs") + 2]) == [jobs]
        diagnostics = [f"native diagnostic {number}" for number in range(output_lines)]
        if failure:
            assert result.stdout == "\n".join(diagnostics) + "\n"
        else:
            displayed = diagnostics[:50]
            if output_lines > 51:
                displayed.append(
                    f"dogfood: {output_lines - 51} additional output lines omitted; "
                    "run .github/scripts/dogfood-python.py directly for full output"
                )
            if output_lines > 50:
                displayed.append(diagnostics[-1])
            displayed.append("dogfood: 2 Python rules, 1 source files, 0 blocking diagnostics")
            assert result.stdout == "\n".join(displayed) + "\n"


_SINGLE_USE_LOCAL = "async def {name}(objects, path, audio):\n    payload = encode(audio)\n    await objects.upload(path=path, data=payload)\n"
_SOURCE = "packages/demo/src/service.py"
_GENERATED = "packages/demo/src/schema.py"


def _accepted_baseline(root: Path) -> str:
    report = analyze(
        [_SOURCE],
        root=root,
        grouped=GroupedPaths(python=[str(root / _SOURCE)]),
        rule_selection=RuleSelection(frozenset({RuleSelector(RuleEngine.PYTHON, RuleId("inline-single-use-local"))})),
    )
    return baseline.render(
        report.diagnostics,
        bundle_version=__version__,
        consumer_base_sha="0" * 40,
        catalog_digest=baseline.bundled_catalog_digest(),
    )


@pytest.mark.parametrize(("copies", "expected"), [(1, 0), (2, 1)])
def test_python_dogfood_lints_generated_files_and_accepts_only_baselined_findings(
    tmp_path: Path, *, copies: int, expected: int
) -> None:
    source = tmp_path / _SOURCE
    source.parent.mkdir(parents=True)
    (tmp_path / _GENERATED).write_text("# Auto-generated. Do not edit.\nSCHEMA_VERSION = 1\n", encoding="utf-8")
    source.write_text(_SINGLE_USE_LOCAL.format(name="store_0"), encoding="utf-8")
    (tmp_path / "diagnostic-baseline.json").write_text(_accepted_baseline(tmp_path), encoding="utf-8")
    source.write_text(
        "".join(_SINGLE_USE_LOCAL.format(name=f"store_{index}") for index in range(copies)), encoding="utf-8"
    )
    argv = (sys.executable, str(_SCRIPTS / "dogfood-python.py"), "--jobs", "1", "--rule", "inline-single-use-local")
    result = subprocess.run(
        (*argv, "--", _SOURCE, _GENERATED), cwd=tmp_path, text=True, capture_output=True, check=False, timeout=120
    )
    assert (result.returncode, result.stderr) == (expected, "")
    assert result.stdout.splitlines()[copies - 1 :] == [f"dogfood: {copies - 1} errors, 0 warnings, 1 accepted"]


@pytest.mark.parametrize("directory_argument", [False, True])
def test_tsconfig_json_control_rejects_malformed_second_document(tmp_path: Path, *, directory_argument: bool) -> None:
    (tmp_path / "base.json").write_text("{}", encoding="utf-8")
    (tmp_path / "strict.json").write_text("{invalid", encoding="utf-8")
    argv = ("node", str(_SCRIPTS / "ci-validate-tsconfig.mts"), *((str(tmp_path),) if directory_argument else ()))
    result = subprocess.run(argv, cwd=tmp_path, capture_output=True, check=False, timeout=10)
    assert result.returncode != 0
