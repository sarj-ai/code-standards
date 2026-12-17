from pathlib import Path
import re

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze, check_source, main
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.prefer_typed_cli import PreferTypedCli


_DEPENDENCY = "\nimport httpx\n"


def _check(path: Path, source: str) -> list[Diagnostic]:
    return PreferTypedCli().check(path, source + _DEPENDENCY)


def test_documented_examples() -> None:
    verify_native_rule(PreferTypedCli, analyze)


CASES = (
    ("raw-slice", "import sys\nmain(sys.argv[1:])", 1),
    ("raw-index", "import sys as system\nservice = system.argv[1]", 1),
    ("direct-alias", "from sys import argv as arguments\nmain(arguments)", 1),
    ("program-name", "import sys\nname = sys.argv[0]", 0),
    (
        "literal-program-name-fallback",
        'import sys\nprogram = sys.argv[0] if sys.argv else "tool.py"\n',
        0,
    ),
    (
        "sys-import-alias",
        'import sys as system\nprogram = system.argv[0] if system.argv else "tool.py"\n',
        0,
    ),
    (
        "argv-import-alias",
        'from sys import argv as arguments\nprogram = arguments[0] if arguments else "tool.py"\n',
        0,
    ),
    (
        "real-argv-slice-retained-error",
        "import sys\narguments = sys.argv[1:] if sys.argv else []\n",
        2,
    ),
    (
        "real-argv-index-retained-error",
        'import sys\nargument = sys.argv[1] if sys.argv else "fallback"\n',
        2,
    ),
    (
        "actual-match-plus-metadata",
        'import sys\nmatch sys.argv:\n    case [_, value]: pass\nprogram = sys.argv[0] if sys.argv else "tool.py"\n',
        1,
    ),
    (
        "argparse-plus-metadata",
        'import argparse, sys\nparser = argparse.ArgumentParser()\nprogram = sys.argv[0] if sys.argv else "tool.py"\n',
        1,
    ),
    (
        "nonliteral-fallback-not-proven",
        "import sys\nprogram = sys.argv[0] if sys.argv else fallback()\n",
        1,
    ),
    (
        "nonstring-fallback-not-metadata",
        "import sys\nprogram = sys.argv[0] if sys.argv else None\n",
        1,
    ),
    (
        "false-is-not-int-zero",
        'import sys\nprogram = sys.argv[False] if sys.argv else "tool.py"\n',
        2,
    ),
    (
        "dynamic-index-not-proven",
        'import sys\nprogram = sys.argv[index] if sys.argv else "tool.py"\n',
        2,
    ),
    (
        "whole-argv-retained-error",
        'import sys\nprogram = sys.argv if sys.argv else "tool.py"\n',
        2,
    ),
    (
        "shadowed-sys-preserves-abstention",
        'import sys\ndef name(sys):\n    return sys.argv[0] if sys.argv else "tool.py"\n',
        0,
    ),
    ("assign-argv", "import sys\nsys.argv = ['tool']", 0),
    ("assign-slice", "import sys\nsys.argv[:] = ['tool']", 0),
    ("shadowed-sys", "import sys\ndef f(sys):\n    return sys.argv[1:]", 0),
    ("shadowed-by-type-parameter", "import sys\ndef f[sys]():\n    return sys.argv[1:]", 0),
    ("normalized-import", "from syｓ import argｖ as arguments\nprint(arguments[1:])", 1),
    ("other-sys-member", "from sys import path as arguments\nprint(arguments[1:])", 0),
    ("replaced-argv", "import sys\nsys.argv = replacement\nmain(sys.argv)", 0),
    ("string-only", "text = 'sys.argv[1:]'", 0),
    ("argparse", "import argparse\nparser = argparse.ArgumentParser()", 1),
    ("argparse-alias", "from argparse import ArgumentParser as Parser\nparser = Parser()", 1),
    ("optparse", "import optparse\nparser = optparse.OptionParser()", 1),
    ("getopt", "from getopt import getopt\ngetopt(arguments, 'v')", 1),
    ("click", "import click\n@click.command()\ndef main(): pass", 1),
    ("other-parser", "from app import ArgumentParser\nArgumentParser()", 0),
    ("import-only", "from argparse import ArgumentParser\ndef adapter(parser: ArgumentParser): pass", 0),
    ("typed-run", "import typer\ndef main(service: str, *, count: int = 1): pass\ntyper.run(main)", 0),
    ("untyped-run", "import typer as cli\ndef main(service): pass\ncli.run(main)", 1),
    ("quoted-type", "import typer\ndef main(service: 'str'): pass\ntyper.run(main)", 0),
    ("any-type", "from typing import Any\nimport typer\ndef main(service: Any): pass\ntyper.run(main)", 1),
    ("object-type", "import typer\ndef main(service: object): pass\ntyper.run(main)", 1),
    (
        "annotated-any",
        "from typing import Annotated, Any\nimport typer\ndef main(service: Annotated[Any, typer.Argument()]): pass\ntyper.run(main)",
        1,
    ),
    (
        "annotated-str",
        "from typing import Annotated\nimport typer\ndef main(service: Annotated[str, typer.Argument()]): pass\ntyper.run(main)",
        0,
    ),
    ("local-app", "import typer\napp = typer.Typer()\n@app.command()\ndef main(service): pass", 1),
    (
        "local-app-alias",
        "from typer import Typer\napp = Typer()\ncli = app\n@cli.callback()\ndef main(service): pass",
        1,
    ),
    ("typed-callback", "import typer\napp = typer.Typer()\n@app.callback()\ndef main(context: typer.Context): pass", 0),
    (
        "forwarding",
        "import typer, sys\napp = typer.Typer()\n@app.command()\ndef main(service: str): pass\napp(args=sys.argv[1:])",
        0,
    ),
    ("unrelated-args", "import sys\nother(args=sys.argv[1:])", 1),
    ("other-command", "@app.command()\ndef main(service): pass", 0),
    ("ordinary-function", "def main(service): pass", 0),
    ("dynamic-namespace", "import sys\nexec(source)\nmain(sys.argv)", 0),
    ("wildcard", "from app import *\nimport sys\nmain(sys.argv)", 0),
    ("malformed", "import sys\ndef", 0),
    (
        "local-class-shadows-alias",
        "import typer\ntype Alias = object\ndef outer():\n    class Alias: pass\n    def main(service: Alias): pass\n    typer.run(main)",
        0,
    ),
    (
        "alias-definition-scope",
        "import typer\ntype Alias = object\ndef main[object](service: Alias): pass\ntyper.run(main)",
        1,
    ),
    ("keyword-run", "import typer\ndef main(service): pass\ntyper.run(function=main)", 1),
    ("typed-keyword-run", "import typer\ndef main(service: str): pass\ntyper.run(function=main)", 0),
    ("untyped-varargs", "import typer\ndef main(*arguments): pass\ntyper.run(main)", 1),
    (
        "shadowed-type-alias",
        "import typer\ntype Erased = object\ndef main[Erased](service: Erased): pass\ntyper.run(main)",
        0,
    ),
)

