from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_unguarded_split_index import NoUnguardedSplitIndex


def _check(source: str, path: str = "app/parsing.py"):
    return NoUnguardedSplitIndex().check(Path(path), source)


@pytest.mark.parametrize(
    ("source", "expected_snippet"),
    [
        pytest.param(
            'def parse(header: str) -> str:\n    return header.split(" ", 1)[1]\n',
            "IndexError",
            id="split-positive-index",
        ),
        pytest.param(
            'def parse(text: str) -> str:\n    return text.rsplit(":", 1)[1]\n',
            "rpartition",
            id="rsplit-positive-index",
        ),
        pytest.param(
            "def second_line(text: str) -> str:\n    return text.splitlines()[1]\n",
            "splitlines",
            id="splitlines-positive-index",
        ),
        pytest.param(
            'def domain(email: str) -> str:\n    return email.rsplit("@", 1)[-1]\n',
            "silently returns the whole string",
            id="rsplit-neg-one-nonleaf",
        ),
        pytest.param(
            'def token(auth: str) -> str:\n    return auth.split(" ", 1)[-1]\n',
            "silently returns the whole string",
            id="split-neg-one-space",
        ),
        pytest.param(
            'def penult(text: str) -> str:\n    return text.split(":")[-2]\n',
            "fewer than 2 parts",
            id="split-neg-two",
        ),
        pytest.param(
            'def parent_dir(path: str) -> str:\n    return path.rsplit("/", 1)[-2]\n',
            "rpartition",
            id="rsplit-neg-two",
        ),
        pytest.param(
            "def prev_line(text: str) -> str:\n    return text.splitlines()[-2]\n",
            "fewer than 2 lines",
            id="splitlines-neg-two",
        ),
        pytest.param(
            "def first_line(text: str) -> str:\n    return text.splitlines()[0]\n",
            "empty input",
            id="splitlines-zero",
        ),
        pytest.param(
            "def last_line(text: str) -> str:\n    return text.splitlines()[-1]\n",
            "empty input",
            id="splitlines-neg-one",
        ),
        pytest.param(
            'def third(text: str) -> str:\n    if text.count(":") >= 2:\n        return text.split(":", 1)[2]\n    return ""\n',
            "fewer than 3 parts",
            id="maxsplit-upper-bound",
        ),
        pytest.param(
            'def rebound(s: str, other: str) -> str:\n    if ":" not in s:\n        return ""\n    s = other\n    return s.split(":")[1]\n',
            "IndexError",
            id="rebound-invalidates-guard",
        ),
        pytest.param(
            'def cased(s: str) -> str:\n    if s.lower().startswith("a"):\n        return s.split("A")[1]\n    return ""\n',
            "IndexError",
            id="cased-delim-under-lower",
        ),
        pytest.param(
            'def unstripped(line: str) -> str:\n    if line.startswith("-r "):\n        return line.split(maxsplit=1)[1]\n    return ""\n',
            "len(parts)",
            id="unstripped-whitespace-startswith",
        ),
        pytest.param(
            'def bad_comp(s: str) -> list[str]:\n    return [x for x in s.split(":")[1] if ":" in s]\n',
            "IndexError",
            id="comp-guard-ordering",
        ),
    ],
)
def test_flags_unguarded_split_index(source: str, expected_snippet: str) -> None:
    [finding] = _check(source)

    assert finding.code == "SARJ718"
    assert finding.severity is Severity.ERROR
    assert expected_snippet in finding.message


