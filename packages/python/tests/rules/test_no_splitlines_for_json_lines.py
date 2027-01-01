from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic


_RULE = "no-splitlines-for-json-lines"
_HEADER = """\
import codecs
import json
import tomllib
from json import loads as parse_json
from pathlib import Path

import httpx
import orjson
import pydantic_core
import requests
from app.tail import Tail
from httpx import Response
from pydantic import TypeAdapter

ROWS = TypeAdapter(dict[str, str])


"""

_REPORTED = {
    "read-text": """
def rows(path: Path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
""",
    "generator": """
def rows(text: str):
    yield from (parse_json(line) for line in text.splitlines(keepends=True))
""",
    "set": """
def rows(text: str):
    return {ROWS.validate_json(line) for line in text.splitlines()}
""",
    "declared-result": """
class Api:
    def read(self) -> str:
        return run()

    def rows(self):
        out = self.read()
        return [json.loads(line) for line in out.splitlines()]
""",
    "sse-slice": """
def rows(body: str):
    for line in body.splitlines():
        if line.startswith("data:"):
            yield json.loads(line[5:])
""",
    "stored": """
def rows(path: Path):
    lines = path.read_text().splitlines()
    for line in lines[1:]:
        yield json.loads(line)
""",
    "reversed": """
def rows(text: str):
    return [json.loads(line) for line in reversed(text.splitlines())]
""",
    "last-line": """
def row(text: str):
    return json.loads(text.splitlines()[-1])
""",
    "two-loops": """
def rows(path: Path, text: str):
    with path.open() as file:
        for line in file:
            print(line)
    for line in text.splitlines():
        yield json.loads(line)
""",
    "helper": """
def parse(number, line):
    return json.loads(line)


def rows(text: str):
    return [parse(0, line) for line in text.splitlines()]
""",
    "method": """
class Reader:
    def rows(self, text: str):
        return [self.parse(line) for line in text.splitlines()]

    def parse(self, line):
        return json.loads(line)
""",
    "httpx-async": """
async def rows(client):
    async with client.stream("GET", "/") as response:
        async for line in response.aiter_lines():
            yield json.loads(line)
""",
    "httpx-stream": """
def rows(client):
    with client.stream("GET", "/") as response:
        return [json.loads(line) for line in response.iter_lines()]
""",
    "httpx-annotation": """
def rows(response: Response):
    return [json.loads(line) for line in response.iter_lines()]
""",
    "httpx-module-annotation": """
def rows(response: httpx.Response):
    return [json.loads(line) for line in response.iter_lines()]
""",
    "orjson": """
def rows(text: str):
    return {line: orjson.loads(line) for line in text.splitlines()}
""",
    "pydantic-core": """
def rows(text: str):
    return [pydantic_core.from_json(line) for line in text.splitlines()]
""",
    "optional": """
def rows(text: str | None):
    return [json.loads(line) for line in text.splitlines()] if text else []
""",
    "decoded-name": """
def rows(body):
    text = body.decode("UTF-8", errors="replace").strip()
    for raw in text.splitlines():
        line = raw.strip()
        if line:
            yield json.loads(line)
""",
    "file-encoding": """
def rows(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
""",
    "function-result": """
def read() -> str:
    return run()


def rows():
    return [json.loads(line) for line in read().splitlines()]
""",
    "trimmed-same-name": """
def rows(body: str):
    for line in body.splitlines():
        line = line.removeprefix("data:")
        line = line.strip()
        if line:
            yield json.loads(line)
""",
    "map": """
def rows(text: str):
    return list(map(json.loads, text.splitlines()))
""",
    "map-validator": """
def rows(path: Path):
    lines = path.read_text().splitlines()
    return list(map(Row.model_validate_json, lines))
""",
    "declared-list": """
def rows(text: str):
    lines: list[str] = text.splitlines()
    return [json.loads(line) for line in lines]
""",
    "filtered-list": """
def rows(text: str):
    lines = [line for line in text.splitlines() if line.strip()]
    for line in lines:
        yield json.loads(line)
""",
    "filtered-generator": """
def rows(text: str):
    lines = (line for line in text.splitlines() if line.strip())
    for line in lines:
        yield json.loads(line)
""",
    "chained-assignment": """
def rows(text: str):
    saved = lines = text.splitlines()
    return saved, [json.loads(line) for line in lines]
""",
    "inner-loop-same-name": """
def rows(files, text: str):
    for line in files:
        for line in text.splitlines():
            yield json.loads(line)
""",
    "while-and-async-for": """
async def rows(client, queue):
    while line := queue.get():
        print(line)
    async with client.stream("GET", "/") as response:
        async for line in response.aiter_lines():
            yield json.loads(line)
""",
    "several-names": """
def row(text: str):
    a = text.splitlines()[0]
    b = a
    c = b
    d = c
    e = d
    f = e
    g = f
    h = g
    return json.loads(h)
""",
    "isascii-elsewhere": """
def plain(text: str):
    return text.isascii()


def rows(text: str):
    return [json.loads(line) for line in text.splitlines()]
""",
}

