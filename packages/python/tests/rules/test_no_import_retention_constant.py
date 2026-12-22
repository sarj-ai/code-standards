from typing import TYPE_CHECKING, Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_import_retention_constant import NoImportRetentionConstant


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_IMPORTS: Final = "from typing import Final\n\nfrom livekit import rtc\nfrom livekit.agents import Agent, Tool\n\n"
_USES: Final = "\n\ndef start(agent: Agent, tool: Tool, room: rtc.Room) -> None:\n    agent.start(tool, room)\n"


def _analyze_source(tmp_path: Path, source: str, name: str = "speech.py") -> list[Diagnostic]:
    target = tmp_path / name
    target.write_text(source, encoding="utf-8", newline="")
    return analyze([NoImportRetentionConstant.id], [target])


def test_documented_examples() -> None:
    assert verify_native_rule(NoImportRetentionConstant, analyze) == 2


@pytest.mark.parametrize(
    "constant",
    [
        "_RUNTIME_ANNOTATION_TYPES = (Agent, rtc.Room)",
        "_ANY_NAME = (Agent,)",
        "_TYPES = [Agent, Tool]",
        "_TYPES = {Agent, Tool}",
        "_TYPES = (Agent | Tool, rtc.Room)",
        "_TYPES = (Agent[Tool], Agent[Tool, rtc.Room])",
        "_TYPES = (\n    Agent,\n    Tool,\n    rtc.Room,\n)",
    ],
    ids=["tuple", "name-is-irrelevant", "list", "set", "union", "subscript", "multi-line"],
)
def test_reports_and_deletes_unread_constant(tmp_path: Path, constant: str) -> None:
    source = f"{_IMPORTS}{constant}\n{_USES}"
    [finding] = _analyze_source(tmp_path, source)
    assert (finding.code, finding.severity, finding.line, finding.col) == ("SARJ765", Severity.WARNING, 6, 1)
    fixed = apply_fixes(source, finding.fixes)
    assert fixed == _IMPORTS.rstrip("\n") + "\n" + _USES
    assert _analyze_source(tmp_path, fixed) == []


@pytest.mark.parametrize("name", ["tests/test_speech.py", "speech.py"])
def test_reports_tests_and_production(tmp_path: Path, name: str) -> None:
    (tmp_path / "tests").mkdir()
    [finding] = _analyze_source(tmp_path, f"{_IMPORTS}_TYPES = (Agent,)\n{_USES}", name)
    assert finding.line == 6


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (f"{_IMPORTS}_TYPES = (Agent, Tool)\n_LIMIT = 3\n{_USES}", f"{_IMPORTS}_LIMIT = 3\n{_USES}"),
        (f"{_IMPORTS}{_USES}\n\n_TYPES = (Agent, Tool)\n", f"{_IMPORTS}{_USES}"),
        (f"{_IMPORTS}{_USES}\n\n_TYPES = (Agent, Tool)", f"{_IMPORTS}{_USES}"),
        (
            f"{_IMPORTS}_TYPES = (\n    Agent,\n)\n{_USES}".replace("\n", "\r\n"),
            f"{_IMPORTS.rstrip()}\n{_USES}".replace("\n", "\r\n"),
        ),
    ],
    ids=["next-to-constant", "end-of-file", "no-final-newline", "crlf"],
)
def test_fix_keeps_surrounding_layout(tmp_path: Path, before: str, after: str) -> None:
    [finding] = _analyze_source(tmp_path, before)
    assert apply_fixes(before, finding.fixes) == after


