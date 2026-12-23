from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_mutable_shared_cache_value import NoMutableSharedCacheValue


_PATH = Path("app/stores/persona_store.py")


def test_documented_examples() -> None:
    verify_native_rule(NoMutableSharedCacheValue, analyze)


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [issue.line for issue in NoMutableSharedCacheValue().check(path, source)]


_STORE = (
    "from pydantic import BaseModel, ConfigDict\n\n"
    "class Persona(BaseModel):\n"
    "{config}"
    "    id: str\n"
    "    terms: list[str]\n\n"
    "class PersonaStore:\n"
    "    def __init__(self) -> None:\n"
    "        self._cache: dict[str, Persona | None] = {{}}\n\n"
    "    async def get(self, persona_id: str) -> Persona | None:\n"
    "        if persona_id in self._cache:\n"
    "            return self._cache[persona_id]\n"
    "        result = await self._read(persona_id)\n"
    "        self._cache[persona_id] = result\n"
    "        return result\n"
    "{extra}"
)


def test_reports_an_instance_cache_of_a_mutable_model() -> None:
    assert _lines(_STORE.format(config="", extra="")) == [15]


@pytest.mark.parametrize(
    "config",
    [
        '    model_config = ConfigDict(frozen=True, extra="forbid")\n',
        "    model_config = ConfigDict(frozen=False)\n",
        "    model_config = _STRICT\n",
    ],
    ids=["frozen", "declared-mutable", "shared-config"],
)
def test_ignores_a_model_whose_frozen_setting_is_declared(config: str) -> None:
    assert _lines(_STORE.format(config=config, extra="")) == []


def test_ignores_a_model_whose_fields_are_written_in_the_module() -> None:
    extra = "\n    def rename(self, persona: Persona) -> None:\n        persona.terms.append('x')\n"
    assert _lines(_STORE.format(config="", extra=extra)) == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("if key not in self._rows:\n            self._rows[key] = load(key)\n        return self._rows[key]", [6]),
        ("rows = self._rows[key] = load(key)\n        return rows", [5]),
        ("self._rows[key] = load(key)\n        return self._other[key]", []),
        ("self._rows[key] = load(key)\n        return self._rows[other]", []),
        ("self._rows[key] = load(key)\n        return list(self._rows[key])", []),
        ("self._rows[1:3] = load(key)\n        return self._rows[1:3]", []),
        ("return self._rows.setdefault(key, [])", []),
        (f"self._rows[key] = {'+'.join(['key'] * 600)}\n        return key", []),
        ("rows[key] = load(key)\n        return rows[key]", []),
    ],
    ids=["entry", "chained", "other-attribute", "other-key", "copy", "slice", "setdefault", "deep-value", "local-dict"],
)
def test_checks_a_method_that_returns_the_entry_it_stored(body: str, expected: list[int]) -> None:
    source = (
        f"class Rows:\n    _rows: dict[str, list[str]]\n\n    def get(self, key: str) -> list[str]:\n        {body}\n"
    )
    assert _lines(source) == expected


def test_ignores_a_registry_that_replaces_its_entries() -> None:
    source = _STORE.format(config="", extra="").replace("        self._cache[persona_id] = result\n", "")
    assert _lines(source) == []


def test_reports_a_cached_mutable_snapshot_model() -> None:
    source = (
        "from pydantic import BaseModel\n\n"
        "class Run(BaseModel):\n"
        "    id: str\n"
        "    status: str\n\n"
        "class Runner:\n"
        "    def __init__(self) -> None:\n"
        "        self._runs: dict[str, Run] = {}\n\n"
        "    def start(self) -> Run:\n"
        "        run = Run(id='a', status='running')\n"
        "        self._runs[run.id] = run\n"
        "        return run\n\n"
        "    def finish(self, run_id: str) -> Run:\n"
        "        run = self._runs[run_id].model_copy(update={'status': 'done'})\n"
        "        self._runs[run_id] = run\n"
        "        return run\n"
    )
    assert _lines(source) == [13]


@pytest.mark.parametrize(
    ("returns", "expected"),
    [
        ("list[Path]", [5]),
        ("set[str]", [5]),
        ("dict[str, int] | None", [5]),
        ("tuple[Path, ...]", []),
        ("frozenset[str]", []),
        ("Mapping[str, int]", []),
    ],
)
def test_checks_the_declared_result_of_a_cached_function(returns: str, expected: list[int]) -> None:
    source = (
        "from collections.abc import Mapping\n"
        "from functools import cache\n"
        "from pathlib import Path\n\n"
        f"@cache\ndef makefiles() -> {returns}:\n"
        "    return load()\n"
    )
    assert _lines(source) == [line + 1 for line in expected]


def test_reports_an_lru_cache_returning_a_mutable_dataclass() -> None:
    source = (
        "import functools\n"
        "from dataclasses import dataclass\n\n"
        "@dataclass\n"
        "class Corpus:\n"
        "    words: tuple[str, ...]\n\n"
        "@functools.lru_cache(maxsize=4)\n"
        "def read_corpus(language: str) -> Corpus:\n"
        "    return Corpus(words=())\n"
    )
    assert _lines(source) == [9]