@pytest.mark.parametrize(
    ("source", "forbidden_snippet"),
    [
        pytest.param(
            "def second_word(text: str) -> str:\n    return text.split()[1]\n",
            "partition",
            id="whitespace-split-no-partition-advice",
        ),
        pytest.param(
            "def second_line(text: str) -> str:\n    return text.splitlines()[1]\n",
            "if sep in s:",
            id="splitlines-no-sep-advice",
        ),
    ],
)
def test_message_avoids_inapplicable_suggestions(source: str, forbidden_snippet: str) -> None:
    [finding] = _check(source)

    assert forbidden_snippet not in finding.message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'def head(text: str) -> str:\n    return text.split(":")[0]\n',
            id="index-zero",
        ),
        pytest.param(
            'def domain(email: str) -> str | None:\n    return email.split("@")[1] if "@" in email else None\n',
            id="ifexp-in-guard",
        ),
        pytest.param(
            'def domain(email: str) -> str | None:\n    if "@" not in email:\n        return None\n    return email.split("@", 1)[1]\n',
            id="early-return-not-in-guard",
        ),
        pytest.param(
            'def parse(text: str) -> str:\n    if text.count("-") >= 2:\n        return text.split("-")[2]\n    return ""\n',
            id="count-guard",
        ),
        pytest.param(
            'def parse(text: str) -> str:\n    if 2 <= text.count("-"):\n        return text.split("-")[2]\n    return ""\n',
            id="reversed-count-guard",
        ),
        pytest.param(
            'def parse(text: str) -> str:\n    if text.count("-") != 0:\n        return text.split("-")[1]\n    return ""\n',
            id="count-neq-zero-guard",
        ),
        pytest.param(
            'def parse(text: str) -> str:\n    if text.find(":") != -1:\n        return text.split(":")[1]\n    return ""\n',
            id="find-neq-neg-one-guard",
        ),
        pytest.param(
            'def parse(text: str) -> str:\n    if text.rfind(":") >= 0:\n        return text.rsplit(":", 1)[1]\n    return ""\n',
            id="rfind-gte-zero-guard",
        ),
        pytest.param(
            'def parse(header: str) -> str | None:\n    try:\n        return header.split(" ", 1)[1]\n    except IndexError:\n        return None\n',
            id="try-except-index-error",
        ),
        pytest.param(
            'def basename(path: str) -> str:\n    return path.rsplit("/", 1)[-1]\n',
            id="leaf-slash-rsplit-neg-one",
        ),
        pytest.param(
            'def short_name(qualname: str) -> str:\n    return qualname.rsplit(".", 1)[-1]\n',
            id="leaf-dot-rsplit-neg-one",
        ),
        pytest.param(
            'def last_ip(forwarded_for: str) -> str:\n    return forwarded_for.split(",")[-1].strip()\n',
            id="leaf-comma-split-neg-one",
        ),
        pytest.param(
            'def bytes_leaves(raw: bytes) -> tuple[bytes, bytes]:\n    return raw.rsplit(b"/", 1)[-1], raw.split(b",")[-1]\n',
            id="leaf-bytes-separators",
        ),
        pytest.param(
            'import re\n_SEP = re.compile(r"\\s+")\ndef tail(text: str) -> str:\n    return _SEP.split(text)[-1]\n',
            id="compiled-regex-split",
        ),
        pytest.param(
            "import os\nimport posixpath\nimport shlex\nfrom os.path import split\ndef non_str(p: str, cmd: str) -> tuple[str, str, str, str]:\n    return os.path.split(p)[1], posixpath.split(p)[1], shlex.split(cmd)[1], split(p)[1]\n",
            id="non-str-stdlib-splits",
        ),
        pytest.param(
            'def const_split() -> str:\n    return "a:b".split(":")[1]\n',
            id="constant-literal-receiver",
        ),
        pytest.param(
            'NODE = "pkg/mod.py::test_fn"\ndef fn_name() -> str:\n    return NODE.rsplit("::", 1)[-1]\n',
            id="module-constant-receiver",
        ),
        pytest.param(
            'def local_const() -> str:\n    node = "a::b"\n    return node.rsplit("::", 1)[-1]\n',
            id="local-constant-receiver",
        ),
        pytest.param(
            'def fstr_split(a: str, b: str) -> str:\n    return f"{a}:{b}".split(":")[1]\n',
            id="fstring-receiver",
        ),
        pytest.param(
            'def loop_literals() -> list[str]:\n    out: list[str] = []\n    for pkg in ("a.b", "c.d"):\n        out.append(pkg.rsplit(".", 1)[1])\n    return out\n',
            id="literal-tuple-loop",
        ),
        pytest.param(
            'def prefixed(token: str) -> str:\n    if token.startswith("local."):\n        return token.split(".")[1]\n    return ""\n',
            id="startswith-direct",
        ),
        pytest.param(
            'def suffixed(token: str) -> str:\n    if token.endswith((".json", ".yaml")):\n        return token.rsplit(".", 1)[1]\n    return ""\n',
            id="endswith-tuple",
        ),
        pytest.param(
            'def stripped_prefix(token: str) -> str:\n    if token.strip().startswith("rate="):\n        return token.split("=", 1)[1]\n    return ""\n',
            id="strip-startswith-guard",
        ),
        pytest.param(
            'def bearer(header: str) -> str:\n    if header and header.lower().startswith("bearer "):\n        return header.split(" ", 1)[1].strip()\n    return ""\n',
            id="lower-startswith-guard",
        ),
        pytest.param(
            'PREFIX = "mode:"\ndef const_prefix(val: str) -> str:\n    if val.startswith(PREFIX):\n        return val.split(":", 1)[1]\n    return ""\n',
            id="module-constant-startswith",
        ),
        pytest.param(
            'def flag_guard(value: str) -> str:\n    is_prefixed = value.lower().startswith("mode:")\n    if is_prefixed:\n        value = value.split(":", 1)[1]\n    return value\n',
            id="boolean-flag-guard",
        ),
        pytest.param(
            'def req_line(raw: str) -> str:\n    line = raw.strip()\n    if line.startswith(("-r ", "--requirement ")):\n        return line.split(maxsplit=1)[1]\n    return ""\n',
            id="stripped-local-whitespace-startswith",
        ),
        pytest.param(
            'def comp_startswith(items: list[str]) -> set[str]:\n    return {msg.split("`", maxsplit=2)[1] for msg in items if msg.startswith("`") and "`" in msg[1:]}\n',
            id="comp-startswith-guard",
        ),
        pytest.param(
            'def len_gte(s: str) -> str:\n    if len(s.split(":")) >= 2:\n        return s.split(":")[1]\n    return ""\n',
            id="len-split-gte",
        ),
        pytest.param(
            'def len_early_return(s: str) -> str:\n    if len(s.split(":")) < 2:\n        return ""\n    return s.split(":")[1]\n',
            id="len-split-early-return",
        ),
        pytest.param(
            'def len_reversed(s: str) -> str:\n    if 2 <= len(s.split(":")):\n        return s.split(":")[1]\n    return ""\n',
            id="len-split-reversed",
        ),
        pytest.param(
            'def len_splitlines(s: str) -> str:\n    if len(s.splitlines()) >= 2:\n        return s.splitlines()[1]\n    return ""\n',
            id="len-splitlines-gte",
        ),
        pytest.param(
            'def or_guard(s: str) -> bool:\n    return ":" not in s or s.split(":")[1] == "ok"\n',
            id="or-short-circuit-guard",
        ),
        pytest.param(
            'def else_exit(s: str) -> str | None:\n    if ":" in s:\n        x = 1\n    else:\n        return None\n    return s.split(":")[1]\n',
            id="else-exit-guard",
        ),
        pytest.param(
            'def guarded_lines(s: str) -> str:\n    if s:\n        return s.splitlines()[0]\n    return ""\n',
            id="splitlines-zero-truthy-guard",
        ),
        pytest.param(
            'def guarded_prefix_line(s: str) -> str:\n    if s.startswith("#"):\n        return s.splitlines()[-1]\n    return ""\n',
            id="splitlines-neg-one-startswith-guard",
        ),
        pytest.param(
            'def guarded_early_empty(s: str) -> str:\n    if not s:\n        return ""\n    return s.splitlines()[-1]\n',
            id="splitlines-neg-one-early-return",
        ),
    ],
)
def test_allows_guarded_or_idiomatic_splits(source: str) -> None:
    assert _check(source) == []


