from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_OWNER = re.compile(r"(?P<entity>\w+?)(?:Store|Repository)")
_WORD_BREAK = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_QUALIFIERS = frozenset(
    {"after", "at", "before", "between", "by", "for", "from", "in", "of", "on", "since", "to", "with", "without"}
)
_STATE_VERBS = frozenset({"has", "is", "set"})

_BAD = """import abc
class InvoiceLineStore(abc.ABC):
    @abc.abstractmethod
    async def update_line(self, line_id: str, amount: int) -> None: ...
    @abc.abstractmethod
    async def list_lines_for_invoice(self, invoice_id: str) -> list[str]: ...
"""
_GOOD = """import abc
class InvoiceLineStore(abc.ABC):
    @abc.abstractmethod
    async def update(self, line_id: str, amount: int) -> None: ...
    @abc.abstractmethod
    async def list_for_invoice(self, invoice_id: str) -> list[str]: ...
    @abc.abstractmethod
    async def list_refunds_for_line(self, line_id: str) -> list[str]: ...
"""


@final
class StoreMethodRepeatsEntity(Rule):
    id = "store-method-repeats-entity"
    code = "SARJ730"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Store and repository method names must not repeat the entity the class is named after.",
        rationale=(
            "The class name already says which entity a store owns, so `UserStore.update_user` says it twice "
            "and invites inconsistent names across stores (`update_user`, `update`, `update_record`)."
        ),
        remediation=(
            "Drop the entity from the method name and keep the verb and any qualifier: `update_line` becomes "
            "`update`, `list_lines_for_invoice` becomes `list_for_invoice`. Name the collection form with `_many` "
            "when the singleton and collection forms would otherwise collide. Rename every caller and "
            "implementation together."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks public methods declared on production classes named `<Entity>Store` or `<Entity>Repository`, "
                "abstract and concrete. The entity is the class name without that suffix; any trailing run of its words, "
                "singular or plural, counts, so a backend prefix such as `Psql` is ignored."
            ),
            (
                "A finding needs the words right after the leading verb to be that entity, optionally followed by a "
                "qualifier starting with a preposition (`for`, `by`, `with`, ...). A different noun "
                "(`list_refunds_for_line`) or an adjective before the entity (`count_unpaid_invoices`) is not "
                "reported. `set_`, `is_` and `has_` methods are skipped because their noun usually names a state."
            ),
            "Renaming changes callers across the project; there is no automatic fix.",
        ),
        examples=(
            RuleExample(
                example_id="store-method-repeats-entity",
                title="Store methods repeat the store's entity",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("app/invoice_line_store.py", _BAD),),
                focus_path=PurePosixPath("app/invoice_line_store.py"),
                expected_count=2,
                public=True,
            ),
            RuleExample(
                example_id="store-method-names-verb-and-qualifier",
                title="Store methods name the verb and qualifier only",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("app/invoice_line_store.py", _GOOD),),
                focus_path=PurePosixPath("app/invoice_line_store.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        return [
            Diagnostic(
                context.path,
                member.lineno,
                member.col_offset + 1,
                self.code,
                f"`{owner.name}.{member.name}` repeats the store's entity; name it `{renamed}`.",
                severity=Severity.WARNING,
            )
            for owner in ast.walk(context.tree)
            if isinstance(owner, ast.ClassDef) and (match := _OWNER.fullmatch(owner.name))
            for member in owner.body
            if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)
            and (renamed := _renamed(member.name, _entity_spellings(match["entity"]))) is not None
        ]


def _entity_spellings(entity: str) -> frozenset[str]:
    words = [word.lower() for word in _WORD_BREAK.split(entity.strip("_")) if word]
    return frozenset(
        "_".join([*words[start:-1], last]) for start in range(len(words)) for last in _plural_forms(words[-1])
    )


def _plural_forms(word: str) -> Iterator[str]:
    yield word
    yield f"{word}s"
    if word.endswith(("s", "x", "ch", "sh")):
        yield f"{word}es"
    if word.endswith("y"):
        yield f"{word[:-1]}ies"


def _renamed(name: str, spellings: frozenset[str]) -> str | None:
    verb, *rest = name.split("_")
    if not verb or not rest or verb in _STATE_VERBS:
        return None
    for end in range(len(rest), 0, -1):
        qualifier = rest[end:]
        if "_".join(rest[:end]) in spellings and (not qualifier or qualifier[0] in _QUALIFIERS):
            return "_".join([verb, *qualifier])
    return None
