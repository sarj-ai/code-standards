import hashlib
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._autofix import fix_source
from sarj_python_lint.rules.prefer_hashlib_file_digest import PreferHashlibFileDigest


_IMPORTS = "import hashlib\nfrom pathlib import Path\n"
_WHILE = "while chunk := stream.read(SIZE):\n            digest.update(chunk)"
_FOR = 'for chunk in iter(lambda: stream.read(SIZE), b""):\n            digest.update(chunk)'


def _function(
    *,
    created: str = "digest = hashlib.sha256()",
    opened: str = 'with path.open("rb") as stream:',
    loop: str = _WHILE,
    after: str = "return digest.hexdigest()",
    parameter: str = "path: Path",
) -> str:
    return f"SIZE = 4\ndef checksum({parameter}):\n    {created}\n    {opened}\n        {loop}\n    {after}\n"


def _reported_lines(source: str, path: Path = Path("checksums.py")) -> list[int]:
    return [finding.line for finding in PreferHashlibFileDigest().check(path, source)]


def _fixed(source: str) -> str:
    return fix_source(Path("checksums.py"), source, rule_ids=[PreferHashlibFileDigest.id])


def test_documented_examples() -> None:
    verify_native_rule(PreferHashlibFileDigest, analyze)


@pytest.mark.parametrize(
    "source",
    [
        _function(),
        _function(loop=_FOR),
        _function(loop=_FOR.replace("SIZE", "8 * 1024 * 1024")),
        _function(loop='for chunk in iter(lambda: stream.read(8<<20), b""): digest.update(chunk)'),
        _function(opened='with open(path, "rb") as stream:', parameter="path"),
        _function(created="digest = hashlib.md5()"),
    ],
)
def test_a_loop_that_only_hashes_the_file_is_replaced(source: str) -> None:
    source = _IMPORTS + source
    assert _reported_lines(source) == [7]
    algorithm = "md5" if "md5" in source else "sha256"
    opened = source.splitlines()[5]
    assert _fixed(source) == (
        f"{_IMPORTS}SIZE = 4\ndef checksum({'path: Path' if 'path.open' in source else 'path'}):\n{opened}\n"
        f'        digest = hashlib.file_digest(stream, "{algorithm}")\n    return digest.hexdigest()\n'
    )


@pytest.mark.parametrize("size", [0, 3, 4, 5, 300_000])
@pytest.mark.parametrize("loop", [_WHILE, _FOR])
def test_the_fix_computes_the_same_hash(tmp_path: Path, size: int, loop: str) -> None:
    content = bytes(index % 251 for index in range(size))
    target = tmp_path / "content"
    target.write_bytes(content)
    source = _IMPORTS + _function(loop=loop)
    results: list[object] = []
    for text in (source, _fixed(source)):
        namespace: dict[str, object] = {"target": target}
        exec(f"{text}result = checksum(target)\n", namespace)  # ruff: ignore[exec] -- runs the fixed test source
        results.append(namespace["result"])
    assert results == [hashlib.sha256(content).hexdigest()] * 2