def test_skips_tests_and_generated_files() -> None:
    bad = 'def f(s: str) -> str:\n    return s.split(":")[1]\n'
    assert _check(bad, path="tests/test_parsing.py") == []
    assert _check("# Generated by tool. Do not edit.\n" + bad, path="app/parsing.py") == []


def test_handles_malformed_syntax_and_inline_suppression(tmp_path: Path) -> None:
    assert _check("def broken(:\n    return x.split(':')[1]\n") == []
    target = tmp_path / "parsing.py"
    target.write_text(
        'def parse(s: str) -> str:\n    return s.split(":")[1]  # sarj-noqa: SARJ718 -- verified invariant\n'
    )
    assert analyze([NoUnguardedSplitIndex.id], [target]) == []


@pytest.mark.parametrize(
    ("source", "preferred"),
    [
        pytest.param('def parse(s: str):\n    _, value = s.split(".", 1)', "partition", id="split-pair"),
        pytest.param('def parse(s: str):\n    _, value = (s.split)(":", 1)', "partition", id="wrapped-method"),
        pytest.param('def parse(s: str):\n    _, विभाजन = s.split(":", 1)', "partition", id="combining-marks"),
        pytest.param(
            'async def parse(s: bytes):\n    [head, tail] = s.rsplit(maxsplit=1, sep=b"::")',
            "rpartition",
            id="rsplit-bytes-keywords",
        ),
        pytest.param(
            'def parse(s: str):\n    if "@" in s:\n        return s\n    s, tag = s.rsplit(":", maxsplit=1)',
            "rpartition",
            id="earlier-branch-rejects-substring",
        ),
        pytest.param(
            'def parse(*, s: str):\n    count = 0\n    a, b = (\n        s.split("::", 1)\n    )',
            "partition",
            id="first-use-after-unrelated-statement",
        ),
        pytest.param(
            'def parse(s: str):\n    (a,  # key\n     b,) = (\n        (s)  # input\n        .rsplit(\n            ":", maxsplit=1\n        )\n    )',
            "rpartition",
            id="multiline-pair",
        ),
        pytest.param(
            'class Metrics:\n    bytes: int\ndef parse(_raw: bytes, /):\n    _, _raw = _raw.split(sep=b":", maxsplit=1)',
            "partition",
            id="unrelated-class-field",
        ),
    ],
)
def test_warns_on_unguarded_split_pair(source: str, preferred: str) -> None:
    [finding] = _check(source)
    assert finding.code == "SARJ718"
    assert finding.severity is Severity.WARNING
    assert "`ValueError`" in finding.message
    assert f"`{preferred}()`" in finding.message
    assert not finding.fixes


