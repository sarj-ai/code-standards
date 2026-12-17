from pathlib import Path
import runpy

from pydantic import ValidationError
import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_pydantic_validator_decorator import NoPydanticValidatorDecorator


_FIELD = "from pydantic import BaseModel, field_validator\nclass M(BaseModel):\n    a: int\n    @field_validator('a')\n    @classmethod\n    def f(cls, a: int) -> int:\n        return a\n"
_CASES = (
    EvaluationCase("field", Language.PYTHON, _FIELD, ExpectedOutcome.MATCH),
    EvaluationCase(
        "model",
        Language.PYTHON,
        _FIELD.replace("field_validator('a')", "model_validator(mode='after')").replace(
            "field_validator", "model_validator"
        ),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "module-attribute",
        Language.PYTHON,
        _FIELD.replace(
            "from pydantic import BaseModel, field_validator", "import pydantic\nfrom pydantic import BaseModel"
        ).replace("@field_validator", "@pydantic.field_validator"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "v1-validator", Language.PYTHON, _FIELD.replace("field_validator", "validator"), ExpectedOutcome.MATCH
    ),
    EvaluationCase(
        "inline-metadata",
        Language.PYTHON,
        "from typing import Annotated\nfrom pydantic import AfterValidator, BaseModel\nclass M(BaseModel):\n    a: Annotated[str, AfterValidator(str.strip)]\n",
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "named-alias",
        Language.PYTHON,
        "from typing import Annotated\nfrom pydantic import AfterValidator, BaseModel\nName = Annotated[str, AfterValidator(str.strip)]\nclass M(BaseModel):\n    a: Name\n",
    ),
    EvaluationCase(
        "other-library",
        Language.PYTHON,
        _FIELD.replace(
            "from pydantic import BaseModel, field_validator",
            "from pydantic import BaseModel\nfrom attrs import field_validator",
        ),
    ),
    EvaluationCase("serializer", Language.PYTHON, _FIELD.replace("field_validator", "field_serializer")),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _FIELD),
    EvaluationCase(
        "suppressed",
        Language.PYTHON,
        _FIELD.replace("@field_validator('a')", "@field_validator('a')  # sarj-noqa: SARJ618 -- upstream schema"),
    ),
    EvaluationCase("malformed", Language.PYTHON, "from pydantic import field_validator\n@field_validator(\n"),
)


