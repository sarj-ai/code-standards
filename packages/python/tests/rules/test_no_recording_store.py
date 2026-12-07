from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_recording_store import NoRecordingStore


_CONTRACT = "from abc import ABC, abstractmethod\nclass TaskStore(ABC):\n    @abstractmethod\n    async def upsert(self, task): ...\n    @abstractmethod\n    async def get(self, key): ...\n"
_PSQL = "from app.contract import TaskStore\nclass PsqlTaskStore(TaskStore):\n    async def upsert(self, task): ...\n    async def get(self, key): ...\n"
_RECORDING = "from app.contract import TaskStore\nclass RecordingTaskStore(TaskStore):\n    def __init__(self):\n        self.upserts = []\n    async def upsert(self, task):\n        self.upserts.append(task)\n"


def _check(tmp_path: Path, double: str, *, psql: str = _PSQL) -> list[str]:
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "contract.py").write_text(_CONTRACT)
    (tmp_path / "app" / "psql.py").write_text(psql)
    target = tmp_path / "tests" / "test_tasks.py"
    target.write_text(double)
    return [
        diagnostic.message
        for diagnostic in analyze(
            [NoRecordingStore.id], [target, tmp_path / "app" / "contract.py", tmp_path / "app" / "psql.py"]
        )
    ]


def test_documented_examples() -> None:
    verify_native_rule(NoRecordingStore, analyze)


@pytest.mark.parametrize(
    ("double", "kind"),
    [
        (_RECORDING, "records calls"),
        (
            _RECORDING.replace("self.upserts = []", "self.rows: dict[str, str] = {}").replace(
                "self.upserts.append(task)", "self.rows[task] = task"
            ),
            "keeps rows in memory",
        ),
        (
            (
                "from app.contract import TaskStore\nclass StrictTaskStore(TaskStore):\n    async def upsert(self, task):\n        raise NotImplementedError\n    async def get(self, key):\n        raise NotImplementedError\n"
                "class RecordingTaskStore(StrictTaskStore):\n    def __init__(self):\n        self.calls = []\n    async def get(self, key):\n        self.calls.append(key)\n        return None\n"
            ),
            "records calls",
        ),
        (
            (
                "from app.contract import TaskStore\nclass InMemoryTaskStore(TaskStore):\n"
                "    def __init__(self, rows: dict[str, str]):\n        self.rows = rows\n"
                "    async def upsert(self, task):\n        self.rows[task] = task\n"
                "    async def get(self, key):\n        return self.rows.get(key)\n"
            ),
            "keeps rows in memory",
        ),
        (
            (
                "from app.contract import TaskStore\nclass SingleTaskStore(TaskStore):\n"
                "    def __init__(self, task=None):\n        self.task = task\n"
                "    async def upsert(self, task):\n        self.task = task\n"
                "    async def get(self, key):\n        return self.task\n"
            ),
            "keeps rows in memory",
        ),
        (
            (
                "from app.contract import TaskStore\nclass GatedTaskStore(TaskStore):\n"
                "    def __init__(self, gate):\n        self.gate = gate\n        self.rows = {}\n"
                "    async def upsert(self, task):\n        await self.gate.wait()\n        self.rows[task] = task\n"
            ),
            "keeps rows in memory",
        ),
    ],
)
def test_reports_in_memory_store_doubles(tmp_path: Path, double: str, kind: str) -> None:
    [message] = _check(tmp_path, double)
    assert kind in message
    assert "PsqlTaskStore" in message


@pytest.mark.parametrize(
    "double",
    [
        _RECORDING.replace(
            "self.upserts.append(task)", "self.upserts.append(task)\n        await super().upsert(task)"
        ),
        "from app.contract import TaskStore\nclass Spy(TaskStore):\n    def __init__(self, inner):\n        self.inner = inner\n        self.upserts = []\n    async def upsert(self, task):\n        self.upserts.append(task)\n        await self.inner.upsert(task)\n",
        "from app.psql import PsqlTaskStore\nclass RecordingTaskStore(PsqlTaskStore):\n    def __init__(self):\n        self.upserts = []\n    async def upsert(self, task):\n        self.upserts.append(task)\n        await super().upsert(task)\n",
        _RECORDING.replace("self.upserts.append(task)", "return task"),
        (
            "from app.contract import TaskStore\nclass Flagged(TaskStore):\n    def __init__(self):\n        self.seen = False\n"
            "    async def upsert(self, task):\n        self.seen = True\n    async def get(self, key):\n        return self.seen\n"
        ),
    ],
)
def test_skips_real_persistence_and_stateless_doubles(tmp_path: Path, double: str) -> None:
    assert _check(tmp_path, double) == []


def test_requires_a_postgres_implementation(tmp_path: Path) -> None:
    assert (
        _check(tmp_path, _RECORDING, psql="from app.contract import TaskStore\nclass GcsTaskStore(TaskStore): ...\n")
        == []
    )


def test_skips_production_code() -> None:
    assert NoRecordingStore().check(Path("app/store.py"), _CONTRACT + _RECORDING) == []
