from __future__ import annotations

from functools import cache
from typing import TYPE_CHECKING, override


if TYPE_CHECKING:
    from sqlglot import exp
    from sqlglot.dialects.postgres import Postgres


@cache
def _postgres_dialect() -> type[Postgres]:
    from sqlglot.dialects.postgres import Postgres  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    class _PostgresForLint(Postgres):
        class Parser(Postgres.Parser):
            @override
            def _warn_unsupported(self) -> None:
                """Unsupported input must not copy private SQL into dependency logs."""

    return _PostgresForLint


def parse_postgres(source: str) -> list[exp.Expr | None]:
    from sqlglot import parse  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    return parse(source, read=_postgres_dialect())
