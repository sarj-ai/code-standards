from collections import Counter
from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] -- fixed local Git metadata query.
import sys
from typing import TYPE_CHECKING, Self

from sarj_python_lint._filesystem import atomic_write_text
from sarj_python_lint.json_boundary import is_object_mapping
from sarj_python_lint.ratchet import count_source


if TYPE_CHECKING:
    from collections.abc import Mapping


def _cache_path(root: Path) -> Path | None:
    ci = os.environ.get("CI", "").lower() in {"1", "true"}  # ruff: ignore[banned-api] -- keep CI checks independent of local caches.
    if ci or not (root / ".git").exists() or (git := shutil.which("git")) is None:
        return None
    result = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] -- fixed arguments query the local Git directory.
        [str(Path(git).resolve()), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=root,
        capture_output=True,
        check=False,
        shell=False,
    )
    if result.returncode != 0:
        return None
    directory = Path(os.fsdecode(result.stdout.removesuffix(b"\n")))
    if not directory.is_absolute() or not directory.is_dir():
        return None
    return directory / "sarj-policy-cache" / "suppression-counts"


def _identity(ruff_aliases: Mapping[str, str]) -> str:
    implementation = Path(__file__)
    digest = hashlib.sha256(sys.version.encode())
    digest.update(json.dumps(dict(ruff_aliases), sort_keys=True).encode())
    digest.update(implementation.read_bytes())
    digest.update(implementation.with_name("ratchet.py").read_bytes())
    return digest.hexdigest()


def _checksum(identity: str, payload: str) -> str:
    return hashlib.sha256((identity + payload).encode()).hexdigest()


def _read_entries(path: Path, identity: str) -> dict[str, dict[str, int]]:
    try:
        checksum, _, payload = path.read_text(encoding="utf-8").partition("\n")
        if checksum != _checksum(identity, payload):
            return {}
        raw: object = json.loads(payload)  # pyright: ignore[reportAny] -- validate the decoded cache shape below.
        if json.dumps(raw, allow_nan=False, separators=(",", ":")) != payload:
            return {}
    except OSError, RecursionError, ValueError:
        return {}
    if not is_object_mapping(raw):
        return {}
    return {
        digest: counts
        for digest, entry in raw.items()
        if isinstance(digest, str) and (counts := _decode_counts(entry)) is not None
    }


def _decode_counts(raw: object) -> dict[str, int] | None:
    if not is_object_mapping(raw):
        return None
    counts: dict[str, int] = {}
    for selector, count in raw.items():
        if not isinstance(selector, str) or not isinstance(count, int) or isinstance(count, bool) or count <= 0:
            return None
        counts[selector] = count
    return counts


class SuppressionCountCache:
    def __init__(self, path: Path, identity: str, ruff_aliases: Mapping[str, str]) -> None:
        self._path = path
        self._identity = identity
        self._ruff_aliases = ruff_aliases
        self._previous = _read_entries(path, identity)
        self._current: dict[str, dict[str, int]] = {}

    @classmethod
    def open(cls, root: Path, ruff_aliases: Mapping[str, str]) -> Self | None:
        with suppress(OSError):
            if (path := _cache_path(root)) is not None:
                return cls(path, _identity(ruff_aliases), ruff_aliases)
        return None

    def count(self, source: str) -> Counter[str]:
        digest = hashlib.sha256(source.encode("utf-8", errors="surrogatepass")).hexdigest()
        if (cached := self._current.get(digest, self._previous.get(digest))) is None:
            cached = dict(count_source(source, ruff_aliases=self._ruff_aliases))
        self._current[digest] = cached
        return Counter(cached)

    def save(self) -> None:
        if self._current == self._previous:
            return
        with suppress(OSError):
            payload = json.dumps(self._current, separators=(",", ":"))
            self._path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self._path, f"{_checksum(self._identity, payload)}\n{payload}")
