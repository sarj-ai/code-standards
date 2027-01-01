from collections.abc import Mapping
from pathlib import Path
import subprocess

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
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


@pytest.mark.parametrize("path", ["/app/tests/test_loans.py", "/app/tests/fakes.py", "/app/fakes.py"])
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


_RECORDS = """\
from dataclasses import {imports}
from typing import {typing}


{decorator}
class LoanSummary{bases}:
    title: str
    {field}
{body}

def summarize(loan):
    return LoanSummary(title=loan.book, branch_code=loan.branch)
"""
_READER = "from app.records import summarize\n\n\ndef describe(loan):\n    return summarize(loan).title\n"


def _records(
    *,
    imports: str = "dataclass, field, KW_ONLY",
    typing: str = "Annotated, ClassVar, Final, Generic, Literal, final",
    decorator: str = "@dataclass(frozen=True)",
    bases: str = "",
    field: str = "branch_code: str",
    body: str = "",
) -> str:
    return _RECORDS.format(imports=imports, typing=typing, decorator=decorator, bases=bases, field=field, body=body)


def _check_records(root: Path, source: str, others: Mapping[str, str]) -> list[Diagnostic]:
    (root / ".git").mkdir(parents=True, exist_ok=True)
    module = root / "app" / "records.py"
    for path, text in {"app/records.py": source, **others}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return analyze([NoUnreadConstructorDependency.id], [module])


def test_points_at_the_dataclass_field(tmp_path: Path) -> None:
    [finding] = _check_records(tmp_path, _records(), {"app/describe.py": _READER})

    assert (finding.line, finding.col, finding.severity) == (8, 5, Severity.WARNING)
    assert finding.message == (
        "no code outside the tests reads `branch_code` of LoanSummary; delete the field and stop passing it, or use it"
    )


@pytest.mark.parametrize(
    ("source", "other"),
    [
        pytest.param(_records(), "branch_code = 1\nshow(branch_code=branch_code)\n", id="only-names-and-arguments"),
        pytest.param(_records(), "def move(record):\n    record.branch_code = 2\n", id="assigned"),
        pytest.param(_records(), "def move(record):\n    record.branch_code += 2\n", id="added-to"),
        pytest.param(
            _records(),
            "from dataclasses import replace\nfrom app.records import LoanSummary\n\n\n"
            "def move(record: LoanSummary):\n    return replace(record, branch_code=2)\n",
            id="replaced",
        ),
        pytest.param(
            _records(),
            "@dataclass\nclass Branch:\n    branch_code: str\n\n\nclass Defaults:\n    branch_code = 1\n",
            id="same-field-of-a-plain-class",
        ),
        pytest.param(_records(decorator="@final\n@dataclass"), "", id="bare-decorator-and-final"),
        pytest.param(_records(bases="[T]"), "", id="type-parameter"),
        pytest.param(_records(bases="(Generic[T])"), "", id="generic"),
        pytest.param(_records(field="branch_code: str = field(default='', repr=False)"), "", id="default"),
        pytest.param(
            _records(),
            "from app.records import LoanSummary\n\n\ndef last(record: LoanSummary | None):\n"
            "    return record == None or record is last\n",
            id="compared-with-none",
        ),
        pytest.param(
            _records(),
            "from app.records import LoanSummary\n\n\ndef names(record: LoanSummary):\n    return 1\n\n\n"
            "def other(record):\n    return str(record)\n",
            id="same-variable-name-in-another-function",
        ),
        pytest.param(
            _records(),
            "from app.records import LoanSummary\n\n\ndef first(records: dict[str, LoanSummary], key: str):\n"
            "    return key in records and records[key]\n",
            id="value-of-a-dictionary",
        ),
        pytest.param(
            _records(),
            "from app.records import LoanSummary\n\n\ndef is_known(record):\n    match record:\n"
            "        case LoanSummary(title=title):\n            return title\n",
            id="pattern-without-the-field",
        ),
    ],
)
def test_reports_a_dataclass_field_that_nothing_reads(tmp_path: Path, source: str, other: str) -> None:
    findings = _check_records(tmp_path, source, {"app/describe.py": _READER, "app/other.py": other})

    assert [item.code for item in findings] == ["SARJ840"]


