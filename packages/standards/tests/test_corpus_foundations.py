from __future__ import annotations

from dataclasses import replace
import os
import shutil
import subprocess
from typing import TYPE_CHECKING, Unpack

import pytest

from sarj_standards.libs.corpus import (
    CorpusKind,
    CorpusManifest,
    CorpusSnapshot,
    CorpusSource,
    CorpusVisibility,
    load_manifest,
    load_private_overlay,
    merge_manifests,
    snapshot,
    verify,
)
from sarj_standards.libs.corpus.snapshot import verify_inventory


if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from tests.call_contracts import SubprocessOptions


_EMPTY_DIGEST = "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
_GIT_ROUTING_VARIABLES = frozenset({"GIT_DIR", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_WORK_TREE"})


def _source(root: Path, *, digest: str = _EMPTY_DIGEST) -> CorpusSource:
    return CorpusSource("sample", root, CorpusKind.LOCAL, digest, ("**/*.py",), ("vendor/**",))


def _isolated_git_environment() -> dict[str, str]:
    environment = {
        name: value
        for name, value in os.environ.items()  # ruff: ignore[banned-api] -- reproduce and sanitize hook routing.
        if name not in _GIT_ROUTING_VARIABLES
    }
    environment.update(
        {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_SYSTEM": os.devnull,
        }
    )
    return environment


def test_snapshot_is_stable_and_sensitive_to_selected_content(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    source_file = tmp_path / "src" / "app.py"
    source_file.write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("ignored\n", encoding="utf-8")

    first = snapshot(_source(tmp_path))
    second = snapshot(_source(tmp_path))
    source_file.write_text("VALUE = 2\n", encoding="utf-8")
    changed = snapshot(_source(tmp_path))

    assert first == second
    assert first.files == 1
    assert first.digest != changed.digest


def test_snapshot_value_rejects_invalid_or_empty_identity() -> None:
    with pytest.raises(ValueError, match="sha256"):
        CorpusSnapshot("sample", "not-a-digest", 1, 1)
    with pytest.raises(ValueError, match="counts"):
        CorpusSnapshot("sample", _EMPTY_DIGEST, 0, -1)


@pytest.mark.parametrize("field", ["files", "bytes", "private"])
def test_snapshot_replacement_rejects_ambiguous_counts_or_privacy(field: str) -> None:
    observed = CorpusSnapshot("sample", _EMPTY_DIGEST, 1, 0)
    changes = {field: 1 if field == "private" else True}
    with pytest.raises(TypeError, match="counts must be integers and privacy must be boolean"):
        replace(observed, **changes)


def test_verify_requires_the_declared_content_digest(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    actual = snapshot(_source(tmp_path))

    verified = verify(_source(tmp_path, digest=actual.digest))
    assert (verified.name, verified.digest, verified.files, verified.bytes, verified.revision) == (
        actual.name,
        actual.digest,
        actual.files,
        actual.bytes,
        actual.revision,
    )
    assert verified.verified is True
    assert actual.verified is False
    with pytest.raises(ValueError, match="digest drifted"):
        verify(_source(tmp_path))


def test_verified_inventory_has_named_fields_and_preserves_tuple_unpacking(tmp_path: Path) -> None:
    source_path = tmp_path / "app.py"
    source_path.write_text("VALUE = 1\n", encoding="utf-8")
    source = _source(tmp_path, digest=snapshot(_source(tmp_path)).digest)

    inventory = verify_inventory(source)
    verified, files = inventory

    assert inventory.snapshot is verified
    assert inventory.files == files == (source_path,)


def test_public_manifest_resolves_local_paths_without_network_access(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    manifest = tmp_path / "corpora.toml"
    manifest.write_text(
        "schema = 1\n"
        "[[corpus]]\n"
        'name = "sample"\n'
        'root = "corpus"\n'
        'kind = "local"\n'
        f'digest = "{_EMPTY_DIGEST}"\n'
        'include = ["**/*.py"]\n',
        encoding="utf-8",
    )

    loaded = load_manifest(manifest)

    assert loaded.sources["sample"].root == corpus
    assert loaded.sources["sample"].visibility is CorpusVisibility.PUBLIC


def test_git_manifest_requires_and_preserves_a_full_revision_pin(tmp_path: Path) -> None:
    corpus = tmp_path / "checkout"
    corpus.mkdir()
    revision = "a" * 40
    manifest = tmp_path / "pinned.toml"
    manifest.write_text(
        "schema = 1\n"
        "[[corpus]]\n"
        'name = "pinned-project"\n'
        'root = "checkout"\n'
        'kind = "git"\n'
        f'revision = "{revision}"\n'
        f'digest = "{_EMPTY_DIGEST}"\n'
        'include = ["**/*.py"]\n',
        encoding="utf-8",
    )

    loaded = load_manifest(manifest)

    assert loaded.sources["pinned-project"].kind is CorpusKind.GIT
    assert loaded.sources["pinned-project"].revision == revision


def test_git_corpus_rejects_a_floating_revision(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="should match pattern"):
        CorpusSource(
            "floating",
            tmp_path,
            CorpusKind.GIT,
            _EMPTY_DIGEST,
            ("**/*.py",),
            revision="main",
        )


def test_public_manifest_cannot_masquerade_as_private_overlay(tmp_path: Path) -> None:
    manifest = tmp_path / "corpora.toml"
    manifest.write_text("schema = 1\nprivate = true\n", encoding="utf-8")

    with pytest.raises(ValueError, match="public manifest"):
        load_manifest(manifest)


def test_private_overlay_requires_owner_only_file_and_redacts_identity(tmp_path: Path) -> None:
    corpus = tmp_path / "customer-code"
    corpus.mkdir()
    (corpus / "sample.py").write_text("value = 1\n", encoding="utf-8")
    overlay = tmp_path / "private.toml"
    overlay.write_text(
        "schema = 1\n"
        "private = true\n"
        "[[corpus]]\n"
        'name = "customer-bank"\n'
        f'root = "{corpus}"\n'
        'kind = "local"\n'
        f'digest = "{_EMPTY_DIGEST}"\n'
        'include = ["**/*.py"]\n',
        encoding="utf-8",
    )
    overlay.chmod(0o644)
    with pytest.raises(PermissionError, match="chmod 600"):
        load_private_overlay(overlay)

    overlay.chmod(0o600)
    loaded = load_private_overlay(overlay)
    source = loaded.sources["customer-bank"]

    assert source.report_name == "<private-corpus>"
    assert "customer-bank" not in repr(loaded)
    private_snapshot = snapshot(source)
    assert str(corpus) not in repr(private_snapshot)
    assert private_snapshot.digest not in repr(private_snapshot)
    assert str(corpus) not in repr(loaded)
    assert source.digest not in repr(loaded)

    with pytest.raises(ValueError, match="digest drifted") as error:
        verify(source)
    assert str(corpus) not in str(error.value)
    assert source.digest not in str(error.value)
    assert private_snapshot.digest not in str(error.value)


def test_private_snapshot_errors_do_not_reveal_roots(tmp_path: Path) -> None:
    root = tmp_path / "confidential-customer"
    source = CorpusSource(
        "customer-bank",
        root,
        CorpusKind.LOCAL,
        _EMPTY_DIGEST,
        ("**/*.py",),
        visibility=CorpusVisibility.PRIVATE,
    )

    with pytest.raises(ValueError, match="root is not a directory") as error:
        snapshot(source)

    assert str(root) not in str(error.value)
    assert "customer-bank" not in str(error.value)


def test_private_overlay_invalid_kind_does_not_echo_private_input(tmp_path: Path) -> None:
    overlay = tmp_path / "private.toml"
    overlay.write_text(
        'private = true\n[[corpus]]\nname = "sample"\nroot = "."\n'
        'kind = "confidential-customer"\n'
        f'digest = "{_EMPTY_DIGEST}"\ninclude = ["**/*.py"]\n',
        encoding="utf-8",
    )
    overlay.chmod(0o600)

    with pytest.raises(ValueError, match="Input should be 'local' or 'git'") as error:
        load_private_overlay(overlay)

    assert "confidential-customer" not in str(error.value)
    assert error.value.__cause__ is None


def test_private_overlay_invalid_utf8_uses_redacted_manifest_error(tmp_path: Path) -> None:
    overlay = tmp_path / "confidential-customer.toml"
    overlay.write_bytes(b"private = true\n\xff")
    overlay.chmod(0o600)

    with pytest.raises(ValueError, match="could not read corpus manifest <private-corpus-overlay>") as error:
        load_private_overlay(overlay)

    assert str(overlay) not in str(error.value)
    assert error.value.__cause__ is None


def test_git_corpus_root_must_match_repository_top_level(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    corpus = tmp_path / "repository" / "nested-corpus"
    corpus.mkdir(parents=True)
    (corpus / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    source = CorpusSource(
        "nested",
        corpus,
        CorpusKind.GIT,
        "sha256:" + "0" * 64,
        ("**/*.py",),
        revision="a" * 40,
    )

    completed = subprocess.CompletedProcess(
        args=("git",),
        returncode=0,
        stdout=f"{corpus.parent}\n{'a' * 40}\n",
    )

    def which(_name: str) -> str:
        return "/usr/bin/git"

    def run(*_args: Sequence[str], **_kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        argv = _args[0]
        if isinstance(argv, tuple) and "ls-files" in argv:
            return subprocess.CompletedProcess(("git",), 0, "app.py\0")
        return completed

    monkeypatch.setattr(shutil, "which", which)  # sarj-noqa: SARJ445 -- intercepts Git process discovery
    monkeypatch.setattr(subprocess, "run", run)  # sarj-noqa: SARJ445 -- intercepts Git process discovery

    with pytest.raises(ValueError, match="repository root does not match"):
        snapshot(source)


def test_git_corpus_ignores_ambient_repository_routing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    corpus = tmp_path / "repository"
    corpus.mkdir()
    (corpus / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    revision = "a" * 40
    source = CorpusSource(
        "pinned",
        corpus,
        CorpusKind.GIT,
        "sha256:" + "0" * 64,
        ("**/*.py",),
        revision=revision,
    )
    monkeypatch.setenv("GIT_DIR", "/wrong/repository/.git")
    monkeypatch.setenv("GIT_WORK_TREE", "/wrong/repository")

    def which(_name: str) -> str:
        return "/usr/bin/git"

    monkeypatch.setattr(shutil, "which", which)  # sarj-noqa: SARJ445 -- intercepts Git process discovery

    def run(*_args: Sequence[str], **kwargs: Unpack[SubprocessOptions]) -> subprocess.CompletedProcess[str]:
        environment = kwargs.get("env")
        assert isinstance(environment, dict)
        assert "GIT_DIR" not in environment
        assert "GIT_WORK_TREE" not in environment
        assert environment["GIT_CONFIG_GLOBAL"] == os.devnull
        assert environment["GIT_CONFIG_NOSYSTEM"] == "1"
        argv = _args[0]
        stdout = "app.py\0" if isinstance(argv, tuple) and "ls-files" in argv else f"{corpus}\n{revision}\n"
        return subprocess.CompletedProcess(("git",), 0, stdout)

    monkeypatch.setattr(subprocess, "run", run)  # sarj-noqa: SARJ445 -- intercepts Git process discovery

    assert snapshot(source).revision == revision


def test_git_corpus_selects_only_tracked_existing_files(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git is required")
    corpus = tmp_path / "repository"
    corpus.mkdir()
    tracked = corpus / "tracked.py"
    tracked.write_text("VALUE = 1\n", encoding="utf-8")
    (corpus / "generated.py").write_text("VALUE = 2\n", encoding="utf-8")
    environment = _isolated_git_environment()
    subprocess.run(("git", "init", "-q"), cwd=corpus, check=True, env=environment)
    subprocess.run(("git", "add", "tracked.py"), cwd=corpus, check=True, env=environment)
    subprocess.run(
        (
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "user.name=Standards",
            "-c",
            "user.email=standards@example.invalid",
            "commit",
            "-qm",
            "pin",
        ),
        cwd=corpus,
        check=True,
        env=environment,
    )
    revision = subprocess.run(
        ("git", "rev-parse", "HEAD"),
        cwd=corpus,
        check=True,
        capture_output=True,
        env=environment,
        text=True,
    ).stdout.strip()
    unpinned = CorpusSource(
        "tracked-only",
        corpus,
        CorpusKind.GIT,
        _EMPTY_DIGEST,
        ("**/*.py",),
        revision=revision,
    )

    actual = snapshot(unpinned)

    assert actual.files == 1
    assert actual.bytes == tracked.stat().st_size


def test_public_manifest_rejects_absolute_nonportable_roots(tmp_path: Path) -> None:
    manifest = tmp_path / "corpora.toml"
    manifest.write_text(
        "schema = 1\n"
        "[[corpus]]\n"
        'name = "sample"\n'
        f'root = "{tmp_path}"\n'
        'kind = "local"\n'
        f'digest = "{_EMPTY_DIGEST}"\n'
        'include = ["**/*.py"]\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="must be relative"):
        load_manifest(manifest)


def test_public_manifest_rejects_parent_directory_roots(tmp_path: Path) -> None:
    manifest = tmp_path / "corpora.toml"
    manifest.write_text(
        "schema = 1\n"
        "[[corpus]]\n"
        'name = "sample"\n'
        'root = "../outside"\n'
        'kind = "local"\n'
        f'digest = "{_EMPTY_DIGEST}"\n'
        'include = ["**/*.py"]\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="below the manifest"):
        load_manifest(manifest)


@pytest.mark.parametrize("outside", [True, False])
def test_public_manifest_resolves_symlink_roots_within_its_directory(tmp_path: Path, *, outside: bool) -> None:
    public = tmp_path / "public"
    public.mkdir()
    corpus = (tmp_path if outside else public) / "corpus"
    corpus.mkdir()
    (public / "checkout").symlink_to(corpus, target_is_directory=True)
    manifest = public / "corpora.toml"
    manifest.write_text(
        "[[corpus]]\n"
        'name = "sample"\n'
        'root = "checkout"\n'
        'kind = "local"\n'
        f'digest = "{_EMPTY_DIGEST}"\n'
        'include = ["**/*.py"]\n',
        encoding="utf-8",
    )

    if outside:
        with pytest.raises(ValueError, match="below the manifest"):
            load_manifest(manifest)
    else:
        assert load_manifest(manifest).sources["sample"].root == corpus


def test_corpus_manifest_rejects_boolean_schema(tmp_path: Path) -> None:
    manifest = tmp_path / "corpora.toml"
    manifest.write_text("schema = true\n", encoding="utf-8")

    with pytest.raises(ValueError, match="schema must be an integer"):
        load_manifest(manifest)


_ENTRY = f'[[corpus]]\nname = "sample"\nroot = "."\nkind = "local"\ndigest = "{_EMPTY_DIGEST}"\ninclude = ["*"]\n'


@pytest.mark.parametrize(
    ("document", "error"),
    [
        ("schema = 2\n", "Input should be 1"),
        ("private = 1\n", "valid boolean"),
        (_ENTRY + _ENTRY, "names must be unique"),
        (_ENTRY.replace("sha256:", "md5:"), "should match pattern"),
        (_ENTRY.replace('["*"]', "[]"), "at least 1 item"),
    ],
)
def test_corpus_manifest_rejects_malformed_documents_at_parse(tmp_path: Path, document: str, error: str) -> None:
    manifest = tmp_path / "corpora.toml"
    manifest.write_text(document, encoding="utf-8")

    with pytest.raises(ValueError, match=error):
        load_manifest(manifest)


def test_snapshot_rejects_a_corpus_that_selects_no_files(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="selected no files"):
        snapshot(_source(tmp_path))


def test_private_overlay_cannot_duplicate_a_public_corpus_name(tmp_path: Path) -> None:
    source = _source(tmp_path)
    public = CorpusManifest(tmp_path / "public.toml", {source.name: source})
    private_source = CorpusSource(
        source.name,
        source.root,
        source.kind,
        source.digest,
        source.include,
        visibility=CorpusVisibility.PRIVATE,
    )
    private = CorpusManifest(tmp_path / "private.toml", {source.name: private_source}, private=True)

    with pytest.raises(ValueError, match="unique"):
        merge_manifests(public, private)
