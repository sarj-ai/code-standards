from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.no_nullable_collaborator import NoNullableCollaborator


_TYPES = (
    "from abc import ABC, abstractmethod\nfrom dataclasses import dataclass\nfrom enum import StrEnum\n"
    "from attrs import define as _define\nfrom pydantic import BaseModel\n\n"
    "class Canary(ABC):\n    @abstractmethod\n    async def run(self) -> None: ...\n\n"
    "class CanaryService(Canary):\n    async def run(self) -> None: ...\n\n"
    "class Settings(BaseModel):\n    def url(self) -> str: ...\n\n"
    "class _Value(BaseModel): ...\n\n"
    "@_define\nclass Reply:\n    def to_dict(self) -> dict: ...\n\n"
    "class Definition(_Value):\n    def matches(self) -> bool: ...\n\n"
    "class Pending:\n    @staticmethod\n    def start() -> Pending | None: ...\n    async def take(self) -> bytes: ...\n\n"
    "@dataclass\nclass Window:\n    def contains(self) -> bool: ...\n\n"
    "class Mode(StrEnum):\n    ON = 'on'\n\n"
    "class Holder:\n    name: str\n"
)


def _check(tmp_path: Path, signature: str) -> list[str]:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "types.py").write_text(_TYPES)
    target = package / "factory.py"
    target.write_text(
        "from typing import Annotated, Literal, Optional, Union\n"
        "from app.types import Canary, CanaryService, Definition, Holder, Mode, Pending, Reply, Settings, Window\n\n"
        f"def build({signature}) -> None: ...\n"
    )
    findings = analyze([NoNullableCollaborator.id], [target, package / "types.py"])
    assert {finding.severity for finding in findings} <= {Severity.ERROR}
    return [finding.message for finding in findings]


@pytest.mark.parametrize(
    ("signature", "count"),
    [
        ("service: Canary | None = None", 1),
        ("service: None | CanaryService", 1),
        ("service: Optional[CanaryService]", 1),
        ("service: Union[CanaryService, None]", 1),
        ("service: Union[None, CanaryService]", 1),
        ("service: Union[CanaryService, Literal[Mode.ON]]", 1),
        ("service: Annotated[CanaryService | None, 'dep']", 1),
        ("service: Annotated[Optional[CanaryService], 'dep']", 1),
        ("service: CanaryService", 0),
        ("service: CanaryService | Literal[Mode.ON]", 1),
        ("service: Literal[Mode.ON] | Canary", 1),
        ("service: CanaryService | Literal['off']", 0),
        ("definition: Definition | None", 0),
        ("pending: Pending | None", 0),
        ("reply: Reply | None", 0),
        ("settings: Settings | None", 0),
        ("window: Window | None", 0),
        ("mode: Mode | None", 0),
        ("holder: Holder | None", 0),
        ("name: str | None", 0),
    ],
)
def test_nullable_collaborators(tmp_path: Path, signature: str, count: int) -> None:
    assert len(_check(tmp_path, signature)) == count


def test_names_the_sentinel(tmp_path: Path) -> None:
    assert (
        "accepts the sentinel `Mode.ON` for collaborator `Canary`"
        in _check(tmp_path, "service: Canary | Literal[Mode.ON]")[0]
    )


def test_skips_lazily_filled_constructor_parameters(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "types.py").write_text(_TYPES)
    target = package / "models.py"
    target.write_text(
        "from app.types import Canary\n\n"
        "class Models:\n"
        "    def __init__(self, canary: Canary | None = None, other: Canary | None = None) -> None:\n"
        "        self._canary = canary\n        self._other = other\n\n"
        "    def canary(self) -> Canary:\n        self._canary = self._canary or load()\n        return self._canary\n"
    )
    findings = analyze([NoNullableCollaborator.id], [target, package / "types.py"])
    assert [finding.message.split("`")[1] for finding in findings] == ["other"]


def test_skips_annotated_lazy_parameter_and_optional_self_factory(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\n")
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "types.py").write_text(
        _TYPES
        + "\nfrom typing import Optional, Self\n\n"
        + "class OptionalFactory:\n"
        + "    @classmethod\n"
        + "    def try_open(cls) -> Optional[Self]: ...\n"
        + "    async def take(self) -> bytes: ...\n"
    )
    target = package / "models.py"
    target.write_text(
        "from app.types import Canary, OptionalFactory\n\n"
        "class Models:\n"
        "    def __init__(self, canary: Canary | None = None, factory: OptionalFactory | None = None) -> None:\n"
        "        self._canary: Canary | None = canary\n"
        "        self._factory = factory\n\n"
        "    def canary(self) -> Canary:\n"
        "        self._canary: Canary | None = self._canary or load()\n"
        "        return self._canary\n"
    )
    assert analyze([NoNullableCollaborator.id], [target, package / "types.py"]) == []


