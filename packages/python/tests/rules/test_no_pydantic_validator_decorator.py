from pathlib import Path
import runpy

from pydantic import ValidationError
import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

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


def _relation_hook(body: str) -> str:
    return (
        "from pydantic import BaseModel, model_validator\n"
        "class Agent(BaseModel):\n    @model_validator(mode='after')\n    def check(self):\n"
        + "".join(f"        {line}\n" for line in body.splitlines())
        + "        return self\n"
    )


_PREDICATE = "for skill in self.skills:\n    if any(task.count(skill.wording) != 1 for task in self.tasks):\n        raise ValueError"
_NAMES = "names = {tool.name for tool in self.tools}\n"
_RELATIONS = {
    "occurrences of nested members": "for skill in self.skills:\n    for wording in skill.rewrites:\n        if any(task.count(wording) != 1 for task in self.instructions.task.values()):\n            raise ValueError",
    "nested loops": "for skill in self.skills:\n    for language, task in self.tasks.items():\n        for wording in skill.rewrites_for(language):\n            if task.count(wording) != 1:\n                raise ValueError",
    "function": "for skill in self.skills:\n    for task in self.tasks:\n        if skill.active and collide(task, skill):\n            raise ValueError",
    "whole view": "pairs = [(skill, wording) for skill in self.skills for wording in skill.rewrites]\nfor (skill, wording), (other, second) in combinations(pairs, 2):\n    if together(skill, other) and collide(self.tasks.values(), wording, second):\n        raise ValueError",
}
_OTHER_GUARDS = {
    "constant member": "if 'voice' in self.channels and any(tool.app for tool in self.tools):\n    raise ValueError",
    "scalar field": "if any(tool.wait > self.limit for tool in self.tools):\n    raise ValueError",
    "scalar argument": "if any(accepts(tool, self.limit) for tool in self.tools):\n    raise ValueError",
    "two members of one collection": "for tool, other in combinations(self.tools, 2):\n    if collide(tool, other):\n        raise ValueError",
    "lengths": "if len(self.tools) != len(self.routes):\n    raise ValueError",
    "subset": "if not set(self.required) <= set(self.properties):\n    raise ValueError",
    "subset of names": f"{_NAMES}for name in self.enabled:\n    if name not in names:\n        raise ValueError",
    "subset by method": f"{_NAMES}if not set(self.enabled).issubset(names):\n    raise ValueError",
    "subset by count": "names = [tool.name for tool in self.tools]\nfor name in self.enabled:\n    if names.count(name) == 0:\n        raise ValueError",
    "subset by helper": f"{_NAMES}if missing(set(self.enabled), names):\n    raise ValueError",
    "subset by helper in a loop": f"{_NAMES}for name in self.enabled:\n    if is_unknown(name, names):\n        raise ValueError",
    "set method of a member": "for route in self.routes:\n    for tool in self.tools:\n        if route.needs.difference(tool.provides):\n            raise ValueError",
    "no occurrence": "for profile in self.profiles:\n    for tool in self.tools:\n        if profile.tools.count(tool.name) == 0:\n            raise ValueError",
    "lookup": "tools = {tool.name: tool for tool in self.tools}\nfor route in self.routes:\n    if tools.get(route.tool) == None:\n        raise ValueError",
    "equal keys": "if {t.id for t in self.tools} != {r.id for r in self.routes}:\n    raise ValueError",
    "both differences": f"{_NAMES}used = {{r.tool for r in self.routes}}\nif names - used or used - names:\n    raise ValueError",
    "side list": "for tool in self.tools:\n    if tool.name in self.required and not tool.enabled:\n        raise ValueError",
    "parallel collections": "if any(differ(a, b) for a, b in zip(self.tools, self.routes)):\n    raise ValueError",
    "type test": "for tool in self.tools:\n    for route in self.routes:\n        if isinstance(tool, type(route)):\n            raise ValueError",
    "listed fields": "for control in (self.link, self.button):\n    if clash(control, self.id):\n        raise ValueError",
    "range": "for index in range(self.count):\n    if any(clash(index, tool) for tool in self.tools):\n        raise ValueError",
    "alternative": "for skill in self.skills:\n    for task in self.tasks:\n        if collide(task, skill) or skill.blank:\n            raise ValueError",
    "second guard": f"{_PREDICATE}\nif self.mode == self.other:\n    raise ValueError",
    "else": f"{_PREDICATE}\n    else:\n        raise TypeError",
    "delegated": f"{_PREDICATE}\nself.check_mode()",
    "rewrites": f"{_PREDICATE}\nself.tools = ()",
}


