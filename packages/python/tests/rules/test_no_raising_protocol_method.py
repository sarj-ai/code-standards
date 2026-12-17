from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_raising_protocol_method import NoRaisingProtocolMethod


def test_documented_examples() -> None:
    verify_native_rule(NoRaisingProtocolMethod, analyze)


@pytest.mark.parametrize(
    ("source", "count"),
    [
        (
            "import typing\nclass Sink(typing.Protocol):\n    def push(self, frame):\n        '''Push a frame.'''\n        raise NotImplementedError(frame)\n",
            1,
        ),
        (
            "from typing import Protocol\nclass Sink[T](Protocol[T]):\n    def push(self, frame: T) -> None:\n        raise NotImplementedError('push')\n",
            1,
        ),
        (
            "from typing import Protocol\nclass Sink(Protocol):\n    def push(self, frame):\n        raise NotImplementedError from None\n",
            0,
        ),
        (
            "from typing import Protocol\nclass Sink(Protocol):\n    def push(self, frame):\n        if frame:\n            raise NotImplementedError\n",
            0,
        ),
        (
            (
                "from typing import \N{FULLWIDTH LATIN CAPITAL LETTER P}rotocol as Shape\n"
                "class Sink(Shape):\n    def push(self, frame):\n        raise NotImplementedError\n"
            ),
            1,
        ),
        (
            (
                "from typing import Protocol\nclass Sink(Protocol):\n"
                "    def push(self, frame):\n        raise NotImplemented\N{FULLWIDTH LATIN CAPITAL LETTER E}rror\n"
            ),
            1,
        ),
        ("class Sink:\n    def push(self, frame):\n        raise NotImplementedError\n", 0),
        (
            "from typing import Protocol\nclass NotImplementedError(Exception): ...\nclass Sink(Protocol):\n    def push(self, frame):\n        raise NotImplementedError\n",
            0,
        ),
        (
            "class Protocol: ...\nclass Sink(Protocol):\n    def push(self, frame):\n        raise NotImplementedError\n",
            0,
        ),
    ],
)
def test_raising_protocol_methods(source: str, count: int) -> None:
    findings = NoRaisingProtocolMethod().check(Path("app/sink.py"), source)
    assert [item.severity for item in findings] == [Severity.ERROR] * count


def test_message_recommends_abc_only_when_every_method_raises() -> None:
    source = "from typing import Protocol\nclass Sink(Protocol):\n    def push(self, frame):\n        raise NotImplementedError\n    def close(self) -> None: ...\n"
    [diagnostic] = NoRaisingProtocolMethod().check(Path("app/sink.py"), source)
    assert "ABC" not in diagnostic.message


@pytest.mark.parametrize("comment", ["", "  # pragma: no cover"])
def test_reports_a_raising_body_without_rewriting_inherited_behavior(comment: str) -> None:
    source = (
        "from typing import Protocol\n\n\n"
        "class Sink(Protocol):\n"
        "    async def push(self, frame):\n"
        f"        raise NotImplementedError(frame){comment}\n\n\n"
        "class LocalSink(Sink):\n"
        "    pass\n"
    )
    path = Path("app/sink.py")
    [finding] = NoRaisingProtocolMethod().check(path, source)
    assert (finding.line, finding.fixes) == (6, ())
    fixed = fix_source(path, source, rule_ids=["no-raising-protocol-method"])
    assert fixed == source
    assert fix_source(path, fixed, rule_ids=["no-raising-protocol-method"]) == fixed