_SWEEPER = """\
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Literal, Optional, Protocol

type Finish = Callable[[], Awaitable[None]]
OldFinish = Callable[[], None]


class Mode(StrEnum):
    OFF = "off"


class Finisher(Protocol):
    async def __call__(self) -> None: ...


class Recorder(Protocol):
    def __call__(self) -> None: ...
    def total(self) -> int: ...


class Sweeper:
    def __init__(self, queue: str, {parameter}) -> None:
        self._on_finished = on_finished
{method}
"""
_CREATES = """\
import functools
from functools import partial

from app import finishing
from app.finishing import announce, finisher
from app.sweeper import Sweeper


def create(queue, given, options, enabled):
    {before}
    return Sweeper({arguments})
"""


def _check_function(
    tmp_path: Path,
    *,
    parameter: str = "on_finished: Callable[[], Awaitable[None]] | None",
    method: str = "",
    before: str = "pass",
    arguments: str = "queue, announce",
    rest: str = "",
    creates_in: str = "app/main.py",
) -> list[Diagnostic]:
    files = {
        "pyproject.toml": "[project]\nname = 'app'\n",
        "app/__init__.py": "",
        "app/finishing.py": "async def announce(): ...\n\n\ndef finisher(enabled): ...\n\n\nlater = None\n",
        "app/sweeper.py": _SWEEPER.format(parameter=parameter, method=method),
        "tests/test_sweeper.py": "from app.sweeper import Sweeper\n\n\ndef test_sweeper():\n    Sweeper('q', None)\n",
        creates_in: _CREATES.format(before=before, arguments=arguments) + rest,
    }
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    return analyze([NoNullableCollaborator.id], [tmp_path / name for name in files if name.endswith(".py")])


@pytest.mark.parametrize(
    ("before", "arguments"),
    [
        pytest.param("pass", "queue, announce", id="imported"),
        pytest.param("pass", "queue, on_finished=announce", id="keyword"),
        pytest.param("pass", "queue, lambda: None", id="lambda"),
        pytest.param("pass", "queue, partial(announce)", id="partial"),
        pytest.param("pass", "queue, functools.partial(announce)", id="qualified-partial"),
        pytest.param("done = partial(announce)", "queue, done", id="local-partial"),
        pytest.param("done: object = partial(announce)", "queue, done", id="annotated-local"),
        pytest.param("async def done(): ...", "queue, done", id="nested-function"),
    ],
)
def test_warns_when_production_always_passes_a_function(tmp_path: Path, before: str, arguments: str) -> None:
    [finding] = _check_function(tmp_path, before=before, arguments=arguments)
    assert finding.severity is Severity.WARNING
    assert finding.message.startswith(
        "`on_finished` accepts None, but outside tests every `Sweeper` is created with a function;"
    )


@pytest.mark.parametrize(
    "parameter",
    [
        "on_finished: None | Callable[[], None]",
        "on_finished: Optional[Callable[[], None]]",
        "on_finished: Finish | None",
        "on_finished: OldFinish | None",
        "on_finished: Finisher | None",
        "on_finished: Finisher | Literal[Mode.OFF]",
    ],
)
def test_reads_every_way_to_write_a_function_type(tmp_path: Path, parameter: str) -> None:
    assert len(_check_function(tmp_path, parameter=parameter)) == 1


@pytest.mark.parametrize(
    ("before", "arguments"),
    [
        pytest.param("pass", "queue, given", id="passed-on"),
        pytest.param("pass", "queue, queue.announce", id="bound-method"),
        pytest.param("pass", "queue, finisher(enabled)", id="built"),
        pytest.param("pass", "queue, announce if enabled else None", id="conditional"),
        pytest.param("pass", "queue, finishing.later", id="module-attribute"),
        pytest.param("pass", "queue, **options", id="unpacked-keywords"),
        pytest.param("pass", "*options", id="unpacked-arguments"),
        pytest.param("done = None; done = partial(announce)", "queue, done", id="bound-twice"),
        pytest.param("announce = given", "queue, announce", id="shadowed-import"),
        pytest.param("done, other = given", "queue, done", id="unpacked-local"),
        pytest.param("@given\n    def done(): ...", "queue, done", id="decorated"),
    ],
)
def test_ignores_an_argument_that_may_be_absent(tmp_path: Path, before: str, arguments: str) -> None:
    assert _check_function(tmp_path, before=before, arguments=arguments) == []