def test_only_predicates_over_two_collections_stay_silent(subtests: pytest.Subtests) -> None:
    for expected, table in enumerate((_RELATIONS, _OTHER_GUARDS)):
        for name, body in table.items():
            with subtests.test(name):
                findings = NoPydanticValidatorDecorator().check(Path("app/models.py"), _relation_hook(body))
                assert [finding.severity for finding in findings] == [Severity.ERROR] * expected


_EMPTY_UPDATE = """\
from pydantic import MISSING, BaseModel, model_validator
class UpdateProject(BaseModel):
    name: str | MISSING = MISSING
    @model_validator(mode="after")
    def check(self):
        if all(value is MISSING for _, value in self):
            message = "Set at least one field"
            raise ValueError(message)
        return self
"""
_ALL_MISSING = "all(value is MISSING for _, value in self)"


@pytest.mark.parametrize(
    "test",
    [
        pytest.param(_ALL_MISSING, id="every-value-missing"),
        pytest.param("all(value is MISSING for value in dict[str, object](self).values())", id="typed-values"),
        pytest.param("all(value is MISSING for value in dict(self).values())", id="untyped-values"),
        pytest.param("not self.model_fields_set", id="no-field-set"),
        pytest.param("self.model_fields_set == set()", id="equals-empty-set"),
        pytest.param("len(self.model_fields_set) == 0", id="zero-fields-set"),
    ],
)
def test_validator_that_only_refuses_an_empty_update_stays_silent(test: str) -> None:
    source = _EMPTY_UPDATE.replace(_ALL_MISSING, test)
    assert NoPydanticValidatorDecorator().check(Path("app/models.py"), source) == []


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param(_ALL_MISSING, "not self.model_dump()", id="serialized-output"),
        pytest.param(_ALL_MISSING, "self.name is MISSING", id="one-field"),
        pytest.param(_ALL_MISSING, "not self.model_fields_set - {'version'}", id="some-fields-do-not-count"),
        pytest.param(_ALL_MISSING, "not self.model_fields_set or self.name == ''", id="second-condition"),
        pytest.param(_ALL_MISSING, "all(value is None for _, value in self)", id="nulls"),
        pytest.param(_ALL_MISSING, "all(name is MISSING for name, value in self)", id="field-names"),
        pytest.param(_ALL_MISSING, "all(name is MISSING for name in dict(self).keys())", id="field-name-keys"),
        pytest.param(_ALL_MISSING, "all(value is MISSING for value in dict(self.name).values())", id="other-mapping"),
        pytest.param(_ALL_MISSING, "all(value is MISSING for _, value in self if value)", id="filtered"),
        pytest.param("import MISSING, BaseModel", "import BaseModel", id="unknown-sentinel"),
        pytest.param('mode="after"', 'mode="before"', id="before"),
        pytest.param(
            "        return self",
            "        if self.name == '':\n            raise ValueError\n        return self",
            id="and-more",
        ),
        pytest.param("        return self", "        self.name = 'x'\n        return self", id="rewrites"),
        pytest.param(
            "        return self", "        else:\n            raise TypeError\n        return self", id="else"
        ),
    ],
)
def test_validator_that_checks_more_than_emptiness_is_reported(old: str, new: str) -> None:
    source = _EMPTY_UPDATE.replace(old, new)
    assert source != _EMPTY_UPDATE
    findings = NoPydanticValidatorDecorator().check(Path("app/models.py"), source)
    assert [finding.severity for finding in findings] == [Severity.ERROR]