@pytest.mark.parametrize(
    "path", ["app/tests/test_records.py", "app/test_records.py", "app/fakes.py", "app/export.json", "README.md"]
)
def test_ignores_reads_in_tests_and_data(tmp_path: Path, path: str) -> None:
    others = {"app/describe.py": _READER, path: "assert summary.branch_code\n"}

    assert len(_check_records(tmp_path, _records(), others)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_records(imports="field", typing="dataclass"), id="other-dataclass"),
        pytest.param(_records().replace("from dataclasses", "from pydantic.dataclasses"), id="pydantic-dataclass"),
        pytest.param(_records(decorator=""), id="plain-class"),
        pytest.param(_records(decorator="@register\n@dataclass"), id="second-decorator"),
        pytest.param(_records(decorator="@dataclass(order=True)"), id="ordered"),
        pytest.param(_records(decorator="@dataclass(**options)"), id="unknown-options"),
        pytest.param(_records(bases="(Base)"), id="base-class"),
        pytest.param(_records(bases="(metaclass=Meta)"), id="metaclass"),
        pytest.param(_records(field="branch_code: ClassVar[str]"), id="class-variable"),
        pytest.param(_records(field="branch_code: Literal['main'] = 'main'"), id="discriminator"),
        pytest.param(_records(field="branch_code: Annotated[str, Field()]"), id="annotated"),
        pytest.param(_records(field="branch_code: asyncio.Task[None]"), id="keeps-a-task-alive"),
        pytest.param(_records(field="branch_code: object"), id="keeps-an-object-alive"),
        pytest.param(_records(field="branch_code: 'str'"), id="quoted-type"),
        pytest.param(_records(field="branch_code: str = field(init=False)"), id="not-in-the-constructor"),
        pytest.param(_records(field="branch_code: str = field(metadata={'cli': 1})"), id="metadata"),
        pytest.param(_records(field="_: KW_ONLY"), id="keyword-only-marker"),
        pytest.param(_records(body="\n    def key(self):\n        return self.branch_code\n"), id="own-method"),
        pytest.param(_records(body="\n    def key(self):\n        return hash(self)\n"), id="own-hash"),
        pytest.param(_records(body="\n    def key(self):\n        return vars(self)\n"), id="own-namespace"),
        pytest.param("# Code generated by tool. DO NOT EDIT.\n" + _records(), id="generated"),
        pytest.param(
            "from typing import NamedTuple\n\n\nclass LoanSummary(NamedTuple):\n    title: str\n    branch_code: str\n"
            "\n\ndef summarize(loan):\n    return LoanSummary(loan.book, loan.branch)\n",
            id="named-tuple",
        ),
    ],
)
def test_ignores_fields_that_are_not_plain_dataclass_values(tmp_path: Path, source: str) -> None:
    assert _check_records(tmp_path, source, {"app/describe.py": _READER}) == []


@pytest.mark.parametrize(
    ("path", "text"),
    [
        pytest.param("app/a.py", "def code(record):\n    return record.branch_code\n", id="attribute"),
        pytest.param("app/a.py", "def code(record):\n    return record \\\n    . branch_code\n", id="spaced-attribute"),
        pytest.param(
            "app/a.py",
            "def code(record):\n    match record:\n        case Summary(branch_code=code):\n            return code\n",
            id="pattern",
        ),
        pytest.param(
            "app/a.py", "class Row(Serializer):\n    branch_code = serializers.CharField()\n", id="serializer-field"
        ),
        pytest.param("app/a.py", "class Row(BaseModel):\n    branch_code: str\n", id="model-field"),
        pytest.param("app/a.py", "@strawberry.type\nclass Row:\n    branch_code: str\n", id="decorated-type-field"),
        pytest.param("app/a.py", "COLUMNS = ('title', 'branch_code')\n", id="text"),
        pytest.param("app/a.py", "TEXT = '{summary.branch_code}'\n", id="text-with-the-attribute"),
        pytest.param("app/page.html", "<b>{{ summary.branch_code }}</b>\n", id="template"),
        pytest.param("app/page.html", "<b>{{ summary['branch_code'] }}</b>\n", id="template-subscript"),
        pytest.param("app/a.ipynb", '{"source": ["summary.branch_code"]}\n', id="notebook"),
        pytest.param("app/a.ipynb", '{"source": ["LoanSummary(1, 2)"]}\n', id="notebook-with-the-class"),
        pytest.param("app/a.py", "branch_code = (\n", id="broken-module"),
    ],
)
def test_stays_silent_when_the_repository_names_the_field(tmp_path: Path, path: str, text: str) -> None:
    assert _check_records(tmp_path, _records(), {"app/describe.py": _READER, path: text}) == []


