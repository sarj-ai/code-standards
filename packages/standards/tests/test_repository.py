from __future__ import annotations

from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, PathDistribution, requires, version
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from typing import TYPE_CHECKING, Unpack

from packaging.requirements import Requirement
import pytest

import sarj_standards.cli.main as cli
from sarj_standards.libs.adoption import lifecycle
from sarj_standards.libs.repository import comment_corpus, hooks, ledger, repository, rule_maintenance


if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Never

    from pydantic import JsonValue

    from tests.call_contracts import RepositoryPolicyOptions, SubprocessOptions


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@dataclass(slots=True)
class _CallbackState:
    calls: int = 0
    installed: bool = False
    records_descriptor: int = 0


def _policy(**changes: Unpack[RepositoryPolicyOptions]) -> repository.RepositoryPolicy:
    values: dict[str, object] = {
        "distinctive": ("secret-repo",),
        "contextual": ("quartzscope",),
        "private_excludes": (),
        "forbidden_paths": (),
        "filename_rules": (),
        "rule_families": (),
        "config_references": (),
        "version_references": (),
        "canonical_config_dir": "configs",
        "versions": {},
        "known_manifests": (),
        "known_locks": (),
    }
    values.update(changes)
    return repository.RepositoryPolicy(**values)  # pyright: ignore[reportArgumentType] -- assemble dynamic policy constructor keywords to exercise validation.


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()  # ruff: ignore[banned-api] — Git subprocesses need the inherited environment minus hook-local variables.
    local_names = subprocess.run(
        ["git", "rev-parse", "--local-env-vars"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    for name in local_names:
        environment.pop(name, None)
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )


def _git_repo(root: Path, files: dict[str, str]) -> None:
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.com")
    for relative, content in files.items():
        _write(root / relative, content)
    _git(root, "add", ".")


def _commit(root: Path, message: str) -> None:
    _git(root, "commit", "-qm", message)


def _commit_file(root: Path, relative: str, text: str, *, message: str) -> None:
    _write(root / relative, text)
    _git(root, "add", relative)
    _commit(root, message)


def _head(root: Path) -> str:
    return _git(root, "rev-parse", "HEAD").stdout.strip()


def test_load_policy_reads_repository_configuration(tmp_path: Path) -> None:
    _write(
        tmp_path / ".sarj-standards.toml",
        """
[repository]
canonical_config_dir = "configs"
[repository.private_refs]
distinctive = ["private"]
contextual = ["quartzscope"]
exclude = ["lock"]
[[repository.filename_rules]]
glob = "*.py"
pattern = '^[a-z_]+\\.py$'
label = "snake case"
[[repository.rule_families]]
name = "python"
source = "src"
tests = "tests"
registry = "registry.py"
extension = "py"
test_pattern = "test_{name}.py"
registry_pattern = "rules.{name} import"
[repository.versions]
python = ["pyproject.toml"]
[repository.version_coverage]
manifests = ["pyproject.toml"]
locks = ["uv.lock"]
""",
    )

    policy = repository.load_policy(tmp_path)

    assert policy.distinctive == ("private",)
    assert policy.rule_families[0].test_pattern == "test_{name}.py"
    assert policy.known_locks == ("uv.lock",)


def test_load_policy_reads_private_patterns_from_untracked_file(tmp_path: Path) -> None:
    _write(tmp_path / ".sarj-standards.toml", "[repository.private_refs]\nexclude = ['lock']\n")
    _write(
        tmp_path / ".sarj-private-refs.toml",
        "[private_refs]\ndistinctive = ['confidential-project']\ncontextual = ['workspace']\n",
    )

    policy = repository.load_policy(tmp_path)

    assert policy.distinctive == ("confidential-project",)
    assert policy.contextual == ("workspace",)
    assert policy.private_excludes == ("lock",)


def test_load_policy_rejects_a_malformed_rule_instead_of_disabling_it(tmp_path: Path) -> None:
    _write(
        tmp_path / ".sarj-standards.toml",
        "[repository]\n[[repository.filename_rules]]\nglob = '*.py'\npattern = '.*'\n",
    )

    with pytest.raises(ValueError, match="filename rule requires: label"):
        repository.load_policy(tmp_path)


def test_load_policy_rejects_unknown_repository_fields(tmp_path: Path) -> None:
    _write(tmp_path / ".sarj-standards.toml", "[repository]\nfilename_rule = []\n")

    with pytest.raises(ValueError, match="unknown repository field"):
        repository.load_policy(tmp_path)


def test_load_policy_rejects_unknown_nested_fields(tmp_path: Path) -> None:
    _write(
        tmp_path / ".sarj-standards.toml",
        "[repository]\n[[repository.filename_rules]]\nglob = '*.py'\npattern = '.*'\nlabel = 'python'\nlabels = []\n",
    )

    with pytest.raises(ValueError, match="unknown filename rule field"):
        repository.load_policy(tmp_path)


def test_load_policy_wraps_invalid_regexes(tmp_path: Path) -> None:
    _write(
        tmp_path / ".sarj-standards.toml",
        "[repository]\n[[repository.filename_rules]]\nglob = '*.py'\npattern = '['\nlabel = 'python'\n",
    )

    with pytest.raises(ValueError, match="invalid filename rule regex"):
        repository.load_policy(tmp_path)


def test_private_reference_check_without_secret_fails_closed(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"conflicted.py": "<<<<<<< branch\n"})

    with pytest.raises(ValueError, match="policy is unavailable"):
        repository.check_private_refs(
            tmp_path,
            _policy(distinctive=(), contextual=()),
            commits=None,
        )


def test_default_repository_check_delegates_private_refs_to_trusted_ci(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"clean.py": "value = 1\n"})
    _write(tmp_path / ".sarj-standards.toml", "[repository]\n")

    assert repository.check(tmp_path) == []


def test_explicit_private_check_fails_without_a_private_policy(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"clean.py": "value = 1\n"})
    _write(tmp_path / ".sarj-standards.toml", "[repository]\n")

    with pytest.raises(ValueError, match="policy is unavailable"):
        repository.check(tmp_path, selected=frozenset({"private-refs"}))


def test_private_names_are_literals_not_regular_expressions(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"clean.py": "name = 'secretXrepo'\n", "leak.py": "name = 'secret.repo'\n"})

    findings = repository.check_private_refs(
        tmp_path,
        _policy(distinctive=("secret.repo",), contextual=()),
        commits=None,
    )

    assert [finding.where for finding in findings] == ["leak.py"]


def test_private_name_variants_are_explicit_literals(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"space.py": "name = 'client alpha zone'\n", "dash.py": "name = 'client-alpha-zone'\n"})

    findings = repository.check_private_refs(
        tmp_path,
        _policy(distinctive=("client alpha zone", "client-alpha-zone"), contextual=()),
        commits=None,
    )

    assert [finding.where for finding in findings] == ["dash.py", "space.py"]


def test_private_policy_rejects_regex_fields(tmp_path: Path) -> None:
    _write(tmp_path / ".sarj-standards.toml", "[repository.private_refs]\ndistinctive_regex = ['client.*']\n")

    with pytest.raises(ValueError, match="unknown private_refs field"):
        repository.load_policy(tmp_path)


def test_private_scan_reads_a_symlink_target_as_data(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"link": "placeholder"})
    (tmp_path / "link").unlink()
    (tmp_path / "link").symlink_to("/confidential-project")

    findings = repository.check_private_refs(
        tmp_path,
        _policy(distinctive=("confidential-project",), contextual=()),
        commits=None,
    )

    assert [finding.where for finding in findings] == ["link"]


