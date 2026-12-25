from pathlib import Path
import shutil
import subprocess

import pytest

from sarj_python_lint._repository_words import files_with_any_word


def _git(root: Path, *arguments: str) -> None:
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, *arguments], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path.resolve()
    _git(root, "init", "-q")
    (root / "app.py").write_text("_greet()\n", encoding="utf-8")
    _git(root, "add", "app.py")
    return root


def _found(root: Path, *words: str) -> list[str] | None:
    files = files_with_any_word(root / "app.py", words)
    return None if files is None else sorted(path.relative_to(root).as_posix() for path in files)


def test_finds_whole_words_in_tracked_and_new_files(repository: Path) -> None:
    (repository / "build").mkdir()
    (repository / "build" / "new.txt").write_text("call _greet now", encoding="utf-8")
    (repository / "near.py").write_text("_greeting()\nmy_greet()\n", encoding="utf-8")
    assert _found(repository, "_greet") == ["app.py", "build/new.txt"]
    assert _found(repository, "_greet", "_greeting") == ["app.py", "build/new.txt", "near.py"]
    assert _found(repository, "_absent") == []


def test_leaves_out_ignored_files(repository: Path) -> None:
    (repository / ".gitignore").write_text("cache.py\n", encoding="utf-8")
    (repository / "cache.py").write_text("_greet()\n", encoding="utf-8")
    assert _found(repository, "_greet") == ["app.py"]


def test_finds_a_use_that_is_only_staged(repository: Path) -> None:
    other = repository / "other.py"
    other.write_text("_greet()\n", encoding="utf-8")
    _git(repository, "add", "other.py")
    other.write_text("pass\n", encoding="utf-8")
    assert _found(repository, "_greet") == ["app.py", "other.py"]


def test_ignores_the_git_variables_of_a_hook(
    repository: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    _git(elsewhere, "init", "-q")
    monkeypatch.setenv("GIT_DIR", str(elsewhere / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(elsewhere))
    assert _found(repository, "_greet") == ["app.py"]


def test_searches_every_file_of_a_folder_git_does_not_manage(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    (root / ".git").mkdir()
    (root / "app.py").write_text("_greet()\n", encoding="utf-8")
    assert _found(root, "_greet") == ["app.py"]


def test_no_answer_without_a_repository_or_a_plain_word(
    repository: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert files_with_any_word(tmp_path_factory.mktemp("plain") / "app.py", ("_greet",)) is None
    assert _found(repository) is None
    assert _found(repository, "_grüß") is None
    (repository / ".git" / "HEAD").write_text("broken", encoding="utf-8")
    assert _found(repository, "_greet") is None
    monkeypatch.setenv("PATH", "")
    assert _found(repository, "_greet") is None
