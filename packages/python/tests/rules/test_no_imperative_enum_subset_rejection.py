from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_imperative_enum_subset_rejection import NoImperativeEnumSubsetRejection


_ENUM = (
    "from enum import StrEnum\n\n"
    "class Provider(StrEnum):\n"
    "    ZOHO = 'zoho'\n"
    "    HUBSPOT = 'hubspot'\n"
    "    SALLA = 'salla'\n\n"
)
_HEAD = "from http import HTTPStatus\nfrom app.providers import Provider\n\n"


def test_documented_examples() -> None:
    verify_native_rule(NoImperativeEnumSubsetRejection, analyze)


def _lines(root: Path, body: str, *, name: str = "app/router.py") -> list[int]:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (root / "app").mkdir(exist_ok=True)
    (root / "app/providers.py").write_text(_ENUM, encoding="utf-8")
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_HEAD + body, encoding="utf-8")
    return [item.line for item in analyze([NoImperativeEnumSubsetRejection.id], [path])]


@pytest.mark.parametrize(
    "body",
    [
        (
            "class HTTPException(Exception):\n"
            "    def __init__(self, status_code: int, detail: str = '') -> None: pass\n\n"
            "def add_token(upsert: object) -> str:\n"
            "    if upsert.provider is Provider.SALLA:\n"
            "        raise HTTPException(status_code=HTTPStatus.UNPROCESSABLE_ENTITY, detail='no')\n"
            "    return str(upsert)\n"
        ),
        (
            "class HTTPException(Exception):\n"
            "    def __init__(self, status_code: int, detail: str = '') -> None: pass\n\n"
            "def delete_token(provider: Provider) -> str:\n"
            "    if provider == Provider.SALLA:\n"
            "        raise HTTPException(422, 'no')\n"
            "    return provider.value\n"
        ),
        (
            "def schedule(booking: object) -> str:\n"
            "    if booking.source in {Provider.SALLA, Provider.ZOHO}:\n"
            "        raise ValueError('unsupported')\n"
            "    return str(booking)\n"
        ),
        (
            "def transition(status: Provider) -> str:\n"
            "    '''Update status.'''\n"
            "    if status not in (Provider.ZOHO, Provider.HUBSPOT):\n"
            "        raise ValueError('not allowed')\n"
            "    return status.value\n"
        ),
        (
            "def delete_swapped(provider: Provider) -> str:\n"
            "    if Provider.SALLA is provider:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
        (
            "def delete_frozenset(provider: Provider) -> str:\n"
            "    if provider in frozenset({Provider.SALLA, Provider.ZOHO}):\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
        (
            "def delete_or_chain(provider: Provider) -> str:\n"
            "    if provider is Provider.SALLA or provider == Provider.ZOHO:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
        (
            "def delete_and_chain(provider: Provider) -> str:\n"
            "    if provider is not Provider.ZOHO and provider != Provider.HUBSPOT:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
        (
            "from enum import Enum\n\n"
            "class LegacyProvider(str, Enum):\n"
            "    ZOHO = 'zoho'\n"
            "    SALLA = 'salla'\n\n"
            "def delete_legacy(provider: LegacyProvider) -> str:\n"
            "    if provider is LegacyProvider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
        (
            "_SUPPORTED = frozenset({Provider.ZOHO, Provider.HUBSPOT})\n\n"
            "def delete_named_subset(provider: Provider) -> str:\n"
            "    if provider not in _SUPPORTED:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
        (
            "from typing import Final\n\n"
            "_REJECTED: Final = (Provider.SALLA,)\n\n"
            "def delete_named_final(provider: Provider) -> str:\n"
            "    if provider in _REJECTED:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
    ],
    ids=[
        "http-422-attr",
        "http-422-param",
        "value-error-set",
        "docstring-not-in",
        "swapped-comparison",
        "frozenset-in",
        "or-chain",
        "and-chain",
        "str-enum-mixin",
        "named-subset",
        "named-final-subset",
    ],
)
def test_reports_imperative_enum_subset_rejection(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        (
            "class HTTPException(Exception):\n"
            "    def __init__(self, status_code: int, detail: str = '') -> None: pass\n\n"
            "def update(batch: object) -> str:\n"
            "    if batch.status is Provider.SALLA:\n"
            "        raise HTTPException(status_code=HTTPStatus.CONFLICT, detail='already cancelled')\n"
            "    return str(batch)\n"
        ),
        (
            "class Service:\n"
            "    def run(self) -> int:\n"
            "        if self.mode is Provider.SALLA:\n"
            "            raise ValueError('closed')\n"
            "        return 1\n"
        ),
        (
            "def require_supported(provider: Provider) -> None:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('not supported')\n"
        ),
        (
            "def after_branch(provider: Provider, flag: bool) -> str:\n"
            "    if flag:\n"
            "        return 'ok'\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('only invalid when not flag')\n"
            "    return provider.value\n"
        ),
        (
            "from pydantic import model_validator\n\n"
            "class Payload:\n"
            "    @model_validator(mode='after')\n"
            "    def check(self) -> 'Payload':\n"
            "        if self.provider is Provider.SALLA:\n"
            "            raise ValueError('no')\n"
            "        return self\n"
        ),
        (
            "def full_enum_or_chain(provider: Provider) -> str:\n"
            "    if provider is Provider.ZOHO or provider is Provider.HUBSPOT or provider is Provider.SALLA:\n"
            "        raise ValueError('none allowed')\n"
            "    return provider.value\n"
        ),
        (
            "def mixed_target_or_chain(a: Provider, b: Provider) -> str:\n"
            "    if a is Provider.SALLA or b is Provider.ZOHO:\n"
            "        raise ValueError('combination unsupported')\n"
            "    return a.value\n"
        ),
        (
            "_SUPPORTED = (Provider.ZOHO,)\n"
            "_SUPPORTED = (Provider.HUBSPOT,)\n\n"
            "def rebound_subset(provider: Provider) -> str:\n"
            "    if provider not in _SUPPORTED:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
        (
            "_SUPPORTED = {Provider.ZOHO}\n"
            "_SUPPORTED.add(Provider.HUBSPOT)\n\n"
            "def mutable_subset(provider: Provider) -> str:\n"
            "    if provider not in _SUPPORTED:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
        (
            "_SUPPORTED = (Provider.ZOHO,)\n\n"
            "def configure(supported: tuple[Provider, ...]) -> None:\n"
            "    global _SUPPORTED\n"
            "    _SUPPORTED = supported\n\n"
            "def globally_rebound_subset(provider: Provider) -> str:\n"
            "    if provider not in _SUPPORTED:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
        (
            "_SUPPORTED = (Provider.ZOHO,)\n\n"
            "def injected_subset(provider: Provider, _SUPPORTED: tuple[Provider, ...]) -> str:\n"
            "    if provider not in _SUPPORTED:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider.value\n"
        ),
    ],
    ids=[
        "http-409-conflict",
        "self-instance-state",
        "dedicated-validator-helper",
        "conditional-after-branch",
        "pydantic-validator",
        "full-enum-or-chain",
        "mixed-target-or-chain",
        "rebound-named-subset",
        "mutable-named-set",
        "global-rebound-named-subset",
        "parameter-shadows-named-subset",
    ],
)
def test_skips_non_boundary_rejections(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_skips_tests(tmp_path: Path) -> None:
    body = (
        "def test_f(provider: Provider) -> str:\n"
        "    if provider is Provider.SALLA:\n"
        "        raise ValueError('no')\n"
        "    return provider.value\n"
    )
    assert _lines(tmp_path, body, name="tests/test_router.py") == []
