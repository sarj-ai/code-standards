from pathlib import Path
import textwrap
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.prefer_class_row import PreferClassRow
from sarj_python_lint.rules.prefer_collection_comprehension import PreferCollectionComprehension
from sarj_python_lint.rules.prefer_declarative_batch_validation import PreferDeclarativeBatchValidation


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


_PATH = Path("app/batches.py")
_MODEL = "from pydantic import BaseModel, ValidationError\nfrom loguru import logger\n\nclass Item(BaseModel):\n    value: int\n\n"


def _check(source: str, *, header: str = _MODEL, path: Path = _PATH) -> list[Diagnostic]:
    return PreferDeclarativeBatchValidation().check(path, header + textwrap.dedent(source))


BATCH_CASES = tuple(
    EvaluationCase(
        case_id=case_id,
        language=Language.PYTHON,
        source=_MODEL + source,
        expected=expected,
    )
    for case_id, source, expected in (
        (
            "homogeneous-list-comprehension",
            "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "drop-with-append-in-try",
            "def load(rows: list[object]):\n    result = []\n    for row in rows:\n        try:\n            result.append(Item.model_validate(row))\n        except ValidationError as exc:\n            logger.warning('invalid record', error=str(exc))\n    return result\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "drop-then-append-after-try",
            "def load(rows: list[object]):\n    result: list[Item] = []\n    for row in rows:\n        try:\n            item = Item.model_validate(row)\n        except ValidationError:\n            logger.exception('invalid record')\n            continue\n        result.append(item)\n    return result\n",
            ExpectedOutcome.MATCH,
        ),
        (
            "reject-batch-declaratively",
            "from pydantic import RootModel\nclass Items(RootModel[list[Item]]):\n    pass\ndef load(rows: list[object]):\n    return Items.model_validate(rows).root\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "ruff-owns-simple-append-loop",
            "def load(rows: list[object]):\n    result = []\n    for row in rows:\n        result.append(Item.model_validate(row))\n    return result\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "explicit-rejection-report",
            "def load(rows: list[object]):\n    result = []\n    errors = []\n    for row in rows:\n        try:\n            result.append(Item.model_validate(row))\n        except ValidationError as exc:\n            errors.append(exc)\n    return result, errors\n",
            ExpectedOutcome.NO_MATCH,
        ),
        (
            "streaming-contract",
            "from collections.abc import Iterator\ndef load(rows: Iterator[object]):\n    return [Item.model_validate(row) for row in rows]\n",
            ExpectedOutcome.NO_MATCH,
        ),
    )
)


@pytest.mark.parametrize("case", BATCH_CASES, ids=tuple(case.case_id for case in BATCH_CASES))
def test_labeled_batch_cases(case: EvaluationCase) -> None:
    findings = PreferDeclarativeBatchValidation().check(_PATH, case.source)
    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)
    assert len(findings) <= 1


@pytest.mark.parametrize(
    "body",
    [
        "try:\n    item = Item.model_validate(row)\n    result.append(item)\nexcept ValidationError:\n    logger.warning('invalid')",
        "try:\n    item = Item.model_validate(row)\nexcept ValidationError:\n    logger.warning('invalid')\nelse:\n    result.append(item)",
        "try:\n    result.append(Item.model_validate(row))\nexcept ValidationError:\n    logger.warning('invalid')\n    continue",
    ],
    ids=["local-in-try", "append-in-else", "explicit-continue"],
)
def test_supported_drop_loop_shapes(body: str) -> None:
    source = "def load(rows: list[object]):\n    result = []\n    for row in rows:\n"
    source += textwrap.indent(body, "        ") + "\n    return result\n"
    [finding] = _check(source)
    assert finding.code == "SARJ494"
    assert finding.severity is Severity.ERROR
    assert finding.line == 9
    assert "RootModel" in finding.message
    assert "class_row" in finding.message
    assert "reject" in finding.message
    assert "module-level TypeAdapter(list[Item])" in finding.message


def test_proven_models_and_batch_aliases(subtests: pytest.Subtests) -> None:
    for case, header, source in [
        (
            "module-alias",
            "import pydantic as pd\nclass Item(pd.BaseModel):\n    value: int\n",
            "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "inherited-model",
            "from pydantic.main import BaseModel as Schema\nclass Parent(Schema):\n    value: int\nclass Item(Parent):\n    pass\n",
            "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "model-alias",
            _MODEL + "Alias = Item\n",
            "def load(rows: list[object]):\n    return [Alias.model_validate(row) for row in rows]",
        ),
        (
            "sequence-alias",
            _MODEL + "from collections.abc import Sequence as Batch\n",
            "def load(rows: Batch[object]):\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "literal-batch",
            _MODEL,
            "def load():\n    rows = [{'value': 1}]\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "tuple-batch",
            _MODEL,
            "def load(rows: tuple[object, ...]):\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "separate-scope-shadow",
            _MODEL,
            "def unrelated(Item):\n    return Item\ndef load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "class-scope-is-not-method-scope",
            _MODEL,
            "class Owner:\n    Item = custom\n    def load(self, rows: list[object]):\n        return [Item.model_validate(row) for row in rows]",
        ),
    ]:
        with subtests.test(case):
            assert len(_check(source, header=header)) == 1