def test_skips_guarded_or_out_of_scope_split_pair(subtests: pytest.Subtests) -> None:
    cases = {
        "in-guard": 'def parse(s: str):\n    if ":" in s:\n        a, b = s.split(":", 1)',
        "stronger-guard-before-unpack": 'def parse(s: str):\n    if ": " not in s:\n        return\n    a, b = s.split(":", 1)',
        "surviving-positive-membership": 'def parse(s: str):\n    if ":" in s:\n        pass\n    else:\n        return\n    a, b = s.split(":", 1)',
        "prior-check": 'def parse(s: str):\n    s.index(":")\n    a, b = s.split(":", 1)',
        "assigned-format-check": 'def parse(s: str, pattern):\n    match = pattern.fullmatch(s)\n    if match is None:\n        return\n    a, b = s.split(":", 1)',
        "handled-value-error": 'def parse(s: str):\n    try:\n        a, b = s.split(":", 1)\n    except ValueError:\n        return',
        "sliced-receiver": 'def parse(s: str):\n    a, b = s[1:].split(":", 1)',
        "reassigned-parameter": 'def parse(s: str):\n    s = f"prefix:{s}"\n    a, b = s.split(":", 1)',
        "variadic-args": 'def parse(*s: str):\n    a, b = s.split(":", 1)',
        "variadic-kwargs": 'def parse(**s: str):\n    a, b = s.split(":", 1)',
        "custom-split": 'def parse(s: Parser):\n    a, b = s.split(":", 1)',
        "shadowed-str": 'from custom import str\ndef parse(s: str):\n    a, b = s.split(":", 1)',
        "relative": 'from .formats import Pair as str\ndef parse(s: str):\n    a, b = s.split(":", 1)',
        "type-only-import": 'from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from formats import Pair as str\ndef parse(s: str):\n    a, b = s.split(":", 1)',
        "wildcard": 'from formats import *\ndef parse(s: str):\n    a, b = s.split(":", 1)',
        "type-parameter": 'class Reader[str: Pair]:\n    def parse(self, s: str):\n        a, b = s.split(":", 1)',
        "private-name-guard": 'class Reader:\n    def parse(self, __s: str):\n        if ":" not in _Reader__s:\n            return\n        a, b = __s.split(":", 1)',
        "dynamic-namespace": 'def parse(s: str):\n    if ":" not in locals()["s"]:\n        return\n    a, b = s.split(":", 1)',
        "dynamic-format": 'def parse(s: str):\n    if ":" not in "{s}".format(**vars()):\n        return\n    a, b = s.split(":", 1)',
        "nonlocal-binding": 'def parse(s: str):\n    def normalize():\n        nonlocal s\n        match "a:b":\n            case s:\n                pass\n    normalize()\n    a, b = s.split(":", 1)',
        "always-exits": 'def parse(s: bytes):\n    if b"" in s:\n        return\n    a, b = s.split(b":", 1)',
        "starred": 'def parse(s: str):\n    a, *b = s.split(":", 1)',
        "not-a-pair": 'def parse(s: str):\n    a, b, c = s.split(":", 1)',
        "different-maxsplit": 'def parse(s: str):\n    a, b = s.split(":", 2)',
        "whitespace": "def parse(s: str):\n    a, b = s.split(None, 1)",
        "empty-separator": 'def parse(s: str):\n    a, b = s.split("", 1)',
        "wrong-separator-type": 'def parse(s: str):\n    a, b = s.split(b":", 1)',
        "splitlines": "def parse(s: str):\n    a, b = s.splitlines(1)",
    }
    for case, source in cases.items():
        with subtests.test(case=case):
            assert _check(source) == []