_ISOLATED_TRANSPORT = """\
from pathlib import Path
import sys
from typing import NoReturn

def _fail(message: str) -> NoReturn:
    raise ValueError(message)

def _require(*, condition: bool, message: str) -> None:
    if not condition:
        _fail(message)

def _text(value: object) -> str:
    if not isinstance(value, str):
        _fail("native bridge value must be text")
    return value

def _path(value: object, *, real: bool = True) -> Path:
    rendered = _text(value)
    _require(condition=bool(rendered) and "\\0" not in rendered, message="invalid native bridge path")
    path = Path(rendered)
    _require(
        condition=path.is_absolute() and str(path) == rendered and ".." not in path.parts,
        message="noncanonical native bridge path",
    )
    if real:
        _require(condition=path.resolve() == path, message="native bridge path traverses a link")
    return path

def main(arguments: list[str] | None = None) -> int:
    supplied = sys.argv[1:] if arguments is None else arguments
    _require(
        condition=sys.flags.isolated == 1 and len(supplied) == 1,
        message="native byte bridge requires isolated fixed invocation",
    )
    if supplied[0] == "--node-path":
        return 0
    path = _path(supplied[0])
    return inspect_payload(path)
"""

_TRANSPORT_NEAR_MISSES = (
    ("missing-isolation", "sys.flags.isolated == 1 and len(supplied) == 1", "len(supplied) == 1"),
    ("nonexact-arity", "len(supplied) == 1", "len(supplied) >= 1"),
    ("different-arity", "len(supplied) == 1", "len(supplied) == 2"),
    ("wrong-boolean", "sys.flags.isolated == 1 and", "sys.flags.isolated == 1 or"),
    ("guard-does-not-raise", "raise ValueError(message)", "return None"),
    ("generator-raise", "raise ValueError(message)", "raise (yield ValueError(message))"),
    ("generator-yield-from", "raise ValueError(message)", "raise (yield from ())"),
    ("generator-delegation", "        _fail(message)", "        _fail((yield message))"),
    ("guard-wrong-polarity", "if not condition:", "if condition:"),
    (
        "guard-swallows-raise",
        "    raise ValueError(message)",
        "    try:\n        raise ValueError(message)\n    except ValueError:\n        return None",
    ),
    (
        "pre-guard-read",
        "    _require(\n        condition=sys.flags",
        "    consume(supplied[0])\n    _require(\n        condition=sys.flags",
    ),
    ("raw-alias-escape", "    return inspect_payload(path)", "    alias = supplied\n    return consume(alias)"),
    (
        "raw-closure-escape",
        "    return inspect_payload(path)",
        "    def captured():\n        return supplied\n    return captured()",
    ),
    ("raw-starred-escape", "    return inspect_payload(path)", "    return consume(*supplied)"),
    (
        "raw-mutation",
        "    return inspect_payload(path)",
        "    supplied.append('extra')\n    return inspect_payload(path)",
    ),
    ("raw-rebinding", "    return inspect_payload(path)", "    supplied = other\n    return inspect_payload(path)"),
    ("extra-index", "path = _path(supplied[0])", "path = _path(supplied[1])"),
    ("dynamic-probe", 'if supplied[0] == "--node-path":', 'if supplied[0].startswith("--"):'),
    ("unterminated-probe", "        return 0\n    path =", "        pass\n    path ="),
    ("shadowed-len", "def main(", "len = other\n\ndef main("),
    ("shadowed-string-check", "def _text(", "isinstance = other\n\ndef _text("),
    ("unproven-Path", "from pathlib import Path", "from pathlib import Path\nPath = other"),
    (
        "annotation-only-text",
        '    if not isinstance(value, str):\n        _fail("native bridge value must be text")\n',
        "",
    ),
    ("annotation-only-path", "    return path\n", "    return value\n"),
    ("unrelated-constructor-input", "path = Path(rendered)", "path = Path(other)"),
    ("rebound-helper", "def main(", "_require = other\n\ndef main("),
    ("checked-string-escape", "    path = Path(rendered)", "    consume(rendered)\n    path = Path(rendered)"),
    (
        "checked-string-rebinding",
        "    path = Path(rendered)",
        "    rendered = transform(rendered)\n    path = Path(rendered)",
    ),
    ("untyped-injected-arguments", "arguments: list[str] | None = None", "arguments=None"),
)


