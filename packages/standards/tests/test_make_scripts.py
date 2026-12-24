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
@pytest.mark.parametrize("full_output", ["", "1"])
def test_python_dogfood_keeps_literal_paths_and_rejects_partial_inventory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    jobs: str,
    full_output: str,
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
        "print('code-standards: summary')\n"
        "sys.exit(int(os.environ['CHECK_STATUS']) if os.environ['FAILURE'] == 'check' else 0)\n",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(tools), prepend=os.pathsep)
    monkeypatch.setenv("FAILURE", failure)
    monkeypatch.setenv("OUTPUT_LINES", str(output_lines))
    monkeypatch.setenv("CHECK_STATUS", str(expected))
    monkeypatch.setenv("DOGFOOD_FULL_OUTPUT", full_output)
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
            assert result.stdout == "\n".join((*diagnostics, "code-standards: summary")) + "\n"
        else:
            displayed = [*(diagnostics if full_output else diagnostics[:50]), "code-standards: summary"]
            if output_lines > 50 and not full_output:
                displayed.append(
                    f"dogfood: {output_lines - 50} diagnostic lines omitted; "
                    "rerun with DOGFOOD_FULL_OUTPUT=1 for full output"
                )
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


def _dogfood(
    root: Path, monkeypatch: pytest.MonkeyPatch, *paths: str, rule: str = "inline-single-use-local", base: str = ""
) -> subprocess.CompletedProcess[str]:
    monkeypatch.setenv("SARJ_STANDARDS_BASE", base)
    argv = (sys.executable, str(_SCRIPTS / "dogfood-python.py"), "--jobs", "1", "--rule", rule, "--", *paths)
    return subprocess.run(argv, cwd=root, text=True, capture_output=True, check=False, timeout=120)


def _baselined_repository(
    root: Path, *, baseline_name: str = "diagnostic-baseline.json", version: str = __version__
) -> Path:
    source = root / _SOURCE
    source.parent.mkdir(parents=True)
    source.write_text(_SINGLE_USE_LOCAL.format(name="store_0"), encoding="utf-8")
    (root / baseline_name).write_text(_accepted_baseline(root).replace(__version__, version), encoding="utf-8")
    return source


def _finding(line: int) -> str:
    return (
        f"{_SOURCE}:{line}:5: error SARJ592 `payload` only feeds the next statement; "
        "inline `encode(audio)` at its use. [sarj-python-lint]"
    )


_ACCEPTED = "code-standards baseline: sarj-python-lint: 1 existing finding(s) accepted by central diagnostic baseline"
_RULE = "inline-single-use-local"


@pytest.mark.parametrize(("copies", "expected"), [(1, 0), (2, 1)])
def test_python_dogfood_accepts_generated_files_and_only_baselined_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, copies: int, expected: int
) -> None:
    source = _baselined_repository(tmp_path)
    (tmp_path / _GENERATED).write_text("# Auto-generated. Do not edit.\nSCHEMA_VERSION = 1\n", encoding="utf-8")
    source.write_text(
        "".join(_SINGLE_USE_LOCAL.format(name=f"store_{index}") for index in range(copies)), encoding="utf-8"
    )
    result = _dogfood(tmp_path, monkeypatch, _SOURCE, _GENERATED)
    assert (result.returncode, result.stderr) == (expected, "")
    assert result.stdout.splitlines() == [
        *[_finding(5)] * (copies - 1),
        _ACCEPTED,
        f"code-standards: {copies - 1} error(s), 0 warning(s), 0 notice(s), 0 execution issue(s)",
    ]