def test_trusted_policy_scans_a_separate_candidate_checkout(tmp_path: Path) -> None:
    trusted = tmp_path / "trusted"
    candidate = tmp_path / "candidate"
    trusted.mkdir()
    candidate.mkdir()
    _write(trusted / ".sarj-standards.toml", "[repository.private_refs]\n")
    secret = _write(tmp_path / "private.toml", "[private_refs]\ndistinctive = ['confidential-project']\n")
    _git_repo(candidate, {"leak.py": "name = 'confidential-project'\n"})

    findings = repository.check(
        candidate,
        selected=frozenset({"private-refs"}),
        policy_root=trusted,
        private_refs_path=secret,
    )

    assert [finding.where for finding in findings] == ["leak.py"]


def test_trusted_policy_cannot_run_candidate_path_checks(tmp_path: Path) -> None:
    trusted = tmp_path / "trusted"
    candidate = tmp_path / "candidate"
    trusted.mkdir()
    candidate.mkdir()

    with pytest.raises(ValueError, match="restricted to the private-refs check"):
        repository.check(candidate, policy_root=trusted)


def test_private_reference_check_scans_tracked_files(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"clean.py": "value = 1\n", "leak.py": "# secret-repo/api\n"})

    findings = repository.check_private_refs(tmp_path, _policy(), commits=None)

    assert [(finding.where, finding.message) for finding in findings] == [
        ("leak.py", "private repository or client reference")
    ]


def test_private_reference_check_scans_tracked_paths(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"secret-repo.txt": "public content\n"})

    findings = repository.check_private_refs(tmp_path, _policy(), commits=None)

    assert [(finding.where, finding.message) for finding in findings] == [
        ("secret-repo.txt", "private repository or client reference")
    ]


def test_private_reference_check_scans_intermediate_commit_blobs(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"value.txt": "public\n"})
    _commit(tmp_path, "base")
    _commit_file(tmp_path, "value.txt", "secret-repo/api\n", message="transient")
    transient = _head(tmp_path)
    _commit_file(tmp_path, "value.txt", "public again\n", message="clean")

    findings = repository.check_private_refs(tmp_path, _policy(), commits="HEAD~2..HEAD")

    assert [(finding.where, finding.message) for finding in findings] == [
        (f"{transient}:value.txt", "private repository or client reference")
    ]


def test_private_reference_check_scans_every_commit_across_message_batches(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"value.txt": "public\n"})
    _commit(tmp_path, "base")
    base = _head(tmp_path)
    revisions: list[str] = []
    parent = base
    for index in range(130):
        parent = _git(
            tmp_path, "commit-tree", "HEAD^{tree}", "-p", parent, "-m", f"change {index}\n\nsecret-repo body"
        ).stdout.strip()
        revisions.append(parent)

    findings = repository.check_private_refs(tmp_path, _policy(), commits=f"{base}..{parent}")

    assert [(item.where, item.message) for item in findings] == [
        (revision, "private reference or conflict marker in commit message") for revision in revisions
    ]


def test_private_reference_check_scans_intermediate_paths_and_symlink_targets(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"value.txt": "public\n"})
    _commit(tmp_path, "base")
    (tmp_path / "secret-repo-link").symlink_to("quartzscope/private")
    _git(tmp_path, "add", "secret-repo-link")
    _commit(tmp_path, "transient")
    transient = _head(tmp_path)
    (tmp_path / "secret-repo-link").unlink()
    _git(tmp_path, "add", "-u")
    _commit(tmp_path, "clean")

    findings = repository.check_private_refs(tmp_path, _policy(), commits="HEAD~2..HEAD")

    assert (f"{transient}:secret-repo-link", "private repository or client reference") in {
        (finding.where, finding.message) for finding in findings
    }


def test_private_reference_check_scans_merge_resolution_blobs(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"left.txt": "base\n", "right.txt": "base\n", "value.txt": "public\n"})
    _commit(tmp_path, "base")
    base = _head(tmp_path)
    _git(tmp_path, "checkout", "-qb", "left")
    _commit_file(tmp_path, "left.txt", "left\n", message="left")
    _git(tmp_path, "checkout", "-qb", "right", base)
    _commit_file(tmp_path, "right.txt", "right\n", message="right")
    _git(tmp_path, "merge", "--no-ff", "--no-commit", "left")
    _commit_file(tmp_path, "value.txt", "secret-repo/api\n", message="merge resolution")
    merge = _head(tmp_path)
    _commit_file(tmp_path, "value.txt", "public again\n", message="clean")

    findings = repository.check_private_refs(tmp_path, _policy(), commits=f"{base}..HEAD")

    assert (f"{merge}:value.txt", "private repository or client reference") in {
        (finding.where, finding.message) for finding in findings
    }


def test_private_reference_check_scans_unmaterialized_gitlink_paths(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"value.txt": "public\n"})
    _commit(tmp_path, "base")
    revision = _head(tmp_path)
    _git(tmp_path, "update-index", "--add", "--cacheinfo", f"160000,{revision},secret-repo-module")

    findings = repository.check_private_refs(tmp_path, _policy(), commits=None)

    assert [(finding.where, finding.message) for finding in findings] == [
        ("secret-repo-module", "private repository or client reference")
    ]


def test_private_reference_check_scans_commit_messages(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"clean.py": "value = 1\n"})
    _commit(tmp_path, "secret-repo change")

    findings = repository.check_private_refs(tmp_path, _policy(), commits="HEAD")

    assert findings[0].where == _head(tmp_path)


def test_private_reference_check_ignores_generated_github_merge_subject(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"left.txt": "base\n", "right.txt": "base\n"})
    _commit(tmp_path, "base")
    base = _head(tmp_path)
    initial_branch = _git(tmp_path, "branch", "--show-current").stdout.strip()
    _git(tmp_path, "checkout", "-qb", "feature")
    _commit_file(tmp_path, "left.txt", "feature\n", message="feature")
    _git(tmp_path, "checkout", "-q", initial_branch)
    _commit_file(tmp_path, "right.txt", "main\n", message="main")
    _git(tmp_path, "merge", "--no-ff", "-m", "Merge pull request #276 from sarj-ai/agent/safe", "feature")

    findings = repository.check_private_refs(
        tmp_path,
        _policy(contextual=("agent",)),
        commits=f"{base}..HEAD",
    )

    assert findings == []


def test_private_reference_check_scans_generated_github_merge_body(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"left.txt": "base\n", "right.txt": "base\n"})
    _commit(tmp_path, "base")
    base = _head(tmp_path)
    initial_branch = _git(tmp_path, "branch", "--show-current").stdout.strip()
    _git(tmp_path, "checkout", "-qb", "feature")
    _commit_file(tmp_path, "left.txt", "feature\n", message="feature")
    _git(tmp_path, "checkout", "-q", initial_branch)
    _commit_file(tmp_path, "right.txt", "main\n", message="main")
    _git(
        tmp_path,
        "merge",
        "--no-ff",
        "-m",
        "Merge pull request #276 from sarj-ai/agent/safe",
        "-m",
        "secret-repo change",
        "feature",
    )

    findings = repository.check_private_refs(tmp_path, _policy(), commits=f"{base}..HEAD")

    assert findings[0].where == _head(tmp_path)