@pytest.mark.parametrize(("label", "source", "count"), CASES, ids=[case[0] for case in CASES])
def test_cli_contracts(label: str, source: str, count: int) -> None:
    findings = _check(Path("app/cli.py"), source)
    assert len(findings) == count, label
    assert all(finding.severity is Severity.ERROR for finding in findings)


def test_exact_suppression_and_generated_source() -> None:
    source = "import sys\nmain(sys.argv[1:])  # sarj-noqa: SARJ533 -- transparent process launcher forwards arguments\n"
    assert check_source([PreferTypedCli()], Path("app/cli.py"), source + _DEPENDENCY) == []
    assert _check(Path("generated/cli.py"), CASES[0][1]) == []


def test_location_and_no_automatic_migration() -> None:
    (finding,) = _check(Path("app/cli.py"), "import sys\nmain(sys.argv[1:])\n")
    assert (finding.line, finding.col) == (2, 6)
    assert finding.fixes == ()
    documentation = PreferTypedCli.documentation
    assert documentation is not None
    assert documentation.default_level is Severity.ERROR


def test_raw_argv_blocks_the_public_cli(tmp_path: Path) -> None:
    path = tmp_path / "cli.py"
    path.write_text(CASES[0][1] + _DEPENDENCY)
    assert main(["check", "--rule", PreferTypedCli.id, str(path)]) == 1
    path.write_text("import typer\ndef main(service: str): pass\ntyper.run(main)\n")
    assert main(["check", "--rule", PreferTypedCli.id, str(path)]) == 0