@pytest.mark.parametrize(
    "logging_call",
    [
        "logger.success('invalid')",
        "logger.trace('invalid')",
        "logger.log('WARNING', 'invalid')",
        "logging.warn('invalid')",
        "logging.fatal('invalid')",
    ],
    ids=["loguru-success", "loguru-trace", "loguru-log", "logging-warn", "logging-fatal"],
)
def test_shared_logging_methods(logging_call: str) -> None:
    source = (
        "import logging\ndef load(rows: list[object]):\n    result = []\n    for row in rows:\n"
        "        try:\n            result.append(Item.model_validate(row))\n"
        f"        except ValidationError:\n            {logging_call}\n"
        "    return result\n"
    )
    assert len(_check(source)) == 1


def test_exception_and_logger_import_aliases() -> None:
    source = """
        from pydantic_core import ValidationError as Invalid
        from loguru import logger as log
        def load(rows: list[object]):
            result = []
            for row in rows:
                try:
                    result.append(Item.model_validate(row))
                except Invalid:
                    log.warning('invalid')
            return result
    """
    assert len(_check(source)) == 1


@pytest.mark.parametrize("inside_cursor", [True, False], ids=["inside-cursor", "after-cursor"])
def test_materialized_attribute_rows_use_the_original_incident_shape(inside_cursor: bool) -> None:
    source = """
        from typing import NamedTuple
        from psycopg.rows import class_row
        class StoredRow(NamedTuple):
            value: int
        async def load(conn):
            async with conn.cursor(row_factory=class_row(StoredRow)) as cursor:
                rows = await cursor.fetchall()
            result: list[Item] = []
            for row in rows:
                try:
                    item = Item.model_validate(row, from_attributes=True)
                except ValidationError:
                    logger.exception('invalid stored row', value=row.value)
                    continue
                result.append(item)
            return result
    """
    if inside_cursor:
        source = textwrap.dedent(source)
        start = source.index("    result: list[Item] = []")
        source = source[:start] + textwrap.indent(source[start:], "    ")
    assert len(_check(source)) == 1


def test_parent_model_has_a_proven_row_factory_and_collection_consumer() -> None:
    source = """
        from psycopg.rows import class_row
        from pydantic import RootModel
        class Display(Item):
            pass
        class Items(RootModel[list[Item]]):
            pass
        async def names(conn):
            async with conn.cursor(row_factory=class_row(Item)) as cursor:
                return await cursor.fetchall()
        async def load(conn):
            async with conn.cursor(row_factory=class_row(Item)) as cursor:
                rows = await cursor.fetchall()
                result: list[Display] = []
                for row in rows:
                    try:
                        item = Display.model_validate(row, from_attributes=True)
                    except ValidationError:
                        logger.exception('invalid', value=row.value)
                        continue
                    result.append(item)
                return result
    """
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "mutation",
    ["cursor.fetchall = lazy_stream", "cursor.row_factory = custom"],
    ids=["fetch-method", "row-factory"],
)
def test_mutated_cursor_does_not_prove_materialized_rows(mutation: str) -> None:
    source = "from psycopg.rows import class_row\nasync def load(conn):\n    async with conn.cursor(row_factory=class_row(Item)) as cursor:\n"
    source += f"        {mutation}\n        return [Item.model_validate(row) for row in await cursor.fetchall()]\n"
    assert _check(source) == []


def test_fetch_after_cursor_context_does_not_prove_materialized_rows() -> None:
    source = """
        from psycopg.rows import class_row
        async def load(conn):
            async with conn.cursor(row_factory=class_row(Item)) as cursor:
                pass
            return [Item.model_validate(row) for row in await cursor.fetchall()]
    """
    assert _check(source) == []


def test_existing_class_row_owner_takes_precedence() -> None:
    source = _MODEL + textwrap.dedent("""
        from psycopg.rows import dict_row
        async def load(conn):
            async with conn.cursor(row_factory=dict_row) as cursor:
                rows = await cursor.fetchall()
                return [Item.model_validate(row) for row in rows]
    """)
    assert len(PreferClassRow().check(_PATH, source)) == 1
    assert PreferDeclarativeBatchValidation().check(_PATH, source) == []