def test_split_pair_warning_keeps_index_error_in_same_file() -> None:
    findings = _check(
        'def parse(s: str, raw: bytes):\n    _, value = s.split(":", 1)\n    return raw.rsplit(b"=", 1)[1], value\n'
    )
    assert [(finding.line, finding.severity) for finding in findings] == [(2, Severity.WARNING), (3, Severity.ERROR)]


def test_unpack_prefilter_does_not_activate_index_diagnostics() -> None:
    source = (
        'def index(s: str) -> str:\n    return (s.split  # literal delimiter\n    (":", 1)[1])\n'
        'def f(v: str) -> list[str]:\n    maxsplit = 1\n    return v.split(";", maxsplit)\n'
    )
    assert _check(source) == []
    [finding] = _check(source + 'def parse(v: str):\n    a, b = v.split(":", 1)\n')
    assert finding.severity is Severity.WARNING


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'async def parse(event: str):\n    fields = dict(row.split(":") for row in event.split(","))',
            id="extra-or-missing-fields",
        ),
        pytest.param(
            'def parse(text: str):\n    return dict([item.split("=", 1) for item in text.split(";")])',
            id="list-comprehension",
        ),
        pytest.param(
            'import sys\ndef parse():\n    fields = dict(line.rstrip("\\n").split("=", 1) for line in sys.stdin)',
            id="stdin",
        ),
        pytest.param(
            'import sys\ndef parse():\n    """Read settings."""\n    return dict(row.split("=") for row in sys.stdin)',
            id="stdin-after-docstring",
        ),
        pytest.param(
            "from sys import stdin as stream\ndef parse():\n"
            '    return dict(row.strip().rsplit(maxsplit=1, sep=":") for row in stream)',
            id="stdin-alias",
        ),
        pytest.param(
            "from pathlib import Path\ndef parse(path: Path):\n"
            "    fields: dict[str, str] = dict(\n"
            '        line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines()\n'
            '        if line and not line.startswith("#")\n    )',
            id="skip-blank-and-comment-lines",
        ),
        pytest.param(
            "from argparse import ArgumentParser\ndef parse(parser: ArgumentParser, other):\n"
            "    args = parser.parse_args()\n"
            "    validate(other.file)\n"
            '    previous = (args.directory / "other").read_text()\n'
            '    path = args.file or args.directory / "config"\n'
            '    return dict((row.split)("=", maxsplit=1) for row in path.read_text().splitlines())',
            id="fresh-file-read",
        ),
        pytest.param(
            "import argparse\ndef parse():\n"
            "    parser = argparse.ArgumentParser(description=__doc__)\n"
            '    parser.add_argument("--file")\n    options = parser.parse_args()\n'
            '    manifest = (options.root / "manifest").read_text()\n'
            '    path = options.file or options.root / "config"\n'
            '    return dict(row.split("=") for row in path.read_text().splitlines())',
            id="local-parser",
        ),
        pytest.param(
            "from pathlib import Path\ndef parse(root: Path, /):\n"
            '    return dict(row.split(":") for row in (root / "config").read_text().splitlines(keepends=False))',
            id="path-composition",
        ),
        pytest.param(
            'import pathlib\ndef parse():\n    """Read settings."""\n    source = pathlib.Path("settings")\n'
            '    return dict(row.split("=") for row in source.read_text().splitlines())',
            id="path-constructor",
        ),
        pytest.param(
            "from pathlib import Path as File\ndef parse(*, path: File):\n"
            '    return dict(row.split("=") for row in path.read_text().splitlines())',
            id="keyword-only-path",
        ),
        pytest.param(
            'def parse(text: str):\n    return dict(row.strip().split("=", 1) for row in text.splitlines() if row.strip())',
            id="skip-whitespace",
        ),
        pytest.param(
            'def parse(s: str):\n    return (dict)(  # rows\n        (row).split(sep=":") for row in s.splitlines())',
            id="parentheses-and-comments",
        ),
    ],
)
def test_warns_on_unchecked_dict_rows(source: str) -> None:
    [finding] = _check(source)
    assert finding.code == "SARJ718"
    assert finding.severity is Severity.WARNING
    assert "`dict()`" in finding.message
    assert "exactly two parts" in finding.message
    assert "handle `ValueError`" in finding.message
    assert not finding.fixes


