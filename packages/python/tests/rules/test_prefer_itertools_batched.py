from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.prefer_itertools_batched import PreferItertoolsBatched


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


FILES = "files = list(load())\n"


def _check(source: str, path: str = "app/batches.py") -> list[Diagnostic]:
    return PreferItertoolsBatched().check(Path(path), source)


def test_documented_examples() -> None:
    verify_native_rule(PreferItertoolsBatched, analyze)


def test_error_without_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY["prefer-itertools-batched"]
    assert rule is PreferItertoolsBatched
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.ERROR
    assert rule.documentation.autofix is AutofixPolicy.NONE


@pytest.mark.parametrize(
    "source",
    [
        "for offset in range(0, len(files), SIZE):\n    run(files[offset : offset + SIZE])\n",
        "for number, offset in enumerate(range(0, len(files), SIZE), start=1):\n    run(number, files[offset : offset + SIZE])\n",
        "batches = [files[offset : offset + SIZE] for offset in range(0, len(files), SIZE)]\n",
        "batches = {files[offset : offset + SIZE] for offset in range(0, len(files), SIZE)}\n",
        "batches = (files[offset : offset + SIZE] for offset in range(0, len(files), SIZE))\n",
        "for offset in range(0, len(files), SIZE):\n    run(files[offset : SIZE + offset])\n",
        "for offset in range(0, len(files), SIZE):\n    batch = files[offset : offset + SIZE]\n    run(tuple(str(path) for path in batch))\n",
        "totals = [sum(size(path) for path in files[offset : offset + SIZE]) for offset in range(0, len(files), SIZE)]\n",
        "for offset in range(0, len(files), SIZE):\n    run({path.name: path for path in files[offset : offset + SIZE]})\n",
    ],
    ids=[
        "loop",
        "enumerate",
        "list",
        "set",
        "generator",
        "reversed-add",
        "unrelated-generator",
        "nested-generator-source",
        "nested-dict-source",
    ],
)
def test_reports_manual_chunking(source: str) -> None:
    [finding] = _check(FILES + source)
    assert finding.code == "SARJ605"
    assert finding.severity is Severity.ERROR
    assert "itertools.batched(" in finding.message
    assert "strict=False" in finding.message
    assert not finding.fixes


def test_location_and_mismatched_width() -> None:
    [finding] = _check(
        "def run(files: list[str]):\n    for offset in range(0, len(files), SIZE):\n        consume(files[offset : offset + 128])\n"
    )
    assert (finding.line, finding.col, finding.code, finding.severity) == (2, 5, "SARJ605", Severity.ERROR)
    assert "slice width `128` differs from the step `SIZE`" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        "for batch in batched(files, SIZE, strict=False):\n    run(batch)\n",
        "for offset in range(0, len(files), SIZE):\n    run(offset, files[offset : offset + SIZE])\n",
        "for offset in range(0, len(files), SIZE):\n    run(other[offset : offset + SIZE])\n",
        "for offset in range(1, len(files), SIZE):\n    run(files[offset : offset + SIZE])\n",
        "for offset in range(0, len(files)):\n    run(files[offset : offset + SIZE])\n",
        "for offset in range(0, len(files), SIZE):\n    run(files[offset : offset + SIZE : 2])\n",
        "for offset in range(0, len(files), SIZE):\n    files = load()\n    run(files[offset : offset + SIZE])\n",
        "for offset in range(0, len(files), SIZE):\n    offset = 0\n    run(files[offset : offset + SIZE])\n",
        "for offset in range(0, len(load()), SIZE):\n    run(load()[offset : offset + SIZE])\n",
        "async for offset in range(0, len(files), SIZE):\n    run(files[offset : offset + SIZE])\n",
        "batches = [files[offset : offset + SIZE] for offset in range(0, len(files), SIZE) if offset]\n",
        "batches = [files[offset : offset + SIZE] for offset in range(0, len(files), SIZE) for extra in other]\n",
        "for offset in range(0, len(files), SIZE):\n    def later():\n        return files[offset : offset + SIZE]\n",
        "def run(range, files):\n    for offset in range(0, len(files), SIZE):\n        consume(files[offset : offset + SIZE])\n",
        "for offset in range(0, len(files), 0):\n    run(files[offset : offset + SIZE])\n",
        "for offset in range(0, len(files), -1):\n    run(files[offset : offset + SIZE])\n",
        "for offset in range(0, len(self.files), SIZE):\n    self.files = load()\n    run(self.files[offset : offset + SIZE])\n",
        "for offset in range(0, len(files), SIZE):\n    run(files[offset : offset + SIZE])\nelse:\n    run(offset)\n",
        "for offset in range(0, len(files), SIZE):\n    run(files[offset : offset + offset])\n",
        "for offset in range(0, len(files), SIZE):\n    save(files[offset : offset + SIZE] for _ in other)\n",
        "for offset in range(0, len(files), SIZE):\n    run((offset, path) for path in files[offset : offset + SIZE])\n",
        "for offset in range(0, len(files), SIZE):\n    run(path for group in groups for path in files[offset : offset + SIZE])\n",
        "for :\n",
    ],
    ids=[
        "batched",
        "offset-use",
        "different-sequence",
        "nonzero",
        "two-args",
        "slice-step",
        "sequence-rebound",
        "offset-rebound",
        "call-operand",
        "async",
        "filter",
        "multiple-generators",
        "nested-scope",
        "shadowed-range",
        "zero-step",
        "negative-step",
        "attribute-rebound",
        "else-use",
        "offset-width",
        "nested-generator",
        "nested-element-offset",
        "nested-second-source",
        "malformed",
    ],
)
def test_keeps_unsupported_and_observable_indices(source: str) -> None:
    assert _check(FILES + source) == []