_ACCEPTED = {
    "open-file": """
def rows(path: Path):
    with path.open() as lines:
        return [json.loads(line) for line in lines]
""",
    "split": """
def rows(text: str):
    return [json.loads(line) for line in text.split("\\n") if line]
""",
    "bytes": """
def rows(path: Path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]
""",
    "bytes-name": """
def rows(raw: bytes):
    return [json.loads(line) for line in raw.splitlines()]
""",
    "encoded": """
def rows(text: str):
    return [json.loads(line) for line in text.encode().splitlines()]
""",
    "bytes-or-text": """
def rows(raw: bytes | str):
    return [json.loads(line) for line in raw.splitlines()]
""",
    "unknown": """
def rows(raw):
    return [json.loads(line) for line in raw.splitlines()]
""",
    "sometimes-unknown": """
def rows(raw):
    text = raw.read()
    if raw.packed:
        text = text.decode()
    return [json.loads(line) for line in text.splitlines()]
""",
    "ascii": """
def rows(path: Path):
    return [json.loads(line) for line in path.read_text("ascii").splitlines()]
""",
    "ascii-keyword": """
def rows(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="ascii").splitlines()]
""",
    "toml": """
def rows(text: str):
    return [tomllib.loads(line) for line in text.splitlines()]
""",
    "own-loads": """
def rows(text: str, json):
    return [json.loads(line) for line in text.splitlines()]
""",
    "other-value": """
def rows(text: str, row: str):
    return [(line, json.loads(row)) for line in text.splitlines()]
""",
    "looked-up": """
def rows(text: str, saved):
    return [json.loads(saved[line]) for line in text.splitlines()]
""",
    "cleaned": """
def rows(text: str):
    for line in text.splitlines():
        line = repair(line)
        yield json.loads(line)
""",
    "bytes-loop-of-two": """
def rows(text: str, raw: bytes):
    for line in text.splitlines():
        print(line)
    for line in raw.splitlines():
        yield json.loads(line)
""",
    "characters": """
def digits(text: str):
    for line in text.splitlines():
        for character in line:
            yield json.loads(character)
""",
    "whole-text": """
def row(text: str):
    return json.loads(text), text.splitlines()
""",
    "line-number": """
def rows(text: str):
    for number, line in enumerate(text.splitlines()):
        yield json.loads(number), line
""",
    "other-parameter": """
def parse(line, row):
    return line, json.loads(row)


def rows(text: str, row: str):
    return [parse(line, row) for line in text.splitlines()]
""",
    "method-of-another-class": """
class Parser:
    def parse(self, line):
        return json.loads(line)


class Reader:
    def rows(self, text: str):
        return [self.parse(line) for line in text.splitlines()]
""",
    "shadowed-helper": """
def parse(line):
    return json.loads(line)


def rows(text: str, parse):
    return [parse(line) for line in text.splitlines()]
""",
    "own-splitlines": """
class Journal:
    def splitlines(self) -> list[str]:
        return []


def rows(journal: Journal):
    return [json.loads(line) for line in journal.splitlines()]
""",
    "own-aiter-lines": """
class Journal:
    async def aiter_lines(self):
        yield "{}"


async def rows(journal: Journal):
    async for line in journal.aiter_lines():
        yield json.loads(line)
""",
    "global": """
def rows(text: str):
    global line
    for line in text.splitlines():
        yield json.loads(line)
""",
    "requests": """
def rows(session: requests.Session):
    with session.get("/", stream=True) as response:
        return [json.loads(line) for line in response.iter_lines()]
""",
    "requests-annotation": """
def rows(response: requests.Response):
    return [json.loads(line) for line in response.iter_lines()]
""",
    "ascii-constant": """
ENCODING = "ascii"


def rows(path: Path):
    return [json.loads(line) for line in path.read_text(encoding=ENCODING).splitlines()]
""",
    "built-here": """
def rows(items):
    text = "\\n".join(map(json.dumps, items))
    return [json.loads(line) for line in text.splitlines()]
""",
    "literal": """
SAMPLE = "{}"


def rows():
    return [json.loads(line) for line in SAMPLE.splitlines()]
""",
    "codec": """
def rows(raw):
    return [json.loads(line) for line in codecs.decode(raw, "base64").splitlines()]
""",
    "isascii": """
def rows(text: str):
    if not text.isascii():
        raise ValueError(text)
    return [json.loads(line) for line in text.splitlines()]
""",
    "rebound-to-bytes": """
def rows(text: str):
    text = text.encode()
    return [json.loads(line) for line in text.splitlines()]
""",
    "separators-replaced": """
def rows(text: str):
    clean = text.replace("\\u2028", " ")
    return [json.loads(line) for line in clean.splitlines()]
""",
    "text-attribute": """
class Journal:
    def __init__(self, path: Path):
        self.text = path.read_bytes()

    def rows(self):
        return [json.loads(line) for line in self.text.splitlines()]
""",
    "bytes-result": """
def read() -> bytes:
    return run()


def rows():
    return [json.loads(line) for line in read().splitlines()]
""",
    "static-method": """
class Reader:
    @staticmethod
    def pair(line, row):
        return line, json.loads(row)

    def rows(self, text: str, row: str):
        return [self.pair(line, row) for line in text.splitlines()]
""",
    "star-arguments": """
def label(name, meta, line):
    return name, json.loads(meta), line


def rows(text: str, source):
    return [label(*source, line) for line in text.splitlines()]
""",
    "star-argument-after": """
def label(name, meta):
    return name, json.loads(meta)


def rows(text: str, source):
    return [label(*source, line) for line in text.splitlines()]
""",
    "own-validate-json": """
def validate_json(name):
    return Path(name).exists()


def rows(text: str):
    return [validate_json(name) for name in text.splitlines()]
""",
    "word": """
def rows(text: str):
    for line in text.splitlines():
        name, value = line.split()
        yield name, json.loads(value)
""",
    "pair": """
def rows(text: str):
    for first, second in text.splitlines():
        yield first, json.loads(second)
""",
    "no-argument": """
def rows(text: str, row):
    return [json.loads(**row) for line in text.splitlines()]
""",
    "collected-arguments": """
def parse(*lines):
    return json.loads(lines)


def rows(text: str):
    return [parse(line) for line in text.splitlines()]
""",
    "parsed-self": """
class Row(str):
    def parse(self, line):
        return line, json.loads(self)

    def rows(self, text: str):
        return [self.parse(line) for line in text.splitlines()]
""",
    "decoded-same-name": """
def rows(text: str):
    for line in text.splitlines():
        line = decode(line)
        yield json.loads(line)
""",
    "trimmed-other-name": """
def rows(text: str, other: str):
    for line in text.splitlines():
        line = other.strip()
        yield json.loads(line)
""",
    "map-bytes": """
def rows(raw: bytes):
    return list(map(json.loads, raw.splitlines()))
""",
    "map-other-function": """
def rows(text: str):
    return list(map(tomllib.loads, text.splitlines()))
""",
    "inner-loop-over-a-file": """
def rows(path: Path, text: str):
    for line in text.splitlines():
        with path.open() as file:
            for line in file:
                yield json.loads(line)
""",
    "while-after-async-for": """
async def rows(client, queue):
    async with client.stream("GET", "/") as response:
        async for line in response.aiter_lines():
            print(line)
    while True:
        line = queue.get()
        yield json.loads(line)
""",
    "changed-list": """
def rows(text: str):
    lines = [names[line] for line in text.splitlines()]
    return [json.loads(line) for line in lines]
""",
    "other-item": """
def rows(text: str, row: str):
    lines = [row for line in text.splitlines()]
    return [json.loads(line) for line in lines]
""",
    "list-of-itself": """
def rows():
    lines = [line for line in lines]
    return [json.loads(line) for line in lines]
""",
    "stream-of-two-names": """
def rows(tail, start, end):
    with tail.stream(start, end) as log:
        return [json.loads(line) for line in log.iter_lines()]
""",
    "own-stream": """
def rows(tail):
    with tail.stream() as log:
        return [json.loads(line) for line in log.iter_lines()]
""",
    "imported-aiter-lines": """
async def rows(tail: Tail):
    return [json.loads(line) async for line in tail.aiter_lines()]
""",
}


