from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

import sarj_standards.cli.main as cli
from sarj_standards.libs.adoption import manifest
from sarj_standards.libs.diagnostics import baseline
from sarj_standards.libs.linting import old_file_fixes
from sarj_standards.libs.linting.policy import Policy


if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path


_SLOTS = "prefer-dataclass-slots"
_IMPORT = "from dataclasses import dataclass\n"
_ACCEPTED = "\n\ndef total(values: list[int]) -> int:\n    return sum(values)\n"
_NEW = "\n\n@dataclass(frozen=True)\nclass _New:\n    x: int\n"
_FIXED = _NEW.replace("frozen=True", "frozen=True, slots=True")
_UNREPORTED = "\n\n@dataclass(frozen=True)\nclass _Old:\n    x: int\n"


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(("git", *arguments), cwd=root, check=True, capture_output=True, env={})


@pytest.fixture(scope="module")
def adopted(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("adopted")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "fixture"\nversion = "0.0.0"\nrequires-python = ">=3.14"\n', encoding="utf-8"
    )
    _git(root, "init", "-q")
    assert cli.main(["--root", str(root), "setup", "--no-install"]) == 0
    return root


@pytest.fixture
def old_file(adopted: Path, tmp_path: Path) -> Path:
    shutil.copytree(adopted, tmp_path, dirs_exist_ok=True)
    return tmp_path / "old.py"


def _accept(path: Path, source: str, *, unlisted: str | None = None) -> None:
    root = path.parent
    path.write_text(source, encoding="utf-8")
    _git(root, "add", "--all")
    assert cli.main(["--root", str(root), "baseline", "init"]) == 0
    ledger = root / "diagnostic-baseline.json"
    if unlisted is not None:
        rows = baseline.matching_rows(ledger, selectors=frozenset({unlisted}), paths=frozenset())
        ledger.write_text(
            baseline.prune_resolved(ledger, {row.fingerprint: 0 for row in rows}).contents, encoding="utf-8"
        )
    assert baseline.load(ledger)
    with (root / ".sarj-standards.toml").open("a", encoding="utf-8") as stream:
        stream.write('\n[baseline]\ndiagnostics = "diagnostic-baseline.json"\n')
    _git(root, "add", "--all")
    _git(
        root,
        *("-c", "user.name=Standards Test", "-c", "user.email=standards-test@example.invalid"),
        *("-c", "core.hooksPath=/dev/null", "commit", "-qm", "accepted"),
    )


def _check_commit(path: Path, source: str, *options: str) -> int:
    path.write_text(source, encoding="utf-8")
    _git(path.parent, "add", "--all")
    return cli.main(["--root", str(path.parent), "check", "--staged", "--fix", *options])