def test_isolated_path_transport_and_renamed_equivalent() -> None:
    assert _check(Path("app/worker.py"), _ISOLATED_TRANSPORT) == []
    renamed = (
        _ISOLATED_TRANSPORT.replace("from pathlib import Path", "from pathlib import Path as Location")
        .replace("Path(", "Location(")
        .replace("-> Path:", "-> Location:")
        .replace("import sys", "import sys as process_runtime")
        .replace("sys.", "process_runtime.")
        .replace('"--node-path"', '"inspect-runtime"')
        .replace("_fail", "reject")
        .replace("_require", "ensure")
        .replace("_text", "checked_text")
        .replace("_path", "checked_location")
        .replace("message", "reason")
        .replace("condition", "valid")
        .replace("arguments", "tokens")
        .replace("supplied", "packet")
        .replace("rendered", "checked")
        .replace("real", "resolve_links")
        .replace("main", "transport_entry")
    )
    renamed = re.sub(r"\bpath\b", "location", renamed)
    assert _check(Path("tools/ipc/transport.py"), renamed) == []


def test_native_worker_uses_the_source_proven_transport() -> None:
    root = Path(__file__).resolve().parents[4]
    worker = root / "packages/standards/src/sarj_standards/libs/linting/native_byte_process.py"
    assert _check(Path("arbitrary/isolated_worker.py"), worker.read_text()) == []


@pytest.mark.parametrize(
    ("label", "before", "after"), _TRANSPORT_NEAR_MISSES, ids=[case[0] for case in _TRANSPORT_NEAR_MISSES]
)
def test_transport_near_misses_remain_errors(label: str, before: str, after: str) -> None:
    assert _ISOLATED_TRANSPORT.count(before) == 1, label
    source = _ISOLATED_TRANSPORT.replace(before, after)
    (finding,) = _check(Path("app/worker.py"), source)
    assert finding.code == PreferTypedCli.code, label
    assert finding.severity is Severity.ERROR, label
    assert finding.fixes == (), label


@pytest.mark.parametrize(
    "additional",
    [
        "import argparse\nparser = argparse.ArgumentParser()\n",
        "import typer\ndef untyped(value): pass\ntyper.run(untyped)\n",
    ],
    ids=("ordinary-parser", "untyped-registered-command"),
)
def test_transport_retention_preserves_other_cli_findings(additional: str) -> None:
    (finding,) = _check(Path("app/worker.py"), _ISOLATED_TRANSPORT + additional)
    assert finding.code == PreferTypedCli.code
    assert finding.severity is Severity.ERROR


