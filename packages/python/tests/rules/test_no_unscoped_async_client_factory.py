from pathlib import Path
from textwrap import indent

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules.no_async_client_in_constructor import NoAsyncClientInConstructor
from sarj_python_lint.rules.no_unscoped_async_client_factory import NoUnscopedAsyncClientFactory


_WRAPPERS = (
    "class Dao:\n    def __init__(self, client):\n        self.client = client\n"
    "class Service:\n    def __init__(self, dao):\n        self.dao = dao\n"
)


def _factory(body: str, imports: str = "import httpx", *, signature: str = "def build(token):") -> str:
    return f"{imports}\n{_WRAPPERS}{signature}\n{indent(body, '    ')}\n"


_RECEIVER = (
    "import httpx\nfrom abc import ABC\nfrom typing import Generic, TypeVar\nT = TypeVar('T')\n"
    "class Dao{bases}:\n    def __init__(self, client):\n        self.client = client\n"
    "    @classmethod\n    def create(cls, token):\n        {body}\n"
)


def _receiver_factory(body: str = "return cls(httpx.AsyncClient())", *, bases: str = "", after: str = "") -> str:
    return _RECEIVER.format(body=body, bases=bases) + after


FACTORY_CASES = (
    EvaluationCase(
        "two-constructors",
        Language.PYTHON,
        _factory("return Service(dao=Dao(httpx.AsyncClient()))"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "assigned-through-two-constructors",
        Language.PYTHON,
        _factory("client = httpx.AsyncClient(headers=token)\ndao = Dao(client)\nreturn Service(dao)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "module-alias",
        Language.PYTHON,
        _factory("return Dao(hx.AsyncClient())", "import httpx as hx"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "symbol-alias",
        Language.PYTHON,
        _factory("return Dao(Http())", "from httpx import AsyncClient as Http"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("sync-client", Language.PYTHON, _factory("return Dao(httpx.Client())"), ExpectedOutcome.MATCH),
    EvaluationCase(
        "one-hop-client-factory",
        Language.PYTHON,
        _factory("return Dao(make_client())", "import httpx\ndef make_client():\n    return httpx.AsyncClient()"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "factory-registers-closure",
        Language.PYTHON,
        _factory(
            "return Dao(make_client(token))",
            "import httpx\ndef make_client(stack):\n    client = httpx.AsyncClient()\n    stack.push_async_callback(client.aclose)\n    return client",
        ),
    ),
    EvaluationCase(
        "async-factory",
        Language.PYTHON,
        _factory("return Dao(httpx.AsyncClient())", signature="async def build():"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "conditional-creation",
        Language.PYTHON,
        _factory("client = None\nif token:\n    client = httpx.AsyncClient()\nreturn Dao(client)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "early-return-before-allocation",
        Language.PYTHON,
        _factory("if not token:\n    return None\nclient = httpx.AsyncClient()\nreturn Dao(client)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "local-method-use",
        Language.PYTHON,
        _factory(
            "client = httpx.AsyncClient()\nclient.headers.update(token)\nif client is None:\n    raise ValueError\nreturn Dao(client)"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "unrelated-closure-parameter",
        Language.PYTHON,
        _factory("client = httpx.AsyncClient()\ndef hook(client):\n    return client\nreturn Dao(client)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "staticmethod-factory",
        Language.PYTHON,
        "import httpx\nclass Dao:\n    def __init__(self, client):\n        self.client = client\n"
        "    @staticmethod\n    def create():\n        return Dao(httpx.AsyncClient())\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "classmethod-factory-by-name",
        Language.PYTHON,
        "import httpx\nclass Dao:\n    def __init__(self, client):\n        self.client = client\n"
        "    @classmethod\n    def create(cls):\n        return Dao(httpx.AsyncClient())\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("classmethod-receiver", Language.PYTHON, _receiver_factory(), ExpectedOutcome.MATCH),
    EvaluationCase(
        "classmethod-receiver-assigned",
        Language.PYTHON,
        _receiver_factory("client = httpx.AsyncClient(headers=token); return cls(client=client)"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "classmethod-receiver-inside-wrapper",
        Language.PYTHON,
        _receiver_factory("return Service(cls(httpx.AsyncClient()))", after="class Service:\n    pass\n"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "classmethod-receiver-owns-closure",
        Language.PYTHON,
        _receiver_factory(after="    async def aclose(self):\n        await self.client.aclose()\n"),
    ),
    EvaluationCase("abstract-classmethod-receiver", Language.PYTHON, _receiver_factory(bases="(ABC)")),
    EvaluationCase(
        "subclass-of-receiver-owns-closure",
        Language.PYTHON,
        _receiver_factory(
            bases="(Generic[T])", after="class Closing(Dao[int]):\n    async def aclose(self):\n        pass\n"
        ),
    ),
    EvaluationCase(
        "rebound-classmethod-receiver",
        Language.PYTHON,
        _receiver_factory("cls = vendor; return cls(httpx.AsyncClient())"),
    ),
    EvaluationCase(
        "instance-method-receiver",
        Language.PYTHON,
        _receiver_factory(after="    def copy(self):\n        return self(httpx.AsyncClient())\n").replace(
            "return cls(httpx.AsyncClient())", "return None"
        ),
    ),
    EvaluationCase(
        "injected-constructor-parameter",
        Language.PYTHON,
        _receiver_factory("return token(httpx.AsyncClient())"),
    ),
    EvaluationCase(
        "dataclass-and-named-tuple-wrappers",
        Language.PYTHON,
        "import httpx\nfrom dataclasses import dataclass\nfrom typing import NamedTuple\n"
        "@dataclass(frozen=True)\nclass Dao:\n    client: httpx.AsyncClient\n"
        "class Bundle(NamedTuple):\n    dao: Dao\n"
        "def build():\n    return Bundle(dao=Dao(client=httpx.AsyncClient()))\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "returned-public-field-is-a-known-limitation",
        Language.PYTHON,
        "import httpx\nfrom dataclasses import dataclass\n@dataclass\nclass Runtime:\n    client: httpx.AsyncClient | None\n"
        "def build(enabled):\n    client = None\n    if enabled:\n        client = httpx.AsyncClient()\n    return Runtime(client=client)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "async-with",
        Language.PYTHON,
        _factory("async with httpx.AsyncClient() as client:\n    return Dao(client)", signature="async def build():"),
    ),
    EvaluationCase(
        "named-async-with",
        Language.PYTHON,
        _factory(
            "client = httpx.AsyncClient()\nasync with client:\n    return Dao(client)", signature="async def build():"
        ),
    ),
    EvaluationCase("sync-with", Language.PYTHON, _factory("with httpx.Client() as client:\n    return Dao(client)")),
    EvaluationCase(
        "exit-stack-context",
        Language.PYTHON,
        _factory(
            "client = await stack.enter_async_context(httpx.AsyncClient())\nreturn Dao(client)",
            signature="async def build(stack):",
        ),
    ),
    EvaluationCase(
        "exit-stack-callback",
        Language.PYTHON,
        _factory(
            "client = httpx.AsyncClient()\nstack.push_async_callback(client.aclose)\nreturn Dao(client)",
            signature="def build(stack):",
        ),
    ),
    EvaluationCase(
        "close-on-failure",
        Language.PYTHON,
        _factory(
            "client = httpx.AsyncClient()\ntry:\n    return Dao(client)\nexcept Exception:\n    await client.aclose()\n    raise",
            signature="async def build():",
        ),
    ),
    EvaluationCase(
        "wrapper-closed-locally",
        Language.PYTHON,
        _factory(
            "service = Service(Dao(httpx.AsyncClient()))\nawait service.dao.client.aclose()\nreturn service",
            signature="async def build():",
        ),
    ),
    EvaluationCase(
        "wrapper-owns-closure",
        Language.PYTHON,
        "import httpx\nclass Dao:\n    def __init__(self, client):\n        self.client = client\n"
        "    async def aclose(self):\n        await self.client.aclose()\n"
        "def build():\n    return Dao(httpx.AsyncClient())\n",
    ),
    EvaluationCase(
        "base-owns-closure",
        Language.PYTHON,
        "import httpx\nclass Closing:\n    def close(self):\n        pass\nclass Dao(Closing):\n    def __init__(self, client):\n        self.client = client\n"
        "def build():\n    return Dao(httpx.Client())\n",
    ),
    EvaluationCase(
        "context-manager-wrapper",
        Language.PYTHON,
        "import httpx\nclass Dao:\n    def __init__(self, client):\n        self.client = client\n"
        "    async def __aexit__(self, *exc):\n        await self.client.aclose()\n"
        "def build():\n    return Dao(httpx.AsyncClient())\n",
    ),
    EvaluationCase(
        "forwarding-wrapper",
        Language.PYTHON,
        "import httpx\nclass Dao:\n    def __init__(self, client):\n        self.client = client\n"
        "    def __getattr__(self, name):\n        return getattr(self.client, name)\n"
        "def build():\n    return Dao(httpx.AsyncClient())\n",
    ),
    EvaluationCase(
        "unresolved-wrapper",
        Language.PYTHON,
        _factory("return Vendor(httpx.AsyncClient())", "import httpx\nfrom vendor import Vendor"),
    ),
    EvaluationCase(
        "unresolved-wrapper-base",
        Language.PYTHON,
        "import httpx\nfrom vendor import Base\nclass Dao(Base):\n    def __init__(self, client):\n        self.client = client\n"
        "def build():\n    return Dao(httpx.AsyncClient())\n",
    ),
    EvaluationCase(
        "metaclass-wrapper",
        Language.PYTHON,
        "import httpx\nclass Dao(metaclass=Meta):\n    def __init__(self, client):\n        self.client = client\n"
        "def build():\n    return Dao(httpx.AsyncClient())\n",
    ),
    EvaluationCase(
        "patched-wrapper",
        Language.PYTHON,
        _factory("return Dao(httpx.AsyncClient())") + "Dao.aclose = close\n",
    ),
    EvaluationCase("bare-return", Language.PYTHON, _factory("return httpx.AsyncClient(base_url=token)")),
    EvaluationCase(
        "annotated-bare-return",
        Language.PYTHON,
        _factory("client = httpx.AsyncClient()\nreturn client", signature="def build() -> httpx.AsyncClient:"),
    ),
    EvaluationCase(
        "bare-return-on-another-path",
        Language.PYTHON,
        _factory("client = httpx.AsyncClient()\nif token:\n    return client\nreturn Dao(client)"),
    ),
    EvaluationCase(
        "lifespan-composition-root",
        Language.PYTHON,
        _factory(
            "client = httpx.AsyncClient()\nservice = Service(Dao(client))\nreturn App(lifespan=partial(lifespan, client), service=service)",
            "import httpx\nfrom functools import partial\nfrom fastapi import FastAPI as App",
        ),
    ),
    EvaluationCase(
        "closure-lifespan",
        Language.PYTHON,
        _factory(
            "client = httpx.AsyncClient()\nasync def lifespan(app):\n    yield\n    await client.aclose()\nreturn Service(Dao(client))"
        ),
    ),
    EvaluationCase(
        "asynccontextmanager",
        Language.PYTHON,
        _factory(
            "async with httpx.AsyncClient() as client:\n    yield Dao(client)",
            "import httpx\nfrom contextlib import asynccontextmanager",
            signature="@asynccontextmanager\nasync def build():",
        ),
    ),
    EvaluationCase("generator", Language.PYTHON, _factory("client = httpx.AsyncClient()\nyield Dao(client)")),
    EvaluationCase(
        "cached-singleton",
        Language.PYTHON,
        _factory(
            "return Dao(httpx.AsyncClient())",
            "import httpx\nimport functools",
            signature="@functools.cache\ndef build():",
        ),
    ),
    EvaluationCase(
        "passed-to-unknown-function",
        Language.PYTHON,
        _factory("client = httpx.AsyncClient()\nregister(client)\nreturn Dao(client)"),
    ),
    EvaluationCase(
        "wrapper-passed-to-unknown-function",
        Language.PYTHON,
        _factory("dao = Dao(httpx.AsyncClient())\nregistry.add(dao)\nreturn Service(dao)"),
    ),
    EvaluationCase(
        "stored-on-receiver",
        Language.PYTHON,
        _factory("self.client = httpx.AsyncClient()\nreturn Dao(self.client)", signature="def build(self):"),
    ),
    EvaluationCase(
        "rebound-to-other-value",
        Language.PYTHON,
        _factory("client = httpx.AsyncClient()\nclient = shared\nreturn Dao(client)"),
    ),
    EvaluationCase("starred-wrapper-argument", Language.PYTHON, _factory("return Dao(*[httpx.AsyncClient()])")),
    EvaluationCase(
        "local-only-use", Language.PYTHON, _factory("client = httpx.AsyncClient()\nDao(client)\nreturn token")
    ),
    EvaluationCase(
        "vendor-client", Language.PYTHON, _factory("return Dao(AsyncClient())", "from vendor import AsyncClient")
    ),
    EvaluationCase(
        "suppressed",
        Language.PYTHON,
        _factory("return Dao(httpx.AsyncClient())  # sarj-noqa: SARJ577 -- process-lifetime client"),
    ),
)


@pytest.mark.parametrize("case", FACTORY_CASES, ids=tuple(case.case_id for case in FACTORY_CASES))
def test_factory_cases(case: EvaluationCase) -> None:
    findings = NoUnscopedAsyncClientFactory().check(Path("app/service.py"), case.source)
    assert [finding.severity for finding in findings] == (
        [Severity.ERROR] if case.expected is ExpectedOutcome.MATCH else []
    )


def test_factory_reports_each_wrapped_client() -> None:
    source = _factory("first = httpx.AsyncClient()\nsecond = httpx.Client()\nreturn Service(Dao(first), Dao(second))")
    findings = NoUnscopedAsyncClientFactory().check(Path("app/service.py"), source)
    assert [(finding.line, finding.col) for finding in findings] == [(9, 13), (10, 14)]


def test_factory_findings_skip_test_helpers() -> None:
    source = _factory("return Dao(httpx.AsyncClient(transport=httpx.MockTransport(handler)))")
    assert NoUnscopedAsyncClientFactory().check(Path("tests/test_service.py"), source) == []


def _write_project(root: Path, files: dict[str, str]) -> list[Path]:
    (root / "pyproject.toml").write_text("[project]\nname = 'example'\nversion = '0.1.0'\n")
    paths: list[Path] = []
    for relative, source in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        paths.append(path)
    return paths


@pytest.mark.parametrize(
    ("dao_source", "expected"),
    [
        pytest.param(
            "import abc\nclass Base(abc.ABC):\n    pass\nclass Dao(Base):\n    def __init__(self, client):\n        self.client = client\n",
            [("app/factory.py", 4)],
            id="inert-imported-wrapper",
        ),
        pytest.param(
            "class Dao:\n    def __init__(self, client):\n        self.client = client\n    async def aclose(self):\n        await self.client.aclose()\n",
            [],
            id="imported-wrapper-owns-closure",
        ),
        pytest.param(
            "from app.base import Closing\nclass Dao(Closing):\n    def __init__(self, client):\n        self.client = client\n",
            [],
            id="imported-base-owns-closure",
        ),
    ],
)
def test_wrappers_resolve_across_modules(tmp_path: Path, dao_source: str, expected: list[tuple[str, int]]) -> None:
    paths = _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/base.py": "class Closing:\n    def close(self):\n        pass\n",
            "app/dao.py": dao_source,
            "app/models/__init__.py": "from app.dao import Dao\n",
            "app/factory.py": "import httpx\nfrom app.models import Dao\ndef build():\n    return Dao(httpx.AsyncClient())\n",
        },
    )
    findings = analyze([NoUnscopedAsyncClientFactory.id], paths)
    assert [(finding.path.relative_to(tmp_path).as_posix(), finding.line) for finding in findings] == expected


@pytest.mark.parametrize(
    ("factory", "build", "expected"),
    [
        pytest.param(
            "def make(timeout):\n    return httpx.AsyncClient(timeout=timeout)\n",
            "return Dao(make(1))",
            1,
            id="imported",
        ),
        pytest.param(
            'def make():\n    """Open a client."""\n    return httpx.Client()\n',
            "return Dao(make())",
            1,
            id="docstring",
        ),
        pytest.param(
            "def make():\n    return httpx.AsyncClient()\n", "return Dao(net.make())", 1, id="module-attribute"
        ),
        pytest.param("def make():\n    return httpx.AsyncClient()\n", "return make()", 0, id="returned-bare"),
        pytest.param(
            "def make():\n    return httpx.AsyncClient()\n",
            "client = make()\n    register(client.aclose)\n    return Dao(client)",
            0,
            id="closed-by-caller",
        ),
        pytest.param("def make():\n    return httpx.AsyncClient()\n", "return Dao(make)", 0, id="factory-injected"),
        pytest.param("@cache\ndef make():\n    return httpx.AsyncClient()\n", "return Dao(make())", 0, id="cached"),
        pytest.param("async def make():\n    return httpx.AsyncClient()\n", "return Dao(make())", 0, id="coroutine"),
        pytest.param(
            "def make(httpx):\n    return httpx.AsyncClient()\n", "return Dao(make(fake))", 0, id="shadowed-client"
        ),
        pytest.param("def make():\n    return httpx.Timeout(1)\n", "return Dao(make())", 0, id="not-a-client"),
        pytest.param(
            "def make():\n    return httpx.AsyncClient()\nmake = shared\n", "return Dao(make())", 0, id="rebound"
        ),
        pytest.param(
            "httpx = fake\ndef make():\n    return httpx.AsyncClient()\n", "return Dao(make())", 0, id="patched-module"
        ),
    ],
)
def test_client_factories_resolve_across_modules(tmp_path: Path, factory: str, build: str, expected: int) -> None:
    paths = _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/net.py": f"import httpx\nfrom functools import cache\n{factory}",
            "app/http/__init__.py": "from app.net import make\n",
            "app/factory.py": (
                "import httpx\nimport app.net as net\nfrom app.http import make\n"
                f"class Dao:\n    def __init__(self, client):\n        self.client = client\ndef build():\n    {build}\n"
            ),
        },
    )
    assert [finding.path.name for finding in analyze([NoUnscopedAsyncClientFactory.id], paths)] == [
        "factory.py"
    ] * expected


@pytest.mark.parametrize(("base", "count"), [("Protocol[T]", 0), ("Protocol", 0), ("ABC", 0), ("Generic[T]", 1)])
def test_packaged_classmethod_receiver_skips_abstract_bases(tmp_path: Path, base: str, count: int) -> None:
    paths = _write_project(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/dao.py": _receiver_factory(bases=f"({base})").replace("Generic,", "Generic, Protocol,"),
        },
    )
    assert len(analyze([NoUnscopedAsyncClientFactory.id], paths)) == count


def test_constructor_allocations_stay_with_sarj549(tmp_path: Path) -> None:
    path = tmp_path / "service.py"
    path.write_text(
        "import httpx\nclass Service:\n    def __init__(self):\n        self.client = httpx.AsyncClient()\n"
        "def build():\n    return Service(httpx.AsyncClient())\n"
    )
    findings = analyze([NoAsyncClientInConstructor.id, NoUnscopedAsyncClientFactory.id], [path])
    assert [(finding.code, finding.line) for finding in findings] == [("SARJ549", 4), ("SARJ577", 6)]


def test_error_policy_has_no_unsafe_autofix() -> None:
    documentation = NoUnscopedAsyncClientFactory.documentation
    assert documentation is not None
    assert documentation.default_level is Severity.ERROR
    assert documentation.autofix is AutofixPolicy.NONE


def test_documented_examples() -> None:
    verify_native_rule(NoUnscopedAsyncClientFactory, analyze)