def test_private_reference_check_scans_extra_text_files(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"clean.py": "value = 1\n"})
    clean_text = _write(tmp_path / "clean-pr.txt", "fix(standards): tighten docs\n\nHeading\n=======\n")
    leaked_text = _write(tmp_path / "pull-request-message.txt", "fix: note\r\n\r\nsecret-repo/api\r\n")
    cr_text = _write(tmp_path / "cr-pr.txt", "fix: title\r\r| quartzscope | col |\r<<<<<<< ours\r")
    nul_text = tmp_path / "nul-pr.txt"
    nul_text.write_bytes(b"fix: title\n\nsec\x00ret-repo/api\n<<<\x00<<<< ours\n")
    policy = _policy(private_excludes=("*.txt", "pull-request-message.txt"))

    assert repository.check_private_refs(tmp_path, policy, commits=None, text_files=(clean_text,)) == []
    assert [
        (finding.where, finding.message)
        for finding in repository.check_private_refs(tmp_path, policy, commits=None, text_files=(leaked_text, cr_text))
    ] == [
        ("pull-request-message.txt", "private repository or client reference"),
        ("cr-pr.txt", "private repository or client reference"),
        ("cr-pr.txt", "unresolved conflict marker"),
    ]
    assert [
        (finding.where, finding.message)
        for finding in repository.check_private_refs(tmp_path, policy, commits=None, text_files=(nul_text,))
    ] == [
        ("nul-pr.txt", "private repository or client reference"),
        ("nul-pr.txt", "unresolved conflict marker"),
    ]


def test_private_reference_check_restricts_extra_text_files_to_private_refs(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"clean.py": "value = 1\n"})
    _write(tmp_path / ".sarj-standards.toml", "[repository.private_refs]\ndistinctive = ['secret-repo']\n")
    real_file = _write(tmp_path / "note.txt", "clean\n")

    with pytest.raises(ValueError, match="restricted to the private-refs check"):
        repository.check(tmp_path, text_files=(real_file,))
    with pytest.raises(ValueError, match="restricted to the private-refs check"):
        repository.check(tmp_path, selected=frozenset({"private-refs", "ci-history"}), text_files=(real_file,))


def test_private_reference_check_rejects_invalid_extra_text_files(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"clean.py": "value = 1\n"})
    real_file = _write(tmp_path / "note.txt", "clean\n")
    symlink_file = tmp_path / "link.txt"
    symlink_file.symlink_to(real_file)
    oversized = tmp_path / "huge.txt"
    oversized.write_bytes(b"a" * (repository.MAX_EXTRA_TEXT_BYTES + 1))

    with pytest.raises(ValueError, match=r"cannot read text file missing\.txt"):
        repository.check_private_refs(tmp_path, _policy(), commits=None, text_files=(tmp_path / "missing.txt",))
    with pytest.raises(ValueError, match="must be a regular file"):
        repository.check_private_refs(tmp_path, _policy(), commits=None, text_files=(tmp_path,))
    with pytest.raises(ValueError, match="must be a regular file"):
        repository.check_private_refs(tmp_path, _policy(), commits=None, text_files=(symlink_file,))
    with pytest.raises(ValueError, match="exceeds"):
        repository.check_private_refs(tmp_path, _policy(), commits=None, text_files=(oversized,))