_ACCEPTED = {
    "seeded-hash": _function(created='digest = hashlib.sha256(b"v1")'),
    "constructor-option": _function(created="digest = hashlib.md5(usedforsecurity=False)"),
    "prefix-hashed-first": _function(created="digest = hashlib.sha256()\n    digest.update(b'v1')"),
    "variable-length-hash": _function(created="digest = hashlib.shake_128()"),
    "other-module": _function(created="digest = hmac.new(key)"),
    "text-mode": _function(opened='with path.open("r") as stream:'),
    "open-option": _function(opened='with path.open("rb", buffering=0) as stream:'),
    "second-context-manager": _function(opened='with path.open("rb") as stream, other.open("wb") as copy:'),
    "counts-too": _function(loop=f"{_WHILE}\n            total += len(chunk)"),
    "skips-a-header": _function(loop=f"stream.seek(4)\n        {_WHILE}"),
    "reads-again": _function(loop=f"{_WHILE}\n        stream.seek(0)"),
    "changed-chunk": _function(loop=_WHILE.replace("update(chunk)", "update(chunk.strip())")),
    "other-stream": _function(loop=_WHILE.replace("stream.read", "other.read")),
    "other-hash": _function(loop=_WHILE.replace("digest.update", "other.update")),
    "other-sentinel": _function(loop=_FOR.replace('b""', 'b"\\n"')),
    "loop-else": _function(loop=f"{_WHILE}\n        else:\n            finish()"),
    "size-has-effects": _function(loop=_WHILE.replace("SIZE", "next(sizes)")),
    "shadowed-iter": f"def iter(*_): ...\n{_function(loop=_FOR)}",
    "wildcard-import": f"from io import *\n{_function()}",
    "suppressed": _function(loop=_WHILE.replace("SIZE):", "SIZE):  # sarj-noqa: SARJ857 -- needs our own chunks")),
}


def test_other_loops_are_accepted(subtests: pytest.Subtests) -> None:
    for case, source in _ACCEPTED.items():
        with subtests.test(case):
            assert _reported_lines(_IMPORTS + source) == []


_LEFT_TO_THE_AUTHOR = {
    "unproven-opener": _IMPORTS + _function(parameter="path"),
    "imported-constructor": (
        f"from hashlib import sha256\n{_function(created='digest = sha256()', opened='with open(path, "rb") as stream:')}"
    ),
    "comment": _IMPORTS + _function(created="digest = hashlib.sha256()  # pinned"),
    "shared-line": _IMPORTS + _function(created="size = 0; digest = hashlib.sha256()"),
    "chunk-read-later": _IMPORTS + _function(after="return digest.hexdigest(), chunk"),
    "chunk-captured": _IMPORTS + _function(after="return lambda: (digest, chunk)"),
    "chunk-deleted": _IMPORTS + _function(after="del chunk\n    return digest.hexdigest()"),
    "open-failure-handled": (
        f"{_IMPORTS}def checksum(path: Path):\n    try:\n        digest = hashlib.sha256()\n"
        '        with path.open("rb") as stream:\n            while chunk := stream.read(4):\n'
        "                digest.update(chunk)\n    except OSError:\n        pass\n    return digest.hexdigest()\n"
    ),
    "open-failure-suppressed": (
        f"{_IMPORTS}from contextlib import suppress\ndef checksum(path: Path):\n    with suppress(OSError):\n"
        '        digest = hashlib.sha256()\n        with path.open("rb") as stream:\n'
        "            while chunk := stream.read(4):\n                digest.update(chunk)\n"
        "    return digest.hexdigest()\n"
    ),
    "module-level-chunk": _IMPORTS + _function(created="global chunk\n    digest = hashlib.sha256()"),
}


def test_a_rewrite_that_could_change_behavior_is_left_to_the_author(subtests: pytest.Subtests) -> None:
    for case, source in _LEFT_TO_THE_AUTHOR.items():
        with subtests.test(case):
            assert len(_reported_lines(source)) == 1
            assert _fixed(source) == source


def test_a_chunk_of_another_function_does_not_hold_the_fix_back() -> None:
    source = f"{_IMPORTS}{_function()}def other(chunk):\n    return chunk\n"
    assert _fixed(source).count("file_digest") == 1


@pytest.mark.parametrize(("requirement", "reported"), [(">=3.10", []), (">=3.11", [7])])
def test_projects_without_file_digest_are_accepted(tmp_path: Path, requirement: str, reported: list[int]) -> None:
    (tmp_path / "pyproject.toml").write_text(f'[project]\nrequires-python = "{requirement}"\n')
    assert _reported_lines(_IMPORTS + _function(), tmp_path / "checksums.py") == reported


def test_scripts_without_file_digest_are_accepted() -> None:
    header = '# /// script\n# requires-python = ">=3.9"\n# ///\n'
    assert _reported_lines(header + _IMPORTS + _function()) == []