@pytest.mark.parametrize("case", _CASES, ids=tuple(case.case_id for case in _CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = NoPydanticValidatorDecorator().check(Path("app/models.py"), case.source)
    assert bool(findings) is (case.expected is ExpectedOutcome.MATCH)


@pytest.mark.parametrize(
    ("decorator", "statement", "advice"),
    [
        ("field_validator('a')", "return a", "Field validators"),
        ("field_validator('a', mode='before')", "return a", "Before and plain validators"),
        ("model_validator(mode='after')", "return a", "Model validators"),
        ("model_validator(mode='before')", "return a", "Before and plain validators"),
        pytest.param(
            "field_validator('a', mode='after')",
            "if len(a) != len(set(a)): raise ValueError",
            "This validator rejects duplicates",
            id="unique",
        ),
        pytest.param(
            "field_validator('a', mode='before')",
            "return Kind(a) if isinstance(a, str) else a",
            "This before validator rebuilds",
            id="strict",
        ),
        pytest.param(
            "field_validator('a', mode='before')",
            "return parse(a)",
            "Before and plain validators",
            id="strict-near-miss",
        ),
        pytest.param(
            "field_validator('a')",
            "if not a.strip(): raise ValueError",
            "This field validator rejects blank",
            id="blank",
        ),
        pytest.param(
            "field_validator('a')",
            "if a not in {'x', 'y'}: raise ValueError",
            "This field validator admits",
            id="closed",
        ),
        pytest.param("field_validator('a')", "if a < 1: raise ValueError", "This validator checks", id="bound"),
        pytest.param(
            "field_validator('a')", "if len(a) > MAX_ITEMS: raise ValueError", "This validator checks", id="len-bound"
        ),
        pytest.param(
            "field_validator('a')", "if a < other: raise ValueError", "Field validators", id="bound-near-miss"
        ),
    ],
)
def test_advice_matches_hook_kind(decorator: str, statement: str, advice: str) -> None:
    source = (
        _FIELD.replace("field_validator('a')", decorator)
        .replace("import BaseModel, field_validator", "import BaseModel, field_validator, model_validator")
        .replace("return a", statement)
    )
    [finding] = NoPydanticValidatorDecorator().check(Path("app/models.py"), source)
    assert finding.message.startswith(advice)


@pytest.mark.parametrize(
    ("test", "advice"),
    [
        ("self.a is None", "This model validator only"),
        ("self.a < 0", "This validator checks a numeric or length bound"),
        pytest.param("len(self.a) > 3", "This validator checks a numeric or length bound", id="model-len-bound"),
        ("self.a < limit", "Model validators"),
        pytest.param("self.a != sum(self.b)", "This model validator checks a stored field", id="derived"),
        pytest.param(
            "self.c is not None and self.a != self.c.a",
            "This model validator checks a stored field",
            id="derived-guarded",
        ),
        pytest.param(
            "isinstance(self.a, Kind) and self.b is None",
            "This model validator allows an optional field",
            id="isinstance",
        ),
        pytest.param("not (self.a or self.b is not None)", "This model validator only", id="at-least-one"),
        pytest.param("(self.a is None) != (self.b is None)", "This model validator only", id="all-or-none"),
        pytest.param("self.a == (self.b is not None)", "This model validator allows an optional field", id="flag"),
        pytest.param("self.a > self.b", "This model validator orders two fields", id="ordering"),
        pytest.param(
            "self.a is not None and self.b is not None and self.a >= self.b",
            "This model validator orders two fields",
            id="ordering-guarded",
        ),
        pytest.param(
            "self.a is not None and self.b is not Kind.X",
            "This model validator allows an optional field",
            id="selection",
        ),
    ],
)
def test_model_advice_matches_check(test: str, advice: str) -> None:
    source = (
        _FIELD.replace("    a: int\n", "    a: bool\n    b: int | None\n    c: int | None\n")
        .replace("field_validator('a')", "model_validator(mode='after')")
        .replace("field_validator", "model_validator")
        .replace("        return a", f"        if {test}:\n            raise ValueError\n        return self")
    )
    [finding] = NoPydanticValidatorDecorator().check(Path("app/models.py"), source)
    assert finding.message.startswith(advice)


def _model_validator(*statements: str) -> str:
    return (
        "from datetime import timedelta\nfrom pydantic import BaseModel, model_validator\n"
        "class Query(BaseModel):\n"
        "    @model_validator(mode='after')\n"
        "    def check(self):\n"
        + "".join(f"        {statement}\n" for statement in statements)
        + "        return self\n"
    )


@pytest.mark.parametrize(
    ("statements", "orders"),
    [
        (("if self.low < self.middle > self.high: raise ValueError",), True),
        (("if self.range.low >= self.range.high: raise ValueError",), True),
        (("length = self.end - self.start", "if length <= timedelta(): raise ValueError"), True),
        (("if (self.end - self.start).total_seconds() > MAX_WINDOW: raise ValueError",), True),
        (("start = self.start", "if self.end <= start: raise ValueError"), True),
        (("if self.start <= self.start: raise ValueError",), False),
        (("if set(self.start) <= set(self.end): raise ValueError",), False),
        (("if self.port > ip_address(self.addr).max_prefixlen: raise ValueError",), False),
        (("if distance > MAX_WINDOW: raise ValueError", "distance = self.end - self.start"), False),
        (
            ("if self.enabled:", "    distance = self.end - self.start", "if distance < 0: raise ValueError"),
            False,
        ),
    ],
)
def test_model_ordering_requires_distinct_fields_or_a_proven_difference(
    statements: tuple[str, ...], orders: bool
) -> None:
    [finding] = NoPydanticValidatorDecorator().check(Path("app/models.py"), _model_validator(*statements))
    assert finding.message.startswith("This model validator orders two fields") is orders


def test_compound_model_hook_points_to_each_additional_guard() -> None:
    source = _model_validator(
        "length = self.end - self.start",
        "if length <= timedelta(): raise ValueError",
        "if length > MAX_WINDOW: raise ValueError",
        "if self.granularity == 'hour' and self.extra is None: raise ValueError",
        "if len(self.ids) != len(set(self.ids)): raise ValueError",
    )
    primary, ordering, selection = NoPydanticValidatorDecorator().check(Path("app/models.py"), source)
    assert primary.severity is Severity.ERROR
    assert primary.message.startswith("This validator rejects duplicates")
    assert [(item.line, item.severity, item.fixes) for item in (ordering, selection)] == [
        (7, Severity.WARNING, ()),
        (9, Severity.WARNING, ()),
    ]
    assert "orders two fields" in ordering.message
    assert "allowed combinations" in selection.message


@pytest.mark.parametrize(
    "statements",
    [
        ("if self.low > self.high: raise ValueError", "if self.start >= self.end: raise ValueError"),
        ("if self.low > self.high or len(self.ids) != len(set(self.ids)): raise ValueError",),
        ("if self.first == self.second: raise ValueError", "if len(self.ids) != len(set(self.ids)): raise ValueError"),
        (
            "if self.granularity == 'hour':",
            "    if self.low > self.high: raise ValueError",
            "if len(self.ids) != len(set(self.ids)): raise ValueError",
        ),
        (
            "if self.extra is None: raise ValueError",
            "if self.kind == 'hour' and self.tags is None: raise ValueError",
        ),
    ],
)
def test_single_family_or_joined_guards_keep_one_diagnostic(statements: tuple[str, ...]) -> None:
    assert len(NoPydanticValidatorDecorator().check(Path("app/models.py"), _model_validator(*statements))) == 1


def test_compound_findings_follow_decorator_suppression() -> None:
    source = _model_validator(
        "if self.low > self.high: raise ValueError", "if len(self.ids) != len(set(self.ids)): raise ValueError"
    ).replace("@model_validator(mode='after')", "@model_validator(mode='after')  # sarj-noqa: SARJ618 -- wire contract")
    assert NoPydanticValidatorDecorator().check(Path("app/models.py"), source) == []


def test_inline_field_reports_once() -> None:
    source = "from typing import Annotated\nfrom pydantic import AfterValidator, BaseModel\nclass M(BaseModel):\n    a: Annotated[str, AfterValidator(str.strip), AfterValidator(str.lower)]\n"
    assert len(NoPydanticValidatorDecorator().check(Path("app/models.py"), source)) == 1


def test_documented_examples() -> None:
    verify_native_rule(NoPydanticValidatorDecorator, analyze)


def test_non_blank_example_preserves_python_whitespace_validation(tmp_path: Path) -> None:
    documentation = NoPydanticValidatorDecorator.documentation
    assert documentation is not None
    source = documentation.examples["precise-type"].focus_source
    path = tmp_path / "mapping.py"
    path.write_text(source + "\nPostTurnMapping(response='\\x1c')\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        runpy.run_path(str(path))

    response = "  وَعَلَيْكُمُ  "
    path.write_text(source + f"\nresult = PostTurnMapping(response={response!r}).response\n", encoding="utf-8")
    assert runpy.run_path(str(path))["result"] == response


@pytest.mark.parametrize(
    ("body", "reports"),
    [
        ("return a if info.context else a", False),
        ("check(info, a)\n        return a", False),
        ("return a if info.field_name else a", True),
    ],
    ids=("reads-context", "passes-info", "reads-field-name"),
)
def test_validation_context_hooks_are_exempt(body: str, *, reports: bool) -> None:
    source = _FIELD.replace("from pydantic import", "from pydantic import ValidationInfo,").replace(
        "def f(cls, a: int) -> int:\n        return a",
        f"def f(cls, a: int, info: ValidationInfo) -> int:\n        {body}",
    )
    assert bool(NoPydanticValidatorDecorator().check(Path("app/models.py"), source)) is reports


@pytest.mark.parametrize(
    ("body", "advice"),
    [
        pytest.param(
            "if not valid_template(a):\n            raise ValueError\n        return a",
            "This field validator checks or rewrites",
            id="helper-check",
        ),
        pytest.param("return to_utc(a)", "This field validator checks or rewrites", id="rewrite"),
        pytest.param(
            "if a not in ALLOWED:\n            raise ValueError\n        return a",
            "This field validator admits",
            id="closed-constant",
        ),
        pytest.param(
            "if parse(a) < 0:\n            raise ValueError\n        return a",
            "Field validators",
            id="order-stays-generic",
        ),
    ],
)
def test_field_advice_names_the_refined_type(body: str, advice: str) -> None:
    source = _FIELD.replace("        return a", f"        {body}")
    [finding] = NoPydanticValidatorDecorator().check(Path("app/models.py"), source)
    assert finding.message.startswith(advice)


def test_model_rewrite_and_helper_uniqueness() -> None:
    rewrite = (
        _FIELD.replace("field_validator('a')", "model_validator(mode='after')")
        .replace("field_validator", "model_validator")
        .replace(
            "def f(cls, a: int) -> int:\n        return a",
            "def f(self) -> Self:\n        self.a = 0\n        return self",
        )
    )
    helper = (
        "from collections import Counter\n"
        + rewrite.replace("self.a = 0", "_reject_duplicates(self.a)")
        + "def _reject_duplicates(items):\n    if [k for k, n in Counter(items).items() if n > 1]:\n        raise ValueError\n"
    )
    [rewritten] = NoPydanticValidatorDecorator().check(Path("app/models.py"), rewrite)
    [unique] = NoPydanticValidatorDecorator().check(Path("app/models.py"), helper)
    assert rewritten.message.startswith("This model validator rewrites fields")
    assert unique.message.startswith("This validator rejects duplicates")


def test_clock_bound_hooks_are_exempt() -> None:
    source = (
        "from datetime import datetime, timedelta\n"
        + _FIELD.replace("    a: int", "    a: datetime").replace(
            "def f(cls, a: int) -> int:\n        return a",
            "def f(cls, a: datetime) -> datetime:\n        return min(a, latest())",
        )
        + "def latest() -> datetime:\n    return datetime.now() + timedelta(days=7)\n"
    )
    assert not NoPydanticValidatorDecorator().check(Path("app/models.py"), source)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from pydantic import BaseModel, field_validator\n\n\nclass M(BaseModel):\n    tags: frozenset[str]\n    name: str\n\n"
            "    @field_validator('tags')\n    @classmethod\n    def _non_empty(cls, v: frozenset[str]) -> frozenset[str]:\n"
            "        if not v:\n            msg = 'tags are required'\n            raise ValueError(msg)\n        return v\n",
            id="non-empty-collection-error-and-schema",
        ),
        pytest.param(
            "from datetime import timedelta\n\nfrom pydantic import BaseModel, Field, field_validator\n\nMAX = timedelta(hours=1)\n\n\n"
            "class M(BaseModel):\n    ttl: timedelta = Field(default=timedelta(minutes=5), alias='TTL')\n\n"
            "    @field_validator('ttl')\n    @classmethod\n    def _bounded(cls, value: timedelta) -> timedelta:\n"
            "        if not timedelta(0) < value <= MAX:\n            raise ValueError\n        return value\n",
            id="chained-bound-evaluation-timing",
        ),
        pytest.param(
            "from pydantic import BaseModel, field_validator\n\n\nclass M(BaseModel):\n    n: int = 3\n\n"
            "    @field_validator('n')  # type: ignore[arg-type]\n    @classmethod\n    def _bounded(cls, n: int) -> int:\n"
            "        if n < 1 or n > 10:\n            raise ValueError\n        return n\n",
            id="either-side-bound-with-directive",
        ),
    ],
)
def test_reported_bound_hooks_preserve_validator_behavior(source: str) -> None:
    path = Path("app/models.py")
    rule = NoPydanticValidatorDecorator()
    [finding] = rule.check(path, source)
    assert finding.code == "SARJ618"
    assert not finding.fixes
    fixed = fix_source(path, source, rule_ids=[rule.id])
    assert fixed == source
    assert fix_source(path, fixed, rule_ids=[rule.id]) == fixed