@pytest.mark.parametrize(
    "rest",
    [
        pytest.param("\n\ndef command():\n    return Sweeper('q', None)\n", id="another-call-passes-none"),
        pytest.param("\n\nKINDS = [Sweeper]\n", id="class-used-as-a-value"),
        pytest.param("\n\nclass Other(Sweeper): ...\n", id="subclass"),
    ],
)
def test_ignores_a_class_that_may_be_created_without_the_function(tmp_path: Path, rest: str) -> None:
    assert _check_function(tmp_path, rest=rest) == []


@pytest.mark.parametrize(
    ("parameter", "method"),
    [
        pytest.param("on_finished: Callable[[], None]", "", id="required"),
        pytest.param("on_finished: Callable[[], None] | None = None", "", id="default-belongs-to-sarj468"),
        pytest.param("on_finished: str | None", "", id="not-a-function"),
        pytest.param("on_finished: Mode | None", "", id="enum"),
        pytest.param(
            "on_finished: Callable[[], None] | None",
            "\n    def listen(self, done) -> None:\n        self._on_finished = done\n",
            id="filled-later",
        ),
        pytest.param(
            "on_finished: Callable[[], None] | None",
            "\n    @classmethod\n    def silent(cls):\n        return cls('q', None)\n",
            id="class-method-creates-it",
        ),
        pytest.param(
            "on_finished: Callable[[], None] | None",
            "\n    def copy(self):\n        return type(self)('q', None)\n",
            id="method-creates-its-own-type",
        ),
        pytest.param(
            "on_finished: Callable[[], None] | None",
            "\n    def copy(self):\n        return self.__class__('q', None)\n",
            id="method-creates-its-own-class",
        ),
    ],
)
def test_ignores_other_parameters(tmp_path: Path, parameter: str, method: str) -> None:
    assert _check_function(tmp_path, parameter=parameter, method=method) == []


def test_reports_a_callable_collaborator_once(tmp_path: Path) -> None:
    [finding] = _check_function(tmp_path, parameter="on_finished: Recorder | None")
    assert finding.severity is Severity.ERROR


def test_ignores_a_class_that_only_tests_create(tmp_path: Path) -> None:
    assert _check_function(tmp_path, creates_in="tests/helpers.py") == []


@pytest.mark.parametrize("arguments", ["queue, None", "queue, on_finished=None"])
def test_warns_when_production_never_passes_a_function(tmp_path: Path, arguments: str) -> None:
    [finding] = _check_function(tmp_path, arguments=arguments)
    assert finding.severity is Severity.WARNING
    assert finding.message.startswith(
        "`on_finished` accepts a function, but outside tests every `Sweeper` is created with None;"
    )


_ONLY_NONE = (
    " But outside tests every `Sweeper` is created with None, so it needs no disabled one: delete the parameter "
)


def test_advises_against_a_disabled_collaborator_that_production_never_passes(tmp_path: Path) -> None:
    [finding] = _check_function(tmp_path, parameter="on_finished: Recorder | None", arguments="queue, None")
    assert finding.severity is Severity.ERROR
    assert _ONLY_NONE in finding.message


@pytest.mark.parametrize(
    ("parameter", "arguments", "rest"),
    [
        pytest.param("on_finished: Recorder | None", "queue, given", "", id="passed-on"),
        pytest.param("on_finished: Recorder | None", "queue, **options", "", id="unpacked"),
        pytest.param("on_finished: Recorder | None = None", "queue", "", id="default-belongs-to-sarj468"),
        pytest.param("on_finished: Recorder | Literal[Mode.OFF]", "queue, None", "", id="sentinel"),
        pytest.param(
            "on_finished: Recorder | None",
            "queue, None",
            "\n\ndef command(given):\n    return Sweeper('q', given)\n",
            id="another-call-may-pass-one",
        ),
        pytest.param("on_finished: Recorder | None", "queue, None", "\n\nKINDS = [Sweeper]\n", id="class-as-a-value"),
    ],
)
def test_keeps_the_advice_for_a_collaborator_that_may_be_passed(
    tmp_path: Path, parameter: str, arguments: str, rest: str
) -> None:
    [finding] = _check_function(tmp_path, parameter=parameter, arguments=arguments, rest=rest)
    assert finding.message.endswith("so call sites stay unconditional.")


def test_honours_a_suppression(tmp_path: Path) -> None:
    parameter = "\n        on_finished: Callable[[], None] | None,  # sarj-noqa: SARJ751 -- another repository passes None.\n    "
    assert _check_function(tmp_path, parameter=parameter) == []