_NOQA = "# sarj-noqa: SARJ533 -- forwards the vector to the typed command"
VECTOR_CASES: tuple[tuple[str, str, list[int]], ...] = (
    (
        "statement-fallback-alias",
        (
            "import sys\n"
            "def main(argv: list[str] | None = None) -> int:\n"
            "    arguments = argv\n"
            "    if arguments is None:\n"
            f"        arguments = sys.argv[1:]  {_NOQA}\n"
            "    if len(arguments) != 4 or arguments[0] != '--stack':\n"
            "        return 2\n"
            "    return run(arguments[1], arguments[3])\n"
        ),
        [6],
    ),
    (
        "ternary-fallback-then-helper",
        (
            "import sys\n"
            "def main(argv: list[str] | None = None) -> int:\n"
            "    arguments = (\n"
            f"        sys.argv[1:]  {_NOQA}\n"
            "        if argv is None\n"
            "        else list(argv)\n"
            "    )\n"
            "    return _delivery(arguments) if arguments[:1] == ['delivery'] else matrix(arguments)\n"
            "def _delivery(argv: list[str]) -> int:\n"
            "    if argv[2::2] != ['--ref', '--base-sha']:\n"
            "        return 2\n"
            "    return plan(argv[3])\n"
            "def matrix(words: list[str]) -> int:\n"
            "    return render(words)\n"
        ),
        [8, 10],
    ),
    (
        "suppressed-call-site",
        (
            "import sys\n"
            "def main(argv: list[str]) -> None:\n"
            "    if len(argv) not in {3, 4} or argv[1] not in ACTIONS:\n"
            "        raise SystemExit('usage')\n"
            "    operate(*argv[1:])\n"
            "if __name__ == '__main__':\n"
            f"    main(sys.argv)  {_NOQA}\n"
        ),
        [3],
    ),
    (
        "classmethod-parser",
        (
            "import sys\n"
            "class Options:\n"
            "    @classmethod\n"
            "    def parse(cls, arguments: list[str]) -> 'Options':\n"
            "        if len(arguments) != 3:\n"
            "            raise SystemExit(2)\n"
            "        return cls(*arguments)\n"
            "def main(arguments: list[str]) -> int:\n"
            "    return reconcile(Options.parse(arguments))\n"
            f"raise SystemExit(main(sys.argv[1:]))  {_NOQA}\n"
        ),
        [5],
    ),
    (
        "starred-remainder",
        (
            "import sys\n"
            "def render(mode: str, arguments: list[str]) -> None:\n"
            "    write(mode, arguments[0])\n"
            f"mode, *rest = sys.argv[1:]  {_NOQA}\n"
            "render(mode, rest)\n"
        ),
        [3],
    ),
    (
        "named-main-argv-without-read",
        (
            "def main(argv: list[str]) -> int:\n"
            "    if len(argv) != 2:\n"
            "        return 2\n"
            "    return verify(argv[0], argv[1])\n"
        ),
        [2],
    ),
    (
        "argument-loop",
        (
            "import sys\n"
            "def main(argv: list[str] | None = None) -> int:\n"
            f"    arguments = sys.argv[1:] if argv is None else argv  {_NOQA}\n"
            "    verbose = False\n"
            "    for argument in arguments:\n"
            "        if argument == '--verbose':\n"
            "            verbose = True\n"
            "    return run(verbose)\n"
        ),
        [5],
    ),
    (
        "unsuppressed-read-reports-once",
        (
            "import sys\n"
            "def main(argv: list[str] | None = None) -> int:\n"
            "    arguments = sys.argv[1:] if argv is None else argv\n"
            "    if len(arguments) != 2:\n"
            "        return 2\n"
            "    return verify(arguments[0])\n"
        ),
        [3],
    ),
    (
        "suppressed-read-forwarded-unparsed",
        (
            "import sys\n"
            "def main(argv: list[str] | None = None) -> int:\n"
            f"    return run(sys.argv[1:] if argv is None else argv)  {_NOQA}\n"
            "def run(arguments: list[str]) -> int:\n"
            "    return application(arguments, prog_name='tool')\n"
        ),
        [],
    ),
    (
        "forwarded-command-vector",
        (
            "import os, sys\n"
            "def launch(command: list[str]) -> None:\n"
            "    os.execvp(command[0], command)\n"
            f"launch(sys.argv[1:])  {_NOQA}\n"
        ),
        [],
    ),
    (
        "main-with-args-name-is-not-proof",
        "def main(args: list[str]) -> int:\n    if len(args) != 2:\n        return 2\n    return verify(args[0])\n",
        [],
    ),
    (
        "subprocess-double-named-argv",
        "def run(argv: list[str]) -> int:\n    if argv[0] == 'gitleaks':\n        return 0\n    return 1\n",
        [],
    ),
    (
        "parse-site-suppression",
        (
            "import sys\n"
            "def main(argv: list[str]) -> None:\n"
            "    if len(argv) != 3:  # sarj-noqa: SARJ533 -- fast path runs before the command graph is imported\n"
            "        raise SystemExit('usage')\n"
            f"main(sys.argv)  {_NOQA}\n"
        ),
        [],
    ),
    (
        "unannotated-main-argv",
        "def main(argv):\n    if len(argv) != 2:\n        return 2\n    return verify(argv[0])\n",
        [],
    ),
)