_OFFSET_HOOK = (
    "from datetime import datetime\nfrom typing import Annotated, Self\n"
    "from pydantic import AfterValidator, BaseModel, field_validator, model_validator\n"
)


@pytest.mark.parametrize(
    ("source", "lines"),
    [
        pytest.param(
            _OFFSET_HOOK + "def _future(value: datetime | None) -> datetime | None:\n"
            "    if value is None:\n        return None\n"
            "    if value.tzinfo is None or value.utcoffset() is None:\n        raise ValueError('needs an offset')\n"
            "    if value <= datetime.now():\n        raise ValueError('past')\n    return value\n"
            "Start = Annotated[datetime | None, AfterValidator(_future)]\n"
            "class Batch(BaseModel):\n    start_at: Start = None\n",
            [7],
            id="alias-guard-reading-the-clock",
        ),
        pytest.param(
            _OFFSET_HOOK
            + "class Call(BaseModel):\n    started: datetime\n    who: str | None = None\n    what: str | None = None\n"
            "    @model_validator(mode='after')\n    def _check(self) -> Self:\n"
            "        if self.started.tzinfo is None:\n            raise ValueError('aware')\n"
            "        if self.what and self.who is None:\n            raise ValueError('who')\n        return self\n",
            [8, 10],
            id="compound-model-guard",
        ),
        pytest.param(
            _OFFSET_HOOK + "class Evidence(BaseModel):\n    scheduled_at: datetime | None\n    done: bool\n"
            "    @property\n    def passed(self) -> bool:\n"
            "        if self.scheduled_at is None or self.scheduled_at.utcoffset() is None:\n            return False\n"
            "        return self.done\n",
            [9],
            id="model-property",
        ),
    ],
)
def test_offset_checks_point_to_aware_datetime(source: str, lines: list[int]) -> None:
    findings = NoPydanticValidatorDecorator().check(Path("app/models.py"), source)
    assert [finding.line for finding in findings] == lines
    assert "AwareDatetime" in findings[-1].message


