from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_OWNER = re.compile(r"(?P<entity>\w+?)(?:Store|Repository)")
_WORD_BREAK = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_IDENTIFIER = re.compile(r"[A-Za-z]\w*")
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
        default_level=Severity.ERROR,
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
                "reported. `set_`, `is_` and `has_` methods are skipped because their noun usually names a state, and so are "
                "methods that start with a preposition (`for_call`), where dropping the entity would leave no name."
            ),
            (
                "A method named after the type it returns (`open_run` returning `OpenRun`) is not reported: its first "
                "word describes the result and is not a verb, so dropping the entity would leave `open`."
            ),
            (
                "Renaming changes callers across the project, so `--fix` never does it. "
                "`sarj-python-lint rename-store-methods ROOT` plans the renames that the complete Python tree proves "
                "unambiguous and lists the rest with a reason; add `--write` to apply them, and `--method OLD=NEW` to pick a "
                "name that other classes already use."
            ),
            (
                "A bare `get`, `create`, `insert`, `upsert`, `update` or `delete` is also checked by SARJ556, which asks "
                "for the matching `_many` method. Where the store has no bulk form, a qualifier such as `get_by_id` "
                "satisfies both rules."
            ),
        ),
        examples={
            "store-method-repeats-entity": RuleExample(
                title="Store methods repeat the store's entity",
                outcome=ExampleOutcome.MATCH,
                files={"app/invoice_line_store.py": _BAD},
                focus_path="app/invoice_line_store.py",
                expected_count=2,
                public=True,
            ),
            "store-method-names-verb-and-qualifier": RuleExample(
                title="Store methods name the verb and qualifier only",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/invoice_line_store.py": _GOOD},
                focus_path="app/invoice_line_store.py",
                expected_count=0,
                public=True,
            ),
        },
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
                severity=Severity.ERROR,
            )
            for owner in walk_ast(context.tree)
            if isinstance(owner, ast.ClassDef) and _OWNER.fullmatch(owner.name)
            for member in owner.body
            if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)
            and (renamed := renamed_method(owner.name, member.name)) is not None
            and not _names_its_result(member, renamed)
        ]


def renamed_method(owner: str, method: str) -> str | None:
    match = _OWNER.fullmatch(owner)
    return None if match is None else _renamed(method, _entity_spellings(match["entity"]))


def _names_its_result(method: ast.FunctionDef | ast.AsyncFunctionDef, renamed: str) -> bool:
    if method.returns is None:
        return False
    named = method.name.removesuffix(renamed.removeprefix(method.name.split("_")[0]))
    results = (_words(match.group()) for match in _IDENTIFIER.finditer(ast.unparse(method.returns)))
    return any(named == "_".join([*words[:-1], last]) for words in results for last in _plural_forms(words[-1]))


def _words(name: str) -> list[str]:
    return [word.lower() for word in _WORD_BREAK.split(name.strip("_")) if word]


def _entity_spellings(entity: str) -> frozenset[str]:
    words = _words(entity)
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
    if not verb or not rest or verb in _STATE_VERBS | _QUALIFIERS:
        return None
    for end in range(len(rest), 0, -1):
        qualifier = rest[end:]
        if "_".join(rest[:end]) in spellings and (not qualifier or qualifier[0] in _QUALIFIERS):
            return "_".join([verb, *qualifier])
    return None
