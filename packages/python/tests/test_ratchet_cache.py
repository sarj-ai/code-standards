from __future__ import annotations

import hashlib
import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint._ratchet_cache import SuppressionCountCache
from sarj_python_lint._ratchet_cli import main
from sarj_python_lint.ratchet import count_source


if TYPE_CHECKING:
    from collections import Counter
    from collections.abc import Mapping
    from pathlib import Path


@pytest.fixture
def ratchet_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    monkeypatch.delenv("CI", raising=False)
    package = tmp_path / "service"
    package.mkdir()
    (package / "first.py").write_text("x = 1  # noqa: F401\n", encoding="utf-8")
    (package / "second.py").write_text("y = 2\n", encoding="utf-8")
    assert main([str(tmp_path), "--update"]) == 0
    return tmp_path


@pytest.fixture
def counted_sources(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    counted: list[str] = []

    def observe(source: str, *, ruff_aliases: Mapping[str, str] | None = None) -> Counter[str]:
        counted.append(source)
        return count_source(source, ruff_aliases=ruff_aliases)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Observe production CLI dispatch without injecting a different scan path.
        "sarj_python_lint._ratchet_cache.count_source", observe
    )
    return counted


def test_check_reuses_unchanged_source_counts(
    ratchet_repository: Path, counted_sources: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    args = [str(ratchet_repository)]
    assert main(args) == 0
    original = capsys.readouterr().out.splitlines()[-1]
    assert counted_sources == ["x = 1  # noqa: F401\n", "y = 2\n"]
    counted_sources.clear()

    assert main(args) == 0
    assert capsys.readouterr().out == f"{original}\n"
    assert not counted_sources


def test_check_recounts_an_edited_source(
    ratchet_repository: Path, counted_sources: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    args = [str(ratchet_repository)]
    assert main(args) == 0
    counted_sources.clear()
    changed = "y = 2  # noqa: F401\n"
    (ratchet_repository / "service" / "second.py").write_text(changed, encoding="utf-8")
    assert main(args) == 1
    diagnostic = capsys.readouterr().out
    assert "FAIL[code] noqa:F401: 2 suppressions, ceiling 1." in diagnostic
    assert "FAIL[file-selector] service/second.py [noqa:F401]" in diagnostic
    assert counted_sources == [changed]


def test_check_recounts_after_alias_change_or_cache_corruption(ratchet_repository: Path) -> None:
    args = [str(ratchet_repository)]
    assert main(args) == 0
    cache = ratchet_repository / ".git" / "sarj-policy-cache" / "suppression-counts"
    contents = cache.read_text(encoding="utf-8")
    assert '"noqa:F401":1' in contents
    cache.write_text(contents.replace('"noqa:F401":1', '"noqa:F401":2'), encoding="utf-8")
    assert main(args) == 0
    assert cache.read_text(encoding="utf-8") == contents

    changed_aliases = SuppressionCountCache.open(ratchet_repository, {})
    assert changed_aliases is not None
    source = (ratchet_repository / "service" / "first.py").read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="unknown Ruff suppression selector: F401"):
        changed_aliases.count(source)


def test_cache_recounts_when_payload_contains_duplicate_keys(tmp_path: Path) -> None:
    source = "x = 1  # noqa: F401\n"
    digest = hashlib.sha256(source.encode()).hexdigest()
    entry = json.dumps({digest: {"noqa:F401": 2}}, separators=(",", ":"))[1:-1]
    payload = f"{{{entry},{entry}}}"
    identity = "test-ratchet"
    checksum = hashlib.sha256(f"{identity}{payload}".encode()).hexdigest()
    path = tmp_path / "suppression-counts"
    path.write_text(f"{checksum}\n{payload}", encoding="utf-8")

    cache = SuppressionCountCache(path, identity, {"F401": "F401"})
    assert cache.count(source) == {"noqa:F401": 1}