@pytest.mark.parametrize(
    ("imports", "decorator", "returns", "expected"),
    [
        ("from async_lru import alru_cache\n", "@alru_cache(maxsize=1)", "set[str]", [4]),
        ("from async_lru import alru_cache as memoize\n", "@memoize", "list[str]", [4]),
        ("import async_lru\n", "@async_lru.alru_cache(ttl=60)", "dict[str, int] | None", [4]),
        ("from async_lru import alru_cache\n", "@alru_cache(ttl=60)", "bool", []),
        ("from async_lru import alru_cache\n", "@alru_cache(maxsize=1)", "frozenset[str]", []),
        ("from app.caching import alru_cache\n", "@alru_cache(maxsize=1)", "set[str]", []),
    ],
    ids=["mutable-set", "aliased", "module-attribute", "immutable-bool", "frozenset", "unrelated-homonym"],
)
def test_checks_the_declared_result_of_an_async_lru_cached_coroutine(
    imports: str, decorator: str, returns: str, expected: list[int]
) -> None:
    source = f"{imports}\n{decorator}\nasync def fetch_domains() -> {returns}:\n    return await load()\n"
    assert _lines(source) == expected


def test_ignores_a_cached_function_installed_as_a_framework_callback() -> None:
    source = (
        "from functools import cache\n\n"
        "def register(app: App) -> None:\n"
        "    @cache\n"
        "    def cached_openapi() -> dict[str, object]:\n"
        "        return build(app)\n\n"
        "    app.openapi = cached_openapi\n"
    )
    assert _lines(source) == []


def test_ignores_an_uncached_function_and_tests() -> None:
    source = "from pathlib import Path\n\ndef makefiles() -> list[Path]:\n    return []\n"
    assert _lines(source) == []
    cached = "from functools import cache\n\n@cache\ndef makefiles() -> list[str]:\n    return []\n"
    assert _lines(cached, Path("tests/test_files.py")) == []


_TRUNKS = (
    "{imports}\n"
    "from pydantic import BaseModel, ConfigDict\n\n"
    "class TrunkList(BaseModel):\n"
    "    rules: list[str]\n\n"
    "class SipService:\n"
    "    def __init__(self, reader: Reader) -> None:\n"
    "        self.reader = reader\n"
    "        {assignment}\n\n"
    "    async def _fetch(self, generation: int) -> {returns}:\n"
    "        return await load()\n"
)


@pytest.mark.parametrize(
    ("imports", "assignment", "returns", "expected"),
    [
        (
            "from async_lru import alru_cache",
            "self._trunks = alru_cache(maxsize=1, ttl=15)(self._fetch)",
            "TrunkList",
            [10],
        ),
        ("from functools import cache", "self._trunks = cache(self._fetch)", "list[str]", [10]),
        ("import async_lru", "self._trunks: Cached = async_lru.alru_cache(maxsize=1)(self._fetch)", "TrunkList", [10]),
        (
            "from async_lru import alru_cache",
            "self._trunks = alru_cache(maxsize=1)(self._fetch)",
            "Mapping[int, str]",
            [],
        ),
        ("from async_lru import alru_cache", "self._trunks = alru_cache(maxsize=1)(self._fetch)", "bool", []),
        ("from async_lru import alru_cache", "read = alru_cache(maxsize=1)(self.reader.read_many)", "TrunkList", []),
        (
            "from async_lru import alru_cache",
            "self._trunks = alru_cache(maxsize=1)(self.reader.read_many)",
            "TrunkList",
            [],
        ),
        ("from async_lru import alru_cache", "self._trunks = alru_cache(maxsize=1)(self._inherited)", "TrunkList", []),
        ("from async_lru import alru_cache", "self._trunks = alru_cache(maxsize=1)(reader._fetch)", "TrunkList", []),
        ("from app.caching import alru_cache", "self._trunks = alru_cache(maxsize=1)(self._fetch)", "TrunkList", []),
    ],
    ids=[
        "alru-call-form",
        "bare-cache-call",
        "module-attribute-annotated",
        "mapping-result",
        "immutable-result",
        "local-external-target",
        "external-callable",
        "method-not-in-class",
        "other-receiver",
        "unrelated-homonym",
    ],
)
def test_checks_a_same_class_method_wrapped_by_a_cache_call(
    imports: str, assignment: str, returns: str, expected: list[int]
) -> None:
    source = _TRUNKS.format(imports=imports, assignment=assignment, returns=returns)
    assert _lines(source) == expected


def test_ignores_a_call_form_cache_of_a_frozen_model_and_in_tests() -> None:
    source = _TRUNKS.format(
        imports="from async_lru import alru_cache",
        assignment="self._trunks = alru_cache(maxsize=1)(self._fetch)",
        returns="TrunkList",
    )
    frozen = source.replace("(BaseModel):\n", "(BaseModel):\n    model_config = ConfigDict(frozen=True)\n")
    assert _lines(frozen) == []
    assert _lines(source, Path("tests/fakes/sip_service.py")) == []


def test_reports_one_diagnostic_per_class_and_value_for_both_cache_forms() -> None:
    source = _TRUNKS.format(
        imports="from async_lru import alru_cache",
        assignment="self._trunks = alru_cache(maxsize=1)(self._fetch)",
        returns="TrunkList",
    ).replace(
        "    async def _fetch",
        "    @alru_cache(maxsize=1)\n    async def _other(self) -> TrunkList:\n        return await load()\n\n    async def _fetch",
    )
    assert _lines(source) == [10]


@pytest.mark.parametrize(
    "source",
    [
        "from functools import cache\n\ndef janitor() -> None:\n    alive = cache(_pid_alive)\n",
        "from functools import cache\n\ndef install(app: App) -> None:\n    app.openapi = cache(partial(_openapi, app))\n",
    ],
    ids=["module-function-call", "framework-callback"],
)
def test_ignores_cache_calls_outside_a_same_class_method(source: str) -> None:
    assert _lines(source) == []