_TEXT_ALIAS = (
    "from enum import Enum, StrEnum\nfrom typing import Annotated\nfrom uuid import UUID\n"
    "from pydantic import AfterValidator, BeforeValidator, Field\n"
    "class Colour(StrEnum):\n    RED = 'red'\n"
    "def read(value: object) -> object:\n    return Colour(value) if isinstance(value, str) else value\n"
    "Stored = Annotated[Colour, BeforeValidator(read)]\n"
)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("", "", id="guarded-expression"),
        pytest.param("isinstance(value, str)", "type(value) is str", id="exact-str"),
        pytest.param(" if isinstance(value, str) else value", "", id="unconditional-enum"),
        pytest.param(
            "    return Colour(value) if isinstance(value, str) else value",
            "    'Read it.'\n    if isinstance(value, str):\n        return Colour(value)\n    return value",
            id="guard-statement",
        ),
        pytest.param("Colour(StrEnum)", "Colour(str, Enum)", id="str-mixin"),
        pytest.param("[Colour, ", "[Colour, Field(description='x'), ", id="other-metadata"),
    ],
)
def test_text_rebuilding_alias_is_a_warning(old: str, new: str) -> None:
    source = _TEXT_ALIAS.replace(old, new) if old else _TEXT_ALIAS
    [finding] = NoPydanticValidatorDecorator().check(Path("app/rows.py"), source)
    assert finding.severity is Severity.WARNING
    assert "Field(strict=False)" in finding.message
    assert (
        finding.line == source.splitlines().index(next(row for row in source.splitlines() if row[:6] == "Stored")) + 1
    )


@pytest.mark.parametrize("prefix", ["Stored = ", "type Stored = "])
def test_uuid_alias_is_reported_in_both_alias_forms(prefix: str) -> None:
    source = (
        _TEXT_ALIAS.replace("Colour(value)", "UUID(value)").replace("[Colour", "[UUID").replace("Stored = ", prefix)
    )
    [finding] = NoPydanticValidatorDecorator().check(Path("app/rows.py"), source)
    assert finding.severity is Severity.WARNING


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("Stored = ", "type Stored = ", id="type-statement-over-enum"),
        pytest.param("BeforeValidator(read)", "AfterValidator(read)", id="after"),
        pytest.param("BeforeValidator(read)", "BeforeValidator(read, json_schema_input_type=str)", id="input-schema"),
        pytest.param("BeforeValidator(read)", "Field(strict=False)", id="lax-field"),
        pytest.param("else value", "else None", id="other-input-becomes-none"),
        pytest.param("else value", "else Colour.RED", id="fallback"),
        pytest.param("Colour(value) if", "Colour(value.lower()) if", id="normalizes"),
        pytest.param("isinstance(value, str)", "value in {'red'}", id="unknown-test"),
        pytest.param("isinstance(value, str)", "isinstance(value, bytes)", id="bytes"),
        pytest.param(
            "    return Colour(value) if isinstance(value, str) else value",
            "    try:\n        return Colour(value)\n    except ValueError:\n        return Colour.RED",
            id="unknown-value-kept-readable",
        ),
        pytest.param("def read(value: object)", "def read(value: object, strict: bool = True)", id="extra-parameter"),
        pytest.param("[Colour, ", "[Colour | int, ", id="union"),
        pytest.param("Colour(StrEnum)", "Colour(Enum)", id="not-proven-string-enum"),
        pytest.param("class Colour(StrEnum):\n    RED = 'red'", "from paint import Colour", id="unresolved-type"),
    ],
)
def test_converters_that_do_more_than_read_text_stay_silent(old: str, new: str) -> None:
    assert old in _TEXT_ALIAS
    assert NoPydanticValidatorDecorator().check(Path("app/rows.py"), _TEXT_ALIAS.replace(old, new)) == []


_TEXT_FACTORY = (
    "from enum import StrEnum\nfrom functools import cache\nfrom typing import Annotated\nfrom uuid import UUID\n"
    "from pydantic import BeforeValidator\n"
    "class Colour(StrEnum):\n    RED = 'red'\n"
    "class Finish(StrEnum):\n    MATT = 'matt'\n"
    "def read(kind):\n    def parse(value):\n        return kind(value)\n    return parse\n"
    "Stored = Annotated[Colour, BeforeValidator(read(Colour))]\n"
    "StoredFinish = Annotated[Finish, BeforeValidator(read(Finish))]\n"
)


