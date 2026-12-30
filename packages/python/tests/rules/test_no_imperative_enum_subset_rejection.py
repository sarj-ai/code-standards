from pathlib import Path

import pytest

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


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator, BaseModel\n\n"
            "def _require_public(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('internal only')\n"
            "    return provider\n\n"
            "type PublicProvider = Annotated[Provider, AfterValidator(_require_public)]\n\n"
            "class Webhook(BaseModel):\n"
            "    provider: PublicProvider\n",
            id="after-validator-pep695-alias",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import BaseModel, BeforeValidator\n\n"
            "def _check_before(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "PublicProvider = Annotated[Provider, BeforeValidator(_check_before)]\n",
            id="before-validator",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import PlainValidator, WrapValidator\n\n"
            "def _wrap(provider: Provider, handler: object) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "def _plain(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "Wrapped = Annotated[Provider, WrapValidator(func=_wrap)]\n"
            "Plain = Annotated[Provider, PlainValidator(_plain)]\n",
            id="wrap-and-plain-validator",
        ),
        pytest.param(
            "from functools import partial\n"
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def _check_partial(provider: Provider, *, strict: bool) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "StrictProvider = Annotated[Provider, AfterValidator(partial(_check_partial, strict=True))]\n",
            id="after-validator-partial",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "class Rules:\n"
            "    @staticmethod\n"
            "    def check(provider: Provider) -> Provider:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider\n\n"
            "Checked = Annotated[Provider, AfterValidator(Rules.check)]\n",
            id="after-validator-staticmethod",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator, BaseModel\n\n"
            "def _require_external(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('internal only')\n"
            "    return provider\n\n"
            "_CHECK_EXTERNAL = _require_external\n"
            "type ExternalProvider = Annotated[Provider, AfterValidator(_CHECK_EXTERNAL)]\n\n"
            "class Webhook(BaseModel):\n"
            "    provider: ExternalProvider\n",
            id="after-validator-module-alias",
        ),
        pytest.param(
            "from typing import Annotated, Final\n"
            "from pydantic import AfterValidator\n\n"
            "def _require_external(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('internal only')\n"
            "    return provider\n\n"
            "_CHECK_A: Final = _require_external\n"
            "_CHECK_B = _CHECK_A\n"
            "type ExternalProvider = Annotated[Provider, AfterValidator(_CHECK_B)]\n",
            id="after-validator-chained-annotated-alias",
        ),
        pytest.param(
            "from functools import partial\n"
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def _check_partial(provider: Provider, *, strict: bool) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "_BOUND = partial(_check_partial, strict=True)\n"
            "StrictProvider = Annotated[Provider, AfterValidator(_BOUND)]\n",
            id="after-validator-aliased-partial",
        ),
        pytest.param(
            "from functools import partial\n"
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def _check_partial(provider: Provider, *, strict: bool) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "_ALIAS = _check_partial\n"
            "StrictProvider = Annotated[Provider, AfterValidator(partial(_ALIAS, strict=True))]\n",
            id="after-validator-partial-of-alias",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "class Rules:\n"
            "    @staticmethod\n"
            "    def check(provider: Provider) -> Provider:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider\n\n"
            "_CHECK = Rules.check\n"
            "Checked = Annotated[Provider, AfterValidator(_CHECK)]\n",
            id="after-validator-aliased-staticmethod",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def _require_public(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('internal only')\n"
            "    return provider\n\n"
            "type PublicProvider = Annotated[Provider, AfterValidator(_require_public)]\n\n"
            "def unrelated(_require_public: int) -> int:\n"
            "    return _require_public + 1\n",
            id="after-validator-with-shadowed-local-name",
        ),
        pytest.param(
            "from functools import partial\n"
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def _check_partial(provider: Provider, *, strict: bool) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "StrictProvider = Annotated[Provider, AfterValidator(partial(_check_partial, strict=True))]\n\n"
            "def unrelated(partial: bool = False, AfterValidator: int = 0) -> int:\n"
            "    return AfterValidator + int(partial)\n",
            id="after-validator-partial-with-shadowed-param-names",
        ),
        pytest.param(
            "from pydantic import field_validator\n\n"
            "class Payload:\n"
            "    @field_validator('provider')\n"
            "    @classmethod\n"
            "    def check(cls, provider: Provider) -> Provider:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('no')\n"
            "        return provider\n\n"
            "def unrelated(field_validator: bool = False) -> bool:\n"
            "    return field_validator\n",
            id="field-validator-with-shadowed-param-name",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator, BaseModel\n\n"
            "class Webhook(BaseModel):\n"
            "    @staticmethod\n"
            "    def _check(provider: Provider) -> Provider:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider\n\n"
            "    provider: Annotated[Provider, AfterValidator(_check)]\n\n"
            "class EventEnvelope(BaseModel):\n"
            "    webhook: Webhook\n"
            "    history: list[Webhook] = []\n\n"
            "    def clone(self) -> Webhook:\n"
            "        return self.webhook\n\n"
            "def handle(payload: Webhook) -> Webhook:\n"
            "    return payload\n",
            id="after-validator-class-body-staticmethod-with-annotation-refs",
        ),
    ],
)
def test_skips_pydantic_functional_validators(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "from functools import partial\n"
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def sync_connector(provider: Provider, *, tenant: str) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "type Checked = Annotated[Provider, AfterValidator(partial(sync_connector, tenant='default'))]\n\n"
            "def run_sync(provider: Provider, tenant: str) -> str:\n"
            "    chosen = sync_connector(provider, tenant=tenant)\n"
            "    return f'{tenant}:{chosen.value}'\n",
            id="partial-validator-also-called-directly",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def sync_connector(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "type Checked = Annotated[Provider, AfterValidator(sync_connector)]\n\n"
            "def run_sync(provider: Provider) -> Provider:\n"
            "    return sync_connector(provider)\n",
            id="direct-validator-also-called-directly",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def sync_connector(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "_CHECK = sync_connector\n"
            "type Checked = Annotated[Provider, AfterValidator(_CHECK)]\n\n"
            "def run_sync(provider: Provider) -> Provider:\n"
            "    return _CHECK(provider)\n",
            id="aliased-validator-also-called-via-alias",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def sync_connector(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "type Checked = Annotated[Provider, AfterValidator(sync_connector)]\n"
            "EXPORTED_HELPER = sync_connector\n",
            id="unused-alias-alongside-validator",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def sync_connector(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "_CHECK = sync_connector\n"
            "type Checked = Annotated[Provider, AfterValidator(_CHECK)]\n\n"
            "def swap(fn: object) -> None:\n"
            "    global _CHECK\n"
            "    _CHECK = fn\n",
            id="globally-rebound-callback-alias",
        ),
        pytest.param(
            "def sync_connector(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "_CHECK = sync_connector\n",
            id="dead-alias-not-registered-as-validator",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def sync_connector(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "_CHECK = sync_connector\n"
            "_CHECK = lambda x: x\n"
            "type Checked = Annotated[Provider, AfterValidator(_CHECK)]\n",
            id="rebound-callback-alias",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def passthrough(fn: object) -> object:\n"
            "    return fn\n\n"
            "@passthrough\n"
            "def sync_connector(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "type Checked = Annotated[Provider, AfterValidator(sync_connector)]\n",
            id="decorated-function-passed-to-validator",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "def sync_connector(provider: Provider) -> Provider:\n"
            "    if provider is Provider.SALLA:\n"
            "        raise ValueError('unsupported')\n"
            "    return provider\n\n"
            "type Checked = Annotated[Provider, AfterValidator(json_schema_input_type=sync_connector)]\n",
            id="non-func-keyword-arg-to-validator",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "class Rules:\n"
            "    @staticmethod\n"
            "    def check(provider: Provider) -> Provider:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider\n\n"
            "Checked = Annotated[Provider, AfterValidator(Rules.check)]\n\n"
            "def run(provider: Provider) -> Provider:\n"
            "    return Rules.check(provider)\n",
            id="staticmethod-validator-also-called-directly",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "class Rules:\n"
            "    @staticmethod\n"
            "    def check(provider: Provider) -> Provider:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider\n\n"
            "Checked = Annotated[Provider, AfterValidator(Rules.check)]\n"
            "INSTANCE = Rules()\n",
            id="staticmethod-owner-class-instantiated",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator, BaseModel\n\n"
            "class Webhook(BaseModel):\n"
            "    @staticmethod\n"
            "    def _check(provider: Provider) -> Provider:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider\n\n"
            "    provider: Annotated[Provider, AfterValidator(_check)]\n"
            "    DEFAULT = _check(Provider.ZOHO)\n",
            id="class-body-staticmethod-also-called-in-class-body",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator, BaseModel\n\n"
            "class Webhook(BaseModel):\n"
            "    @staticmethod\n"
            "    def _check(provider: Provider) -> Provider:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider\n\n"
            "    provider: Annotated[Provider, AfterValidator(_check)]\n\n"
            "def run(provider: Provider) -> Provider:\n"
            "    return Webhook._check(provider)\n",
            id="class-body-staticmethod-also-called-via-class",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator, BaseModel\n\n"
            "class Webhook(BaseModel):\n"
            "    @staticmethod\n"
            "    def _check(provider: Provider) -> Provider:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider\n\n"
            "    provider: Annotated[Provider, AfterValidator(_check)]\n\n"
            "    def run(self, provider: Provider) -> Provider:\n"
            "        return self._check(provider)\n",
            id="class-body-staticmethod-also-called-via-self",
        ),
        pytest.param(
            "from typing import Annotated\n"
            "from pydantic import AfterValidator\n\n"
            "class Rules:\n"
            "    @classmethod\n"
            "    def check(cls, provider: Provider) -> Provider:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider\n\n"
            "Checked = Annotated[Provider, AfterValidator(Rules.check)]\n",
            id="classmethod-not-exempt-as-functional-validator",
        ),
    ],
)
def test_reports_dual_use_or_non_validator_functional_callbacks(tmp_path: Path, body: str) -> None:
    assert len(_lines(tmp_path, body)) == 1


def test_still_reports_non_validator_next_to_functional_validator(tmp_path: Path) -> None:
    body = (
        "from typing import Annotated\n"
        "from pydantic import AfterValidator\n\n"
        "def _validate(provider: Provider) -> Provider:\n"
        "    if provider is Provider.SALLA:\n"
        "        raise ValueError('unsupported')\n"
        "    return provider\n\n"
        "type CheckedProvider = Annotated[Provider, AfterValidator(_validate)]\n\n"
        "def dispatch(provider: Provider) -> str:\n"
        "    if provider is Provider.SALLA:\n"
        "        raise ValueError('unsupported')\n"
        "    return provider.value\n"
    )
    assert len(_lines(tmp_path, body)) == 1


def test_still_reports_function_passed_to_non_pydantic_wrapper(tmp_path: Path) -> None:
    body = (
        "def wrap(fn: object) -> object:\n"
        "    return fn\n\n"
        "def dispatch(provider: Provider) -> str:\n"
        "    if provider is Provider.SALLA:\n"
        "        raise ValueError('unsupported')\n"
        "    return provider.value\n\n"
        "REGISTERED = wrap(dispatch)\n"
    )
    assert len(_lines(tmp_path, body)) == 1


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "from abc import ABC, abstractmethod\n"
            "from typing import final, override\n\n"
            "class Dispatcher(ABC):\n"
            "    @abstractmethod\n"
            "    def send(self, provider: Provider) -> str:\n"
            "        raise NotImplementedError\n\n"
            "@final\n"
            "class DigitalDispatcher(Dispatcher):\n"
            "    @override\n"
            "    def send(self, provider: Provider) -> str:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider.value\n",
            id="explicit-typing-override",
        ),
        pytest.param(
            "from typing_extensions import override\n\n"
            "class ExternalSub:\n"
            "    @override\n"
            "    def send(self, provider: Provider) -> str:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider.value\n",
            id="typing-extensions-override",
        ),
        pytest.param(
            "from typing import override\n\n"
            "class ExternalSub:\n"
            "    @override\n"
            "    def send(self, provider: Provider, *, override: bool = False) -> str:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider.value\n",
            id="explicit-override-with-shadowed-param",
        ),
        pytest.param(
            "import typing\n\n"
            "class ExternalSub:\n"
            "    @typing.override\n"
            "    def send(self, provider: Provider, *, override: bool = False) -> str:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider.value\n",
            id="qualified-typing-override-with-shadowed-param",
        ),
        pytest.param(
            "from abc import ABC, abstractmethod\n\n"
            "class Dispatcher(ABC):\n"
            "    @abstractmethod\n"
            "    def send(self, provider: Provider) -> str:\n"
            "        raise NotImplementedError\n\n"
            "class DigitalDispatcher(Dispatcher):\n"
            "    def send(self, provider: Provider) -> str:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider.value\n",
            id="implicit-same-file-override",
        ),
    ],
)
def test_skips_override_methods(tmp_path: Path, body: str) -> None:
    assert _lines(tmp_path, body) == []