@pytest.mark.parametrize(
    "use",
    [
        pytest.param(
            "from dataclasses import asdict\n\n\ndef use(record: LoanSummary):\n    return asdict(record)\n",
            id="asdict",
        ),
        pytest.param(
            "import dataclasses\n\n\ndef use(record: LoanSummary):\n    return dataclasses.fields(record)\n",
            id="fields",
        ),
        pytest.param(
            "from dataclasses import fields\n\n\ndef use(record: LoanSummary):\n    return fields(record)\n",
            id="imported-fields",
        ),
        pytest.param("def use(record, name):\n    return getattr(record, name)\n\n\nLoanSummary(1, 2)\n", id="getattr"),
        pytest.param("ADAPTER = TypeAdapter(LoanSummary)\n", id="type-adapter"),
        pytest.param("class Weekly(LoanSummary):\n    pass\n", id="subclass"),
        pytest.param("class Page(BaseModel):\n    items: list[LoanSummary]\n", id="held-by-a-model"),
        pytest.param("@router.get('/')\ndef use() -> LoanSummary:\n    return build()\n", id="returned-by-a-route"),
        pytest.param("@cache\ndef use(record: LoanSummary):\n    return 1\n", id="cache-argument"),
        pytest.param(
            "def use(record):\n    match record:\n        case LoanSummary(title, code):\n            return 1\n",
            id="positional-pattern",
        ),
        pytest.param("SEEN: set[LoanSummary] = set()\n", id="set"),
        pytest.param("SEEN: dict[tuple[str, LoanSummary], int] = {}\n", id="part-of-a-key"),
        pytest.param("def use(old: LoanSummary, new):\n    return old == new\n", id="compared"),
        pytest.param("def use(record: LoanSummary, known):\n    return record in known\n", id="membership"),
        pytest.param("def use(record: LoanSummary):\n    return f'{record}'\n", id="formatted"),
        pytest.param("def use(record: 'LoanSummary'):\n    logger.info('loan', record)\n", id="logged"),
        pytest.param("def use(record: LoanSummary, totals):\n    return totals[record]\n", id="index"),
        pytest.param("def use():\n    return {LoanSummary(1, 2): 1}\n", id="dictionary-key"),
        pytest.param(
            "def use(loan):\n    return known.get(summarize(loan))\n\n\nLoanSummary(1, 2)\n", id="built-and-looked-up"
        ),
        pytest.param(
            "def use(records: list[LoanSummary]):\n    for item in records:\n        print(item)\n", id="loop"
        ),
        pytest.param(
            "def use(record):\n    if isinstance(record, LoanSummary):\n        print(record)\n", id="narrowed"
        ),
        pytest.param(
            "async def use():\n    record = await load()\n    print(record)\n\n\nasync def load() -> LoanSummary: ...\n",
            id="awaited",
        ),
        pytest.param(
            "class Store:\n    def __init__(self):\n        self.last = LoanSummary(1, 2)\n\n    def use(self):\n        return str(self.last)\n",
            id="stored",
        ),
        pytest.param("def use():\n    if record := LoanSummary(1, 2):\n        print(record)\n", id="walrus"),
        pytest.param("HANDLERS = [LoanSummary]\n", id="class-in-a-list"),
        pytest.param("ROWS = parse(LoanSummary, data)\n", id="class-passed-on"),
        pytest.param("ROW: LoanSummary = load()\nprint(ROW)\n", id="annotated-variable"),
        pytest.param("def use(record: LoanSummary):\n    return {record}\n", id="set-display"),
        pytest.param("LOADED = load('app.records:LoanSummary')\n", id="import-path"),
        pytest.param("type Row = LoanSummary | None\n\n\ndef use(row: Row):\n    print(row)\n", id="alias"),
    ],
)
def test_stays_silent_when_the_record_may_be_used_whole(tmp_path: Path, use: str) -> None:
    others = {"app/describe.py": _READER, "app/use.py": f"from app.records import LoanSummary, summarize\n{use}"}

    assert _check_records(tmp_path, _records(), others) == []