def _findings(path: Path, source: str) -> list[Diagnostic]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return analyze([_RULE], [path])


@pytest.mark.parametrize("source", _REPORTED.values(), ids=_REPORTED)
def test_reports_a_json_line_cut_as_text(tmp_path: Path, source: str) -> None:
    cut = next(
        number
        for number, line in enumerate((_HEADER + source).split("\n"), 1)
        if "splitlines(" in line or "iter_lines(" in line
    )
    assert [finding.line for finding in _findings(tmp_path / "app/rows.py", _HEADER + source)] == [cut]


@pytest.mark.parametrize("source", _ACCEPTED.values(), ids=_ACCEPTED)
def test_accepts_other_lines_and_other_cuts(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path / "app/rows.py", _HEADER + source) == []


def test_iter_lines_without_httpx_is_accepted(tmp_path: Path) -> None:
    source = "import json\n" + _REPORTED["httpx-async"] + _REPORTED["httpx-stream"]
    assert _findings(tmp_path / "app/rows.py", source) == []


def test_reports_a_line_parsed_twice_once(tmp_path: Path) -> None:
    source = """
def rows(text: str):
    for line in text.splitlines():
        yield json.loads(line), orjson.loads(line)
"""
    assert len(_findings(tmp_path / "app/rows.py", _HEADER + source)) == 1