def test_skips_implicit_cross_module_override_and_reports_new_method(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (tmp_path / "app").mkdir(exist_ok=True)
    (tmp_path / "app/__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app/providers.py").write_text(_ENUM, encoding="utf-8")
    (tmp_path / "app/ports.py").write_text(
        "from abc import ABC, abstractmethod\n"
        "from app.providers import Provider\n\n"
        "class BaseDispatcher(ABC):\n"
        "    @abstractmethod\n"
        "    def send(self, provider: Provider) -> str:\n"
        "        raise NotImplementedError\n\n"
        "class MidDispatcher(BaseDispatcher):\n"
        "    pass\n",
        encoding="utf-8",
    )
    impl = tmp_path / "app/digital.py"
    impl.write_text(
        "from app.ports import MidDispatcher\n"
        "from app.providers import Provider\n\n"
        "class DigitalDispatcher(MidDispatcher):\n"
        "    def send(self, provider: Provider) -> str:\n"
        "        if provider is Provider.SALLA:\n"
        "            raise ValueError('unsupported')\n"
        "        return provider.value\n\n"
        "    def extra_action(self, provider: Provider) -> str:\n"
        "        if provider is Provider.SALLA:\n"
        "            raise ValueError('unsupported')\n"
        "        return provider.value\n",
        encoding="utf-8",
    )
    found = analyze([NoImperativeEnumSubsetRejection.id], [impl])
    assert [item.line for item in found] == [11]


def test_skips_implicit_cross_module_override_via_module_import(tmp_path: Path, subtests: pytest.Subtests) -> None:
    for case, import_line in [
        ("from-dot-import-module", "from . import ports\n"),
        ("from-pkg-import-module", "from app import ports\n"),
    ]:
        with subtests.test(case):
            root = tmp_path / case
            root.mkdir()
            (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
            (root / "app").mkdir()
            (root / "app/__init__.py").write_text("", encoding="utf-8")
            (root / "app/providers.py").write_text(_ENUM, encoding="utf-8")
            (root / "app/ports.py").write_text(
                "from abc import ABC, abstractmethod\n"
                "from app.providers import Provider\n\n"
                "class BaseDispatcher(ABC):\n"
                "    @abstractmethod\n"
                "    def send(self, provider: Provider) -> str:\n"
                "        raise NotImplementedError\n",
                encoding="utf-8",
            )
            impl = root / "app/digital.py"
            impl.write_text(
                f"{import_line}"
                "from app.providers import Provider\n\n"
                "class DigitalDispatcher(ports.BaseDispatcher):\n"
                "    def send(self, provider: Provider) -> str:\n"
                "        if provider is Provider.SALLA:\n"
                "            raise ValueError('unsupported')\n"
                "        return provider.value\n\n"
                "    def extra_action(self, provider: Provider) -> str:\n"
                "        if provider is Provider.SALLA:\n"
                "            raise ValueError('unsupported')\n"
                "        return provider.value\n",
                encoding="utf-8",
            )
            found = analyze([NoImperativeEnumSubsetRejection.id], [impl])
            assert [item.line for item in found] == [11]


def test_still_reports_shadowed_and_nested_base_class_methods(tmp_path: Path, subtests: pytest.Subtests) -> None:
    with subtests.test("local-base-shadows-imported-base"):
        root = tmp_path / "shadow_base"
        root.mkdir()
        (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
        (root / "app").mkdir()
        (root / "app/__init__.py").write_text("", encoding="utf-8")
        (root / "app/providers.py").write_text(_ENUM, encoding="utf-8")
        (root / "app/ports.py").write_text(
            "from abc import ABC, abstractmethod\n"
            "from app.providers import Provider\n\n"
            "class BaseDispatcher(ABC):\n"
            "    @abstractmethod\n"
            "    def send(self, provider: Provider) -> str:\n"
            "        raise NotImplementedError\n",
            encoding="utf-8",
        )
        impl = root / "app/digital.py"
        impl.write_text(
            "from app.ports import BaseDispatcher\n"
            "from app.providers import Provider\n\n"
            "class BaseDispatcher:\n"
            "    pass\n\n"
            "class DigitalDispatcher(BaseDispatcher):\n"
            "    def send(self, provider: Provider) -> str:\n"
            "        if provider is Provider.SALLA:\n"
            "            raise ValueError('unsupported')\n"
            "        return provider.value\n",
            encoding="utf-8",
        )
        found = analyze([NoImperativeEnumSubsetRejection.id], [impl])
        assert [item.line for item in found] == [9]

    with subtests.test("function-local-class-shadows-module-base"):
        nested_root = tmp_path / "nested_base"
        nested_root.mkdir()
        body = (
            "class BaseDispatcher:\n"
            "    def send(self, provider: Provider) -> str:\n"
            "        return provider.value\n\n"
            "def build() -> object:\n"
            "    class BaseDispatcher:\n"
            "        pass\n\n"
            "    class LocalDispatcher(BaseDispatcher):\n"
            "        def send(self, provider: Provider) -> str:\n"
            "            if provider is Provider.SALLA:\n"
            "                raise ValueError('unsupported')\n"
            "            return provider.value\n\n"
            "    return LocalDispatcher\n"
        )
        assert len(_lines(nested_root, body)) == 1


def test_still_reports_subclass_init(tmp_path: Path) -> None:
    body = (
        "class Base:\n"
        "    def __init__(self, provider: Provider) -> None:\n"
        "        self.provider = provider\n\n"
        "class Sub(Base):\n"
        "    def __init__(self, provider: Provider) -> None:\n"
        "        if provider is Provider.SALLA:\n"
        "            raise ValueError('unsupported')\n"
        "        super().__init__(provider)\n"
    )
    assert len(_lines(tmp_path, body)) == 1