_CHANGED = (
    "from collections.abc import Mapping, Sequence\nfrom app.records import LoanSummary, summarize\n\n\n"
    "def changed(old: Mapping[str, LoanSummary], new: Mapping[str, LoanSummary], rows: Sequence[LoanSummary], loan):\n"
)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("return [key for key, item in new.items() if old.get(key) != item]", id="mapping-items"),
        pytest.param("return old['a'] != new['a']", id="mapping-values"),
        pytest.param("return rows[-1] == summarize(loan)", id="last-element"),
        pytest.param("first, *others = rows\n    return first == others[0]", id="unpacked"),
        pytest.param("last = [summarize(item) for item in loan]\n    return last != rows", id="list"),
        pytest.param("return {'a': summarize(loan)} == new", id="dictionary-literal"),
        pytest.param("with opened(rows) as opened_rows, rows[0] as row:\n        return row == loan", id="with"),
        pytest.param("return list(dict.fromkeys(rows))", id="deduplicated"),
        pytest.param("return frozenset(row for row in rows)", id="set-of-a-generator"),
        pytest.param("seen = set()\n    seen.update(rows)\n    return seen", id="set-update"),
        pytest.param("return library.to_json({'loan': rows[0]})", id="library-call"),
        pytest.param("loan.log(extra={'loan': rows[0]})", id="log-argument"),
        pytest.param("return '%s' % rows[0]", id="old-style-format"),
        pytest.param(
            "return publish(rows[0])\n\n\nclass Topic:\n"
            "    def publish(self, item: LoanSummary):\n        self._client.publish('loans', item)\n",
            id="wrapper-around-the-same-method",
        ),
        pytest.param(
            "return loan\n\n\ndef send(item: LoanSummary):\n    client.post(item)\n\n\ndef post(item):\n    return 1\n",
            id="method-of-another-object",
        ),
        pytest.param(
            "return loan\n\n\nclass LoanError(Exception):\n"
            "    def __init__(self, item: LoanSummary):\n        super().__init__(item)\n",
            id="exception-argument",
        ),
        pytest.param("return LoanSummary(*loan)", id="unpacked-arguments"),
        pytest.param("return LoanSummary(**loan)", id="unpacked-keywords"),
    ],
)
def test_stays_silent_when_a_record_from_a_container_is_used_whole(tmp_path: Path, body: str) -> None:
    others = {"app/describe.py": _READER, "app/changed.py": f"{_CHANGED}    {body}\n"}

    assert _check_records(tmp_path, _records(), others) == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("return [item.title for key, item in new.items() if key != 'a']", id="only-attributes"),
        pytest.param("return changed(old, new, list(rows), loan)", id="passed-to-a-function-of-the-module"),
        pytest.param("return [key == loan for key, item in new.items()]", id="mapping-key"),
        pytest.param("return [index == loan for index, item in enumerate(rows)]", id="position"),
        pytest.param(
            "return loan.show(rows[0])\n\n\nclass Page:\n    def show(self, item: LoanSummary):\n        return item.title\n",
            id="method-that-takes-the-record",
        ),
        pytest.param("found = []\n    found.append(rows[0])\n    return found, len(rows)", id="collected"),
    ],
)
def test_reports_a_field_when_a_container_only_moves_the_records(tmp_path: Path, body: str) -> None:
    others = {"app/describe.py": _READER, "app/changed.py": f"{_CHANGED}    {body}\n"}

    assert len(_check_records(tmp_path, _records(), others)) == 1