def test_dict_row_drop_loop_is_not_owned_by_the_existing_conversion_rule() -> None:
    source = _MODEL + textwrap.dedent("""
        from psycopg.rows import dict_row
        async def load(conn):
            async with conn.cursor(row_factory=dict_row) as cursor:
                result = []
                for row in await cursor.fetchall():
                    try:
                        result.append(Item.model_validate(row))
                    except ValidationError:
                        logger.warning('invalid')
                return result
    """)
    assert PreferClassRow().check(_PATH, source) == []
    assert len(PreferDeclarativeBatchValidation().check(_PATH, source)) == 1


def test_database_precedence_does_not_hide_an_independent_batch() -> None:
    source = _MODEL + textwrap.dedent("""
        from psycopg.rows import dict_row
        async def load(conn, payload: list[object]):
            async with conn.cursor(row_factory=dict_row) as cursor:
                rows = await cursor.fetchall()
                first = [Item.model_validate(row) for row in rows]
                second = [Item.model_validate(row) for row in payload]
                return first, second
    """)
    [finding] = PreferDeclarativeBatchValidation().check(_PATH, source)
    assert finding.line == 13


def test_ambiguous_or_behavioral_comprehensions_are_clean(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("unknown-input", "def load(rows):\n    return [Item.model_validate(row) for row in rows]"),
        (
            "model-parameter",
            "def load(rows: list[object], Item):\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "local-model-shadow",
            "def load(rows: list[object]):\n    Item = custom\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "varying-context",
            "def load(rows: list[object]):\n    return [Item.model_validate(row, context=row) for row in rows]",
        ),
        (
            "validation-options",
            "def load(rows: list[object]):\n    return [Item.model_validate(row, strict=True) for row in rows]",
        ),
        ("filtered", "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows if row]"),
        (
            "dynamic-model",
            "def load(rows: list[object]):\n    return [choose(row).model_validate(row) for row in rows]",
        ),
        (
            "preprocessing",
            "def load(rows: list[object]):\n    return [Item.model_validate(transform(row)) for row in rows]",
        ),
        ("iterator-call", "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in iter(rows)]"),
        (
            "async-iterator",
            "async def load(rows: list[object]):\n    return [Item.model_validate(row) async for row in rows]",
        ),
        ("lazy-generator", "def load(rows: list[object]):\n    return (Item.model_validate(row) for row in rows)"),
        (
            "nested-generator",
            "def load(rows: list[object]):\n    return [Item.model_validate(row) for batch in rows for row in batch]",
        ),
        (
            "method-mutation",
            "Item.model_validate = custom\ndef load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "model-escape",
            "borrow(Item)\ndef load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "alias-mutation",
            "Alias = Item\nAlias.model_validate = custom\ndef load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "global-model",
            "def load(rows: list[object]):\n    global Item\n    return [Item.model_validate(row) for row in rows]",
        ),
        (
            "module-model-rebound",
            "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]\nItem = custom",
        ),
    ]:
        with subtests.test(case):
            assert _check(source) == []


def test_unproven_model_semantics_are_clean(subtests: pytest.Subtests) -> None:
    for case, header in [
        ("unresolved-import", "from app.models import Item\n"),
        ("same-method-name", "class Item:\n    @classmethod\n    def model_validate(cls, row):\n        return row\n"),
        (
            "validation-override",
            "from pydantic import BaseModel\nclass Item(BaseModel):\n    @classmethod\n    def model_validate(cls, row):\n        return row\n",
        ),
        ("base-shadow", "from pydantic import BaseModel\nBaseModel = custom\nclass Item(BaseModel):\n    value: int\n"),
        (
            "module-mutation",
            "import pydantic as pd\npd.BaseModel = custom\nclass Item(pd.BaseModel):\n    value: int\n",
        ),
        ("wildcard", "from pydantic import BaseModel\nfrom app import *\nclass Item(BaseModel):\n    value: int\n"),
        ("decorated-model", "from pydantic import BaseModel\n@decorate\nclass Item(BaseModel):\n    value: int\n"),
        ("pydantic-v1", "from pydantic.v1 import BaseModel\nclass Item(BaseModel):\n    value: int\n"),
        (
            "conditional-validation-method",
            "from pydantic import BaseModel\nclass Item(BaseModel):\n    value: int\n    if True:\n        @classmethod\n        def model_validate(cls, row):\n            return row\n",
        ),
        (
            "conditional-validation-import",
            "from pydantic import BaseModel\nclass Item(BaseModel):\n    value: int\n    if True:\n        from custom import model_validate\n",
        ),
        (
            "module-alias-mutation",
            "import pydantic as pd\nother = pd\nother.BaseModel = custom\nclass Item(pd.BaseModel):\n    value: int\n",
        ),
        (
            "imported-base-alias-mutation",
            "from pydantic import BaseModel\nAlias = BaseModel\nAlias.model_validate = custom\nclass Item(BaseModel):\n    value: int\n",
        ),
        (
            "qualified-base-alias-mutation",
            "import pydantic as pd\nAlias = pd.BaseModel\nAlias.model_validate = custom\nclass Item(pd.BaseModel):\n    value: int\n",
        ),
        (
            "imported-base-escape",
            "from pydantic import BaseModel\nborrow(BaseModel)\nclass Item(BaseModel):\n    value: int\n",
        ),
        (
            "module-attribute-mutator",
            "import pydantic as pd\npd.__setattr__('BaseModel', custom)\nclass Item(pd.BaseModel):\n    value: int\n",
        ),
    ]:
        with subtests.test(case):
            source = "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]"
            assert _check(source, header=header) == []


