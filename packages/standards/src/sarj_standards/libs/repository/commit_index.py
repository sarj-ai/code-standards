from pathlib import Path

from sarj_standards.libs.release.process import run_process


_INDEX_OF_A_COMMIT_THAT_NAMES_PATHS = "next-index-"
_CHANGES_HIDDEN_BY_LEFTHOOK = "lefthook-unstaged*.patch"


def git(*arguments: str) -> str:
    return run_process(("git", *arguments), cwd=Path.cwd(), capture_output=True).stdout


def git_path(name: str) -> Path:
    return Path(git("rev-parse", "--git-path", name).strip())


def commit_names_paths() -> bool:
    return git_path("index").name.startswith(_INDEX_OF_A_COMMIT_THAT_NAMES_PATHS)


def partly_staged(*names: str) -> bool:
    patches = [patch.read_bytes() for patch in git_path("info").glob(_CHANGES_HIDDEN_BY_LEFTHOOK)]
    if not patches:
        return False
    quoted = git("--literal-pathspecs", "ls-files", "--", *names).splitlines()
    return any(name.strip('"').encode() in patch for patch in patches for name in quoted)
