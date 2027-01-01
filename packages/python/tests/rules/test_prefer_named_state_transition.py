from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.prefer_named_state_transition import PreferNamedStateTransition


_ENUM = (
    "from enum import StrEnum\n\n"
    "class SeatStatus(StrEnum):\n"
    "    HELD = 'held'\n"
    "    SOLD = 'sold'\n"
    "    RELEASED = 'released'\n\n"
    "class SeatKind(StrEnum):\n"
    "    AISLE = 'aisle'\n"
    "    WINDOW = 'window'\n"
)
_HEAD = (
    "from typing import Literal\n"
    "from psycopg_pool import AsyncConnectionPool\n"
    "from app.seats import SeatKind, SeatStatus\n\n"
    "class SeatStore:\n"
    "    def __init__(self, pool: AsyncConnectionPool) -> None:\n"
    "        self.pool = pool\n\n"
)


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


@pytest.mark.parametrize(
    "body",
    [
        (
            "    async def check(self, seat_id: str, error: str | None, now: str) -> None:\n"
            "        await self.record_check(\n"
            "            seat_id,\n"
            "            status=SeatStatus.SOLD if error is None else SeatStatus.RELEASED,\n"
            "            sold_at=now if error is None else None,\n"
            "            error=error,\n"
            "        )\n"
        ),
        (
            "    async def check(self, seat_id: str, paid: bool, now: str) -> None:\n"
            "        await self.write(seat_id, SeatStatus.HELD if not paid else SeatStatus.SOLD, None if not paid else now)\n"
        ),
    ],
    ids=["keyword-status-and-payload", "positional-status-and-payload"],
)
def test_reports_call_switching_state_and_payload(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == [10]


@pytest.mark.parametrize(
    ("call", "callee", "state", "payload"),
    [
        ("Seat(status={state}, sold_at={payload})", "Seat", "status", "sold_at"),
        ("store.write({state}, {payload})", "write", "argument 1", "argument 2"),
    ],
    ids=["snapshot", "writer"],
)
def test_switched_call_message_claims_no_transition(call: str, callee: str, state: str, payload: str) -> None:
    switched = call.format(state="SeatStatus.SOLD if paid else SeatStatus.HELD", payload="now if paid else None")
    source = f"{_ENUM}\ndef build(paid: bool, now: str) -> object:\n    return {switched}\n"

    (finding,) = PreferNamedStateTransition().check(Path("app/seats.py"), source)

    assert finding.message == (
        f"`{callee}` gets `{state}` and `{payload}` from copies of one condition, so an edit to one copy can give a "
        "`SeatStatus` the wrong payload. Branch on the condition once and make one call per outcome. Where you own "
        f"`{callee}`, give each outcome its own method or type that takes only its own payload."
    )


@pytest.mark.parametrize(
    "body",
    [
        (
            "    async def check(self, seat_id: str, error: str | None, now: str) -> None:\n"
            "        if error is None:\n"
            "            await self.record_sold(seat_id, at=now)\n"
            "        else:\n"
            "            await self.record_released(seat_id, error=error)\n"
        ),
        (
            "    async def check(self, seat_id: str, error: str | None, now: str) -> None:\n"
            "        await self.record_check(seat_id, Sold(at=now) if error is None else Released(error=error))\n"
        ),
        (
            "    async def check(self, seat_id: str, window: bool, row: str) -> None:\n"
            "        await self.place(seat_id, kind=SeatKind.WINDOW if window else SeatKind.AISLE, row=row if window else None)\n"
        ),
        (
            "    async def check(self, seat_id: str, paid: bool, late: bool, now: str) -> None:\n"
            "        await self.write(seat_id, status=SeatStatus.SOLD if paid else SeatStatus.HELD, at=now if late else None)\n"
        ),
        (
            "    async def check(self, seat_id: str, paid: bool, now: str) -> None:\n"
            "        await self.write(seat_id, status=SeatStatus.SOLD if paid else SeatStatus.HELD, note='a' if paid else 'b')\n"
        ),
        (
            "    async def check(self, seat_id: str, mine: bool) -> None:\n"
            "        await self.write(who=seat_id if mine else None, other=None if mine else seat_id)\n"
        ),
    ],
    ids=[
        "branch-per-transition",
        "variant-value",
        "attribute-enum",
        "different-conditions",
        "no-nullable-payload",
        "no-state-switch",
    ],
)
def test_ignores_calls_without_a_switched_transition(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_ignores_switched_calls_in_tests(tmp_path: Path) -> None:
    body = (
        "    async def check(self, seat_id: str, error: str | None, now: str) -> None:\n"
        "        await self.record_check(\n"
        "            seat_id, status=SeatStatus.SOLD if error is None else SeatStatus.RELEASED, at=now if error is None else None\n"
        "        )\n"
    )
    assert _lines(tmp_path, body, name="tests/test_seat_check.py") == []


@pytest.mark.parametrize(
    "body",
    [
        (
            "    async def end_seat(self, seat_id: str, status: SeatStatus, *, note: str | None = None) -> bool:\n"
            "        async with self.pool.connection() as conn, conn.cursor() as cur:\n"
            "            await cur.execute(\n"
            "                'UPDATE seat SET status = %s, note = %s WHERE id = %s AND status = %s',\n"
            "                (status, note, seat_id, 'held'),\n"
            "            )\n"
            "            ended = cur.rowcount > 0\n"
            "        if ended and status is SeatStatus.RELEASED:\n"
            "            await self.announce(seat_id, note)\n"
            "        return ended\n"
        ),
        (
            "    async def end_seat(self, seat_id: str, status: SeatStatus, note: str | None) -> None:\n"
            "        async with self.pool.connection() as conn:\n"
            "            await conn.execute('UPDATE seat SET status = %s, note = %s WHERE id = %s', (status, note, seat_id))\n"
            "        if status == SeatStatus.SOLD:\n"
            "            await self.announce(seat_id, note)\n"
        ),
        (
            "    async def end_seat(self, seat_id: str, status: SeatStatus, note: str | None) -> None:\n"
            "        async with self.pool.connection() as conn:\n"
            "            await conn.execute('UPDATE seat SET status = %s, note = %s WHERE id = %s', (status, note, seat_id))\n"
            "        match status:\n"
            "            case SeatStatus.SOLD:\n"
            "                await self.announce(seat_id, note)\n"
            "            case _:\n"
            "                pass\n"
        ),
    ],
    ids=["is-member", "equals-member", "match-member"],
)
def test_reports_writer_that_special_cases_one_target(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == [9]


@pytest.mark.parametrize(
    "predicate",
    [
        "SeatStatus.SOLD is status",
        "SeatStatus.SOLD == status",
        "status is not SeatStatus.SOLD",
        "SeatStatus.SOLD != status",
    ],
)
def test_reports_equivalent_state_comparisons(tmp_path: Path, predicate: str) -> None:
    writer = (
        "    async def end_seat(self, seat_id: str, status: SeatStatus, note: str | None) -> None:\n"
        "        async with self.pool.connection() as conn:\n"
        "            await conn.execute('UPDATE seat SET status = %s, note = %s WHERE id = %s', (status, note, seat_id))\n"
    )
    branch = f"        if {predicate}:\n            await self.announce(seat_id, note)\n"

    assert _lines(tmp_path, writer + branch) == [9]


@pytest.mark.parametrize(
    "body",
    [
        (
            "    async def release(self, seat_id: str, *, note: str) -> bool:\n"
            "        async with self.pool.connection() as conn, conn.cursor() as cur:\n"
            "            await cur.execute(\n"
            "                \"UPDATE seat SET status = 'released', note = %s WHERE id = %s AND status = 'held'\",\n"
            "                (note, seat_id),\n"
            "            )\n"
            "            return cur.rowcount > 0\n"
        ),
        (
            "    async def end_seat(self, seat_id: str, status: SeatStatus, note: str | None) -> None:\n"
            "        async with self.pool.connection() as conn:\n"
            "            await conn.execute('UPDATE seat SET status = %s, note = %s WHERE id = %s', (status, note, seat_id))\n"
        ),
        (
            "    async def end_seat(self, seat_id: str, status: SeatStatus, note: str) -> None:\n"
            "        async with self.pool.connection() as conn:\n"
            "            await conn.execute('UPDATE seat SET status = %s, note = %s WHERE id = %s', (status, note, seat_id))\n"
            "        if status is SeatStatus.SOLD:\n"
            "            await self.announce(seat_id, note)\n"
        ),
        (
            "    async def place(self, seat_id: str, kind: SeatKind, note: str | None) -> None:\n"
            "        async with self.pool.connection() as conn:\n"
            "            await conn.execute('UPDATE seat SET kind = %s, note = %s WHERE id = %s', (kind, note, seat_id))\n"
            "        if kind is SeatKind.WINDOW:\n"
            "            await self.announce(seat_id, note)\n"
        ),
        (
            "    def seat_changed(self, seat_id: str, status: SeatStatus, note: str | None) -> dict:\n"
            "        if status is SeatStatus.SOLD:\n"
            "            return {'seat_id': seat_id, 'note': note}\n"
            "        return {'seat_id': seat_id}\n"
        ),
        (
            "    async def end_seat(self, seat_id: str, status: SeatStatus, note: str | None) -> None:\n"
            "        async with self.pool.connection() as conn:\n"
            "            await conn.execute(\n"
            "                'INSERT INTO seat_log (seat_id, status, note) VALUES (%s, %s, %s)', (seat_id, status, note)\n"
            "            )\n"
            "        if status is SeatStatus.SOLD:\n"
            "            await self.announce(seat_id, note)\n"
        ),
    ],
    ids=["named-transition", "no-special-case", "required-payload", "not-a-state-enum", "observer", "insert"],
)
def test_ignores_writers_without_a_callee_chosen_transition(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []
