from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_type_checking_only_model_annotation import NoTypeCheckingOnlyModelAnnotation


_PATH = Path("app/models.py")
_RULE_ID = NoTypeCheckingOnlyModelAnnotation.id
_HEAD = "from typing import TYPE_CHECKING\nfrom fastapi import APIRouter\nfrom pydantic import BaseModel\n"
_LAZY = "if TYPE_CHECKING:\n    from decimal import Decimal\n    import uuid\n"


def _check(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in NoTypeCheckingOnlyModelAnnotation().check(path, source)]


def _fix(source: str, path: Path = _PATH) -> str:
    return fix_source(path, source, rule_ids=[_RULE_ID])


@pytest.mark.parametrize(
    ("body", "line", "expect_fix"),
    [
        pytest.param("class A(BaseModel):\n    total: Decimal\n", 8, True, id="plain-field"),
        pytest.param("class A(BaseModel):\n    total: Decimal | None = None\n", 8, True, id="optional-field"),
        pytest.param("class A(BaseModel):\n    total: list[Decimal]\n", 8, True, id="container-field"),
        pytest.param("class A(BaseModel):\n    key: uuid.UUID\n", 8, False, id="module-attribute"),
        pytest.param("class A(BaseModel):\n    total: Annotated[Decimal, 1]\n", 8, True, id="annotated"),
        pytest.param("class A(BaseModel):\n    total: dict[str, list[Decimal]]\n", 8, True, id="nested-container"),
        pytest.param("class A(BaseModel):\n    total: Decimal = Field(default=None)\n", 8, True, id="field-default"),
        pytest.param("class A(BaseModel):\n    pass\nclass B(A):\n    total: Decimal\n", 10, True, id="same-file-base"),
        pytest.param(
            "from pydantic.dataclasses import dataclass\n@dataclass\nclass A:\n    total: Decimal\n",
            10,
            True,
            id="pydantic-dataclass",
        ),
        pytest.param(
            "router = APIRouter()\n@router.get('/x')\ndef route(total: Decimal) -> None: ...\n",
            9,
            True,
            id="route-parameter",
        ),
        pytest.param(
            "router = APIRouter()\n@router.get('/x')\nasync def route() -> list[Decimal]: ...\n",
            9,
            True,
            id="route-return",
        ),
    ],
)
def test_reports_lazy_annotations(body: str, line: int, expect_fix: bool) -> None:
    source = _HEAD + _LAZY + body
    assert _check(source) == [line]
    issue = NoTypeCheckingOnlyModelAnnotation().check(_PATH, source)[0]
    assert issue.severity is Severity.ERROR
    assert bool(issue.fixes) is expect_fix


def test_quoted_names_count_only_with_deferred_annotations() -> None:
    body = "class A(BaseModel):\n    total: 'list[Decimal]'\n    other: Optional['Decimal'] = None\n"
    assert _check(_HEAD + _LAZY + body) == []
    deferred = "from __future__ import annotations\n" + _HEAD + _LAZY + body
    assert _check(deferred) == [9, 10]
    assert _check(
        "from __future__ import annotations\n" + _HEAD + _LAZY + "class A(BaseModel):\n    total: Decimal\n"
    ) == [9]


def test_reports_aliased_import_and_attribute_guard() -> None:
    source = (
        "import typing\nfrom pydantic import BaseModel\n"
        "if typing.TYPE_CHECKING:\n    from decimal import Decimal as Money\n"
        "class A(BaseModel):\n    total: Money\n"
    )
    assert _check(source) == [6]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _HEAD + "from decimal import Decimal\nclass A(BaseModel):\n    total: Decimal\n", id="runtime-import"
        ),
        pytest.param(
            _HEAD + _LAZY + "from decimal import Decimal\nclass A(BaseModel):\n    t: Decimal\n", id="also-runtime"
        ),
        pytest.param(
            _HEAD + "if TYPE_CHECKING:\n    from decimal import Decimal\nelse:\n    from decimal import Decimal\n"
            "class A(BaseModel):\n    total: Decimal\n",
            id="else-branch-runtime",
        ),
        pytest.param(
            _HEAD + _LAZY + "class A(BaseModel):\n    total: int\n    _private: Decimal\n", id="private-attribute"
        ),
        pytest.param(
            _HEAD + _LAZY + "from dataclasses import dataclass\n@dataclass\nclass A:\n    total: Decimal\n",
            id="stdlib-dataclass",
        ),
        pytest.param(_HEAD + _LAZY + "class A:\n    total: Decimal\n", id="plain-class"),
        pytest.param(
            _HEAD + _LAZY + "class A(BaseModel):\n    total: 'Decimal'\nA.model_rebuild(_types_namespace={})\n",
            id="model-rebuild",
        ),
        pytest.param(_HEAD + _LAZY + "class A(BaseModel):\n    total: 'Decimal'\n", id="explicit-forward-reference"),
        pytest.param(
            _HEAD + _LAZY + "class A(BaseModel):\n    total: 'Decimal'\nA.update_forward_refs()\n",
            id="update-forward-refs",
        ),
        pytest.param(_HEAD + _LAZY + "def helper(total: Decimal) -> Decimal: ...\n", id="plain-function"),
        pytest.param(
            _HEAD + _LAZY + "router = APIRouter()\ndef helper(total: Decimal) -> None: ...\n", id="undecorated-function"
        ),
        pytest.param(
            _HEAD
            + _LAZY
            + "class A(BaseModel):\n    total: Decimal  # sarj-noqa: SARJ680 -- runtime import is provided later\n",
            id="suppressed",
        ),
    ],
)
def test_near_misses(source: str) -> None:
    assert not _check(source)


@pytest.mark.parametrize("path", [Path("tests/test_models.py")])
def test_tests_are_excluded(path: Path) -> None:
    assert not _check(_HEAD + _LAZY + "class A(BaseModel):\n    total: Decimal\n", path)


def test_documented_examples() -> None:
    verify_native_rule(NoTypeCheckingOnlyModelAnnotation, analyze)


def test_route_return_is_skipped_when_response_model_is_passed() -> None:
    template = (
        _HEAD + _LAZY + "router = APIRouter()\n@router.get('/x'{extra})\nasync def route() -> Decimal:\n    return 1\n"
    )
    assert _check(template.format(extra="")) != []
    assert _check(template.format(extra=", response_model=None")) == []
    assert _check(template.format(extra=", response_model=int")) == []


def test_route_parameters_are_still_checked_with_response_model() -> None:
    source = (
        _HEAD
        + _LAZY
        + "router = APIRouter()\n@router.get('/x', response_model=int)\nasync def route(a: Decimal) -> int:\n    return 1\n"
    )
    assert _check(source) != []


def test_model_rebuild_in_a_comment_does_not_abstain() -> None:
    source = _HEAD + _LAZY + "# call model_rebuild later\nclass A(BaseModel):\n    t: Decimal\n"
    assert _check(source) != []


def test_model_rebuild_call_abstains() -> None:
    source = _HEAD + _LAZY + "class A(BaseModel):\n    t: Decimal\nA.model_rebuild()\n"
    assert _check(source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "from typing import TYPE_CHECKING\n"
            "from pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n"
            "    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n",
            "from pydantic import BaseModel\n"
            "from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n",
            id="sole-import-deletes-block-and-tc-import",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\n"
            "from pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n"
            "    from decimal import Decimal\n"
            "    import uuid\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n",
            "from typing import TYPE_CHECKING\n"
            "from pydantic import BaseModel\n"
            "from decimal import Decimal\n"
            "if TYPE_CHECKING:\n"
            "    import uuid\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n",
            id="partial-move-preserves-remaining-block",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING, Any\n"
            "from pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n"
            "    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n"
            "    meta: Any\n",
            "from typing import Any\n"
            "from pydantic import BaseModel\n"
            "from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n"
            "    meta: Any\n",
            id="trims-tc-from-multi-name-typing-import",
        ),
        pytest.param(
            "from typing import Any, TYPE_CHECKING, Final\n"
            "from pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n"
            "    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n"
            "    meta: Any\n"
            "    tag: Final[str] = 'a'\n",
            "from typing import Any, Final\n"
            "from pydantic import BaseModel\n"
            "from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n"
            "    meta: Any\n"
            "    tag: Final[str] = 'a'\n",
            id="trims-middle-tc-from-typing-import",
        ),
        pytest.param(
            "import typing\n"
            "from pydantic import BaseModel\n"
            "if typing.TYPE_CHECKING:\n"
            "    from decimal import Decimal as Money\n"
            "class Invoice(BaseModel):\n"
            "    total: Money\n",
            "from pydantic import BaseModel\n"
            "from decimal import Decimal as Money\n"
            "class Invoice(BaseModel):\n"
            "    total: Money\n",
            id="aliased-import-and-unused-import-typing",
        ),
        pytest.param(
            "import typing\n"
            "from pydantic import BaseModel\n"
            "if typing.TYPE_CHECKING:\n"
            "    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n"
            "    meta: typing.Any\n",
            "import typing\n"
            "from pydantic import BaseModel\n"
            "from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n"
            "    meta: typing.Any\n",
            id="keeps-import-typing-when-still-used",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\n"
            "from pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n"
            "    from decimal import Decimal\n"
            "if TYPE_CHECKING:\n"
            "    import uuid\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n",
            "from typing import TYPE_CHECKING\n"
            "from pydantic import BaseModel\n"
            "from decimal import Decimal\n"
            "if TYPE_CHECKING:\n"
            "    import uuid\n"
            "class Invoice(BaseModel):\n"
            "    total: Decimal\n",
            id="keeps-tc-import-when-second-block-remains",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\n"
            "from pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n"
            "    from datetime import date\n"
            "    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    issued: date\n"
            "    total: Decimal\n",
            "from pydantic import BaseModel\n"
            "from datetime import date\n"
            "from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    issued: date\n"
            "    total: Decimal\n",
            id="moves-multiple-imports-across-fields",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\n"
            "from pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n"
            "    from datetime import date\n"
            "if TYPE_CHECKING:\n"
            "    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    issued: date\n"
            "    total: Decimal\n",
            "from pydantic import BaseModel\n"
            "from datetime import date\n"
            "from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    issued: date\n"
            "    total: Decimal\n",
            id="empties-two-blocks-without-orphaning-tc-import",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\n"
            "from pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n"
            "    from datetime import date\n"
            "    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    entries: dict[date, Decimal]\n",
            "from pydantic import BaseModel\n"
            "from datetime import date\n"
            "from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    entries: dict[date, Decimal]\n",
            id="moves-two-imports-referenced-by-one-field",
        ),
        pytest.param(
            "from __future__ import annotations\n"
            "from typing import TYPE_CHECKING\n"
            "from pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n"
            "    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    total: 'list[Decimal]'\n",
            "from __future__ import annotations\n"
            "from pydantic import BaseModel\n"
            "from decimal import Decimal\n"
            "class Invoice(BaseModel):\n"
            "    total: 'list[Decimal]'\n",
            id="deferred-quoted-annotation",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\r\n"
            "from pydantic import BaseModel\r\n"
            "if TYPE_CHECKING:\r\n"
            "    from decimal import Decimal\r\n"
            "class Invoice(BaseModel):\r\n"
            "    total: Decimal\r\n",
            "from pydantic import BaseModel\r\n"
            "from decimal import Decimal\r\n"
            "class Invoice(BaseModel):\r\n"
            "    total: Decimal\r\n",
            id="preserves-crlf-line-endings",
        ),
    ],
)
def test_autofix_rewrites_safe_cases(source: str, expected: str) -> None:
    fixed = _fix(source)
    assert fixed == expected
    assert _check(fixed) == []
    assert _fix(fixed) == fixed


@pytest.mark.parametrize(
    ("module", "symbol"),
    [
        pytest.param("collections.abc", "Sequence", id="collections-abc"),
        pytest.param("datetime", "datetime", id="datetime"),
        pytest.param("decimal", "Decimal", id="decimal"),
        pytest.param("enum", "Enum", id="enum"),
        pytest.param("fractions", "Fraction", id="fractions"),
        pytest.param("ipaddress", "IPv4Address", id="ipaddress"),
        pytest.param("pathlib", "Path", id="pathlib"),
        pytest.param("re", "Pattern", id="re"),
        pytest.param("typing", "Annotated", id="typing"),
        pytest.param("uuid", "UUID", id="uuid"),
        pytest.param("zoneinfo", "ZoneInfo", id="zoneinfo"),
    ],
)
def test_autofix_allows_each_pure_stdlib_module(module: str, symbol: str) -> None:
    source = (
        "from typing import TYPE_CHECKING\n"
        "from pydantic import BaseModel\n"
        "if TYPE_CHECKING:\n"
        f"    from {module} import {symbol}\n"
        "class Item(BaseModel):\n"
        f"    value: {symbol}\n"
    )
    expected = (
        f"from pydantic import BaseModel\nfrom {module} import {symbol}\nclass Item(BaseModel):\n    value: {symbol}\n"
    )
    fixed = _fix(source)
    assert fixed == expected
    assert _check(fixed) == []


def test_autofix_deduplicates_fix_across_fields_and_routes() -> None:
    source = (
        "from typing import TYPE_CHECKING\n"
        "from fastapi import APIRouter\n"
        "from pydantic import BaseModel\n"
        "if TYPE_CHECKING:\n"
        "    from decimal import Decimal\n"
        "class Invoice(BaseModel):\n"
        "    subtotal: Decimal\n"
        "    total: Decimal\n"
        "router = APIRouter()\n"
        "@router.get('/x')\n"
        "def route(amount: Decimal) -> Decimal: ...\n"
    )
    issues = NoTypeCheckingOnlyModelAnnotation().check(_PATH, source)
    assert len(issues) == 4
    assert len(issues[0].fixes) == 1
    assert issues[0].fixes[0].safety is AutofixPolicy.SAFE
    assert all(not issue.fixes for issue in issues[1:])
    fixed = _fix(source)
    assert _check(fixed) == []
    assert _fix(fixed) == fixed