def test_skips_checked_or_unproven_dict_rows(subtests: pytest.Subtests) -> None:
    parse = "def parse(s: str):\n    "
    fields = 'dict(row.split("=", 1) for row in s.splitlines())'
    cases = {
        "guarded": parse + 'return dict(row.split("=", 1) for row in s.splitlines() if "=" in row)',
        "count": parse + 'return dict(row.split("=") for row in s.splitlines() if row.count("=") == 1)',
        "compound": parse + 'return dict(row.split("=", 1) for row in s.splitlines() if row and "=" in row)',
        "alternative": parse
        + 'return dict(row.split("=", 1) for row in s.splitlines() if row or not row.startswith("#"))',
        "other-filter": parse + 'return dict(row.split("=") for row in s.splitlines() if valid)',
        "other-prefix": parse + 'return dict(row.split("=") for row in s.splitlines() if not s.startswith("#"))',
        "positive-prefix": parse + 'return dict(row.split("=", 1) for row in s.splitlines() if row.startswith("id="))',
        "empty-prefix": parse + 'return dict(row.split("=", 1) for row in s.splitlines() if not row.startswith(""))',
        "prior-validation": parse + f"validate(s)\n    return {fields}",
        "validated-separator": parse + 'return dict(row.split("=") for row in s.split(detect_separator(s)))',
        "validated-keyword": parse + 'return dict(row.split("=") for row in s.split(sep=detect_separator(s)))',
        "decorated": "@validate\n" + parse + f"return {fields}",
        "caught": parse + f"try:\n        return {fields}\n    except ValueError:\n        return None",
        "conditional": parse + f"return {fields} if valid(s) else None",
        "local-output": "def parse():\n    s = produce()\n    return " + fields,
        "custom-split": "def parse(s: Parser):\n    return " + fields,
        "shadowed-dict": "def parse(s: str, dict):\n    return " + fields,
        "shadowed-sys": 'import sys\ndef parse(sys):\n    return dict(row.split("=") for row in sys.stdin)',
        "checked-alias": (
            "import sys\nfrom sys import stdin\ndef parse():\n"
            "    validate(stdin)\n    stdin.seek(0)\n"
            '    return dict(row.split("=") for row in sys.stdin)'
        ),
        "rebound-stdin": 'import sys\ndef parse():\n    sys.stdin = trusted()\n    return dict(row.split("=") for row in sys.stdin)',
        "non-path": 'def parse(p: Reader):\n    return dict(row.split("=") for row in p.read_text().splitlines())',
        "custom-read-text": (
            'class Defaults:\n    def read_text(self):\n        return "key=value"\n'
            'def parse():\n    p = Defaults()\n    return dict(row.split("=") for row in p.read_text().splitlines())'
        ),
        "shadowed-path": 'from other import Path\ndef parse(p: Path):\n    return dict(row.split("=") for row in p.read_text().splitlines())',
        "prior-write": (
            "from pathlib import Path\ndef parse(root: Path):\n"
            '    (root / "config").write_text("key=value")\n    p = root / "config"\n'
            '    return dict(row.split("=") for row in p.read_text().splitlines())'
        ),
        "path-alias": (
            "from pathlib import Path\ndef parse(path: Path):\n    p = path\n"
            '    validate(path.read_text())\n    return dict(row.split("=") for row in p.read_text().splitlines())'
        ),
        "captured-path": (
            "from pathlib import Path\ndef outer(path: Path):\n"
            '    path.write_text("name=value")\n    def parse():\n'
            '        return dict(row.split("=") for row in path.read_text().splitlines())\n'
            "    return parse()"
        ),
        "captured-path-caught": (
            "from pathlib import Path\ndef outer(path: Path):\n    def parse():\n"
            '        return dict(row.split("=") for row in path.read_text().splitlines())\n'
            "    try:\n        return parse()\n    except ValueError:\n        return None"
        ),
        "variadic-path": (
            "from pathlib import Path\ndef parse(*path: Path):\n"
            '    return dict(row.split("=") for row in path.read_text().splitlines())'
        ),
        "inline-constructor": (
            "from pathlib import Path\ndef parse(filename: str):\n"
            '    return dict(row.split("=") for row in Path(filename).read_text().splitlines())'
        ),
        "constructed-after-write": (
            "from pathlib import Path\ndef parse(path: Path):\n    source = Path(save(path))\n"
            '    return dict(row.split("=") for row in source.read_text().splitlines())'
        ),
        "validated-encoding": (
            "from pathlib import Path\ndef parse(path: Path):\n"
            '    return dict(row.split("=") for row in path.read_text(encoding=validate(path)).splitlines())'
        ),
        "validated-lines": (
            "from pathlib import Path\ndef parse(path: Path):\n"
            '    return dict(row.split("=") for row in path.read_text().splitlines(keepends=validate(path)))'
        ),
        "custom-division": (
            'def parse(package):\n    p = package.directory / "config"\n'
            '    return dict(row.split("=") for row in p.read_text().splitlines())'
        ),
        "path-factory": (
            "from pathlib import Path\ndef save(path: Path) -> Path:\n"
            '    path.write_text("key=value")\n    return path\n'
            'def parse(path: Path):\n    p = save(path)\n    return dict(row.split("=") for row in p.read_text().splitlines())'
        ),
        "other-config": (
            'import argparse\ndef parse(parser: argparse.ArgumentParser, other):\n    args = parser.parse_args()\n    p = args.file or other.dir / "config"\n'
            '    return dict(row.split("=") for row in p.read_text().splitlines())'
        ),
        "checked-override": (
            "import argparse\ndef parse(parser: argparse.ArgumentParser):\n    args = parser.parse_args()\n"
            '    checked = args.file or args.root / "settings"\n    validate(checked.read_text())\n'
            '    p = args.file or args.root / "settings"\n'
            '    return dict(row.split("=") for row in p.read_text().splitlines())'
        ),
        "custom-config": (
            'def parse(package):\n    p = package.file or package.dir / "config"\n'
            '    return dict(row.split("=") for row in p.read_text().splitlines())'
        ),
        "empty-path": (
            'import argparse\ndef parse(parser: argparse.ArgumentParser):\n    args = parser.parse_args()\n    p = args.file or args.dir / ""\n'
            '    return dict(row.split("=") for row in p.read_text().splitlines())'
        ),
        "verified-file": 'from pathlib import Path\ndef parse(p: Path):\n    validate(p)\n    return dict(row.split("=") for row in p.read_text().splitlines())',
        "other-row": parse + 'return dict(other.split("=") for row in s.splitlines())',
        "other-stripped-row": parse + 'return dict(other.strip().split("=") for row in s.splitlines())',
        "normalized": parse + 'return dict(row.format().split("=") for row in s.splitlines())',
        "named-pairs": parse + 'return dict(row.split("=") for row in s.splitlines() if valid(row))',
        "wildcard": "from custom import *\n" + parse + "return " + fields,
        "dynamic": parse + f'validate(locals()["s"])\n    return {fields}',
        "extra-keyword": parse + 'return dict((row.split("=") for row in s.splitlines()), key="value")',
        "nested": parse + 'return dict(row.split("=") for row in s.splitlines() for _ in validate(row))',
        "dynamic-separator": parse + "return dict(row.split(sep) for row in s.splitlines())",
        "wrong-separator": parse + 'return dict(row.split(b"=") for row in s.splitlines())',
        "empty-separator": parse + 'return dict(row.split("") for row in s.splitlines())',
        "more-parts": parse + 'return dict(row.split("=", 2) for row in s.splitlines())',
        "whitespace": parse + "return dict(row.split() for row in s.splitlines())",
        "mapping": 'def parse(s: dict[str, str]):\n    return dict(row.split("=") for row in s["data"].split())',
    }
    for case, source in cases.items():
        with subtests.test(case=case):
            assert _check(source) == []