@pytest.mark.parametrize(
    "returned",
    ["kind(value)", "kind(value) if isinstance(value, str) else value"],
    ids=["unconditional", "guarded"],
)
def test_converter_factory_is_a_warning_on_each_alias(returned: str) -> None:
    source = _TEXT_FACTORY.replace("return kind(value)", f"return {returned}")
    findings = NoPydanticValidatorDecorator().check(Path("app/rows.py"), source)
    assert [(finding.line, finding.severity) for finding in findings] == [
        (14, Severity.WARNING),
        (15, Severity.WARNING),
    ]


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("read(Colour)", "read(Finish)", id="other-type"),
        pytest.param("read(Colour)", "read(Colour, Colour.RED)", id="extra-argument"),
        pytest.param("read(Colour)", "read(kind=Colour)", id="keyword"),
        pytest.param("read(Colour)", "missing(Colour)", id="unknown-factory"),
        pytest.param("Stored = ", "type Stored = ", id="type-statement-over-enum"),
        pytest.param(
            "Annotated[Colour, BeforeValidator(read(Colour))]",
            "Annotated[UUID, BeforeValidator(read(UUID))]",
            id="unconditional-uuid",
        ),
        pytest.param("def read(kind):", "def read(kind, fallback=None):", id="factory-option"),
        pytest.param("def read(kind):", "@cache\ndef read(kind):", id="decorated-factory"),
        pytest.param("    def parse(value):", "    @cache\n    def parse(value):", id="decorated-converter"),
        pytest.param("return kind(value)", "return kind(value.lower())", id="normalizes"),
        pytest.param("return kind(value)", "return kind(value) if value else None", id="blank-becomes-none"),
        pytest.param("return kind(value)", "return Colour(value)", id="fixed-type"),
        pytest.param(
            "def parse(value):\n        return kind(value)",
            "def parse(kind):\n        return kind(kind)",
            id="shadowed-type",
        ),
        pytest.param("    return parse", "    return str", id="returns-something-else"),
        pytest.param("    def parse", "    print(kind)\n    def parse", id="factory-does-more"),
    ],
)
def test_factories_that_do_more_than_read_text_stay_silent(old: str, new: str) -> None:
    source = _TEXT_FACTORY.replace("StoredFinish = Annotated[Finish, BeforeValidator(read(Finish))]\n", "")
    assert old in source
    assert NoPydanticValidatorDecorator().check(Path("app/rows.py"), source.replace(old, new)) == []


def test_unconditional_uuid_converter_stays_silent() -> None:
    source = _TEXT_ALIAS.replace("Colour(value) if isinstance(value, str) else value", "UUID(value)").replace(
        "[Colour", "[UUID"
    )
    assert NoPydanticValidatorDecorator().check(Path("app/rows.py"), source) == []


def test_text_alias_examples_read_the_same_values(tmp_path: Path) -> None:
    documentation = NoPydanticValidatorDecorator.documentation
    assert documentation is not None
    path = tmp_path / "paint.py"
    read = "\n\ndef accepted(value: object) -> bool:\n    try:\n        return PaintRow.model_validate({'colour': value}).colour is Colour.RED\n    except ValueError:\n        return False\n\n\nresults = [accepted(value) for value in ('red', Colour.RED, 'green', 1, None, ['red'])]\nschema = PaintRow.model_json_schema()\n"
    outcomes: list[tuple[object, object]] = []
    for example in ("text-rebuilding-alias", "lax-text-alias"):
        path.write_text(documentation.examples[example].focus_source + read, encoding="utf-8")
        namespace = runpy.run_path(str(path))
        outcomes.append((namespace["results"], namespace["schema"]))
    assert outcomes[0] == outcomes[1]
    assert outcomes[0][0] == [True, True, False, False, False, False]
