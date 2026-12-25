from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_call_recording_double import NoCallRecordingDouble


def test_documented_examples() -> None:
    verify_native_rule(NoCallRecordingDouble, analyze)


_CONTRACT = "from abc import ABC, abstractmethod\nclass Notifier(ABC):\n    @abstractmethod\n    async def send(self, text: str) -> bool: ...\n    @abstractmethod\n    async def close(self) -> None: ...\n"
_HEAD = "from app.notifier import Notifier\nclass Recorder(Notifier):\n    def __init__(self, result=True):\n        self.sent = []\n        self.result = result\n        self.closes = 0\n        self.last = None\n"


def _check(tmp_path: Path, body: str) -> list[Severity]:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "notifier.py").write_text(_CONTRACT)
    target = tmp_path / "tests" / "test_notifier.py"
    target.write_text(_HEAD + body)
    return [item.severity for item in analyze([NoCallRecordingDouble.id], [target, tmp_path / "app" / "notifier.py"])]


@pytest.mark.parametrize(
    ("body", "count"),
    [
        ("    async def send(self, text):\n        self.sent.append(text)\n        return self.result\n", 1),
        (
            "    async def send(self, text):\n        '''Record.'''\n        self.sent.append(text)\n        return True\n    async def close(self):\n        raise NotImplementedError\n",
            1,
        ),
        (
            "    async def send(self, text):\n        self.sent.append(text)\n        if not text:\n            return False\n        return True\n",
            0,
        ),
        (
            "    async def send(self, text):\n        self.sent.append(text)\n        await self.inner.send(text)\n        return True\n",
            0,
        ),
        ("    async def send(self, text):\n        self.sent.append(text)\n        return len(self.sent) > 1\n", 0),
        ("    async def send(self, text):\n        return True\n", 0),
        ("    async def send(self, **fields):\n        self.sent.append(dict(fields))\n        return True\n", 1),
        ("    async def _deliver(self, text):\n        self.sent.append(text)\n        return True\n", 0),
        ("    async def close(self):\n        self.closes += 1\n", 1),
        ("    async def close(self):\n        self.closes += 2\n", 0),
        ("    async def send(self, text):\n        self.sent.append(self.result)\n        return True\n", 0),
        ("    async def send(self, text):\n        self.last = text.strip()\n        return True\n", 1),
        ("    async def send(self, text):\n        self.last = self.result\n        return True\n", 0),
        (
            (
                "    async def send(self, text):\n        self.last = text\n        return True\n"
                "    async def close(self):\n        return self.last\n"
            ),
            0,
        ),
        *(
            (f"    async def send(self, text):\n        self.sent.append(text)\n        return {value}\n", count)
            for value, count in (
                ("Reply(status=Status.SENT, ids=[ReplyId('r-1')], result=self.result)", 1),
                ("{'state': (Choice.YES, 0.95)}", 1),
                ("[]", 1),
                ("Reply(text)", 0),
                ("Reply(self.sent)", 0),
                ("Reply(self)", 0),
                ("[*self.sent]", 0),
                ("Reply(at=utc_now())", 0),
                ("build_reply('sent')", 0),
                ("replies.Reply('sent')", 1),
                ("self.stub.Send('sent')", 0),
                ("Builder(text).Build()", 0),
                ("text.Build()", 0),
            )
        ),
        *(
            (f"    async def send(self, text):\n        self.sent.append({value})\n        return True\n", count)
            for value, count in (
                ("'send'", 1),
                ("[str(word) for word in text.split()]", 1),
                ("trace.get_current_span().name", 0),
                ("(text, time.monotonic())", 0),
                ("Event('closed')", 1),
                ("{'text': text, 'extra': dict()}", 1),
            )
        ),
        ("    async def send(self, text):\n        self.last = (text, monotonic())\n        return True\n", 0),
    ],
)
def test_call_recorders(tmp_path: Path, body: str, count: int) -> None:
    assert _check(tmp_path, body) == [Severity.ERROR] * count


_BUFFERED = "from abc import ABC, abstractmethod\nclass Buffered(ABC):\n    def __init__(self):\n        self.items = []\n    def read(self):\n        return self.items.pop()\n    @abstractmethod\n    async def close(self) -> None: ...\nclass Channel(Buffered): ...\n"


@pytest.mark.parametrize("body", ["raise NotImplementedError", "raise NotImplementedError('read')", "return None"])
def test_doubles_of_unimplemented_methods_are_reported(tmp_path: Path, body: str) -> None:
    contract = _BUFFERED.replace("return self.items.pop()", body)
    assert _check_buffered(tmp_path, contract, "Buffered", "super().__init__()", "") == 1


@pytest.mark.parametrize("contract", ["Buffered", "Channel"])
@pytest.mark.parametrize(
    ("init", "extra", "count"),
    [
        ("super().__init__()", "", 0),
        ("pass", "", 1),
        ("super().__init__()", "    def read(self):\n        return None\n", 1),
        ("pass", "    class Nested(list):\n        def __init__(self):\n            super().__init__()\n", 1),
    ],
    ids=["keeps-state", "drops-state", "overrides-everything", "nested-class"],
)
def test_doubles_that_keep_inherited_behavior_are_skipped(
    tmp_path: Path, contract: str, init: str, extra: str, count: int
) -> None:
    assert _check_buffered(tmp_path, _BUFFERED, contract, init, extra) == count


def _check_buffered(tmp_path: Path, contracts: str, contract: str, init: str, extra: str) -> int:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    source = tmp_path / "app" / "buffered.py"
    source.write_text(contracts)
    target = tmp_path / "tests" / "test_buffered.py"
    target.write_text(
        f"from app.buffered import {contract}\nclass Recorder({contract}):\n    def __init__(self):\n        {init}\n"
        f"        self.closes = 0\n    async def close(self):\n        self.closes += 1\n{extra}"
    )
    return len(analyze([NoCallRecordingDouble.id], [target, source]))


def test_postgres_backed_contracts_belong_to_sarj544(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "psql.py").write_text("from app.notifier import Notifier\nclass PsqlNotifier(Notifier): ...\n")
    body = "    async def send(self, text):\n        self.sent.append(text)\n        return True\n"
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "notifier.py").write_text(_CONTRACT)
    target = tmp_path / "tests" / "test_notifier.py"
    target.write_text(_HEAD + body)
    paths = [target, tmp_path / "app" / "notifier.py", tmp_path / "app" / "psql.py"]
    assert analyze([NoCallRecordingDouble.id], paths) == []
