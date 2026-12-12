from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_named_state_transition import PreferNamedStateTransition


_ENUM = (
    "from enum import StrEnum\n\n"
    "class SeatStatus(StrEnum):\n"
    "    HELD = 'held'\n"
    "    SOLD = 'sold'\n"
    "    RELEASED = 'released'\n"
)
_HEAD = (
    "from typing import Literal\n"
    "from psycopg_pool import AsyncConnectionPool\n"
    "from app.seats import SeatStatus\n\n"
    "class SeatStore:\n"
    "    def __init__(self, pool: AsyncConnectionPool) -> None:\n"
    "        self.pool = pool\n\n"
)


def test_documented_examples() -> None:
    verify_native_rule(PreferNamedStateTransition, analyze)


def _lines(root: Path, body: str, *, name: str = "app/seat_store.py") -> list[int]:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (root / "app").mkdir(exist_ok=True)
    (root / "app/seats.py").write_text(_ENUM, encoding="utf-8")
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_HEAD + body, encoding="utf-8")
    return [item.line for item in analyze([PreferNamedStateTransition.id], [path])]


@pytest.mark.parametrize(
    "body",
    [
        (
            "    async def set_status(\n"
            "        self, seat_id: str, status: SeatStatus, *, expected_statuses: tuple[SeatStatus, ...]\n"
            "    ) -> None:\n"
            "        async with self.pool.connection() as conn, conn.cursor() as cur:\n"
            "            await cur.execute(\n"
            "                'UPDATE seat SET status = %s, updated_at = NOW() WHERE id = %s AND status = ANY(%s)',\n"
            "                (status.value, seat_id, [expected.value for expected in expected_statuses]),\n"
            "            )\n"
        ),
        (
            "    async def update_status_if_current(\n"
            "        self, seat_id: str, *, expected_status: SeatStatus, status: SeatStatus\n"
            "    ) -> bool:\n"
            "        async with self.pool.connection() as conn, conn.cursor() as cursor:\n"
            "            await cursor.execute(\n"
            "                'UPDATE seat SET status = %s, updated_at = NOW() WHERE id = %s AND status = %s',\n"
            "                (status, seat_id, expected_status),\n"
            "            )\n"
            "            return cursor.rowcount > 0\n"
        ),
        (
            "    async def move(self, seat_id: str, to: SeatStatus, from_: SeatStatus | None = None) -> None:\n"
            "        async with self.pool.connection() as conn, conn.cursor() as cur:\n"
            "            await cur.execute(\n"
            "                'UPDATE seat SET status = %(to)s WHERE id = %(id)s AND status IN (%(from_)s)',\n"
            "                {'to': to, 'id': seat_id, 'from_': from_},\n"
            "            )\n"
        ),
    ],
    ids=["target-and-source-set", "target-and-observed-source", "named-placeholders"],
)
def test_reports_open_transition_writer(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == [9]


@pytest.mark.parametrize(
    "body",
    [
        (
            "    async def set_held_status(self, seat_id: str, status: Literal[SeatStatus.HELD, SeatStatus.SOLD]) -> None:\n"
            "        async with self.pool.connection() as conn, conn.cursor() as cur:\n"
            "            await cur.execute(\n"
            "                'UPDATE seat SET status = %s WHERE id = %s AND status = ANY(%s)',\n"
            "                (status, seat_id, ['held', 'sold']),\n"
            "            )\n"
        ),
        (
            "    async def record_change(self, seat_id: str, from_status: SeatStatus, to_status: SeatStatus) -> None:\n"
            "        async with self.pool.connection() as conn, conn.cursor() as cur:\n"
            "            await cur.execute(\n"
            "                'INSERT INTO seat_history (seat_id, from_status, to_status) VALUES (%s, %s, %s)',\n"
            "                (seat_id, from_status, to_status),\n"
            "            )\n"
        ),
        (
            "    async def relabel(self, seat_id: str, key: SeatStatus, into: SeatStatus) -> None:\n"
            "        async with self.pool.connection() as conn, conn.cursor() as cur:\n"
            "            await cur.execute(\n"
            "                'UPDATE seat SET labels = labels - %s WHERE id = %s AND labels ? %s',\n"
            "                (key, seat_id, into),\n"
            "            )\n"
        ),
        (
            "    def emit_status_changed(self, seat_id: str, from_status: SeatStatus, to_status: SeatStatus) -> dict:\n"
            "        return {'seat_id': seat_id, 'from': from_status.value, 'to': to_status.value}\n"
        ),
        (
            "    async def release_all(self, statuses: tuple[SeatStatus, ...], kept: frozenset[SeatStatus]) -> None:\n"
            "        async with self.pool.connection() as conn, conn.cursor() as cur:\n"
            "            await cur.execute(\n"
            "                'UPDATE seat SET status = %s WHERE status = ANY(%s) AND NOT (status = ANY(%s))',\n"
            "                ('released', list(statuses), list(kept)),\n"
            "            )\n"
        ),
    ],
    ids=["literal-target-fixed-source", "history-insert", "different-column", "observer", "collections-only"],
)
def test_ignores_named_or_observed_transitions(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_ignores_tests(tmp_path: Path) -> None:
    body = (
        "    async def set_status(self, seat_id: str, status: SeatStatus, expected: SeatStatus) -> None:\n"
        "        async with self.pool.connection() as conn, conn.cursor() as cur:\n"
        "            await cur.execute(\n"
        "                'UPDATE seat SET status = %s WHERE id = %s AND status = %s', (status, seat_id, expected)\n"
        "            )\n"
    )
    assert _lines(tmp_path, body, name="tests/test_seat_store.py") == []