def test_stays_silent_when_the_class_is_imported_under_another_name(tmp_path: Path) -> None:
    others = {"app/describe.py": _READER, "app/use.py": "from app.records import LoanSummary as Row\n"}

    assert _check_records(tmp_path, _records(), others) == []


def test_stays_silent_when_a_record_that_holds_it_is_serialized(tmp_path: Path) -> None:
    holder = (
        "from dataclasses import dataclass\nfrom app.records import LoanSummary\n\n\n"
        "@dataclass\nclass Report:\n    rows: list[LoanSummary]\n"
    )
    dump = "from dataclasses import asdict\n\n\ndef dump(report: Report):\n    return asdict(report)\n"
    others = {"app/describe.py": _READER, "app/report.py": holder}

    assert len(_check_records(tmp_path, _records(), others)) == 1
    assert _check_records(tmp_path, _records(), {**others, "app/dump.py": dump}) == []


def test_needs_proof_that_the_record_is_built_and_read(tmp_path: Path) -> None:
    signature = _records().replace("title: str", "size: int").replace("title=", "size=")

    assert _check_records(tmp_path / "unread", signature, {}) == []
    assert len(_check_records(tmp_path / "read", _records(), {"app/describe.py": _READER})) == 1
    unbuilt = _records().replace("return LoanSummary(title=loan.book, branch_code=loan.branch)", "return loan.title")
    assert _check_records(tmp_path / "unbuilt", unbuilt, {"app/describe.py": _READER}) == []


_CONNECTION = """\
from app.records import LoanSummary, summarize


class Connection:
    current: LoanSummary | None = None

    def __init__(self, loan, first: LoanSummary) -> None:
        self.loan = loan
        self.opened = first

    @property
    def identity(self) -> LoanSummary | None:
        return summarize(self.loan)
"""


@pytest.mark.parametrize(
    "use",
    [
        pytest.param("def use(old, new):\n    return old.identity != new.identity\n", id="property"),
        pytest.param("def use(old, new):\n    return old.current == new\n", id="declared-attribute"),
        pytest.param("def use(old, new):\n    return new == old.opened\n", id="attribute-set-from-a-parameter"),
        pytest.param("def use(old, new):\n    return new == summarize(old)\n", id="function-result"),
        pytest.param("def use(old, new):\n    last = old.identity\n    return last == new\n", id="variable"),
        pytest.param("def use(old, new):\n    return new == (old.identity or old)\n", id="fallback"),
        pytest.param("def use(old, new):\n    return new == (old.identity if old else new)\n", id="condition"),
        pytest.param("def use(old, new):\n    return new == (last := old.identity)\n", id="named-expression"),
        pytest.param("identity = (\n", id="broken-module"),
        pytest.param("def use(old, new):\n    return new in (old.identity, old)\n", id="one-of-a-tuple"),
        pytest.param("def use(old, seen):\n    return old.identity not in seen\n", id="membership"),
        pytest.param("def use(old):\n    return {item.identity for item in old}\n", id="set-comprehension"),
        pytest.param(
            "def use(old):\n    return {item.identity: item for item in old}\n", id="dictionary-comprehension"
        ),
        pytest.param(
            "def use(old, new):\n    match new:\n        case old.identity:\n            return 1\n", id="match-value"
        ),
        pytest.param("def use(old, seen):\n    return seen[old.identity]\n", id="index"),
    ],
)
def test_stays_silent_when_a_member_that_holds_the_record_is_compared(tmp_path: Path, use: str) -> None:
    others = {"app/describe.py": _READER, "app/connection.py": _CONNECTION}

    assert len(_check_records(tmp_path, _records(), others)) == 1
    assert _check_records(tmp_path, _records(), {**others, "app/use.py": use}) == []


def test_stays_silent_when_a_record_that_holds_it_is_compared(tmp_path: Path) -> None:
    holder = (
        "from dataclasses import dataclass\nfrom app.records import LoanSummary\n\n\n"
        "@dataclass\nclass Report:\n    rows: tuple[LoanSummary, ...]\n"
    )
    use = "from app.report import Report\n\n\ndef changed(old: Report, new):\n    return old != new\n"
    others = {"app/describe.py": _READER, "app/report.py": holder}

    assert len(_check_records(tmp_path, _records(), others)) == 1
    assert _check_records(tmp_path, _records(), {**others, "app/use.py": use}) == []