@pytest.mark.parametrize(
    "handler",
    [
        "errors.append(exc)",
        "logger.warning('invalid')\nrejected.append(row)",
        "logger.warning('invalid')\nreturn result",
        "logger.warning('invalid')\nraise",
        "notify(row)",
        "logger.warning(format_error(exc))",
        "unknown_logger.warning('invalid')",
    ],
    ids=[
        "error-report",
        "rejection-report",
        "partial-return",
        "raise",
        "secondary-effect",
        "formatting-effect",
        "unknown-logger",
    ],
)
def test_handler_reporting_and_side_effects_are_clean(handler: str) -> None:
    source = "def load(rows: list[object]):\n    result = []\n    for row in rows:\n        try:\n            result.append(Item.model_validate(row))\n        except ValidationError as exc:\n"
    source += textwrap.indent(handler, "            ") + "\n    return result\n"
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "def load(rows: list[object]):\n    result = shared\n    for row in rows:\n        try:\n            result.append(Item.model_validate(row))\n        except ValidationError:\n            logger.warning('invalid')\n    return result",
        "def load(rows: list[object]):\n    result = []\n    alias = result\n    for row in rows:\n        try:\n            result.append(Item.model_validate(row))\n        except ValidationError:\n            logger.warning('invalid')\n    return alias",
        "def load(rows: list[object]):\n    result = []\n    for row in rows:\n        try:\n            result.append(Item.model_validate(row))\n        except ValueError:\n            logger.warning('invalid')\n    return result",
        "def load(rows: list[object]):\n    result = []\n    for row in rows:\n        try:\n            result.append(Item.model_validate(row))\n        except ValidationError:\n            logger.warning('invalid')\n        finally:\n            cleanup(row)\n    return result",
        "def load(rows: list[object]):\n    result = []\n    for row in rows:\n        try:\n            result.append(Item.model_validate(row))\n            audit(row)\n        except ValidationError:\n            logger.warning('invalid')\n    return result",
        "def load(rows: list[object]):\n    result = []\n    for row in rows:\n        try:\n            result.append(Item.model_validate(row))\n        except ValidationError:\n            logger.warning('invalid')\n    print(row)\n    return result",
    ],
    ids=[
        "existing-collection",
        "collection-alias",
        "broad-error-contract",
        "finally",
        "success-side-effect",
        "leaking-loop-target",
    ],
)
def test_mutation_and_error_contract_near_misses_are_clean(source: str) -> None:
    assert _check(source) == []


def test_no_overlap_with_collection_comprehension_rule() -> None:
    case = next(case for case in BATCH_CASES if case.case_id == "drop-with-append-in-try")
    assert PreferCollectionComprehension().check(_PATH, case.source) == []
    assert len(PreferDeclarativeBatchValidation().check(_PATH, case.source)) == 1


def test_suppression_uses_the_reported_comprehension_line() -> None:
    source = "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]  # sarj-noqa: SARJ494 — collection error indices are intentionally stable"
    assert _check(source) == []


@pytest.mark.parametrize("path", [Path("vendor/batches.py"), Path("generated/batches.py")], ids=["vendor", "generated"])
def test_generated_and_vendor_sources_are_clean(path: Path) -> None:
    assert (
        _check("def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]", path=path) == []
    )


def test_malformed_source_is_clean() -> None:
    assert _check("def load(:") == []


