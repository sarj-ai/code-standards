from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

from sarj_python_lint.__main__ import analyze, main
from sarj_python_lint.rule_base import Severity, is_suppressed
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.require_precise_factory_signature import RequirePreciseFactorySignature


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


_PREFIX = "from collections.abc import Callable\nclass Result: pass\n"
_PARTIAL_PREFIX = "from functools import partial\nclass Result: pass\n"
_PARTIAL_SOURCE = _PARTIAL_PREFIX + "def build(factory: partial[Result]):\n    return factory(size=4)\n"
_RETAINED = _PREFIX + (
    "class Service:\n"
    "    def __init__(self, factory: Callable[..., Result]) -> None:\n"
    "        self._factory: Callable[..., Result] = factory\n"
    "    def start(self):\n"
    "        return self._factory(size=4)\n"
)
_CASES = (
    EvaluationCase(
        "fixed-keyword",
        Language.PYTHON,
        _PREFIX + "def build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "async",
        Language.PYTHON,
        _PREFIX + "async def build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "default-constructor",
        Language.PYTHON,
        _PREFIX + "def build(factory: Callable[..., Result] = Result):\n    return factory(size=4)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "typing-alias",
        Language.PYTHON,
        "from typing import Callable as Factory\nclass Result: pass\ndef build(factory: Factory[..., Result]):\n    return factory(size=4)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "qualified",
        Language.PYTHON,
        "import collections.abc as contracts\nclass Result: pass\ndef build(factory: contracts.Callable[..., Result]):\n    return factory(size=4)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "multiple-calls",
        Language.PYTHON,
        _PREFIX + "def build(factory: Callable[..., Result]):\n    factory(size=4)\n    return factory(size=5)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "callable-walrus-in-function-default",
        Language.PYTHON,
        _PREFIX
        + "class Marker:\n    @classmethod\n    def __class_getitem__(cls, item):\n        return object\ndef configure(unused=(Callable := Marker)):\n    pass\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "callable-namespace-walrus-in-function-default",
        Language.PYTHON,
        "import typing as contracts\nclass Result: pass\nclass Marker:\n    Callable = list\ndef configure(unused=(contracts := Marker)):\n    pass\ndef build(factory: contracts.Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "unrelated-default-walrus",
        Language.PYTHON,
        _PREFIX
        + "def configure(unused=(record := None)):\n    pass\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "exact", Language.PYTHON, _PREFIX + "def build(factory: Callable[[int], Result]):\n    return factory(4)\n"
    ),
    EvaluationCase(
        "constructor-type", Language.PYTHON, _PREFIX + "def build(factory: type[Result]):\n    return factory(size=4)\n"
    ),
    EvaluationCase(
        "positional-only",
        Language.PYTHON,
        _PREFIX + "def build(factory: Callable[..., Result]):\n    return factory(4)\n",
    ),
    EvaluationCase(
        "no-arguments", Language.PYTHON, _PREFIX + "def build(factory: Callable[..., Result]):\n    return factory()\n"
    ),
    EvaluationCase(
        "unpacking",
        Language.PYTHON,
        _PREFIX + "def build(factory: Callable[..., Result], options):\n    return factory(size=4, **options)\n",
    ),
    EvaluationCase(
        "starred",
        Language.PYTHON,
        _PREFIX + "def build(factory: Callable[..., Result], args):\n    return factory(*args, size=4)\n",
    ),
    EvaluationCase(
        "mixed-dynamic",
        Language.PYTHON,
        _PREFIX
        + "def build(factory: Callable[..., Result], options):\n    factory(size=4)\n    return factory(**options)\n",
    ),
    EvaluationCase(
        "forwarded",
        Language.PYTHON,
        _PREFIX + "def build(factory: Callable[..., Result]):\n    register(factory)\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "returned", Language.PYTHON, _PREFIX + "def build(factory: Callable[..., Result]):\n    return factory\n"
    ),
    EvaluationCase(
        "nested-capture",
        Language.PYTHON,
        _PREFIX
        + "def build(factory: Callable[..., Result]):\n    def inner():\n        return factory(size=4)\n    return inner\n",
    ),
    EvaluationCase(
        "nested-shadow",
        Language.PYTHON,
        _PREFIX
        + "def build(factory: Callable[..., Result]):\n    def inner(factory):\n        return factory(size=4)\n    return inner\n",
    ),
    EvaluationCase(
        "rebound",
        Language.PYTHON,
        _PREFIX + "def build(factory: Callable[..., Result]):\n    factory = Result\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "exception-binding",
        Language.PYTHON,
        _PREFIX
        + "def build(factory: Callable[..., Result]):\n    try:\n        pass\n    except Exception as factory:\n        return factory(size=4)\n",
    ),
    EvaluationCase(
        "pattern-binding",
        Language.PYTHON,
        _PREFIX
        + "def build(factory: Callable[..., Result], other):\n    match other:\n        case factory:\n            return factory(size=4)\n",
    ),
    EvaluationCase(
        "unknown-result",
        Language.PYTHON,
        "from collections.abc import Callable\ndef build(factory: Callable[..., External]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "builtin-result",
        Language.PYTHON,
        "from collections.abc import Callable\ndef build(factory: Callable[..., str]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "rebound-class",
        Language.PYTHON,
        _PREFIX + "Result = external\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "deleted-class",
        Language.PYTHON,
        _PREFIX + "del Result\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "duplicate-class",
        Language.PYTHON,
        _PREFIX + "class Result: pass\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "shadowed-callable",
        Language.PYTHON,
        _PREFIX + "Callable = custom\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "pattern-captured-callable",
        Language.PYTHON,
        _PREFIX
        + "match source:\n    case Callable:\n        pass\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "pattern-captured-typing-namespace",
        Language.PYTHON,
        "import typing\nclass Result: pass\nmatch source:\n    case typing:\n        pass\ndef build(factory: typing.Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "exception-captured-callable",
        Language.PYTHON,
        _PREFIX
        + "try:\n    action()\nexcept Exception as Callable:\n    pass\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "star-captured-callable",
        Language.PYTHON,
        _PREFIX
        + "match source:\n    case [*Callable]:\n        pass\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "mapping-captured-callable",
        Language.PYTHON,
        _PREFIX
        + "match source:\n    case {**Callable}:\n        pass\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "wildcard",
        Language.PYTHON,
        _PREFIX + "from custom import *\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "decorated",
        Language.PYTHON,
        _PREFIX + "@adapter\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "string-annotation",
        Language.PYTHON,
        _PREFIX + 'def build(factory: "Callable[..., Result]"):\n    return factory(size=4)\n',
    ),
    EvaluationCase(
        "paramspec",
        Language.PYTHON,
        _PREFIX + "def build[P](factory: Callable[P, Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "late-class",
        Language.PYTHON,
        "from collections.abc import Callable\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\nclass Result: pass\n",
    ),
    EvaluationCase("malformed", Language.PYTHON, "def build(:\n"),
    EvaluationCase(
        "global-callable-writer",
        Language.PYTHON,
        _PREFIX
        + "class Marker:\n    @classmethod\n    def __class_getitem__(cls, item):\n        return object\ndef configure():\n    global Callable\n    Callable = Marker\nconfigure()\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "global-callable-read-only",
        Language.PYTHON,
        _PREFIX
        + "def configure():\n    global Callable\n    return Callable\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "unrelated-global-writer",
        Language.PYTHON,
        _PREFIX
        + "def configure():\n    global other\n    other = None\ndef build(factory: Callable[..., Result]):\n    return factory(size=4)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("partial-fixed-keyword", Language.PYTHON, _PARTIAL_SOURCE, ExpectedOutcome.MATCH),
    EvaluationCase(
        "partial-alias-async",
        Language.PYTHON,
        "from functools import partial as Factory\nclass Result: pass\nasync def build(factory: Factory[Result]):\n    return factory(size=4)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "partial-qualified",
        Language.PYTHON,
        "import functools as factories\nclass Result: pass\ndef build(factory: factories.partial[Result]):\n    return factory(size=4)\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "partial-other-import",
        Language.PYTHON,
        _PARTIAL_SOURCE.replace("from functools", "from custom"),
    ),
    EvaluationCase(
        "partial-mutated-namespace",
        Language.PYTHON,
        "import functools\nclass Result: pass\nfunctools.partial = custom\ndef build(factory: functools.partial[Result]):\n    return factory(size=4)\n",
    ),
    EvaluationCase(
        "partial-annotation-arity",
        Language.PYTHON,
        _PARTIAL_SOURCE.replace("partial[Result]", "partial[Result, Result]"),
    ),
)
_PARTIAL_EXCLUSIONS = tuple(
    case
    for case in _CASES
    if case.case_id
    in {
        "positional-only",
        "unpacking",
        "starred",
        "forwarded",
        "nested-capture",
        "rebound",
        "rebound-class",
        "shadowed-callable",
        "decorated",
        "string-annotation",
        "callable-walrus-in-function-default",
        "pattern-captured-callable",
        "global-callable-writer",
    }
)


def _check(source: str, path: Path = Path("app/service.py")) -> list[Diagnostic]:
    return RequirePreciseFactorySignature().check(path, source)


@pytest.mark.parametrize(
    "source",
    [_RETAINED, _RETAINED.replace(_PREFIX, _PARTIAL_PREFIX).replace("Callable[..., Result]", "partial[Result]")],
    ids=("callable", "partial"),
)
def test_constructor_retained_factory(source: str) -> None:
    findings = _check(source)
    assert len(findings) == 1
    assert (findings[0].code, findings[0].line, findings[0].severity) == ("SARJ473", 4, Severity.WARNING)
    assert "`factory`" in findings[0].message


@pytest.mark.parametrize(
    "source",
    [
        _RETAINED.replace("_factory", "factory_"),
        _RETAINED.replace("self._factory(size=4)", "self._factory(4)"),
        _RETAINED.replace("self._factory(size=4)", "self._factory(**options)"),
        _RETAINED + "    def expose(self):\n        return self._factory\n",
        _RETAINED + "    def swap(self, other):\n        self._factory = other\n",
        _RETAINED + "def peek(service):\n    return service._factory(size=1)\n",
        _RETAINED.replace("Callable[..., Result]", "Callable[[int], Result]"),
        _RETAINED.replace("Callable[..., Result]", "Callable[..., str]"),
        _RETAINED.replace(" = factory\n", " = factory\n        register(factory)\n"),
        _RETAINED.replace("self._factory(size=4)", "self._factory(*args, size=4)"),
        _RETAINED + "    def clear(self):\n        del self._factory\n",
        _RETAINED + '    def reflect(self):\n        return getattr(self, "_factory")\n',
        _RETAINED.replace("self._factory(size=4)", "lambda: self._factory(size=4)"),
        _RETAINED.replace("self._factory(size=4)", "[self._factory(size=item) for item in items]"),
        _RETAINED.replace("        return self._factory(size=4)\n", "        pass\n"),
        _RETAINED.replace("class Service:", "@decorate\nclass Service:"),
        _RETAINED.replace("class Service:", "class Service[T]:"),
        _RETAINED.replace("    def __init__", "    @decorate\n    def __init__"),
        _RETAINED.replace("    def __init__", "    async def __init__"),
        _RETAINED + "    def __init__(self):\n        pass\n",
        _RETAINED.replace("        self._factory:", "        if enabled:\n            self._factory:"),
        _RETAINED.replace(" = factory\n", " = factory\n        factory = Result\n"),
    ],
    ids=(
        "public-field",
        "positional-call",
        "keyword-unpacking",
        "escaped",
        "reassigned-field",
        "external-call",
        "precise-callable",
        "unowned-result",
        "reused-parameter",
        "positional-unpacking",
        "deleted-field",
        "reflection",
        "lambda",
        "comprehension",
        "unused-field",
        "decorated-class",
        "generic-class",
        "decorated-constructor",
        "async-constructor",
        "duplicate-constructor",
        "conditional-assignment",
        "rebound-parameter",
    ),
)
def test_ignores_unsafe_constructor_retention(source: str) -> None:
    assert _check(source) == []


def test_constructor_retention_excluded_path() -> None:
    assert _check(_RETAINED, Path("tests/test_service.py")) == []


@pytest.mark.parametrize("case", _CASES, ids=tuple(case.case_id for case in _CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = _check(case.source)
    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)
    assert len(findings) <= 1
    assert all(item.severity is Severity.WARNING for item in findings)


@pytest.mark.parametrize(
    "case",
    _PARTIAL_EXCLUSIONS,
    ids=tuple(case.case_id for case in _PARTIAL_EXCLUSIONS),
)
def test_partial_preserves_shared_exclusions(case: EvaluationCase) -> None:
    source = (
        case.source.replace(_PREFIX, _PARTIAL_PREFIX)
        .replace("Callable[..., Result]", "partial[Result]")
        .replace("Callable", "partial")
    )
    assert _check(source) == []


@pytest.mark.parametrize("result", ["str", "External", "list[Result]", "Result | None"])
def test_partial_requires_owned_result(result: str) -> None:
    assert _check(_PARTIAL_SOURCE.replace("partial[Result]", f"partial[{result}]")) == []


@pytest.mark.parametrize("path", ["tests/test_factory.py", "app/fakes/service.py", "app/generated/client.py"])
@pytest.mark.parametrize("source", [_CASES[0].source, _PARTIAL_SOURCE], ids=("callable", "partial"))
def test_excluded_paths(path: str, source: str) -> None:
    assert _check(source, Path(path)) == []


@pytest.mark.parametrize("source", [_CASES[0].source, _PARTIAL_SOURCE], ids=("callable", "partial"))
def test_exact_suppression(source: str) -> None:
    source = source.replace("):\n", "):  # sarj-noqa: SARJ473 -- intentionally dynamic plugin contract.\n")
    findings = _check(source)
    assert len(findings) == 1
    assert is_suppressed(source.splitlines(), findings[0].line, findings[0].code)


@pytest.mark.parametrize("mutation", ["", "Result = external\n", "del Result\n"])
@pytest.mark.parametrize("carrier", ["Callable[..., Result]", "partial[Result]"])
def test_imported_owned_result(tmp_path: Path, mutation: str, carrier: str) -> None:
    root = tmp_path / "project"
    package = root / "app"
    package.mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname='example'\nversion='0.1.0'\n")
    (package / "__init__.py").write_text("")
    definition = package / "result.py"
    service = package / "service.py"
    definition.write_text(f"class Result: pass\n{mutation}")
    service.write_text(
        f"from collections.abc import Callable\nfrom functools import partial\nfrom app.result import Result\ndef build(factory: {carrier}):\n    return factory(size=4)\n"
    )
    sources = {path: path.read_text() for path in (definition, service)}
    rule = RequirePreciseFactorySignature()
    rule.prepare(ProjectIndexSet.build(list(sources), sources))
    assert bool(rule.check(service, sources[service])) is (not mutation)


@pytest.mark.parametrize(
    ("import_source", "result_annotation", "capture"),
    [
        ("from app.result import Result", "Result", "match source:\n    case Result:\n        pass\n"),
        ("from app.result import Result", "Result", "try:\n    action()\nexcept Exception as Result:\n    pass\n"),
        ("import app.result as models", "models.Result", "match source:\n    case models:\n        pass\n"),
        ("import app.result as models", "models.Result", "try:\n    action()\nexcept Exception as models:\n    pass\n"),
        ("from app.result import Result", "Result", "def configure(unused=(Result := object)):\n    pass\n"),
        (
            "import app.result as models",
            "models.Result",
            "class Marker:\n    Result = str\ndef configure(unused=(models := Marker)):\n    pass\n",
        ),
    ],
)
def test_imported_owned_result_capture(
    tmp_path: Path, import_source: str, result_annotation: str, capture: str
) -> None:
    root = tmp_path / "project"
    package = root / "app"
    package.mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname='example'\nversion='0.1.0'\n")
    (package / "__init__.py").write_text("")
    definition = package / "result.py"
    service = package / "service.py"
    definition.write_text("class Result: pass\n")
    service.write_text(
        f"from collections.abc import Callable\n{import_source}\n{capture}def build(factory: Callable[..., {result_annotation}]):\n    return factory(size=4)\n"
    )
    sources = {path: path.read_text() for path in (definition, service)}
    rule = RequirePreciseFactorySignature()
    rule.prepare(ProjectIndexSet.build(list(sources), sources))
    assert rule.check(service, sources[service]) == []


_COMMAND = "def command(tool: str, *args: str, capture: bool = False) -> str: ...\n"
_DEFAULT = "from collections.abc import Callable\n" + _COMMAND
_RUN = "def version(run: Callable[..., str] = command) -> str:\n    return run('git')\n"


@pytest.mark.parametrize(
    "source",
    [
        _DEFAULT + _RUN,
        _DEFAULT
        + "def version(tag, /, *, run: Callable[..., str] = command) -> str:\n    return publish(tag, run=run)\n",
        _DEFAULT + "class Release:\n    async def version(self, run: Callable[..., str] = command) -> str: ...\n",
        _DEFAULT + "def version(run: Callable[..., list[str]] = command): ...\n",
        _DEFAULT.replace("def command", "async def command") + _RUN,
        _DEFAULT + _RUN + "def other():\n    command = 1\n    return command\n",
    ],
    ids=("called", "forwarded", "method", "container-result", "async-default", "local-name-elsewhere"),
)
def test_known_default_function(source: str) -> None:
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR
    assert "`run` defaults to `command`" in finding.message


def test_ignores_unknown_default(subtests: pytest.Subtests) -> None:
    sources = {
        "precise": _DEFAULT + _RUN.replace("Callable[..., str]", "Callable[[str], str]"),
        "no-default": _DEFAULT + _RUN.replace(" = command", ""),
        "lambda": _DEFAULT + _RUN.replace("= command", "= lambda tool: tool"),
        "optional": _DEFAULT + _RUN.replace("Callable[..., str] = command", "Callable[..., str] | None = None"),
        "decorated-default": _DEFAULT.replace("def command", "@traced\ndef command") + _RUN,
        "generic-default": _DEFAULT.replace("def command", "def command[T]") + _RUN,
        "opaque-default": _DEFAULT.replace("capture: bool = False", "**options: str") + _RUN,
        "rebound-default": _DEFAULT + "command = other\n" + _RUN,
        "conditional-default": _DEFAULT + "if fast:\n    def command(): ...\n" + _RUN,
        "enclosing-parameter": _DEFAULT + "def outer(command):\n    " + _RUN.replace("\n    ", "\n        "),
        "class-attribute": _DEFAULT
        + "class Release:\n    command = other\n    "
        + _RUN.replace("\n    ", "\n        "),
        "third-party-default": "from collections.abc import Callable\nimport uvicorn\ndef main(serve: Callable[..., None] = uvicorn.run): ...\n",
    }
    for name, source in sources.items():
        with subtests.test(name):
            assert _check(source) == []


_FIELD = "from collections.abc import Callable\nfrom dataclasses import dataclass\n"
_STARTUP = "@dataclass(frozen=True)\nclass Startup:\n    dial: Callable[..., str]\n"


@pytest.mark.parametrize(
    "source",
    [
        _FIELD + _STARTUP,
        _FIELD + _STARTUP.replace("(frozen=True)", ""),
        "import collections.abc as abc\nimport dataclasses\n"
        + _STARTUP.replace("@dataclass", "@dataclasses.dataclass").replace("Callable", "abc.Callable"),
        _FIELD + _STARTUP.replace("..., str", "..., Awaitable[None]"),
        _FIELD + _STARTUP.replace("str]", "str] = connect"),
    ],
    ids=("configured", "bare", "module-attributes", "awaitable-result", "with-default"),
)
def test_dataclass_field(source: str) -> None:
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR
    assert "Field `dial` of dataclass `Startup` accepts any arguments" in finding.message


def test_ignores_other_class_fields(subtests: pytest.Subtests) -> None:
    sources = {
        "precise": _FIELD + _STARTUP.replace("..., str", "[str], str"),
        "opaque-result": _FIELD + _STARTUP.replace("..., str", "..., object"),
        "opaque-any": "from typing import Any\n" + _FIELD + _STARTUP.replace("..., str", "..., Any"),
        "optional": _FIELD + _STARTUP.replace("str]", "str] | None"),
        "registry": _FIELD + _STARTUP.replace("Callable[..., str]", "dict[str, Callable[..., str]]"),
        "partial": _FIELD + "from functools import partial\n" + _STARTUP.replace("Callable[..., str]", "partial[str]"),
        "not-a-dataclass": _FIELD + _STARTUP.replace("@dataclass(frozen=True)\n", ""),
        "other-decorator": _FIELD + "from app import dataclass\n" + _STARTUP,
        "other-callable": _FIELD + "from app import Callable\n" + _STARTUP,
        "forwards-positional": _FIELD + _STARTUP + "    def run(self, args): return self.dial(*args)\n",
        "forwards-keywords": _FIELD + _STARTUP + "def run(job, options): return job.dial(**options)\n",
    }
    for name, source in sources.items():
        with subtests.test(name):
            assert _check(source) == []


@pytest.mark.parametrize(
    ("statement", "default"),
    [
        ("from app.common import command", "command"),
        ("import app.common as shared", "shared.command"),
    ],
    ids=("name", "module-attribute"),
)
@pytest.mark.parametrize("definition", [_COMMAND, "from vendor import command\n"], ids=("function", "re-export"))
def test_imported_default_function(tmp_path: Path, statement: str, default: str, definition: str) -> None:
    package = tmp_path / "project" / "app"
    package.mkdir(parents=True)
    (package.parent / "pyproject.toml").write_text("[project]\nname='example'\nversion='0.1.0'\n")
    (package / "__init__.py").write_text("")
    common, service = package / "common.py", package / "service.py"
    common.write_text(definition)
    service.write_text(
        f"from collections.abc import Callable\n{statement}\ndef version(run: Callable[..., str] = {default}): ...\n"
    )
    sources = {path: path.read_text() for path in (common, service)}
    rule = RequirePreciseFactorySignature()
    rule.prepare(ProjectIndexSet.build(list(sources), sources))
    assert bool(rule.check(service, sources[service])) is (definition == _COMMAND)


@pytest.mark.parametrize("source", [_CASES[0].source, _PARTIAL_SOURCE], ids=("callable", "partial"))
def test_cli_and_interactions_are_stable(tmp_path: Path, capsys: pytest.CaptureFixture[str], source: str) -> None:
    path = tmp_path / "service.py"
    path.write_text(source)
    rules = [
        RequirePreciseFactorySignature.id,
        "no-unused-underscored-keyword-parameter",
        "no-nullable-dependency-fallback",
    ]
    assert analyze(rules, [path]) == analyze(list(reversed(rules)), [path])
    assert [finding.code for finding in analyze(rules, [path])] == ["SARJ473"]
    assert main(["check", "--rule", RequirePreciseFactorySignature.id, str(path)]) == 0
    assert "SARJ473" in capsys.readouterr().out


def test_native_partial_erases_keyword_contract() -> None:
    @dataclass(frozen=True, slots=True, kw_only=True)
    class Result:
        size: int

    def build(factory: partial[Result]) -> Result:
        return factory(szie=4)

    factory = partial(Result)
    assert factory(size=4).size == 4
    with pytest.raises(TypeError, match="unexpected keyword argument 'szie'"):
        build(factory)
