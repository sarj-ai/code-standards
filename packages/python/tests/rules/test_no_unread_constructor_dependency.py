from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic
from sarj_python_lint.rules.no_unread_constructor_dependency import NoUnreadConstructorDependency


_ROUTER = """\
from fastapi import APIRouter


{before}class LoanRouter{bases}:
    def __init__(self, loans, {parameter}) -> None:
        self.loans = loans
        {assignment}

    def build(self) -> APIRouter:
        router = APIRouter()

        @router.get("/loans")
        async def list_loans():
            return await self.loans.list({used})

        return router
{after}"""
_SERVICE = """\
import abc
from external import Base


{before}class Reminders{bases}:
    def __init__(self, loans, {parameter}) -> None:
        self._loans = loans
        {assignment}

    async def due(self):
        return await self._loans.due({used})
{after}"""
_CONTRACT = "class Sender(abc.ABC):\n    @abc.abstractmethod\n    async def due(self): ...\n\n\n"


def _check(source: str, path: str = "/app/loans.py") -> list[Diagnostic]:
    return NoUnreadConstructorDependency().check(Path(path), source)


def _router(
    *,
    parameter: str = "books",
    assignment: str = "self.books = books",
    used: str = "",
    bases: str = "",
    before: str = "",
    after: str = "",
) -> str:
    return _ROUTER.format(
        parameter=parameter, assignment=assignment, used=used, bases=bases, before=before, after=after
    )


def _service(
    *,
    parameter: str = "clock",
    assignment: str = "self._clock = clock",
    used: str = "",
    bases: str = "",
    before: str = "",
    after: str = "",
) -> str:
    return _SERVICE.format(
        parameter=parameter, assignment=assignment, used=used, bases=bases, before=before, after=after
    )


def test_documented_examples() -> None:
    verify_native_rule(NoUnreadConstructorDependency, analyze)


def test_reports_a_stored_parameter_that_nothing_reads(subtests: pytest.Subtests) -> None:
    sources = {
        "router-public-attribute": _router(),
        "router-private-attribute": _router(assignment="self._books = books"),
        "router-keyword-only": _router(parameter="*, books: Books"),
        "router-annotated-attribute": _router(assignment="self.books: Books = books"),
        "router-same-attribute-of-another-object": _router(used="request.books"),
        "service-private-attribute": _service(),
        "service-with-a-contract-in-the-module": _service(bases="(Sender)", before=_CONTRACT),
        "service-default": _service(parameter="clock=None"),
        "another-class-has-the-same-attribute": _service(
            after="\n\nclass Other:\n    def now(self):\n        return self._clock\n"
        ),
    }
    for name, source in sources.items():
        with subtests.test(name):
            assert [item.code for item in _check(source)] == ["SARJ840"]


def test_points_at_the_parameter() -> None:
    [finding] = _check(_router())

    assert (finding.line, finding.col) == (5, 31)
    assert "LoanRouter stores `books` in `self.books`" in finding.message


def test_stays_silent_when_the_value_may_be_read(subtests: pytest.Subtests) -> None:
    sources = {
        "router-reads-it": _router(used="self.books"),
        "router-with-a-base": _router(bases="(Base)", before="from external import Base\n\n\n"),
        "router-passes-itself-on": _router(used="self"),
        "router-read-by-name": _router(used="getattr(self, 'books')"),
        "router-is-extended": _router(
            after="\n\nclass BookRouter(LoanRouter):\n    def find(self):\n        return self.books\n"
        ),
        "generic-class-is-extended": _service(
            bases="[T]",
            after="\n\nclass Weekly(Reminders[int]):\n    def now(self):\n        return self._clock.now()\n",
        ),
        "constructor-uses-the-parameter": _router(assignment="self.books = books\n        self.titles = Titles(books)"),
        "stored-value-is-built": _router(assignment="self.books = Books(books)"),
        "service-reads-it": _service(used="self._clock.now()"),
        "service-public-attribute": _service(assignment="self.clock = clock"),
        "base-class-from-another-module": _service(bases="(Base)"),
        "abstract-class": _service(bases="(abc.ABC)"),
        "base-class-reads-it": _service(
            bases="(Timed)",
            before="class Timed:\n    def now(self):\n        return self._clock.now()\n\n\n",
        ),
        "module-function-reads-it": _service(after="\n\ndef now(reminders):\n    return reminders._clock.now()\n"),
        "read-as-a-namespace": _service(used="vars(self)"),
        "read-through-the-instance-dictionary": _service(used="self.__dict__"),
        "decorated-class": _service(before="@dataclass\n"),
    }
    for name, source in sources.items():
        with subtests.test(name):
            assert _check(source) == []


@pytest.mark.parametrize("path", ["/app/tests/test_loans.py", "/app/tests/fakes.py"])
def test_ignores_tests(path: str) -> None:
    assert _check(_router(), path) == []


@pytest.mark.parametrize(
    ("source", "other", "expected"),
    [
        pytest.param(
            _router(),
            "class BookRouter(LoanRouter):\n    def find(self):\n        return self.books\n",
            0,
            id="subclass",
        ),
        pytest.param(_router(), "class SlowRouter(LoanRouter):\n    delay = 1\n", 1, id="subclass-without-the-name"),
        pytest.param(_router(), "LoanRouter(loans=loans, books=books).build()\n", 1, id="router-is-created"),
        pytest.param(
            _service(), "def now(reminders: Reminders):\n    return reminders._clock.now()\n", 0, id="private-read"
        ),
        pytest.param(_service(), "Reminders(loans, clock=clock)\n", 1, id="service-is-created"),
    ],
)
def test_looks_for_reads_in_other_modules(tmp_path: Path, source: str, other: str, expected: int) -> None:
    (tmp_path / ".git").mkdir()
    module = tmp_path / "loans.py"
    module.write_text(source, encoding="utf-8")
    (tmp_path / "other.py").write_text(other, encoding="utf-8")

    assert len(analyze([NoUnreadConstructorDependency.id], [module])) == expected