def test_stays_silent_when_an_alias_of_the_class_is_serialized(tmp_path: Path) -> None:
    others = {
        "app/describe.py": _READER,
        "app/rows.py": "from app.records import LoanSummary\n\ntype Row = LoanSummary | None\n",
        "app/dump.py": "from dataclasses import asdict\n\n\ndef dump(row: Row):\n    return asdict(row)\n",
    }

    assert _check_records(tmp_path, _records(), others) == []


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        pytest.param("def show(record: LoanSummary):\n    return record.title\n", 1, id="read-by-a-parameter"),
        pytest.param("def is_known(record):\n    return isinstance(record, LoanSummary)\n", 2, id="class-check"),
        pytest.param("def show(record: LoanSummary):\n    record.title = 1\n", 0, id="only-assigned"),
        pytest.param(
            "class Shelf:\n    @property\n    def last(self) -> LoanSummary:\n        return self._last\n\n"
            "    @staticmethod\n    def show(record: LoanSummary):\n        return record.title\n",
            1,
            id="methods",
        ),
        pytest.param("def show(rows):\n    return [row.title for row in map(LoanSummary, rows)]\n", 1, id="mapped"),
    ],
)
def test_counts_evidence_from_modules_that_name_the_class(tmp_path: Path, other: str, expected: int) -> None:
    source = _records().replace("def summarize(loan):\n    return ", "LAST = ").replace("loan.", "")
    others = {"app/other.py": f"from app.records import LoanSummary\n\n\n{other}"}

    assert len(_check_records(tmp_path, source, others)) == expected


def test_needs_a_repository(tmp_path: Path) -> None:
    module = tmp_path / "records.py"
    module.write_text(_records() + "\n\nprint(summarize(1).title)\n", encoding="utf-8")

    assert analyze([NoUnreadConstructorDependency.id], [module]) == []
    (tmp_path / ".git").mkdir()
    assert len(analyze([NoUnreadConstructorDependency.id], [module])) == 1


