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
    ],
)
def test_call_recorders(tmp_path: Path, body: str, count: int) -> None:
    assert _check(tmp_path, body) == [Severity.ERROR] * count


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