@pytest.mark.parametrize(
    "constant",
    [
        "_TYPES = (Agent, Unread)",
        "# LiveKit resolves these at runtime.\n_TYPES = (Agent, Tool)",
        "_TYPES = (Agent, Tool)  # keep",
        "_TYPES = (\n    Agent,  # keep\n    Tool,\n)",
        '_TYPES = (Agent, Tool)\n"""Types resolved at runtime."""',
        "_TYPES = (Agent, Tool); start_worker()",
        "_LIMIT = 3; _TYPES = (Agent, Tool)",
        "_TYPES = (Agent, Tool)\nNAMES = sorted(globals())",
    ],
    ids=[
        "import-has-no-other-read",
        "comment-above",
        "trailing-comment",
        "inner-comment",
        "attribute-docstring",
        "statement-after",
        "statement-before",
        "dynamic-namespace",
    ],
)
def test_reports_without_fix(tmp_path: Path, constant: str) -> None:
    [finding] = _analyze_source(tmp_path, f"from livekit.extra import Unread\n{_IMPORTS}{constant}\n{_USES}")
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "module",
    [
        "_TYPES = (Agent, Tool)\n\n\ndef known(value: object) -> bool:\n    return isinstance(value, _TYPES)\n",
        '_TYPES = (Agent, Tool)\n__all__ = ["_TYPES"]\n',
        "_TYPES = (Agent, Tool)\n\n\ndef reset() -> None:\n    global _TYPES\n    _TYPES = ()\n",
        "_TYPES = (Agent,)\n_TYPES = (Tool,)\n",
        "_TYPES = (Agent,)\n_TYPES += (Tool,)\n",
        "TYPES = (Agent, Tool)\n",
        "__all__ = [Agent, Tool]\n",
        "__types__ = (Agent, Tool)\n",
        "_TYPES = ()\n",
        "_TYPES = (Agent, 'Tool')\n",
        "_TYPES = (Agent, None)\n",
        "_TYPES = (Agent, str)\n",
        "_TYPES = (Agent(), Tool)\n",
        "_TYPES = (Agent, *Tool)\n",
        "_TYPES = (Agent, rtc.rooms()[0])\n",
        "class Local:\n    pass\n\n\n_TYPES = (Agent, Local)\n",
        "_TYPES = {Agent: Tool}\n",
        "_ALIAS = Agent\n",
        "_UNION = Agent | Tool\n",
        "_FIRST, _SECOND = (Agent, Tool)\n",
        "class Registry:\n    _TYPES = (Agent, Tool)\n",
        "_ = (Agent, Tool)\n",
        "if DEBUG:\n    _TYPES = (Agent, Tool)\n",
        "_FIRST = _SECOND = (Agent, Tool)\n",
        "from livekit.plugins import *\n\n_TYPES = (Agent, StarImported)\n",
        "_TYPES = (Agent, Tool)  # sarj-noqa: SARJ765 -- Loaded by the plugin host.\n",
    ],
    ids=[
        "isinstance",
        "exported",
        "global",
        "rebound",
        "augmented",
        "public",
        "dunder-all",
        "dunder",
        "empty",
        "string-element",
        "none-element",
        "builtin-element",
        "call-element",
        "starred-element",
        "nested-call",
        "local-class",
        "mapping",
        "alias",
        "union-alias",
        "unpacking",
        "class-attribute",
        "value-marker",
        "inside-if-block",
        "chained",
        "star-imported-element",
        "suppressed",
    ],
)
def test_allows_read_public_and_mixed_constants(tmp_path: Path, module: str) -> None:
    assert _analyze_source(tmp_path, f"{_IMPORTS}{module}{_USES}") == []


@pytest.mark.parametrize(
    "module",
    [
        "from fixtures import client, clock\n\n_FIXTURES = (client, clock)\n\n\ndef test_open(client):\n    client.open()\n",
        "from app import invoices, payments\n\n_REGISTERED = (invoices, payments)\n",
        "from fixtures import client, clock\n\n_FIRST = (client,)\n_SECOND = (client,)\n",
        (
            "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from livekit.agents import Agent\n\n"
            "_TYPES = (Agent,)\n\n\ndef start(agent: Agent) -> None:\n    agent.start()\n"
        ),
    ],
    ids=["pytest-fixtures", "registration-imports", "two-constants-share-an-import", "type-checking-import"],
)
def test_allows_a_constant_without_a_runtime_import_read_elsewhere(tmp_path: Path, module: str) -> None:
    assert _analyze_source(tmp_path, module, "test_module.py") == []


def test_withholds_both_fixes_when_only_constants_share_an_import(tmp_path: Path) -> None:
    source = f"from fixtures import client\n{_IMPORTS}_FIRST = (Agent, client)\n_SECOND = (Tool, client)\n{_USES}"
    assert [(finding.line, finding.fixes) for finding in _analyze_source(tmp_path, source)] == [(7, ()), (8, ())]


def test_withholds_the_fix_when_only_the_annotation_uses_an_import(tmp_path: Path) -> None:
    source = f"from typing import Final\n{_IMPORTS}_TYPES: Final = (Agent, Tool)\n{_USES}"
    assert [finding.fixes for finding in _analyze_source(tmp_path, source)] == [()]


@pytest.mark.parametrize(
    "module",
    [
        "from fixtures import Client, client\n\n_FIXTURES = (client, Client)\n\n\ndef test_open(client: Client) -> None:\n    client.open()\n",
        (
            "from typing import TYPE_CHECKING\n\nfrom livekit.agents import Agent\n\nif TYPE_CHECKING:\n    from livekit import rtc\n\n"
            "_TYPES = (Agent, rtc)\n\n\ndef start(agent: Agent) -> None:\n    agent.start()\n"
        ),
    ],
    ids=["fixture-shadowed-by-parameter", "type-checking-import"],
)
def test_withholds_the_fix_when_an_import_would_become_unused(tmp_path: Path, module: str) -> None:
    assert [finding.fixes for finding in _analyze_source(tmp_path, module, "test_module.py")] == [()]


def test_fixes_two_constants_whose_imports_are_read(tmp_path: Path) -> None:
    imports = f"from typing import Final\n{_IMPORTS}"
    source = f"{imports}_FIRST = (Agent,)\n_LIMIT: Final = 3\n_SECOND: Final = (Agent, Tool)\n{_USES}"
    fixes = [fix for finding in _analyze_source(tmp_path, source) for fix in finding.fixes]
    assert apply_fixes(source, fixes) == f"{imports}_LIMIT: Final = 3\n{_USES}"


def test_ignores_generated_files(tmp_path: Path) -> None:
    source = f"# Code generated by tool. Do not edit.\n{_IMPORTS}_TYPES = (Agent, Tool)\n{_USES}"
    assert _analyze_source(tmp_path, source) == []