def test_private_reference_cli_scans_text_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _git_repo(tmp_path, {"clean.py": "value = 1\n"})
    _write(tmp_path / ".sarj-standards.toml", "[repository.private_refs]\ndistinctive = ['secret-repo']\n")
    clean_file = _write(tmp_path / "pull-request-message.txt", "fix: public description\n")
    leaked_file = _write(tmp_path / "leaked-pr.txt", "fix: mentions secret-repo in body\n")
    symlink_file = tmp_path / "symlink-pr.txt"
    symlink_file.symlink_to(clean_file)

    assert (
        cli.main(
            ["--root", str(tmp_path), "maintain", "check", "--only", "private-refs", "--text-file", str(clean_file)]
        )
        == 0
    )
    capsys.readouterr()

    assert (
        cli.main(
            [
                "--root",
                str(tmp_path),
                "maintain",
                "check",
                "--only",
                "private-refs",
                "--text-file",
                str(clean_file),
                "--text-file",
                str(leaked_file),
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "error[private-refs]: leaked-pr.txt: private repository or client reference" in captured.out
    assert "secret-repo" not in captured.out + captured.err
    assert (
        cli.main(
            ["--root", str(tmp_path), "maintain", "check", "--only", "private-refs", "--text-file", str(symlink_file)]
        )
        == 2
    )
    assert cli.main(["--root", str(tmp_path), "maintain", "check", "--text-file", str(clean_file)]) == 2


def test_private_reference_cli_can_redact_findings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _git_repo(tmp_path, {"secret-repo.txt": "public\n"})
    _write(tmp_path / ".sarj-standards.toml", "[repository.private_refs]\ndistinctive = ['secret-repo']\n")

    status = cli.main(["--root", str(tmp_path), "maintain", "check", "--only", "private-refs", "--quiet"])

    assert status == 1
    assert capsys.readouterr().out == "repository policy failed\n"


def test_git_fixtures_ignore_a_hooks_repository_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    outer = tmp_path / "outer"
    inner = tmp_path / "inner"
    outer.mkdir()
    inner.mkdir()
    _git_repo(outer, {"outer.py": "value = 1\n"})
    _commit(outer, "outer")
    outer_head = _git(outer, "rev-parse", "HEAD").stdout

    monkeypatch.setenv("GIT_DIR", str(outer / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(outer))
    monkeypatch.setenv("GIT_INDEX_FILE", str(outer / ".git" / "index"))
    _git_repo(inner, {"inner.py": "value = 2\n"})
    _commit(inner, "inner")

    assert _git(outer, "rev-parse", "HEAD").stdout == outer_head
    assert _git(inner, "show", "--format=%s", "--no-patch", "HEAD").stdout.strip() == "inner"


def test_repository_checks_ignore_a_hooks_repository_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    outer = tmp_path / "outer"
    inner = tmp_path / "inner"
    outer.mkdir()
    inner.mkdir()
    _git_repo(outer, {"outer.py": "value = 1\n"})
    _commit(outer, "outer")
    _git_repo(inner, {"leak.py": "# secret-repo/api\n"})

    monkeypatch.setenv("GIT_DIR", str(outer / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(outer))
    monkeypatch.setenv("GIT_INDEX_FILE", str(outer / ".git" / "index"))

    findings = repository.check_private_refs(inner, _policy(), commits=None)

    assert [(finding.where, finding.message) for finding in findings] == [
        ("leak.py", "private repository or client reference")
    ]


def test_repository_git_queries_reuse_names_but_refresh_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    outer = tmp_path / "outer"
    inner = tmp_path / "inner"
    outer.mkdir()
    inner.mkdir()
    _git_repo(outer, {"outer.txt": "outer\n"})
    _git_repo(inner, {"inner.txt": "secret-repo/api\n"})
    original_run = subprocess.run
    queries: list[list[str]] = []

    def run(argv: list[str], **options: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        queries.append(argv)
        return original_run(argv, **options)

    # Real Git must observe each requested checkout, even after hook variables change.
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- real subprocess counting is the performance oracle.
        subprocess, "run", run
    )
    expected = repository.check_private_refs(inner, _policy(), commits=None)
    assert [finding.where for finding in expected] == ["inner.txt"]
    monkeypatch.setenv("GIT_DIR", str(outer / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(outer))
    monkeypatch.setenv("GIT_INDEX_FILE", str(outer / ".git" / "index"))
    assert repository.check_private_refs(inner, _policy(), commits=None) == expected
    assert repository.check_private_refs(outer, _policy(), commits=None) == []
    assert sum(argv[1:] == ["rev-parse", "--local-env-vars"] for argv in queries) <= 1


def test_ci_history_requires_full_checkout_for_test_jobs(tmp_path: Path) -> None:
    _write(
        tmp_path / ".github/workflows/ci.yml",
        "jobs:\n  tests:\n    steps:\n      - uses: actions/checkout@v4\n      - run: pytest\n",
    )

    findings = repository.check_ci_history(tmp_path)

    assert findings[0].where == ".github/workflows/ci.yml:tests"


def test_file_conventions_pair_rules_tests_and_registry(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"src/example.py": "pass\n", "registry.py": ""})
    (tmp_path / "configs").mkdir()
    family = repository.RuleFamily(
        "python", "src", "tests", "registry.py", "py", "test_{name}.py", "rules.{name} import"
    )

    findings = repository.check_file_conventions(tmp_path, _policy(rule_families=(family,)))

    assert {finding.message for finding in findings} >= {
        "missing tests/test_example.py",
        "rule is absent from its registry",
    }


def test_file_conventions_accepts_unquoted_eslint_registry_keys(tmp_path: Path) -> None:
    _git_repo(
        tmp_path,
        {
            "packages/typescript/src/rules/stepdown.ts": "export default {};\n",
            "packages/typescript/src/index.ts": "const RULES = {\n  stepdown: implementation,\n} as const;\n",
            "packages/typescript/tests/rules/stepdown.test.ts": "export {};\n",
        },
    )
    (tmp_path / "configs").mkdir()
    family = repository.RuleFamily(
        "typescript",
        "packages/typescript/src/rules",
        "packages/typescript/tests/rules",
        "packages/typescript/src/index.ts",
        "ts",
        "{name}.test.ts",
        '"{name}"',
    )

    findings = repository.check_file_conventions(tmp_path, _policy(rule_families=(family,)))

    assert not findings


@pytest.mark.parametrize(
    ("tasks", "messages"),
    [
        (("a", "b", "c"), []),
        (("a", "c", "b"), ["iac/b must come before iac/c"]),
        (("a", "b", "b", "c"), ["iac/b has more than one task"]),
        (("a", "c"), ["iac/b has no task"]),
        (("a", "b", "c", "d"), ["iac/d is not a live rule"]),
    ],
    ids=["sorted", "unsorted", "repeated", "missing", "retired"],
)
def test_file_conventions_check_calibration_tasks(tmp_path: Path, tasks: tuple[str, ...], messages: list[str]) -> None:
    campaign = {"tasks": [{"family": "iac", "ruleId": rule} for rule in tasks]}
    inventory = {"rules": [{"family": "iac", "id": rule} for rule in ("a", "b", "c")]}
    _git_repo(
        tmp_path,
        {
            "configs/rule-calibration-campaign.v1.json": json.dumps(campaign),
            "configs/rule-inventory.v1.json": json.dumps(inventory),
        },
    )

    findings = repository.check_file_conventions(tmp_path, _policy())

    assert [finding.message for finding in findings] == messages


def test_file_conventions_reject_forbidden_paths(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"scripts/check.sh": "#!/bin/sh\n"})
    (tmp_path / "configs").mkdir()

    findings = repository.check_file_conventions(tmp_path, _policy(forbidden_paths=("scripts/*",)))

    assert findings[0].where == "scripts/check.sh"


def test_file_conventions_allow_audit_records(tmp_path: Path) -> None:
    _git_repo(tmp_path, {"docs/audits/finding.md": "# Finding\n"})
    (tmp_path / "configs").mkdir()

    findings = repository.check_file_conventions(tmp_path, _policy())

    assert not findings


@pytest.mark.parametrize(
    "document",
    [
        "CODE_OF_CONDUCT.md",
        "CONTRIBUTING.md",
        ".agents/skills/audit-protocol/SKILL.md",
        ".claude/skills/audit-protocol/SKILL.md",
    ],
)
def test_file_conventions_allow_maintained_policy_documents(tmp_path: Path, document: str) -> None:
    _git_repo(tmp_path, {document: "# Project policy\n"})
    (tmp_path / "configs").mkdir()

    findings = repository.check_file_conventions(tmp_path, _policy())

    assert not findings


def test_file_conventions_reject_config_outside_canonical_dir(tmp_path: Path) -> None:
    _git_repo(
        tmp_path, {"package/pyproject.toml": 'extend = "local.toml"\n', "package/local.toml": "line-length = 100\n"}
    )
    (tmp_path / "configs").mkdir()
    reference = repository.ConfigReference("package/pyproject.toml", re.compile(r'^extend = "([^"]+)"$', re.MULTILINE))

    findings = repository.check_file_conventions(tmp_path, _policy(config_references=(reference,)))

    assert findings[0].message == "extended config is outside configs"


def test_file_conventions_allow_exact_managed_root_configs(tmp_path: Path) -> None:
    config = "line-length = 100\n"
    _git_repo(
        tmp_path,
        {
            "configs/ruff.strict.toml": config,
            ".ruff-strict.toml": config,
            "packages/python/pyproject.toml": 'extend = "../../.ruff-strict.toml"\n',
        },
    )
    reference = repository.ConfigReference(
        "packages/*/pyproject.toml", re.compile(r'^extend = "([^"]+)"$', re.MULTILINE)
    )

    findings = repository.check_file_conventions(tmp_path, _policy(config_references=(reference,)))

    assert not findings


def test_file_conventions_reject_drifted_managed_root_config(tmp_path: Path) -> None:
    _git_repo(
        tmp_path,
        {
            "configs/ruff.strict.toml": "line-length = 100\n",
            ".ruff-strict.toml": "line-length = 80\n",
            "packages/python/pyproject.toml": 'extend = "../../.ruff-strict.toml"\n',
        },
    )
    reference = repository.ConfigReference(
        "packages/*/pyproject.toml", re.compile(r'^extend = "([^"]+)"$', re.MULTILINE)
    )

    findings = repository.check_file_conventions(tmp_path, _policy(config_references=(reference,)))

    assert [(finding.where, finding.message) for finding in findings] == [
        (
            ".ruff-strict.toml",
            "generated config drifted from configs/ruff.strict.toml; run `code-standards setup`",
        )
    ]


@pytest.mark.parametrize(
    ("destination", "source"),
    [
        ("pyright.strict.json", "pyright.strict.json"),
        (".basedpyright-strict.json", "basedpyright.strict.json"),
    ],
)
def test_file_conventions_reject_drifted_managed_pyright_layers(tmp_path: Path, destination: str, source: str) -> None:
    _git_repo(
        tmp_path,
        {
            f"configs/{source}": '{"typeCheckingMode": "strict"}\n',
            destination: '{"typeCheckingMode": "basic"}\n',
        },
    )

    findings = repository.check_file_conventions(tmp_path, _policy())

    assert [(finding.where, finding.message) for finding in findings] == [
        (
            destination,
            f"generated config drifted from configs/{source}; run `code-standards setup`",
        )
    ]


def test_file_conventions_reject_extra_exact_config_copy(tmp_path: Path) -> None:
    config = "line-length = 100\n"
    _git_repo(
        tmp_path,
        {
            "configs/ruff.strict.toml": config,
            ".ruff-strict.toml": config,
            "package/copied.toml": config,
        },
    )

    findings = repository.check_file_conventions(tmp_path, _policy())

    assert [(finding.where, finding.message) for finding in findings] == [
        ("package/copied.toml", "duplicates configs/ruff.strict.toml; remove the unmanaged copy")
    ]


@pytest.mark.parametrize(
    ("destination", "source"),
    [(".checkov.yml", "checkov.strict.yml"), ("zizmor.yml", "zizmor.strict.yml")],
)
@pytest.mark.parametrize("state", ["current", "drift", "extra"])
def test_file_conventions_validate_managed_security_configs(
    tmp_path: Path, destination: str, source: str, state: str
) -> None:
    config = "policy: strict\n"
    files = {
        f"configs/{source}": config,
        destination: "policy: relaxed\n" if state == "drift" else config,
    }
    if state == "extra":
        files["package/copied.yml"] = config
    _git_repo(tmp_path, files)

    findings = repository.check_file_conventions(tmp_path, _policy())

    expected = {
        "current": [],
        "drift": [(destination, f"generated config drifted from configs/{source}; run `code-standards setup`")],
        "extra": [("package/copied.yml", f"duplicates configs/{source}; remove the unmanaged copy")],
    }
    assert [(finding.where, finding.message) for finding in findings] == expected[state]


def test_version_references_detect_lock_drift(tmp_path: Path) -> None:
    _git_repo(
        tmp_path,
        {
            "pyproject.toml": '[project]\nversion = "2.0.0"\n',
            "uv.lock": '[[package]]\nname = "demo"\nversion = "1.0.0"\n',
        },
    )
    reference = repository.VersionReference("uv.lock", "uv-lock", "demo", "demo")
    policy = _policy(versions={"demo": ("pyproject.toml",)}, version_references=(reference,), known_locks=("uv.lock",))

    findings = repository.check_versions(tmp_path, policy)

    assert findings[0].message == "demo is 1.0.0, expected 2.0.0"


def test_comment_corpus_defaults_to_an_aggregate_summary(tmp_path: Path) -> None:
    _write(tmp_path / "example.py", '"""One. Two."""\n# Explain why.\n')
    output = io.StringIO()

    assert comment_corpus.emit_summary([tmp_path], output) == 0
    assert output.getvalue().startswith("repository\t0-1\t2\t3+\n")
    assert "repository-1\t1\t1\t0\n" in output.getvalue()
    assert tmp_path.name not in output.getvalue()
    assert "One. Two." not in output.getvalue()


def test_comment_corpus_writes_text_to_a_private_new_file(tmp_path: Path) -> None:
    _write(tmp_path / "example.py", "# Sensitive explanation.\n")
    destination = tmp_path / "corpus.jsonl"

    assert comment_corpus.write_records([tmp_path], destination) == 0
    assert json.loads(destination.read_text(encoding="utf-8")) == {
        "repository": tmp_path.name,
        "path": "example.py",
        "line": 1,
        "language": "python",
        "kind": "comment",
        "sentences": 1,
        "text": "Sensitive explanation.",
    }
    assert destination.stat().st_mode & 0o777 == 0o600

    with pytest.raises(FileExistsError):
        comment_corpus.write_records([tmp_path], destination)


@pytest.mark.parametrize(
    "case",
    [
        ("migration.sql", "SELECT '-- data';\n-- Remove old rows.\n", "sql", "Remove old rows.", "data"),
        ("main.tf", 'name = "# value"\n# Keep the state name stable.\n', "iac", "Keep the state name stable.", "value"),
        ("config.yaml", 'name: "# value"\n# Keep this key stable.\n', "config", "Keep this key stable.", "value"),
        ("config.toml", 'name = "# value"\n# Keep this key stable.\n', "config", "Keep this key stable.", "value"),
        (
            "README.md",
            "```sql\n<!-- example only -->\n```\n<!-- Keep this marker stable. -->\n",
            "markdown",
            "Keep this marker stable.",
            "example only",
        ),
    ],
    ids=["sql", "hcl", "yaml", "toml", "markdown"],
)
def test_comment_corpus_extracts_every_supported_language(
    tmp_path: Path,
    case: tuple[str, str, str, str, str],
) -> None:
    name, source, language, expected, excluded = case
    _write(tmp_path / name, source)

    records = list(comment_corpus.records([tmp_path]))

    assert [(record["language"], record["text"]) for record in records] == [(language, expected)]
    assert all(excluded not in record["text"] for record in records)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("~~~\n<!-- hidden -->\n```\n<!-- also hidden -->\n~~~\n<!-- visible -->", ["visible"]),
        ("<!-- first\n```\nlast -->\n<!-- second -->", ["first\n```\nlast", "second"]),
        ("<!-- unterminated\n~~~\nretained", ["unterminated\n~~~\nretained"]),
    ],
    ids=["different-fence-keeps-block-open", "fence-inside-comment", "unterminated-comment"],
)
def test_markdown_modes_preserve_comment_ownership_and_unfinished_input(
    tmp_path: Path, source: str, expected: list[str]
) -> None:
    _write(tmp_path / "README.md", source)
    assert [record["text"] for record in comment_corpus.records([tmp_path])] == expected


def test_comment_corpus_skips_symlinked_files(tmp_path: Path) -> None:
    outside = _write(tmp_path.parent / f"{tmp_path.name}-outside.py", "# Sensitive explanation.\n")
    (tmp_path / "linked.py").symlink_to(outside)
    output = io.StringIO()

    comment_corpus.emit_summary([tmp_path], output)

    assert output.getvalue() == "repository\t0-1\t2\t3+\n"


def test_comment_corpus_rejects_a_file_swapped_to_a_symlink(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = _write(tmp_path / "example.py", "# Initial comment.\n")
    outside = _write(tmp_path.parent / f"{tmp_path.name}-outside.py", "# Sensitive explanation.\n")
    original_open = os.open

    def swap_before_open(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if path == "example.py":
            source.unlink()
            source.symlink_to(outside)
        return original_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.comment_corpus.os.open", swap_before_open
    )

    assert list(comment_corpus.records([tmp_path])) == []


def test_comment_corpus_removes_partial_output_after_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class ExtractionError(Exception):
        pass

    destination = tmp_path / "corpus.jsonl"
    failure = ExtractionError()

    def fail(_roots: Sequence[Path]) -> Never:
        raise failure

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        comment_corpus, "records", fail
    )

    with pytest.raises(ExtractionError):
        comment_corpus.write_records([tmp_path], destination)

    assert not destination.exists()
    assert list(tmp_path.glob(".corpus.jsonl.*.tmp")) == []


def test_comment_corpus_does_not_remove_a_colliding_staging_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    destination = tmp_path / "corpus.jsonl"
    staging = tmp_path / ".corpus.jsonl.collision.tmp"
    marker = _write(staging / "owned-by-another-process", "keep")

    def collision_token(_length: int) -> str:
        return "collision"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.comment_corpus.secrets.token_hex", collision_token
    )

    with pytest.raises(FileExistsError):
        comment_corpus.write_records([tmp_path], destination)

    assert marker.read_text(encoding="utf-8") == "keep"
    assert not destination.exists()


def test_comment_corpus_rejects_a_staging_file_swap(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _write(tmp_path / "example.py", "# Initial comment.\n")
    destination = tmp_path / "corpus.jsonl"
    replacement = _write(tmp_path / "replacement.jsonl", '{"text": "attacker controlled"}\n')
    original_link = os.link

    def swap_before_link(
        source: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        target: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
        follow_symlinks: bool = True,
    ) -> None:
        assert src_dir_fd is not None
        os.unlink(source, dir_fd=src_dir_fd)
        os.symlink(replacement, source, dir_fd=src_dir_fd)
        original_link(
            source,
            target,
            src_dir_fd=src_dir_fd,
            dst_dir_fd=dst_dir_fd,
            follow_symlinks=follow_symlinks,
        )

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.comment_corpus.os.link", swap_before_link
    )

    with pytest.raises(RuntimeError, match="staging file changed"):
        comment_corpus.write_records([tmp_path], destination)

    assert replacement.read_text(encoding="utf-8") == '{"text": "attacker controlled"}\n'
    assert destination.is_symlink()
    assert destination.resolve() == replacement
    staging_directories = list(tmp_path.glob(".corpus.jsonl.*.tmp"))
    assert len(staging_directories) == 1
    assert (staging_directories[0] / "records").is_symlink()


def test_comment_corpus_does_not_delete_a_destination_replaced_after_publication(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write(tmp_path / "example.py", "# Initial comment.\n")
    destination = tmp_path / "corpus.jsonl"
    original_fsync = os.fsync
    callback_state = _CallbackState(calls=0)

    def replace_before_directory_fsync(descriptor: int) -> None:
        callback_state.calls += 1
        if callback_state.calls == 2:
            destination.unlink()
            _write(destination, "owned by another process")
            error = OSError("directory fsync failed")
            raise error
        original_fsync(descriptor)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.comment_corpus.os.fsync", replace_before_directory_fsync
    )

    with pytest.raises(OSError, match="directory fsync failed"):
        comment_corpus.write_records([tmp_path], destination)

    assert destination.read_text(encoding="utf-8") == "owned by another process"
    assert list(tmp_path.glob(".corpus.jsonl.*.tmp")) == []


def test_comment_corpus_does_not_use_or_remove_a_swapped_staging_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    destination = tmp_path / "corpus.jsonl"
    staging = tmp_path / ".corpus.jsonl.swap.tmp"
    moved = tmp_path / "original-staging"
    original_open = os.open

    def swap_before_open(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if path == staging.name:
            staging.rename(moved)
            staging.mkdir()
        return original_open(path, flags, mode, dir_fd=dir_fd)

    def swap_token(_length: int) -> str:
        return "swap"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.comment_corpus.secrets.token_hex", swap_token
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.comment_corpus.os.open", swap_before_open
    )

    with pytest.raises(RuntimeError, match="staging directory changed"):
        comment_corpus.write_records([tmp_path], destination)

    assert staging.is_dir()
    assert moved.is_dir()
    assert list(staging.iterdir()) == []
    assert list(moved.iterdir()) == []
    assert not destination.exists()


def test_comment_corpus_rejects_a_nonsticky_shared_output_directory(tmp_path: Path) -> None:
    output_directory = tmp_path / "shared"
    output_directory.mkdir(mode=0o777)
    output_directory.chmod(0o777)

    with pytest.raises(PermissionError, match="group/world writable"):
        comment_corpus.write_records([tmp_path], output_directory / "corpus.jsonl")


def test_comment_corpus_does_not_open_parent_when_token_generation_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class TokenError(Exception):
        pass

    opened: list[object] = []
    failure = TokenError()
    original_open = os.open

    def fail_token(_length: int) -> str:
        raise failure

    def record_open(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int = 0o777,
        *,
        dir_fd: int | None = None,
    ) -> int:
        opened.append((path, flags, mode, dir_fd))
        return original_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.comment_corpus.secrets.token_hex", fail_token
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.comment_corpus.os.open", record_open
    )

    with pytest.raises(TokenError):
        comment_corpus.write_records([tmp_path], tmp_path / "corpus.jsonl")

    assert opened == []