@pytest.mark.parametrize(("label", "source", "lines"), VECTOR_CASES, ids=[case[0] for case in VECTOR_CASES])
def test_hand_parsed_argument_vectors(label: str, source: str, lines: list[int]) -> None:
    findings = _check(Path("scripts/tool.py"), source)
    assert [finding.line for finding in findings] == lines, label


def test_hand_parse_message_names_the_suppression_gap() -> None:
    (finding,) = _check(Path("scripts/tool.py"), VECTOR_CASES[2][1])
    assert "parses the process argument vector by hand" in finding.message
    assert finding.fixes == ()


def test_reports_suppressed_hand_parse_and_untyped_command_in_same_file() -> None:
    source = f"""import sys
import typer

app = typer.Typer()

@app.command()
def show(name):
    print(name)

def legacy(argv: list[str]) -> None:
    if len(argv) == 1:
        print(argv[0])

program = sys.argv[0]
legacy(sys.argv[1:])  {_NOQA}
"""
    findings = PreferTypedCli().check(Path("scripts/tool.py"), source)

    assert [finding.line for finding in findings] == [7, 11]


@pytest.mark.parametrize(
    "source",
    [
        f"import sys\narguments = sys.argv[1:]  {_NOQA}\narguments = build_command()\nprint(arguments[0])\n",
        (
            "import sys\nclass Options:\n"
            "    @classmethod\n    def parse(cls, args):\n        return args[0]\n"
            f"unknown.parse(sys.argv[1:])  {_NOQA}\n"
        ),
    ],
    ids=["rebound-vector", "unresolved-receiver"],
)
def test_vector_or_callee_requires_provenance(source: str) -> None:
    assert _check(Path("scripts/tool.py"), source) == []


def test_registered_typer_main_accepts_a_typed_sequence_of_positional_values() -> None:
    source = """import typer

def main(argv: list[str]) -> None:
    print(argv[0])

if __name__ == "__main__":
    typer.run(main)
"""
    assert _check(Path("scripts/tool.py"), source) == []


def test_unregistered_main_accepts_optional_spelling_as_vector_evidence() -> None:
    source = """from collections.abc import Sequence
from typing import Optional

def main(argv: Optional[Sequence[str]]) -> int:
    if argv is None or len(argv) != 2:
        return 2
    return send(argv[0], argv[1])
"""
    (finding,) = _check(Path("scripts/tool.py"), source)
    assert finding.line == 5


_STDLIB_SCRIPT = """#!/usr/bin/env python3
import argparse, json, sys
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("report")
    return check(json.load(open(parser.parse_args().report)))
"""


def test_stdlib_only_runner_abstains_until_it_imports_a_package(tmp_path: Path) -> None:
    script = tmp_path / "check_report.py"
    assert PreferTypedCli().check(script, _STDLIB_SCRIPT) == []
    assert len(PreferTypedCli().check(script, "import httpx\n" + _STDLIB_SCRIPT)) == 1
    assert len(PreferTypedCli().check(script, "from . import report\n" + _STDLIB_SCRIPT)) == 1
    (tmp_path / "bootstrap_process.py").write_text("import subprocess\n")
    (tmp_path / "client.py").write_text("import httpx\n")
    assert PreferTypedCli().check(script, "import bootstrap_process\n" + _STDLIB_SCRIPT) == []
    assert len(PreferTypedCli().check(script, "import client\n" + _STDLIB_SCRIPT)) == 1
    assert len(PreferTypedCli().check(script, "import missing\n" + _STDLIB_SCRIPT)) == 1
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "tools"\ndependencies = ["typer>=0.12"]\n')
    assert len(PreferTypedCli().check(script, _STDLIB_SCRIPT)) == 1


def test_packaged_argv_reader_reports() -> None:
    source = "import sys\nimport httpx\ndef main() -> None:\n    target = sys.argv[1]\n    httpx.get(target)\n"
    (finding,) = PreferTypedCli().check(Path("scripts/fetch.py"), source)
    assert finding.line == 4