def test_each_message_names_its_own_way_out(tmp_path: Path) -> None:
    source = _HEADER + _REPORTED["read-text"] + _REPORTED["httpx-stream"]
    text, stream = [finding.message for finding in _findings(tmp_path / "app/rows.py", source)]
    assert ("open text file" in text, "if line.strip()" in text) == (True, True)
    assert ("iter_bytes" in stream, "left when the stream ends" in stream) == (True, True)


@pytest.mark.parametrize("name", ["tests/rows.py", "app/test_rows.py", "app/fake_rows.py"])
def test_tests_and_test_support_are_excluded(tmp_path: Path, name: str) -> None:
    assert _findings(tmp_path / name, _HEADER + _REPORTED["read-text"]) == []


def test_generated_files_are_excluded(tmp_path: Path) -> None:
    source = f"# Code generated by protoc. DO NOT EDIT.\n{_HEADER}{_REPORTED['read-text']}"
    assert _findings(tmp_path / "app/rows.py", source) == []


def test_every_caller_of_a_helper_is_reported(tmp_path: Path) -> None:
    source = _HEADER + _REPORTED["helper"]
    second = """
def events(text: str):
    return [parse(1, line) for line in text.splitlines()]
"""
    assert len(_findings(tmp_path / "app/rows.py", source + second)) == 2


_MANY = 400
_COSTLY = {
    "rebound-text": "def rows(body: bytes):\n    text = body.decode()\n"
    + "    text = text.replace(X, Y)\n" * _MANY
    + "    return [json.loads(line) for line in text.splitlines()]\n",
    "name-chain": "def row(text: str):\n    a0 = text.splitlines()[0]\n"
    + "".join(f"    a{number} = a{number - 1}\n" for number in range(1, 3 * _MANY))
    + f"    return json.loads(a{3 * _MANY - 1})\n",
    "helpers-calling-helpers": "".join(
        f"def p{number}(x: str):\n    json.loads(x)\n"
        + "".join(f"    p{other}(x)\n" for other in range(20) if other != number)
        for number in range(20)
    )
    + "TEXT = open('x').read().splitlines()\n",
    "one-name-in-many-loops": "def rows(path: Path, text: str):\n"
    + "    for line in path.open():\n        json.loads(line)\n" * _MANY
    + "    return text.splitlines()\n",
    "many-helpers": "".join(
        f"def p{number}(x: str):\n    return json.loads(x)\n\n\np{number}(X)\n" for number in range(_MANY)
    )
    + "TEXT = open('x').read().splitlines()\n",
}


@pytest.mark.parametrize("source", _COSTLY.values(), ids=_COSTLY)
def test_long_files_stay_silent_and_cheap(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path / "app/rows.py", _HEADER + source) == []