def test_comment_corpus_closes_records_descriptor_when_fstat_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    destination = tmp_path / "corpus.jsonl"
    original_fstat = os.fstat
    callback_state = _CallbackState(calls=0)
    callback_state.records_descriptor = -1

    def fail_records_fstat(descriptor: int) -> os.stat_result:
        callback_state.calls += 1
        if callback_state.calls == 3:
            callback_state.records_descriptor = descriptor
            error = OSError("records fstat failed")
            raise error
        return original_fstat(descriptor)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.comment_corpus.os.fstat", fail_records_fstat
    )

    with pytest.raises(OSError, match="records fstat failed"):
        comment_corpus.write_records([tmp_path], destination)

    with pytest.raises(OSError, match="Bad file descriptor"):
        original_fstat(callback_state.records_descriptor)
    assert not destination.exists()
    assert list(tmp_path.glob(".corpus.jsonl.*.tmp")) == []


@pytest.mark.parametrize(
    "hook_type", ["pre-commit", "pre-push", "commit-msg", "post-checkout", "post-commit", "post-merge"]
)
@pytest.mark.parametrize("legacy_managed", [False, True], ids=("generated", "previous-managed"))
def test_hook_install_resolves_environment_binaries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, hook_type: str, legacy_managed: bool
) -> None:
    calls: list[list[str]] = []
    shims = tmp_path / "mise/shims"
    shims.mkdir(parents=True)
    (shims / "uvx").touch(mode=0o755)

    def which(name: str, *, path: str | None = None) -> str:
        assert path is not None
        return str(tmp_path / "mise/installs/uv/0.13.14/uvx") if name == "uvx" else f"/bin/{name}"

    def run(argv: list[str], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({hook_type: {}}))

    def git(_root: Path, *args: str) -> str:
        return f".git/{args[-1]}\n"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks.shutil.which", which
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks.subprocess.run", run
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks._git", git
    )
    native = _write(tmp_path / "installed" / "lefthook", "native binary")
    native.chmod(0o755)
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks._native_binary", lambda: native
    )
    hook = tmp_path / ".git/hooks" / hook_type
    hook.parent.mkdir(parents=True)
    arguments = " --no-auto-install" if legacy_managed else ""
    _write(hook, f'#!/bin/sh\ncall_lefthook run "{hook_type}"{arguments} "$@"\n')
    _write(tmp_path / "lefthook.yml", f"{hook_type}: {{}}\n")

    hooks.install(tmp_path)
    hooks.install(tmp_path)

    assert calls[0] == ["/bin/lefthook", "dump", "--format", "json"]
    assert calls[1] == ["/bin/lefthook", "install", "-f"]
    durable = hook.parent / ".sarj-lefthook"
    assert durable.read_text(encoding="utf-8") == "native binary"
    assert stat.S_IMODE(durable.stat().st_mode) == 0o755
    assert hooks.is_durable_binary(durable)
    assert hook.read_text(encoding="utf-8").count(f"export LEFTHOOK_BIN={durable.as_posix()}") == 1
    assert hook.read_text(encoding="utf-8").count("# sarj-standards: empty-index gate") == (hook_type == "pre-commit")
    assert hooks.managed_hook_call(hook_type) in hook.read_text(encoding="utf-8")
    assert hook.read_text(encoding="utf-8").count("--no-stage-fixed") == (hook_type == "pre-commit")
    assert hook.read_text(encoding="utf-8").count(f'export PATH={shims}:"$PATH" # sarj-standards: uvx-path') == 1