@pytest.mark.parametrize(("copies", "findings"), [(1, []), (2, [_finding(5)])])
def test_python_dogfood_lints_past_a_stale_baseline_digest_and_still_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, copies: int, findings: list[str]
) -> None:
    source = _baselined_repository(tmp_path)
    recorded = tmp_path / "diagnostic-baseline.json"
    digest = baseline.bundled_catalog_digest()
    recorded.write_text(recorded.read_text(encoding="utf-8").replace(digest, "e" * 64), encoding="utf-8")
    source.write_text(
        "".join(_SINGLE_USE_LOCAL.format(name=f"store_{index}") for index in range(copies)), encoding="utf-8"
    )

    result = _dogfood(tmp_path, monkeypatch, _SOURCE)

    assert result.returncode == 2
    assert result.stdout.splitlines()[:-1] == [*findings, _ACCEPTED]
    assert result.stderr.endswith(f"set provenance.catalogDigest to {digest}\n")


@pytest.mark.parametrize(("changed", "expected"), [(False, _ACCEPTED), (True, _finding(2))])
def test_python_dogfood_reports_baselined_findings_on_changed_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, changed: bool, expected: str
) -> None:
    git = ("git", "-c", "user.name=dogfood", "-c", "user.email=dogfood@example.com")
    subprocess.run((*git, "init", "-q"), cwd=tmp_path, check=True, timeout=10)
    subprocess.run((*git, "commit", "-q", "--allow-empty", "-m", "base"), cwd=tmp_path, check=True, timeout=10)
    base = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=tmp_path, text=True, capture_output=True, check=True, timeout=10
    ).stdout.strip()
    _baselined_repository(tmp_path)
    subprocess.run((*git, "add", "."), cwd=tmp_path, check=True, timeout=10)
    subprocess.run((*git, "commit", "-q", "-m", "change"), cwd=tmp_path, check=True, timeout=10)
    result = _dogfood(tmp_path, monkeypatch, _SOURCE, base=base * changed)
    assert (result.returncode, result.stderr) == (int(changed), "")
    assert result.stdout.splitlines()[0] == expected


@pytest.mark.parametrize(
    ("path", "rule", "baseline_name", "version", "message"),
    [
        (
            "packages/demo/src/link.py",
            _RULE,
            "diagnostic-baseline.json",
            __version__,
            "input must not traverse a symlink: packages/demo/src/link.py",
        ),
        (
            "../outside.py",
            _RULE,
            "diagnostic-baseline.json",
            __version__,
            "input must exist inside repository root: ../outside.py",
        ),
        (
            _SOURCE,
            _RULE,
            "unused.json",
            __version__,
            "diagnostic baseline must be a regular file: {root}/diagnostic-baseline.json",
        ),
        (
            _SOURCE,
            _RULE,
            "diagnostic-baseline.json",
            "0.0.1",
            "diagnostic baseline bundle version does not match the executing Standards bundle",
        ),
        (
            _SOURCE,
            "Invalid Rule",
            "diagnostic-baseline.json",
            __version__,
            "rule ID must be non-empty lowercase kebab-case",
        ),
    ],
)
def test_python_dogfood_rejects_invalid_inputs_with_status_two(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    path: str,
    rule: str,
    baseline_name: str,
    version: str,
    message: str,
) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    source = _baselined_repository(root, baseline_name=baseline_name, version=version)
    (tmp_path / "outside.py").write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    (root / "packages/demo/src/link.py").symlink_to(source)
    result = _dogfood(root, monkeypatch, path, rule=rule)
    assert (result.returncode, result.stdout) == (2, "")
    assert result.stderr == f"error: {message.format(root=root.resolve())}\n"


@pytest.mark.parametrize("directory_argument", [False, True])
def test_tsconfig_json_control_rejects_malformed_second_document(tmp_path: Path, *, directory_argument: bool) -> None:
    (tmp_path / "base.json").write_text("{}", encoding="utf-8")
    (tmp_path / "strict.json").write_text("{invalid", encoding="utf-8")
    argv = ("node", str(_SCRIPTS / "ci-validate-tsconfig.mts"), *((str(tmp_path),) if directory_argument else ()))
    result = subprocess.run(argv, cwd=tmp_path, capture_output=True, check=False, timeout=10)
    assert result.returncode != 0
