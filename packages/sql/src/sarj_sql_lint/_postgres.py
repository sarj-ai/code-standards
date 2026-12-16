from __future__ import annotations

from typing import ClassVar, override

from sqlglot import exp, parse
from sqlglot.dialects.postgres import Postgres
from sqlglot.tokenizer_core import TokenType


def parse_postgres(source: str) -> list[exp.Expr | None]:
    return parse(source, read=PostgresForLint)


class PostgresForLint(Postgres):
    class Parser(Postgres.Parser):
        LAMBDAS: ClassVar = {  # pyright: ignore[reportUnknownVariableType] -- Preserve SQLGlot's untyped callbacks except ->, which extracts JSON in PostgreSQL.
            token: parser
            for token, parser in Postgres.Parser.LAMBDAS.items()  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType] -- Keep SQLGlot's other callbacks, including named arguments.
            if token is not TokenType.ARROW
        }

        @override
        def _warn_unsupported(self) -> None:
            """Unsupported input must not copy SQL source into dependency logs."""