@pytest.mark.parametrize("count", [0, 2], ids=("missing", "duplicate"))
@pytest.mark.parametrize("hook_type", ["pre-push", "post-checkout", "post-commit", "post-merge"])
def test_configured_hook_requires_a_unique_managed_entry_point(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int, hook_type: str
) -> None:
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    hook = hooks_dir / hook_type
    original = "#!/bin/sh\n" + f'call_lefthook run "{hook_type}" "$@"\n' * count
    _write(hook, original)
    _write(tmp_path / "lefthook.yml", f"{hook_type}: {{}}\n")

    def run(argv: list[str], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        if argv[1] == "rev-parse":
            return subprocess.CompletedProcess(argv, 0, stdout=f".git/{argv[-1]}\n")
        contents = json.dumps({hook_type: {}}) if argv[1] == "dump" else ""
        return subprocess.CompletedProcess(argv, 0, stdout=contents)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- the external installer output is the behavior under test.
        "sarj_standards.libs.repository.hooks.subprocess.run", run
    )

    with pytest.raises(OSError, match=f"no unique {hook_type} entry point"):
        hooks.install(tmp_path)

    assert hook.read_text(encoding="utf-8") == original
    assert not (hooks_dir / ".sarj-lefthook").exists()


def test_managed_hook_environment_requires_one_executable_uvx_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    hooks_dir = tmp_path / ".git" / "hooks"
    durable = _write(hooks_dir / ".sarj-lefthook", "native")
    durable.chmod(0o755)
    uvx_directory = tmp_path / "managed tools"
    uvx = _write(uvx_directory / "uvx", "#!/bin/sh\n")
    uvx.chmod(0o755)
    hook = _write(
        hooks_dir / "commit-msg",
        "#!/bin/sh\n"
        f"export LEFTHOOK_BIN={durable.as_posix()}\n"
        f"export PATH='{uvx_directory.as_posix()}':\"$PATH\" # sarj-standards: uvx-path\n"
        + hooks.managed_hook_call("commit-msg")
        + "\n",
    )

    def durable_binary(path: Path) -> bool:
        return path == durable

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        hooks, "is_durable_binary", durable_binary
    )

    assert hooks.has_durable_environment(hook)

    _write(hook, f"#!/bin/sh\nexport LEFTHOOK_BIN={durable.as_posix()}\n")
    assert not hooks.has_durable_environment(hook)