def test_a_new_finding_is_fixed_and_the_accepted_one_stays(old_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _accept(old_file, _ACCEPTED.lstrip())

    assert _check_commit(old_file, _IMPORT + _ACCEPTED + _NEW) == 1
    assert old_file.read_text(encoding="utf-8") == _IMPORT + _ACCEPTED + _FIXED
    assert "Review and stage" in capsys.readouterr().err

    assert _check_commit(old_file, _IMPORT + _ACCEPTED + _FIXED) == 0
    assert old_file.read_text(encoding="utf-8") == _IMPORT + _ACCEPTED + _FIXED


@pytest.mark.parametrize("setting", ["fix", "fix-only"])
def test_a_project_that_lets_ruff_fix_still_gets_the_fix(old_file: Path, setting: str) -> None:
    pyproject = old_file.parent / "pyproject.toml"
    adopted = pyproject.read_text(encoding="utf-8")
    assert "\n[tool.ruff]\n" in adopted
    pyproject.write_text(adopted.replace("\n[tool.ruff]\n", f"\n[tool.ruff]\n{setting} = true\n"), encoding="utf-8")
    _accept(old_file, _ACCEPTED.lstrip())
    unused = "import os\n" + _IMPORT + _ACCEPTED

    assert _check_commit(old_file, unused + _NEW) == 1
    assert old_file.read_text(encoding="utf-8") == unused + _FIXED


def test_ruff_still_leaves_the_file_alone(old_file: Path) -> None:
    _accept(old_file, _ACCEPTED.lstrip())
    unused = "import os\n" + _IMPORT + _ACCEPTED

    assert _check_commit(old_file, unused + _NEW) == 1
    assert old_file.read_text(encoding="utf-8") == unused + _FIXED


@pytest.mark.parametrize(
    ("accepted", "unlisted", "added"),
    [
        pytest.param(_IMPORT + _ACCEPTED + _UNREPORTED, None, _NEW, id="rule-already-accepted-here"),
        pytest.param(
            _IMPORT + _ACCEPTED + _UNREPORTED,
            _SLOTS,
            "\n\ndef one() -> int:\n    return 1\n",
            id="not-from-this-commit",
        ),
    ],
)
def test_the_file_stays_as_staged(old_file: Path, accepted: str, unlisted: str | None, added: str) -> None:
    _accept(old_file, accepted, unlisted=unlisted)

    _check_commit(old_file, accepted + added)

    assert old_file.read_text(encoding="utf-8") == accepted + added


def test_a_mode_change_alone_fixes_nothing(old_file: Path) -> None:
    source = _IMPORT + _ACCEPTED + _UNREPORTED
    _accept(old_file, source, unlisted=_SLOTS)
    old_file.chmod(0o755)

    _check_commit(old_file, source)

    assert old_file.read_text(encoding="utf-8") == source


def test_a_rule_with_older_findings_in_the_file_is_not_fixed(
    old_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    accepted = _IMPORT + _ACCEPTED + _UNREPORTED
    _accept(old_file, accepted, unlisted=_SLOTS)

    assert _check_commit(old_file, accepted + _NEW) == 1

    assert old_file.read_text(encoding="utf-8") == accepted + _NEW
    assert f"old.py: {_SLOTS} also has findings on lines this commit does not change" in capsys.readouterr().err


def test_skipping_one_rule_does_not_report_the_changed_file_as_unfixed(
    old_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    accepted = _IMPORT + _ACCEPTED + _UNREPORTED
    _accept(old_file, accepted, unlisted=_SLOTS)
    staged = accepted + _NEW + "\n\ndef limit() -> int:\n    return 1000000\n"

    assert _check_commit(old_file, staged) == 1
    expected = staged.replace("1000000", "1_000_000")
    assert old_file.read_text(encoding="utf-8") == expected
    output = capsys.readouterr()
    assert f"skipped fix: old.py: {_SLOTS} also has findings" in output.err
    assert "not fixed: old.py" not in output.err

    assert _check_commit(old_file, expected) == 1
    assert old_file.read_text(encoding="utf-8") == expected


@pytest.mark.parametrize("options", [(), ("--rule", f"python:{_SLOTS}")], ids=["every-rule", "one-rule"])
def test_an_edit_on_the_line_of_an_accepted_finding_is_refused(
    old_file: Path, capsys: pytest.CaptureFixture[str], options: tuple[str, ...]
) -> None:
    accepted = _IMPORT + _UNREPORTED.replace("(frozen=True)", "(frozen=True)  # ========")
    _accept(old_file, accepted, unlisted=_SLOTS)

    renamed = accepted.replace("_Old", "_Renamed")

    assert _check_commit(old_file, renamed, *options) == 1

    assert old_file.read_text(encoding="utf-8") == renamed
    assert "skipped fix: old.py: the fix would edit the lines of another" in capsys.readouterr().err


def test_a_fix_that_breaks_a_ruff_rule_is_refused(old_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with (old_file.parent / "pyproject.toml").open("a", encoding="utf-8") as stream:
        stream.write(
            '\n[tool.ruff.lint]\nextend-select = ["E501"]\n\n[tool.ruff.lint.pycodestyle]\nmax-line-length = 60\n'
        )
    _accept(old_file, _ACCEPTED.lstrip())
    commented = _NEW.replace("(frozen=True)", "(frozen=True)  # sent to the billing export")

    assert _check_commit(old_file, _IMPORT + _ACCEPTED + commented) == 1

    assert old_file.read_text(encoding="utf-8") == _IMPORT + _ACCEPTED + commented
    assert "skipped fix: old.py: the fix would introduce Ruff E501" in capsys.readouterr().err


def test_a_failed_ruff_check_does_not_claim_a_new_finding(old_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _accept(old_file, _ACCEPTED.lstrip())
    root = old_file.parent
    (root / "ruff.toml").write_text("unknown-option = true\n", encoding="utf-8")
    staged = _IMPORT + _ACCEPTED + _NEW
    old_file.write_text(staged, encoding="utf-8")
    _git(root, "add", old_file.name)

    assert cli.main(["--root", str(root), "check", "--staged", "--fix", "--rule", f"python:{_SLOTS}"]) == 1
    assert old_file.read_text(encoding="utf-8") == staged
    assert "skipped fix: old.py: Ruff could not compare findings" in capsys.readouterr().err


def _refusal(old_file: Path, fix: Callable[[Path, str, Sequence[str]], str]) -> str:
    root = old_file.parent
    _accept(old_file, _ACCEPTED.lstrip())
    old_file.write_text(_IMPORT + _ACCEPTED + _NEW, encoding="utf-8")
    _git(root, "add", "--all")
    result = old_file_fixes.plan(
        root,
        (old_file,),
        policy=Policy.from_manifest(root, manifest.load(root)),
        ledger=root / "diagnostic-baseline.json",
        fixer=old_file_fixes.PythonFixer({_SLOTS: "SARJ712"}, lambda _path: (_SLOTS,), fix),
    )
    assert result.fixed == ()
    [refused] = result.refused
    assert refused.path == old_file
    return refused.reason


@pytest.mark.parametrize(
    ("before", "after", "reason"),
    [
        pytest.param(_NEW, "def (", "Ruff could not format the proposed edit", id="invalid-edit"),
        pytest.param(
            _NEW,
            _NEW + _NEW.replace("_New", "_Other"),
            "the fix would leave a new prefer-dataclass-slots finding",
            id="new-finding",
        ),
        pytest.param(
            "list[int]",
            "tuple[int, ...]",
            "the fix would change another prefer-read-only-container-parameter finding",
            id="accepted-finding-gone",
        ),
    ],
)
def test_a_wrong_fix_is_refused(old_file: Path, before: str, after: str, reason: str) -> None:
    def fix(_path: Path, source: str, _rules: Sequence[str]) -> str:
        return source.replace(before, after)

    assert _refusal(old_file, fix) == reason


def test_a_fixer_that_fails_does_not_stop_the_commit(old_file: Path) -> None:
    def fix(path: Path, _source: str, _rules: Sequence[str]) -> str:
        msg = f"{path.name} did not settle"
        raise ValueError(msg)

    assert _refusal(old_file, fix) == "a fixer failed: old.py did not settle"