_PUBLIC_EXAMPLES = PreferDeclarativeBatchValidation.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(PreferDeclarativeBatchValidation().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


_TARGETS = (
    "from pydantic import BaseModel, RootModel\n\n"
    "class Update(BaseModel):\n    name: str\n\n"
    "class Field(BaseModel):\n    name: str\n\n"
    "class Point(BaseModel):\n    bucket: int\n    inbound: int\n\n"
    "class Metrics(RootModel[list[tuple[str, int, list[tuple[str, int, int]]]]]):\n    pass\n\n"
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "def convert(fields: list[Update]):\n    return [Field.model_validate(u.model_dump()) for u in fields]\n",
            "dumped and re-validated as `Field`",
            id="dump-revalidate-list",
        ),
        pytest.param(
            "def convert(rows):\n"
            "    return {row.key: Field.model_validate(row.model_dump(exclude={'key'})) for row in rows}\n",
            "dumped and re-validated as `Field`",
            id="dump-revalidate-keyed",
        ),
        pytest.param(
            "def points(result):\n"
            "    return [Point.model_validate({'bucket': row[0], 'inbound': row[1]}) for row in result.result_rows]\n",
            "built from positional fields",
            id="positional-row-fields",
        ),
        pytest.param(
            "def points(result):\n"
            "    return [Point.model_validate(dict(zip(Point.model_fields, row, strict=True))) for row in result]\n",
            "built from positional fields",
            id="zipped-row-fields",
        ),
        pytest.param(
            "def points(result):\n"
            "    return [Point.model_validate({'bucket': bucket or 0, 'inbound': n}) for bucket, n in result.result_rows]\n",
            "positional fields of each `(bucket, n)`",
            id="unpacked-row-fields",
        ),
        pytest.param(
            "def points(result, seen):\n"
            "    for values in result.result_rows:\n"
            "        point = Point.model_validate(dict(zip(Point.model_fields, values, strict=True)))\n"
            "        seen[point.bucket].append(point)\n",
            "positional fields of each `values`",
            id="zipped-row-fields-in-a-loop",
        ),
        pytest.param(
            "def points(rows, points):\n"
            "    for bucket, inbound in rows.result_rows:\n"
            "        points.append(Point.model_validate({'bucket': bucket, 'inbound': inbound}))\n",
            "positional fields of each `(bucket, inbound)`",
            id="unpacked-row-fields-in-a-loop",
        ),
        pytest.param(
            "NIL = 0\n"
            "def points(result):\n"
            "    return [Point.model_validate({'bucket': None if b == NIL else b, 'inbound': n}) for b, n in result.result_rows]\n",
            "positional fields of each `(b, n)`",
            id="unpacked-row-fields-with-a-module-constant",
        ),
        pytest.param(
            "def metrics(result):\n"
            "    return {kb: (count, languages) for kb, count, languages in Metrics.model_validate(result).root}\n",
            "unpacked by position",
            id="unpacked-root-rows",
        ),
    ],
)
def test_reports_per_item_reshaping_as_an_error(source: str, expected: str) -> None:
    [finding] = _check(source, header=_TARGETS)
    assert finding.severity is Severity.ERROR
    assert expected in finding.message
    assert "module-level TypeAdapter" in finding.message or "row model" in finding.message