@pytest.mark.parametrize("path", ["app/batches.pyi", "generated/batches.py", "vendor/batches.py"])
def test_excludes_stubs_and_generated_paths(path: str) -> None:
    assert (
        _check(FILES + "for offset in range(0, len(files), SIZE):\n    run(files[offset : offset + SIZE])\n", path)
        == []
    )


def test_generated_banner_and_exact_suppression() -> None:
    source = FILES + "for offset in range(0, len(files), SIZE):\n    run(files[offset : offset + SIZE])\n"
    assert _check("# This file is generated; do not edit.\n" + source) == []
    assert _check(source.replace(":\n", ":  # sarj-noqa: SARJ605 -- tuple batches are incompatible here.\n", 1)) == []
    assert len(_check(source.replace(":\n", ":  # sarj-noqa: SARJ999 -- unrelated rule.\n", 1))) == 1


@pytest.mark.parametrize("minimum", ["3.10", "3.11", "3.12", "3.13"])
def test_declared_python_api_support(tmp_path: Path, minimum: str) -> None:
    (tmp_path / "pyproject.toml").write_text(f'[project]\nrequires-python = ">={minimum}"\n')
    findings = _check(
        FILES + "for offset in range(0, len(files), SIZE):\n    run(files[offset : offset + SIZE])\n",
        str(tmp_path / "batches.py"),
    )
    if minimum in {"3.10", "3.11"}:
        assert findings == []
    else:
        [finding] = findings
        assert ("strict=False" in finding.message) is (minimum == "3.13")


def test_class_field_does_not_shadow_builtins_in_other_scopes() -> None:
    source = "class Record:\n    range: object = None\n\ndef run(files: list[str]):\n    for offset in range(0, len(files), SIZE):\n        consume(files[offset : offset + SIZE])\n"
    assert len(_check(source)) == 1