def test_skips_unproven_or_previously_used_options(subtests: pytest.Subtests) -> None:
    header = "import argparse\ndef parse(parser: argparse.ArgumentParser):\n    args = parser.parse_args()\n"
    read = (
        '    path = args.file or args.root / "settings"\n'
        '    return dict(row.split("=", 1) for row in path.read_text().splitlines())'
    )
    cases = {
        "alias": f"{header}    options = args\n    validate(options.file)\n{read}",
        "helper": f"{header}    if not valid(args):\n        return None\n{read}",
        "match": f"{header}    match args:\n        case Options(file=name):\n            validate(name)\n{read}",
        "captured-options": (
            header + "    def inner():\n"
            '        path = args.file or args.root / "settings"\n'
            '        return dict(row.split("=", 1) for row in path.read_text().splitlines())\n'
            "    return inner()"
        ),
        "custom-parser": f"def parse(parser: Parser):\n    args = parser.parse_args()\n{read}",
        "custom-constructor": f"def parse():\n    parser = Parser()\n    args = parser.parse_args()\n{read}",
        "untyped-parser": f"def parse(parser):\n    args = parser.parse_args()\n{read}",
        "another-method": "import argparse\ndef parse(parser: argparse.ArgumentParser):\n    args = parser.load()\n"
        + read,
    }
    for case, source in cases.items():
        with subtests.test(case=case):
            assert _check(source) == []


def test_dict_rows_keep_existing_split_checks_independent() -> None:
    source = (
        'def parse(s: str, tag: str):\n    a, b = tag.split(":", 1)\n'
        '    values = dict(row.split("=") for row in s.splitlines())\n'
        '    return values, a.split(":")[1]\n'
    )
    assert [(d.line, d.severity) for d in _check(source)] == [
        (2, Severity.WARNING),
        (3, Severity.WARNING),
        (4, Severity.ERROR),
    ]