def test_keeps_per_item_shapes_with_extra_data_or_named_access(subtests: pytest.Subtests) -> None:
    for source in [
        "def convert(fields):\n    return [Field.model_validate(u.model_dump() | {'x': 1}) for u in fields]\n",
        "def convert(fields):\n    return [Field.model_validate({**u.model_dump(), 'x': 1}) for u in fields]\n",
        "def convert(fields):\n    return [Field.model_validate(prepare(u.model_dump())) for u in fields]\n",
        "def convert(fields):\n    return [Field.model_validate(other.model_dump()) for u in fields]\n",
        "def convert(fields, rules):\n    return [Field.model_validate(u.model_dump(), context=rules) for u in fields]\n",
        "def points(rows):\n    return [Point.model_validate({'bucket': row[0], 'inbound': 1}) for row in rows]\n",
        "def points(rows):\n    return [Point.model_validate({'bucket': row.a, 'inbound': row.b}) for row in rows]\n",
        "def pairs(rows):\n    return {kb: count for kb, count in rows}\n",
        "def points(flags):\n    return [Point.model_validate({'bucket': k, 'inbound': v}) for k, v in flags.items()]\n",
        "def points(rows, kind):\n    return [Point.model_validate({'bucket': b, 'inbound': kind}) for b, _ in rows.result_rows]\n",
        "def points(rows):\n    for b, n in rows.result_rows:\n        point = Point.model_validate({'bucket': b, 'inbound': n})\n        if point.inbound:\n            return point\n",
        "async def points(rows, send):\n    for b, n in rows.result_rows:\n        await send(Point.model_validate({'bucket': b, 'inbound': n}))\n",
        "async def points(rows, send):\n    for b, n in rows.result_rows:\n        point = Point.model_validate({'bucket': b, 'inbound': n})\n        await send(point)\n",
        "def points(rows, log):\n    for b, n in rows.result_rows:\n        try:\n            log(Point.model_validate({'bucket': b, 'inbound': n}))\n        except ValueError:\n            log(b)\n",
        "def points(cursor, sink):\n    for b, n in cursor:\n        point = Point.model_validate({'bucket': b, 'inbound': n})\n        sink.write(point)\n",
        "def points(reader, sink):\n    for r in reader:\n        point = Point.model_validate({'bucket': r[0], 'inbound': r[1]})\n        sink.write(point)\n",
        "def points(result, out):\n    total = 0\n    for b, n in result.result_rows:\n        point = Point.model_validate({'bucket': b, 'inbound': n + total})\n        total += point.inbound\n        out.append(point)\n",
        "def points(flags):\n    items = flags.items()\n    return [Point.model_validate({'bucket': k, 'inbound': v}) for k, v in items]\n",
        "def points(result):\n    return [Point.model_validate({'bucket': b, 'inbound': b + 1}) for b, _ in result.result_rows]\n",
        "def points(r, t):\n    return [Point.model_validate({'bucket': b, 'inbound': n, 'extra': t}) for b, n in r.result_rows]",
        "def points(r, names):\n    return [Point.model_validate({'bucket': names[b], 'inbound': n}) for b, n in r.result_rows]",
        "def points(r):\n    return [Point.model_validate({'bucket': int(b), 'inbound': n}) for b, n in r.result_rows]",
        "async def points(r, g):\n    return [Point.model_validate({'bucket': await g(b), 'inbound': n}) for b, n in r.result_rows]",
        "def points(r):\n    return next(Point.model_validate({'bucket': b, 'inbound': n}) for b, n in r.result_rows)",
        "def points(r, out):\n    for b, n in r.result_rows:\n        point = Point.model_validate({'bucket': b, 'inbound': n})\n        out.append(point)\n        if point.inbound:\n            raise ValueError",
        "def convert(updates, out):\n    for u in updates:\n        field = Field.model_validate(u.model_dump())\n        out.append(field)\n",
        "def pairs(raw):\n    return {kb: count for kb, count in Point.model_validate(raw).model_dump().items()}\n",
    ]:
        with subtests.test(source=source):
            assert _check(source, header=_TARGETS) == []


@pytest.mark.parametrize("module", ["app.models", ".models"], ids=["absolute", "relative"])
def test_resolves_imported_first_party_models(tmp_path: Path, module: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.1.0"\n')
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    models = package / "models.py"
    models.write_text(
        "from pydantic import BaseModel\n\nclass Base(BaseModel):\n    pass\n\nclass Update(Base):\n    name: str\n"
    )
    target = package / "sinks.py"
    source = (
        f"from {module} import Update\n\n"
        "def convert(fields):\n    return [Update.model_validate(field.model_dump()) for field in fields]\n\n"
        "def load(rows: list[object]):\n    return [Update.model_validate(row) for row in rows]\n"
    )
    target.write_text(source)
    rule = PreferDeclarativeBatchValidation()
    rule.prepare(ProjectIndexSet.build([target, models], {target: source, models: models.read_text()}))
    findings = rule.check(target, source)
    assert [(finding.line, finding.severity) for finding in findings] == [(4, Severity.ERROR), (7, Severity.ERROR)]
    assert "TypeAdapter(list[Update])" in findings[1].message


_ROWS = (
    "from psycopg.rows import dict_row\n\n"
    "async def load(pool, limit):\n"
    "    async with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cursor:\n"
    "        rows = await cursor.fetchall()\n"
)


@pytest.mark.parametrize(
    "source",
    [
        _ROWS + "    return tuple(Item.model_validate(row) for row in rows[:limit])\n",
        _ROWS + "    return [Item.model_validate(row, strict=False) for row in rows]\n",
        "def load(rows: list[object]):\n    return list(Item.model_validate(row) for row in rows[1:])\n",
        (
            "import pydantic\n\nclass Page(BaseModel):\n    items: tuple[Item, ...]\n    first: Item | None\n"
            "    raw: pydantic.JsonValue | None\n\n"
            "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]\n"
        ),
        "def load(response):\n    return [Item.model_validate(item) for item in response.json()['data']]\n",
        "async def load(response):\n    return [Item.model_validate(item) for item in (await response.json())['data']['items']]\n",
    ],
    ids=[
        "sliced-rows-in-tuple",
        "lax-option",
        "sliced-sequence-in-list",
        "model-in-annotations",
        "decoded-json",
        "awaited-decoded-json",
    ],
)
def test_reports_materialized_batch_sources(source: str) -> None:
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    "source",
    [
        "def load(rows):\n    return [Item.model_validate(row) for row in rows[:10]]\n",
        "def load(response):\n    return [Item.model_validate(item) for item in response.json(parse)['data']]\n",
        "def load(response, key):\n    return [Item.model_validate(item) for item in response.json()[key]]\n",
        "def load(rows: list[object]):\n    return sorted(Item.model_validate(row) for row in rows)\n",
        "def load(rows: list[object], tuple):\n    return tuple(Item.model_validate(row) for row in rows)\n",
        "def load(rows: list[object]):\n    return tuple((Item.model_validate(row) for row in rows), extra)\n",
    ],
    ids=[
        "slice-of-unknown",
        "json-with-arguments",
        "dynamic-json-key",
        "other-consumer",
        "shadowed-builtin",
        "extra-argument",
    ],
)
def test_unproven_batch_sources_are_clean(source: str) -> None:
    assert _check(source) == []