def test_class_body_loop_respects_its_class_bindings() -> None:
    source = "class Record:\n    range = custom_range\n    files = list(load())\n    for offset in range(0, len(files), SIZE):\n        consume(files[offset : offset + SIZE])\n"
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "def send(pcm: bytes, size: int):\n    for offset in range(0, len(pcm), size):\n        emit(pcm[offset : offset + size])\n",
        "def split(text: str, size: int) -> list[str]:\n    return [text[offset : offset + size] for offset in range(0, len(text), size)]\n",
        "def frames(samples: np.ndarray, size: int):\n    for offset in range(0, len(samples), size):\n        emit(samples[offset : offset + size])\n",
        "def frames(samples: npt.NDArray[np.int16], size: int):\n    for offset in range(0, len(samples), size):\n        emit(samples[offset : offset + size])\n",
        "def send(pcm: bytes | None, size: int):\n    for offset in range(0, len(pcm), size):\n        emit(pcm[offset : offset + size])\n",
        "def run(size):\n    buffer: bytearray = read()\n    for offset in range(0, len(buffer), size):\n        emit(buffer[offset : offset + size])\n",
        "def run(size):\n    text = 'word ' * 20 + 'tail'\n    for offset in range(0, len(text), size):\n        emit(text[offset : offset + size])\n",
        "def run(path, size):\n    pcm = path.read_bytes()\n    for offset in range(0, len(pcm), size):\n        emit(pcm[offset : offset + size])\n",
        "def run(size):\n    wave = np.zeros(32_000, dtype='<i2')\n    for offset in range(0, len(wave), size):\n        emit(wave[offset : offset + size])\n",
        "def run(size):\n    samples = array('h')\n    for offset in range(0, len(samples), size):\n        emit(samples[offset : offset + size])\n",
    ],
    ids=[
        "bytes-parameter",
        "str-parameter",
        "ndarray",
        "ndarray-alias",
        "optional-bytes",
        "annotated-local",
        "str-literal",
        "read-bytes",
        "numpy-constructor",
        "array-constructor",
    ],
)
def test_skips_sequences_whose_slices_keep_their_type(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "def run(files: list[str], size: int):\n    for offset in range(0, len(files), size):\n        consume(files[offset : offset + size])\n",
        "def run(files: Sequence[Path] | None, size: int):\n    for offset in range(0, len(files), size):\n        consume(files[offset : offset + size])\n",
        "def run(files: tuple[str, ...], size: int):\n    for offset in range(0, len(files), size):\n        consume(files[offset : offset + size])\n",
        "def run(size):\n    files = ['a', 'b']\n    for offset in range(0, len(files), size):\n        consume(files[offset : offset + size])\n",
        "def run(names, size):\n    files = [name.upper() for name in names]\n    for offset in range(0, len(files), size):\n        consume(files[offset : offset + size])\n",
        "def run(names, size):\n    files: list[str] = load(names)\n    for offset in range(0, len(files), size):\n        consume(files[offset : offset + size])\n",
        "def run(names, size):\n    files = sorted(names)\n    for offset in range(0, len(files), size):\n        consume(files[offset : offset + size])\n",
        "def run(raw: bytes):\n    fields = raw.decode().split('\\0')\n    for offset in range(0, len(fields), 3):\n        status, source, target = fields[offset : offset + 3]\n",
        "def run(text: str, size: int):\n    parts = text.splitlines(keepends=True)\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
        "def run(text: str, size: int):\n    parts = re.split(',', text)\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
        "def run(text: str, size: int):\n    parts = text.split()\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
        "def run(text: str, size: int):\n    parts = text.rsplit(sep=',', maxsplit=9)\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
        "def run(text: str, size: int):\n    lines = text.splitlines()\n    for offset in range(0, len(lines), size):\n        consume(lines[offset : offset + size])\n",
    ],
    ids=[
        "list-parameter",
        "optional-sequence",
        "tuple-parameter",
        "list-literal",
        "list-comprehension",
        "annotated-local",
        "sorted",
        "split",
        "splitlines-keepends",
        "regex-split",
        "split-whitespace",
        "rsplit-keyword",
        "splitlines",
    ],
)
def test_reports_sequences_proven_to_be_lists(source: str) -> None:
    [finding] = _check(source)
    assert finding.code == "SARJ605"


@pytest.mark.parametrize(
    "source",
    [
        "def run(source, size):\n    rows = source.fetch_rows()\n    for offset in range(0, len(rows), size):\n        consume(rows[offset : offset + size])\n",
        "def run(text, size):\n    for offset in range(0, len(text), size):\n        consume(text[offset : offset + size])\n",
        "def run(self, size):\n    for offset in range(0, len(self.pcm), size):\n        consume(self.pcm[offset : offset + size])\n",
        "def run(size):\n    samples = tone_samples()\n    for offset in range(0, len(samples), size):\n        emit(samples[offset : offset + size].tobytes())\n",
        "def run(names, size):\n    files = list(names)\n    if names:\n        files = names\n    for offset in range(0, len(files), size):\n        consume(files[offset : offset + size])\n",
        "for offset in range(0, len(files), SIZE):\n    run(files[offset : offset + SIZE])\n",
        "def run(frame, size):\n    parts = frame.name.str.split(',')\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
        "def run(source, count, size):\n    parts = jax.random.split(source, count)\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
        "def run(source, count, size):\n    parts = np.char.split(source)\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
        "def run(source, count, size):\n    parts = source.split(count)\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
        "def run(source, size):\n    parts = np.char.split(source, sep=',')\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
        "def run(source, size):\n    parts = np.char.splitlines(source)\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
        "def run(source, size):\n    parts = source.split(',', expand=True)\n    for offset in range(0, len(parts), size):\n        consume(parts[offset : offset + size])\n",
    ],
    ids=[
        "other-call",
        "unannotated-parameter",
        "attribute",
        "unknown-buffer",
        "one-unproven-binding",
        "unbound",
        "column-split",
        "random-key-split",
        "character-array-split",
        "tensor-split",
        "character-array-split-keyword",
        "character-array-splitlines",
        "expanded-column-split",
    ],
)
def test_skips_sequences_without_list_evidence(source: str) -> None:
    assert _check(source) == []
