from pathlib import Path
import shutil
import subprocess

import pytest

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules.no_unused_private_default import NoUnusedPrivateDefault


_SOURCE = "def _greet(name: str, tone: str = 'kind') -> str:\n    return name + tone\n\n\n_greet('Sara', 'dry')\n"
_FIXED = _SOURCE.replace(" = 'kind'", "")


@pytest.fixture
def root(tmp_path: Path) -> Path:
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "init", "-q"], cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


def _fix(root: Path, source: str) -> str:
    path = root / "greeting.py"
    path.write_text(source, encoding="utf-8", newline="")
    fixed = fix_source(path, source, rule_ids=[NoUnusedPrivateDefault.id])
    path.write_text(fixed, encoding="utf-8", newline="")
    assert fix_source(path, fixed, rule_ids=[NoUnusedPrivateDefault.id]) == fixed
    return fixed


def test_deletes_the_defaults(root: Path, subtests: pytest.Subtests) -> None:
    for before, after in [
        ("tone: str = 'kind'", "tone: str"),
        ("tone: str='kind'", "tone: str"),
        ("tone: str | None = None", "tone: str | None"),
        ("tone: tuple[int, ...] = (-1, 2)", "tone: tuple[int, ...]"),
        ("tone: str = 'سارة'", "tone: str"),
        ("tone: dict[str, int] = {\n    'a': 1,\n},\n", "tone: dict[str, int],\n"),
    ]:
        with subtests.test(before):
            source = _SOURCE.replace("tone: str = 'kind'", before)
            assert _fix(root, source) == source.replace(before, after)
            crlf = source.replace("\n", "\r\n")
            assert _fix(root, crlf) == source.replace(before, after).replace("\n", "\r\n")


def test_leaves_unclear_defaults_to_the_author(root: Path, subtests: pytest.Subtests) -> None:
    for before, after in [
        ("tone: str = 'kind'", "tone='kind'"),
        ("tone: str = 'kind'", "tone: str = KIND"),
        ("tone: str = 'kind'", "tone: Tone = Tone.KIND"),
        ("tone: str = 'kind'", "tone: str = f'{KIND}'"),
        ("tone: str = 'kind'", "tone: frozenset[str] = frozenset()"),
        ("tone: str = 'kind'", "tone: str = 'kind',  # friendlier\n"),
        ("tone: str = 'kind'", "tone: str = 'kind',  # noqa: E501\n"),
        ("    return", "    '''The tone defaults to kind.'''\n    return"),
        ("    return", "    # By default, kind.\n    return"),
        ("    return", "    '''Kind if omitted.'''\n    return"),
        ("    return", "    # tone is friendly\n    return"),
        ("def _greet", "# Kind unless told otherwise.\ndef _greet"),
        ("def _greet", "# ruff: noqa: FBT002\n\ndef _greet"),
        ("name: str, tone", "\n    name: str,\n    # matches the greeting\n    tone"),
        ("tone: str = 'kind'", "tone: str = None"),
        ("tone: str = 'kind'", "tone: dict[str, None] = None"),
        (":\n    return name + tone", ": return name + tone  # kind is friendlier"),
        ("def _greet", "# ruff: ignore[FBT002]\ndef _greet"),
        ("def _greet", "# tone is friendly\n\n\ndef _greet"),
        ("    return", "    '''Kind when not set.'''\n    return"),
        ("tone: str = 'kind'", "tone: Callable[[], int] = lambda: 0"),
    ]:
        with subtests.test(after):
            source = _SOURCE.replace(before, after)
            assert _fix(root, source) == source


def test_looks_at_every_file_of_the_repository(root: Path, subtests: pytest.Subtests) -> None:
    for name, text, expected in [
        ("tests/test_greeting.py", "from greeting import _greet\n", _SOURCE),
        ("tests/test_greeting.py", "import greeting\n\ngreeting._greet('Sara')\n", _SOURCE),
        ("tests/test_greeting.py", "patch('greeting._greet')\n", _SOURCE),
        ("tests/test_greeting.py", "def broken(:\n    _greet\n", _SOURCE),
        ("build/greeting_test.py", "from greeting import _greet\n", _SOURCE),
        ("big.py", "from greeting import _greet\n" + "# filler\n" * 70_000, _SOURCE),
        ("greeting.pyi", "def _greet(name: str, tone: str = ...) -> str: ...\n", _SOURCE),
        ("jobs.yaml", "run: greeting:_greet\n", _SOURCE),
        ("notebook.ipynb", '{"source": ["_greet(1)"]}\n', _SOURCE),
        ("other.py", "def _greet(name):\n    return name\n\n\n_greet('Sara')\n", _FIXED),
        ("other.py", "# _greet lives in greeting\n", _FIXED),
        ("other.py", "from greeting import _greeting\n", _FIXED),
    ]:
        with subtests.test(name, text=text[:60]):
            other = root / name
            other.parent.mkdir(exist_ok=True)
            other.write_text(text, encoding="utf-8")
            assert _fix(root, _SOURCE) == expected
            other.unlink()


def test_counts_a_use_that_is_only_staged(root: Path) -> None:
    git = shutil.which("git")
    assert git is not None
    other = root / "other.py"
    other.write_text("from greeting import _greet\n", encoding="utf-8")
    subprocess.run([git, "add", "other.py"], cwd=root, check=True, capture_output=True)
    other.write_text("pass\n", encoding="utf-8")
    assert _fix(root, _SOURCE) == _SOURCE


def test_leaves_files_with_accepted_type_errors_alone(root: Path) -> None:
    (root / ".basedpyright").mkdir()
    baseline = root / ".basedpyright" / "baseline.json"
    baseline.write_text('{"files": {"./greeting.py": []}}', encoding="utf-8")
    assert _fix(root, _SOURCE) == _SOURCE
    baseline.write_text('{"files": {"./other.py": []}}', encoding="utf-8")
    assert _fix(root, _SOURCE) == _FIXED


def test_no_edit_outside_a_repository(tmp_path: Path) -> None:
    assert _fix(tmp_path, _SOURCE) == _SOURCE