def test_reads_tracked_and_untracked_files_of_a_checkout(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    others = {"app/describe.py": _READER, "app/tests/test_a.py": "assert summary.branch_code\n"}

    assert len(_check_records(tmp_path, _records(), others)) == 1
    reader = {**others, "app/a.py": "def code(record):\n    return record.branch_code\n"}
    assert _check_records(tmp_path, _records(), reader) == []


def test_stays_silent_when_the_checkout_cannot_answer(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    others = {"app/describe.py": _READER, "app/use.py": "from app.records import LoanSummary\n"}

    assert len(_check_records(tmp_path, _records(), others)) == 1
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    changed = {**others, "app/use.py": "from app.records import LoanSummary\n\nCOUNT = 1\n"}
    assert _check_records(tmp_path, _records(), changed) == []
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    assert len(_check_records(tmp_path, _records(), changed)) == 1
    assert len(_check_records(tmp_path, _records() + "\n\nCOUNT = 1\n", changed)) == 1
    assert _check_records(tmp_path, _records(), {".gitmodules": "[submodule]\n"}) == []


def test_checks_a_field_that_a_checkout_only_assigns(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    others = {"app/describe.py": _READER, "app/move.py": "def move(record):\n    record.branch_code = 2\n"}

    assert len(_check_records(tmp_path, _records(), others)) == 1


def test_stays_silent_when_a_tracked_file_is_missing(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    others = {"app/describe.py": _READER, "app/use.py": "def code(record):\n    return record.title\n"}

    assert len(_check_records(tmp_path, _records(), others)) == 1
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    (tmp_path / "app" / "use.py").unlink()
    assert analyze([NoUnreadConstructorDependency.id], [tmp_path / "app" / "records.py"]) == []


def test_stays_silent_in_a_repository_inside_another(tmp_path: Path) -> None:
    others = {"app/describe.py": _READER}
    inner = tmp_path / "inner"

    assert len(_check_records(inner, _records(), others)) == 1
    (tmp_path / ".git").mkdir()
    assert _check_records(inner, _records(), others) == []


def test_finds_the_same_fields_for_one_file_and_for_all(tmp_path: Path) -> None:
    others = {"app/describe.py": _READER}
    alone = _check_records(tmp_path, _records(), others)

    assert alone == analyze([NoUnreadConstructorDependency.id], sorted(tmp_path.glob("app/*.py")))


_CACHE = """\
import asyncio
from tempfile import TemporaryDirectory
import time
from external import Base


class LoanCache{bases}:
    def __init__(self, path: str) -> None:
        self._loans = {{}}
        {write}

    async def refresh(self, loans: list[str], worker: asyncio.Task[None], folder: TemporaryDirectory[str]) -> None:
        self._loans = loans
        {again}

    def get(self, loan_id):
        return {result}
"""


_SETTER = "\n    @_at.setter\n    def _at(self, value):\n        print(value)\n"
_INNER = "class Handler(Base):\n            def setup(self):\n                self._sent = False"


def _cache(*, write: str, again: str = "", bases: str = "", result: str = "self._loans[loan_id]") -> str:
    return _CACHE.format(write=write, again=again, bases=bases, result=result)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_cache(write="self._at = 0.0", again="self._at = time.monotonic()"), id="clock"),
        pytest.param(_cache(write="self._count = 0", again="self._count += 1"), id="counter"),
        pytest.param(_cache(write="self._last: list[str] | None = None", again="self._last = loans"), id="parameter"),
        pytest.param(_cache(write="self._path = path; self._name = f'{path}!'; print(self._name)"), id="used-twice"),
    ],
)
def test_reports_a_private_attribute_that_is_only_written(source: str) -> None:
    [finding] = _check(source)

    assert finding.line == 10
    assert "and never reads it; delete the attribute and every write" in finding.message


def test_ignores_an_attribute_that_may_be_read_or_kept_alive(subtests: pytest.Subtests) -> None:
    sources = {
        "read": _cache(write="self._at = 0.0", result="self._at"),
        "read-by-name": _cache(write="self._at = 0.0", result="getattr(self, '_at')"),
        "read-from-another-object": _cache(write="self._at = 0.0", result="other._at"),
        "outside-base": _cache(write="self._at = 0.0", bases="(Base)"),
        "passes-itself-on": _cache(write="self._at = 0.0", result="vars(self)"),
        "public": _cache(write="self.at = 0.0"),
        "may-own-a-resource": _cache(write="self._file = open('loans')"),
        "keeps-a-task-alive": _cache(write="self._task = None", again="self._task = worker"),
        "deleted": _cache(write="self._at = 0.0", again="del self._at"),
        "unpacked": _cache(write="self._at = 0.0", again="self._at, rest = loans"),
        "keeps-an-owner-alive": _cache(write="self._from = None", again="self._from = folder"),
        "quoted-type": _cache(write="self._task: Optional['asyncio.Task[None]'] = None"),
        "rebound-parameter": _cache(write="path = open(path); self._file = path"),
        "property-setter": _cache(write="self._at = 0.0") + _SETTER,
        "inner-class-with-an-outside-base": _cache(write=_INNER),
    }
    for name, source in sources.items():
        with subtests.test(name):
            assert _check(source) == []


def test_looks_for_reads_of_a_written_attribute_in_other_modules(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    module = tmp_path / "cache.py"
    module.write_text(_cache(write="self._at = 0.0"))
    assert len(_check(module.read_text(), str(module))) == 1

    (tmp_path / "test_cache.py").write_text("from cache import LoanCache\n\nassert LoanCache('a')._at == 0.0\n")
    assert _check(module.read_text(), str(module)) == []


def test_ignores_a_class_that_another_module_extends(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    module = tmp_path / "cache.py"
    module.write_text(_cache(write="self._at = 0.0"))
    (tmp_path / "branches.py").write_text("from cache import LoanCache\n\n\nclass BranchCache(LoanCache):\n    pass\n")

    assert _check(module.read_text(), str(module)) == []