@pytest.mark.parametrize(
    "hook",
    [
        (
            "@field_validator('at')\n    @classmethod\n    def _aware(cls, value: datetime) -> datetime:\n"
            "        if value.tzinfo is None:\n            raise ValueError('aware')\n        return value\n"
        ),
        (
            "@model_validator(mode='after')\n    def _aware(self) -> Self:\n"
            "        if self.at.tzinfo is None:\n            raise ValueError('aware')\n        return self\n"
        ),
    ],
    ids=("field-validator", "model-validator"),
)
def test_offset_hook_advice_names_aware_datetime(hook: str) -> None:
    source = _OFFSET_HOOK + f"class Event(BaseModel):\n    at: datetime\n    {hook}"
    [finding] = NoPydanticValidatorDecorator().check(Path("app/models.py"), source)
    assert finding.severity is Severity.ERROR
    assert "AwareDatetime" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _OFFSET_HOOK + "class Session(BaseModel):\n    created_at: datetime\n    def expires(self) -> datetime:\n"
            "        moment = self.created_at\n        if self.created_at.tzinfo is None:\n"
            "            moment = self.created_at.replace(tzinfo=None)\n        return moment\n",
            id="legacy-conversion",
        ),
        pytest.param(
            _OFFSET_HOOK + "class Window(BaseModel):\n    starts: str\n    def zoned(self, moment: datetime) -> bool:\n"
            "        return moment.tzinfo is not None\n",
            id="argument-not-field",
        ),
        pytest.param(
            "from dataclasses import dataclass\nfrom datetime import datetime\n"
            "@dataclass\nclass Policy:\n    created_at: datetime\n"
            "    def valid(self) -> bool:\n        return self.created_at.tzinfo is not None\n",
            id="dataclass",
        ),
        pytest.param(
            _OFFSET_HOOK
            + "def _zoned(value: datetime) -> datetime:\n    return value if value.tzinfo is not None else value.astimezone()\n"
            "Zoned = Annotated[datetime, AfterValidator(_zoned)]\n",
            id="converting-alias",
        ),
        pytest.param(
            _OFFSET_HOOK + "from pydantic import AwareDatetime\nclass Event(BaseModel):\n    at: AwareDatetime\n",
            id="aware",
        ),
    ],
)
def test_offset_negatives_stay_silent(source: str) -> None:
    assert NoPydanticValidatorDecorator().check(Path("app/models.py"), source) == []