def test_autofix_moves_only_safe_stdlib_when_mixed_with_first_party() -> None:
    source = (
        "from typing import TYPE_CHECKING\n"
        "from pydantic import BaseModel\n"
        "if TYPE_CHECKING:\n"
        "    from app.billing import Customer\n"
        "    from decimal import Decimal\n"
        "class Invoice(BaseModel):\n"
        "    entry: dict[Customer, Decimal]\n"
    )
    expected = (
        "from typing import TYPE_CHECKING\n"
        "from pydantic import BaseModel\n"
        "from decimal import Decimal\n"
        "if TYPE_CHECKING:\n"
        "    from app.billing import Customer\n"
        "class Invoice(BaseModel):\n"
        "    entry: dict[Customer, Decimal]\n"
    )
    fixed = _fix(source)
    assert fixed == expected
    assert _check(fixed) == [7]
    assert _fix(fixed) == fixed


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from app.schemas import Customer\n"
            "class Invoice(BaseModel):\n    customer: Customer\n",
            id="first-party-import",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from httpx import AsyncClient\n"
            "class Invoice(BaseModel):\n    client: AsyncClient\n",
            id="third-party-import",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from http import HTTPStatus\n"
            "class Invoice(BaseModel):\n    status: HTTPStatus\n",
            id="non-allowlisted-stdlib",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if True:\n    if TYPE_CHECKING:\n        from decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="nested-type-checking-block",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal\nelse:\n    pass\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="type-checking-with-else",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:  # type-only\n    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="comment-on-block-header",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    # money type\n    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="comment-inside-block",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal  # noqa\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="inline-comment-on-moved-import",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal\n    # trailing note\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="indented-trailing-comment-in-block",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import (\n        Decimal,\n    )\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="multiline-import-from",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal, InvalidOperation\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="multi-alias-import-from",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    import uuid\n"
            "class Invoice(BaseModel):\n    key: uuid.UUID\n",
            id="plain-import",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from .decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="relative-import",
        ),
        pytest.param(
            "from typing import (\n    TYPE_CHECKING,\n    Any,\n)\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n    meta: Any\n",
            id="multiline-typing-import-cleanup",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING  # keep\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="comment-on-typing-import",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "class Invoice(BaseModel):\n    total: Decimal\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal\n",
            id="type-checking-block-after-model",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="duplicate-lazy-import",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "from other import *\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="wildcard-import-present",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n"
            "ns = globals()\n",
            id="dynamic-namespace-present",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING; import os\n"
            "from pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="semicolon-on-type-checking-import",
        ),
        pytest.param(
            "import os, typing\n"
            "from pydantic import BaseModel\n"
            "if typing.TYPE_CHECKING:\n    from decimal import Decimal\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="multi-module-import-typing-cleanup",
        ),
        pytest.param(
            "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
            "if TYPE_CHECKING:\n    from decimal import Decimal; import uuid\n"
            "class Invoice(BaseModel):\n    total: Decimal\n",
            id="semicolon-on-moved-import-line",
        ),
    ],
)
def test_autofix_bails_out_safely(source: str) -> None:
    issues = NoTypeCheckingOnlyModelAnnotation().check(_PATH, source)
    assert issues
    assert all(not issue.fixes for issue in issues)
    assert _fix(source) == source


def test_autofix_bails_out_when_stdlib_namespace_is_shadowed(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'acme'\n", encoding="utf-8")
    (tmp_path / "decimal.py").write_text("class Decimal: ...\n", encoding="utf-8")
    target = tmp_path / "app" / "models.py"
    target.parent.mkdir(parents=True)
    source = (
        "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
        "if TYPE_CHECKING:\n    from decimal import Decimal\n"
        "class Invoice(BaseModel):\n    total: Decimal\n"
    )
    target.write_text(source, encoding="utf-8")
    issues = NoTypeCheckingOnlyModelAnnotation().check(target, source)
    assert len(issues) == 1
    assert not issues[0].fixes
    assert _fix(source, target) == source


def test_autofix_respects_suppression_unicode_separator_and_empty_rule_ids() -> None:
    suppressed = (
        "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
        "if TYPE_CHECKING:\n    from decimal import Decimal\n"
        "class Invoice(BaseModel):\n"
        "    total: Decimal  # sarj-noqa: SARJ680 -- bound dynamically\n"
    )
    assert _fix(suppressed) == suppressed
    with_separator = (
        "SEP = 'a\u2028b'\nfrom typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
        "if TYPE_CHECKING:\n    from decimal import Decimal\n"
        "class Invoice(BaseModel):\n    total: Decimal\n"
    )
    assert _fix(with_separator) == with_separator
    plain = (
        "from typing import TYPE_CHECKING\nfrom pydantic import BaseModel\n"
        "if TYPE_CHECKING:\n    from decimal import Decimal\n"
        "class Invoice(BaseModel):\n    total: Decimal\n"
    )
    assert fix_source(_PATH, plain, rule_ids=[]) == plain