@pytest.mark.parametrize("failure", ["dump", "shape", "validate"])
@pytest.mark.parametrize("hook_type", ["pre-commit", "post-checkout", "post-commit", "post-merge"])
def test_hook_install_rolls_back_every_hook_when_validation_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    failure: str,
    hook_type: str,
) -> None:
    hooks_dir = tmp_path / ".git" / "hooks"
    original = _write(hooks_dir / hook_type, "#!/bin/sh\noriginal\n")
    original.chmod(0o744)
    native = _write(tmp_path / "installed" / "lefthook", "native binary")
    native.chmod(0o755)
    _write(tmp_path / "lefthook.yml", f"{hook_type}: {{}}\n")

    def which(name: str, *, path: str | None = None) -> str:
        assert path is not None
        return f"/bin/{name}"

    callback_state = _CallbackState(installed=False)

    def run(argv: list[str], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        if argv[1] == "install":
            callback_state.installed = True
            _write(original, f'#!/bin/sh\nchanged\ncall_lefthook run "{hook_type}" "$@"\n')
            _write(hooks_dir / f"{hook_type}.legacy", "partial legacy\n")
            if hook_type != "pre-commit":
                _write(hooks_dir / f"{hook_type}.old", "partial native backup\n")
            _write(hooks_dir / "commit-msg", "#!/bin/sh\nnew\n")
            return subprocess.CompletedProcess(argv, 0)
        if argv[1] == "dump" and not callback_state.installed:
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({hook_type: {}}))
        if argv[1] == "dump" and failure != "dump":
            contents = "[]" if failure == "shape" else json.dumps({hook_type: {}})
            return subprocess.CompletedProcess(argv, 0, stdout=contents)
        raise subprocess.CalledProcessError(1, argv)

    def binary(_name: str) -> Path:
        return Path("/bin/true")

    def native_binary() -> Path:
        return native

    def git(_root: Path, *args: str) -> str:
        return f".git/{args[-1]}\n"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks.shutil.which", which
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        hooks, "_binary", binary
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        hooks, "_native_binary", native_binary
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        hooks, "_git", git
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks.subprocess.run", run
    )

    with pytest.raises(ValueError if failure == "shape" else subprocess.CalledProcessError):
        hooks.install(tmp_path)

    assert original.read_text(encoding="utf-8") == "#!/bin/sh\noriginal\n"
    assert stat.S_IMODE(original.stat().st_mode) == 0o744
    assert not (hooks_dir / f"{hook_type}.legacy").exists()
    assert not (hooks_dir / f"{hook_type}.old").exists()
    assert not (hooks_dir / "commit-msg").exists()
    assert not (hooks_dir / ".sarj-lefthook").exists()


@pytest.mark.parametrize("hook_type", ["post-checkout", "post-commit", "post-merge"])
@pytest.mark.parametrize("boundary", ["inner", "outer-lefthook", "outer-precommit"])
@pytest.mark.parametrize("configured", [False, True])
@pytest.mark.parametrize("link_kind", ["symlink", "hardlink"])
@pytest.mark.parametrize("remote", [False, True])
def test_linked_post_hooks_are_validated_only_when_the_installer_can_change_them(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    hook_type: str,
    boundary: str,
    *,
    configured: bool,
    link_kind: str,
    remote: bool,
) -> None:
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    target = _write(tmp_path / "custom-hook", "custom hook\n")
    hook = hooks_dir / hook_type
    if link_kind == "symlink":
        hook.symlink_to(target)
    else:
        hook.hardlink_to(target)
    _write(tmp_path / "lefthook.yml", "pre-commit: {}\n")

    def run(argv: list[str], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        if "rev-parse" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout=f".git/{argv[-1]}\n")
        if argv[1:2] == ["dump"]:
            configuration: dict[str, object] = {hook_type if configured else "pre-commit": {}}
            if remote:
                configuration["remotes"] = [{"git_url": "/owned-local-remote"}]
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(configuration))
        if boundary == "inner":
            raise subprocess.CalledProcessError(7, argv)
        return subprocess.CompletedProcess(argv, 7)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- isolate installer failure after ownership validation.
        "sarj_standards.libs.repository.hooks.subprocess.run", run
    )

    def install() -> int:
        if boundary == "inner":
            return hooks.install(tmp_path)
        label = "Lefthook repository hooks" if boundary == "outer-lefthook" else "pre-commit hooks"
        return lifecycle.execute([lifecycle.Command(label, ("git",), tmp_path)])

    if configured and not remote and boundary != "outer-precommit":
        with pytest.raises(OSError, match=r"symlink|hard-linked"):
            install()
    elif boundary == "inner":
        with pytest.raises(subprocess.CalledProcessError) as error:
            install()
        assert error.value.returncode == 7
    else:
        assert install() == 7
    assert target.read_text(encoding="utf-8") == "custom hook\n"
    assert hook.is_symlink() if link_kind == "symlink" else hook.stat().st_ino == target.stat().st_ino


