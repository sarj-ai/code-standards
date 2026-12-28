import ast
from pathlib import Path

import pytest

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rules._namespace_access import dynamic_namespace_access
from sarj_python_lint.rules.no_empty_nominal_id import NoEmptyNominalId


_PREFIX = (
    'import os\nfrom typing import NewType\nAccountId = NewType("AccountId", str)\nToken = NewType("Token", str)\n'
)


def test_empty_and_fallback_sentinels(subtests: pytest.Subtests) -> None:
    for case, expr, expected in [
        ("empty-literal", 'AccountId("")', 1),
        ("whitespace-only-literal", 'Token("   ")', 1),
        ("or-whitespace-fallback", 'AccountId(raw or "  ")', 1),
        ("ternary-else-empty", 'AccountId(raw if raw is not None else "")', 1),
        ("ternary-body-empty", 'AccountId("" if raw is None else raw)', 1),
        ("mapping-get-empty-default", 'AccountId(row.get("id", ""))', 1),
        ("getattr-empty-default", 'AccountId(getattr(obj, "id", ""))', 1),
        ("empty-str-call", "AccountId(str())", 1),
        ("empty-fstring", 'AccountId(f"")', 1),
        ("mapping-pop-empty-default", 'AccountId(row.pop("id", ""))', 1),
        ("stripped-empty-fallback", 'AccountId((raw or "").strip())', 1),
        ("fstring-display-text", 'AccountId(f"Account {raw}")', 1),
        ("concat-display-text", 'AccountId("Account " + str(raw))', 1),
        ("fstring-no-whitespace", 'AccountId(f"acct_{raw}")', 0),
        ("mapping-get-nonempty-default", 'AccountId(row.get("id", "acct_1"))', 0),
        ("ternary-nonempty", 'AccountId(raw if raw is not None else "acct_1")', 0),
        ("non-id-display-text-allowed", 'Token("bearer token")', 0),
        ("os-getenv-empty-default", 'AccountId(os.getenv("ACCOUNT_ID", ""))', 1),
        ("os-getenv-kw-empty-default", 'AccountId(os.getenv("ACCOUNT_ID", default=""))', 1),
        ("mapping-get-kw-empty-default", 'AccountId(row.get("id", default=""))', 1),
        ("concat-empty-literals", 'AccountId("" + "   ")', 1),
        ("stripped-with-chars-empty-fallback", 'AccountId((raw or "").strip("/"))', 1),
        ("or-display-text-fallback", 'AccountId(raw or "Savings Account")', 1),
        ("ternary-display-text-fallback", 'AccountId(raw if raw else "Savings Account")', 1),
    ]:
        with subtests.test(case):
            source = (
                _PREFIX + f"def load(raw: str | None, row: dict[str, str], obj: object) -> object:\n    return {expr}\n"
            )
            findings = NoEmptyNominalId().check(Path("app/accounts.py"), source)
            assert len(findings) == expected


def test_qualified_builtins_str_empty_sentinel() -> None:
    source = (
        "import builtins\n"
        "from typing import NewType\n"
        'AccountId = NewType("AccountId", builtins.str)\n'
        "def load() -> AccountId:\n"
        "    return AccountId(builtins.str())\n"
    )
    findings = NoEmptyNominalId().check(Path("app/accounts.py"), source)
    assert len(findings) == 1


def test_reading_loaded_module_names_keeps_the_constructor_known(subtests: pytest.Subtests) -> None:
    for case, statement, expected in [
        ("copied-names", "LOADED = [name for name in list(sys.modules) if name]", 1),
        ("comprehension", "LOADED = [name for name in sys.modules]", 1),
        ("membership", 'LOADED = "app" in sys.modules', 1),
        ("absence", 'LOADED = "app" not in sys.modules', 1),
        ("loop", "for name in sys.modules:\n    print(name)", 1),
        ("module-write", 'sys.modules["app"].AccountId = str', 0),
        ("module-objects", "LOADED = list(sys.modules.values())", 0),
        ("alias", "LOADED = sys.modules", 0),
        ("contained-table", "LOADED = sys.modules in loaded", 0),
        ("shadowed-builtin", "def list(value): ...\nLOADED = list(sys.modules)", 0),
        ("relative-import", "from .tools import same as list\nLOADED = list(sys.modules)", 0),
        ("local-import", "def load():\n    from tools import list\n    return list(sys.modules)", 0),
        (
            "conditional-import",
            "try:\n    from fast import list\nexcept ImportError:\n    from slow import list\nLOADED = list(sys.modules)",
            0,
        ),
    ]:
        with subtests.test(case):
            source = f'import sys\n{_PREFIX}{statement}\nMISSING = AccountId("")\n'

            assert len(NoEmptyNominalId().check(Path("app/accounts.py"), source)) == expected


def test_replaceable_builtins_keep_the_namespace_dynamic(subtests: pytest.Subtests) -> None:
    for case, setup in [
        ("wildcard-import", "from tools import *"),
        ("replaced-builtin", "import builtins\nbuiltins.list = same"),
    ]:
        with subtests.test(case):
            source = f"import sys\n{setup}\nLOADED = list(sys.modules)\n"

            assert PythonFileContext(Path("app/accounts.py"), source).dynamic_namespace


def test_part_of_a_file_cannot_prove_a_builtin(subtests: pytest.Subtests) -> None:
    for case, statement, expected in [
        ("copied-names", "list(sys.modules)", True),
        ("loop", "[n for n in sys.modules]", False),
    ]:
        with subtests.test(case):
            context = PythonFileContext(Path("app/accounts.py"), f"import sys\nLOADED = {statement}\n")

            assert dynamic_namespace_access(context.nodes(ast.AST), context.imports, context.parents) is expected


def test_union_with_an_empty_literal_is_an_empty_id(subtests: pytest.Subtests) -> None:
    for case, annotation, expected in [
        ("empty-literal", 'AccountId | Literal[""]', 1),
        ("literal-first", 'Literal[""] | AccountId', 1),
        ("optional-too", 'AccountId | Literal[""] | None', 1),
        ("one-empty-choice", 'AccountId | Literal["all", ""]', 1),
        ("optional-id", "AccountId | None", 0),
        ("named-choice", 'AccountId | Literal["all"]', 0),
        ("plain-string-choices", 'Literal["asc", ""] | None', 0),
    ]:
        with subtests.test(case):
            source = f"from typing import Literal\n{_PREFIX}class Entry:\n    account_id: {annotation}\n"
            assert len(NoEmptyNominalId().check(Path("app/accounts.py"), source)) == expected
            assert NoEmptyNominalId().check(Path("tests/test_accounts.py"), source) == []