def test_resolves_models_re_exported_by_the_imported_module(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.1.0"\n')
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    definitions = package / "definitions.py"
    definitions.write_text("from pydantic import BaseModel\n\nclass Update(BaseModel):\n    name: str\n")
    models = package / "models.py"
    models.write_text("from app.definitions import Update\n")
    target = package / "sinks.py"
    source = "from app.models import Update\n\ndef load(rows: list[object]):\n    return [Update.model_validate(row) for row in rows]\n"
    target.write_text(source)
    files = {path: path.read_text() for path in (target, models, definitions)}
    rule = PreferDeclarativeBatchValidation()
    rule.prepare(ProjectIndexSet.build(list(files), files))
    assert [finding.line for finding in rule.check(target, source)] == [4]


def test_module_import_read_in_a_union_annotation_keeps_the_model_proven() -> None:
    header = "import pydantic\n\nclass Item(pydantic.BaseModel):\n    raw: pydantic.JsonValue | None\n\n"
    [finding] = _check(
        "def load(rows: list[object]):\n    return [Item.model_validate(row) for row in rows]\n", header=header
    )
    assert finding.severity is Severity.ERROR


def test_drop_loop_supports_list_call_annotated_local_and_single_tuple_handler() -> None:
    source = """
        def load(rows: list[object]):
            result: list[Item] = list()
            for row in rows:
                try:
                    parsed: Item = Item.model_validate(row)
                except (ValidationError,):
                    logger.warning('invalid')
                    continue
                result.append(parsed)
            return result
    """
    assert len(_check(source)) == 1


def test_annotated_local_sequence_assigned_from_call_is_reported() -> None:
    header = "from collections.abc import Sequence\n" + _MODEL
    source = """
        def load(exc):
            raw_errors: Sequence[object] = exc.errors()
            return [Item.model_validate(error) for error in raw_errors]
    """
    [finding] = _check(source, header=header)
    assert finding.severity is Severity.ERROR


def test_annotated_local_cursor_fetch_still_defers_to_class_row() -> None:
    source = _MODEL + textwrap.dedent("""
        from psycopg.rows import dict_row
        async def load(conn):
            async with conn.cursor(row_factory=dict_row) as cur:
                rows: list[dict[str, object]] = await cur.fetchall()
                return [Item.model_validate(row) for row in rows]
    """)
    assert len(PreferClassRow().check(_PATH, source)) == 1
    assert PreferDeclarativeBatchValidation().check(_PATH, source) == []


def test_local_parameterized_generic_model_batch_is_reported() -> None:
    local_header = "from pydantic import BaseModel\n\nclass Box[T](BaseModel):\n    value: T\n\n"
    [local_finding] = _check(
        "def load(rows: list[object]):\n    return [Box[int].model_validate(row) for row in rows]\n",
        header=local_header,
    )
    assert local_finding.severity is Severity.ERROR


def test_imported_parameterized_generic_model_batch_is_reported(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.1.0"\n')
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    models = package / "models.py"
    models.write_text("from pydantic import BaseModel\n\nclass Record[T](BaseModel):\n    values: T\n")
    target = package / "handler.py"
    source = (
        "from collections.abc import Sequence\n"
        "from app.models import Record\n\n"
        "def load(records: Sequence[object]):\n"
        "    return [Record[dict[str, str]].model_validate(r) for r in records]\n"
    )
    target.write_text(source)
    files = {path: path.read_text() for path in (target, models)}
    rule = PreferDeclarativeBatchValidation()
    rule.prepare(ProjectIndexSet.build(list(files), files))
    assert [finding.line for finding in rule.check(target, source)] == [5]


def test_dynamic_or_custom_subscript_models_are_clean(subtests: pytest.Subtests) -> None:
    box_header = "from pydantic import BaseModel\n\nclass Box[T](BaseModel):\n    value: T\n\n"
    for case, header, source in [
        (
            "loop-target-type-argument",
            box_header,
            "def load(rows: list[object]):\n    return [Box[row].model_validate(row) for row in rows]\n",
        ),
        (
            "call-in-type-argument",
            box_header,
            "def load(rows: list[object]):\n    return [Box[pick(row)].model_validate(row) for row in rows]\n",
        ),
        (
            "parameter-type-argument",
            box_header,
            "def load(rows: list[object], item_type):\n    return [Box[item_type].model_validate(row) for row in rows]\n",
        ),
        (
            "outer-loop-type-argument",
            box_header,
            "def load(rows: list[object], schemas):\n    return [[Box[schema].model_validate(row) for row in rows] for schema in schemas]\n",
        ),
        (
            "function-type-param-argument",
            box_header,
            "def load[T](rows: list[object]):\n    return [Box[T].model_validate(row) for row in rows]\n",
        ),
        (
            "runtime-mapping-lookup-argument",
            f"{box_header}SCHEMAS = {{'a': int}}\n",
            "def load(rows: list[object], kind):\n    return [Box[SCHEMAS[kind]].model_validate(row) for row in rows]\n",
        ),
        (
            "runtime-attribute-argument",
            box_header,
            "def load(rows: list[object], cfg):\n    return [Box[cfg.item_type].model_validate(row) for row in rows]\n",
        ),
        (
            "subscript-method-mutation",
            f"{box_header}Box[int].model_validate = custom\n",
            "def load(rows: list[object]):\n    return [Box[int].model_validate(row) for row in rows]\n",
        ),
        (
            "nested-subscript",
            box_header,
            "def load(rows: list[object]):\n    return [Box[int][str].model_validate(row) for row in rows]\n",
        ),
        (
            "custom-class-getitem",
            (
                "from pydantic import BaseModel\n\nclass Box(BaseModel):\n    value: int\n"
                "    def __class_getitem__(cls, item):\n        return cls\n\n"
            ),
            "def load(rows: list[object]):\n    return [Box[int].model_validate(row) for row in rows]\n",
        ),
        (
            "mapping-lookup",
            _MODEL + "MODELS = {'a': Item}\n",
            "def load(rows: list[object]):\n    return [MODELS['a'].model_validate(row) for row in rows]\n",
        ),
    ]:
        with subtests.test(case):
            assert _check(source, header=header) == []


def test_imported_model_with_custom_class_getitem_is_clean(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname="sample"\nversion="0.1.0"\n')
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    models = package / "models.py"
    models.write_text(
        "from pydantic import BaseModel\n\n"
        "class Registry(BaseModel):\n"
        "    value: int\n"
        "    def __class_getitem__(cls, key):\n"
        "        return cls\n"
    )
    target = package / "handler.py"
    source = (
        "from app.models import Registry\n\n"
        "def load(rows: list[object]):\n"
        "    return [Registry[int].model_validate(row) for row in rows]\n"
    )
    target.write_text(source)
    files = {path: path.read_text() for path in (target, models)}
    rule = PreferDeclarativeBatchValidation()
    rule.prepare(ProjectIndexSet.build(list(files), files))
    assert rule.check(target, source) == []


def test_typing_generic_and_same_file_model_argument_are_reported() -> None:
    header = (
        "from typing import Generic, TypeVar\n"
        "from pydantic import BaseModel\n\n"
        "T = TypeVar('T')\n"
        "class Item(BaseModel):\n    value: int\n"
        "class Box(BaseModel, Generic[T]):\n    item: T\n\n"
    )
    source = """
        def load(rows: list[object]):
            sample = Box[Item](item=Item(value=1))
            return sample, [Box[Item].model_validate(row) for row in rows], [Item.model_validate(row) for row in rows]
    """
    assert len(_check(source, header=header)) == 2


def test_annotated_local_in_if_under_dict_row_cursor_defers_to_class_row() -> None:
    source = _MODEL + textwrap.dedent("""
        from psycopg.rows import dict_row
        async def load(conn, flag: bool):
            async with conn.cursor(row_factory=dict_row) as cur:
                if flag:
                    rows: list[dict[str, object]] = await cur.fetchall()
                    return [Item.model_validate(row) for row in rows]
            return []
    """)
    assert len(PreferClassRow().check(_PATH, source)) == 1
    assert PreferDeclarativeBatchValidation().check(_PATH, source) == []


def test_annotated_local_and_generic_model_work_in_drop_loops() -> None:
    header = "from collections.abc import Sequence\nfrom pydantic import BaseModel, ValidationError\nfrom loguru import logger\n\nclass Box[T](BaseModel):\n    value: T\n\n"
    source = """
        def load(exc):
            raw: Sequence[object] = exc.errors()
            result: list[Box[int]] = []
            for row in raw:
                try:
                    result.append(Box[int].model_validate(row))
                except ValidationError:
                    logger.warning('invalid')
            return result
    """
    assert len(_check(source, header=header)) == 1