@pytest.mark.parametrize("hook_type", ["post-checkout", "post-commit", "post-merge"])
@pytest.mark.parametrize("cached", [False, True])
def test_remote_post_hooks_keep_native_installation_behavior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hook_type: str, *, cached: bool
) -> None:
    hook = tmp_path / ".git" / "hooks" / hook_type
    hook.parent.mkdir(parents=True)
    _write(tmp_path / "lefthook.yml", "pre-push: {}\n")
    native_hook = f'#!/bin/sh\ncall_lefthook run "{hook_type}" "$@"\n'
    callback_state = _CallbackState(installed=False)

    def run(argv: list[str], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        if "rev-parse" in argv:
            return subprocess.CompletedProcess(argv, 0, stdout=f".git/{argv[-1]}\n")
        if argv[1] == "install":
            callback_state.installed = True
            _write(hook, native_hook)
        configuration: dict[str, object] = {"remotes": [{"git_url": "/owned-local-remote"}]}
        if cached or callback_state.installed:
            configuration[hook_type] = {}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(configuration))

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- a refreshed remote's post hook must retain native installer behavior.
        "sarj_standards.libs.repository.hooks.subprocess.run", run
    )

    assert hooks.install(tmp_path) == 0
    assert callback_state.installed
    assert hook.read_text(encoding="utf-8") == native_hook
    assert not (hook.parent / ".sarj-lefthook").exists()


@pytest.mark.parametrize(
    ("link_kind", "expected_error"),
    [
        pytest.param("symlink", "refusing symlink mutation target", id="symlink"),
        pytest.param("hardlink", "refusing hard-linked mutation target", id="hardlink"),
    ],
)
def test_hook_install_refuses_linked_durable_binary_without_overwriting_its_target(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    link_kind: str,
    expected_error: str,
) -> None:
    calls: list[list[str]] = []
    native = _write(tmp_path / "installed" / "lefthook", "new binary")
    hook = _write(tmp_path / ".git" / "hooks" / "pre-commit", '#!/bin/sh\ncall_lefthook run "pre-commit" "$@"\n')
    victim = _write(tmp_path / "outside", "keep me")
    durable = hook.parent / ".sarj-lefthook"
    if link_kind == "symlink":
        durable.symlink_to(victim)
    else:
        durable.hardlink_to(victim)
    _write(tmp_path / "lefthook.yml", "pre-commit: {}\n")

    def run(argv: list[str], **_kwargs: Unpack[SubprocessOptions]) -> None:
        calls.append(argv)

    def binary(_name: str) -> Path:
        return Path("/bin/true")

    def git(_root: Path, *_args: str) -> str:
        return ".git/hooks/pre-commit\n"

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks._binary", binary
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks._native_binary", lambda: native
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks._git", git
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks.subprocess.run", run
    )

    with pytest.raises(OSError, match=expected_error):
        hooks.install(tmp_path)

    assert calls == []
    assert victim.read_text(encoding="utf-8") == "keep me"


@pytest.mark.parametrize("layout", ["present", "missing-binary", "missing-distribution"])
@pytest.mark.parametrize(
    "runtime",
    [
        pytest.param(("Darwin", "arm64", "lefthook-darwin-arm64", "lefthook"), id="macos-arm64"),
        pytest.param(("Linux", "aarch64", "lefthook-linux-arm64", "lefthook"), id="linux-arm64"),
        pytest.param(("Windows", "AMD64", "lefthook-windows-x86_64", "lefthook.exe"), id="windows-x64"),
    ],
)
def test_native_hook_binary_matches_the_runtime_platform(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    runtime: tuple[str, str, str, str],
    layout: str,
) -> None:
    system, machine, directory, filename = runtime
    expected = _write(tmp_path / "lefthook" / "bin" / directory / filename, "binary")

    def which(name: str, *, path: str | None = None) -> str:
        assert path is not None
        return f"/bin/{name}"

    def run(argv: list[str], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 0, stdout='{"pre-commit": {}}')

    def git(_root: Path, *_args: str) -> str:
        return ".git/hooks/pre-commit\n"

    metadata = tmp_path / "lefthook-2.3.3.dist-info"
    _write(metadata / "METADATA", "Name: lefthook\nVersion: 2.3.3\n")

    def installed_distribution(name: str) -> PathDistribution:
        assert name == "lefthook"
        if layout == "missing-distribution":
            raise PackageNotFoundError(name)
        return PathDistribution(metadata)

    hook = _write(tmp_path / ".git/hooks/pre-commit", '#!/bin/sh\ncall_lefthook run "pre-commit" "$@"\n')
    _write(tmp_path / "lefthook.yml", "pre-commit: {}\n")
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks.shutil.which", which
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks.subprocess.run", run
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks._git", git
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks.platform.system", lambda: system
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks.platform.machine", lambda: machine
    )
    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- filesystem and tool lookup interception is the behavior under test.
        "sarj_standards.libs.repository.hooks.distribution", installed_distribution
    )

    durable = hook.parent / f".sarj-lefthook{expected.suffix}"
    if layout != "present":
        expected.unlink()
        with pytest.raises(OSError, match="native Lefthook"):
            hooks.install(tmp_path)
        assert not durable.exists()
        return

    hooks.install(tmp_path)
    assert durable.read_text(encoding="utf-8") == "binary"


def test_live_rule_inventory_is_machine_readable() -> None:
    root = Path(__file__).parents[3]

    inventory = rule_maintenance.inventory(root)

    assert inventory
    assert {item["family"] for item in inventory} == {"python", "sql", "iac", "text", "typescript"}


def test_live_rule_inventory_does_not_depend_on_consumer_repository_layout(tmp_path: Path) -> None:
    inventory = rule_maintenance.inventory(tmp_path)

    typescript = [item for item in inventory if item["family"] == "typescript"]
    assert typescript
    assert {item["id"] for item in typescript} == set(ledger.load().rules[ledger.OXLINT])


def test_retired_rename_sync_preserves_historical_aliases_outside_live_source(tmp_path: Path) -> None:
    _write(tmp_path / "packages" / "typescript" / "src" / "rules" / "_renamed-rules.ts", "export const renames = {};\n")
    previous: dict[str, JsonValue] = {
        "retired": [
            {
                "id": "historical-alias",
                "kind": "iac",
                "status": "renamed",
                "replacement": "current-rule",
                "note": "Use the current rule.",
            },
            {
                "id": "live-alias",
                "kind": "iac",
                "status": "renamed",
                "replacement": "live-rule",
                "note": "Use the live rule.",
            },
        ]
    }

    retired = rule_maintenance._retired(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal _retired contract directly with controlled fixture data.
        previous,
        tmp_path,
        {("iac", "live-alias"): "live-rule"},
    )

    assert {str(entry["id"]) for entry in retired} == {"historical-alias", "live-alias"}


@pytest.mark.parametrize("registry_name", ["RULES", "rules"])
@pytest.mark.parametrize("rule_key", ['"prefer-modern-syntax"', "stepdown"])
def test_typescript_rule_names_supports_canonical_and_legacy_registry_names(
    tmp_path: Path, registry_name: str, rule_key: str
) -> None:
    _write(
        tmp_path / "packages/typescript/src/index.ts",
        f"const {registry_name} = {{\n  {rule_key}: implementation,\n}} as const;\n",
    )

    assert repository.typescript_rule_names(tmp_path) == [rule_key.strip('"')]


def test_hook_runner_accepts_exact_declared_dependency_pin(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    dependencies = requires("code-standards")
    assert dependencies is not None
    requirements = tuple(Requirement(value) for value in dependencies)
    lefthook = [requirement for requirement in requirements if requirement.name == "lefthook"]
    assert len(lefthook) == 1
    pins = tuple(lefthook[0].specifier)
    assert len(pins) == 1
    assert pins[0].operator == "=="
    assert version("lefthook") == pins[0].version
    _git(tmp_path, "init")
    monkeypatch.chdir(tmp_path)
    assert hooks.run(["version"]) == 0
