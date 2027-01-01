from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, RootModel, ValidationError, model_validator
import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language, RuleProblem, problem_key, relative_path
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze, check_source, main
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules import REGISTRY
from sarj_python_lint.rules.prefer_discriminated_model_union import PreferDiscriminatedModelUnion


_BASE = (
    "from typing import Literal, Self\n"
    "from pydantic import BaseModel, model_validator\n"
    "class Delivery(BaseModel):\n"
    "    kind: Literal['email', 'pickup']\n"
    "    address: str | None = None\n"
    "    @model_validator(mode='after')\n"
    "    def validate_address(self) -> Self:\n"
    "        if self.kind == 'email' and self.address is None:\n"
    "            raise ValueError('Email requires an address')\n"
    "        return self\n"
)

_PROBLEM = RuleProblem(
    key=problem_key("literal-tag-dependent-required-payload"),
    summary="A direct after validator proves a tag-dependent field requirement missing from the model type.",
    harm="Consumers must repeat None guards and static checking admits a payload state rejected by the model validator.",
    languages=(Language.PYTHON,),
    bad_examples=(_BASE,),
    good_examples=(tuple(PreferDiscriminatedModelUnion.public_examples().values())[1].focus_source,),
    exclusions=(
        "Independent nullable fields, open or computed tags, inherited models and opaque validators remain excluded.",
        "Optional fields in other variants remain legal unless an explicit invariant excludes them.",
    ),
)


def _check(source: str, path: str = "app/models.py"):
    return PreferDiscriminatedModelUnion().check(Path(path), source)


_CONSTRUCTOR_MODEL = """\
from typing import Literal
from pydantic import BaseModel
class Batch(BaseModel):
    phase: Literal['stopped', 'completed']
    items: list[int] | None = None
"""
_CONSTRUCTORS = "Batch(phase='stopped')\nBatch(phase='completed', items=[1])\n"
_CONSTRUCTOR_PROPERTY = "    @property\n    def item_count(self) -> int:\n        return len(self.items or [])\n"
_OPAQUE_CONSTRUCTORS = (
    "def build(previous, items):\n"
    "    Batch(phase='stopped', items=None)\n"
    "    Batch(phase='completed', items=previous.items)\n"
    "    Batch(phase='completed', items=items)\n"
)
_FIELD_MODEL = _CONSTRUCTOR_MODEL.replace("import BaseModel", "import BaseModel, Field")
_PARTIAL_DOMAIN_MODEL = _CONSTRUCTOR_MODEL.replace("'completed']", "'completed', 'queued']")


def test_constructor_finding_lists_each_correlated_payload() -> None:
    source = PreferDiscriminatedModelUnion.public_examples()["producer-dependent-payload"].focus_source
    [finding] = _check(source)
    assert finding.line == 3
    assert finding.severity is Severity.ERROR
    assert "`unavailable_part` with `reason` in {'availability'}" in finding.message
    assert "`byte_limit` with `reason` in {'download_limit'}" in finding.message


@pytest.mark.parametrize("ambiguous", ["", "import models\nmodels.Check = alternate\n", "from models import *\n"])
def test_constructor_finding_resolves_imported_enum_and_cross_module_producers(tmp_path: Path, ambiguous: str) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '0.0.0'\n")
    (tmp_path / "status.py").write_text(
        "from enum import StrEnum\nclass State(StrEnum):\n    READY = 'r'\n    WAITING = 'w'\n    PAUSED = 'p'\n"
    )
    model = tmp_path / "models.py"
    model.write_text(
        "from typing import ClassVar\nfrom status import State\nfrom pydantic import BaseModel, ConfigDict\n"
        "class Check(BaseModel):\n    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)\n"
        "    state: State\n    detail: str | None = None\n"
        "def keep(other):\n    return other.model_copy(update={'unrelated': True})\n"
    )
    (tmp_path / "start.py").write_text(
        "import models as models\nfrom status import State as Status\n"
        "def start(name):\n    return models.Check(state=Status.WAITING, detail=f'Checking {name}')\n"
    )
    (tmp_path / "finish.py").write_text(
        "from models import Check as Result\nfrom status import State\n"
        "Result(state=State.READY, detail=None)\nResult(state=State.PAUSED, detail='Paused')\n"
    )
    (tmp_path / "other.py").write_text(ambiguous)
    (tmp_path / "test_check.py").write_text("from models import Check\nCheck(state=some_state)\n")
    findings = analyze([PreferDiscriminatedModelUnion.id], [model], root=tmp_path)
    if ambiguous:
        assert findings == []
        return
    [finding] = findings
    assert finding.path == model
    assert "`detail` with `state` in {State.PAUSED, State.WAITING}" in finding.message


@pytest.mark.parametrize(
    "declaration",
    [
        "from dataclasses import dataclass, field\n@dataclass\nclass Batch:\n    phase: bool\n    items: list[int] | None = field(default=None)\n",
        "from typing import NotRequired, Optional, TypedDict\nclass Batch(TypedDict):\n    phase: bool\n    items: NotRequired[Optional[list[int]]]\n",
    ],
    ids=("dataclass", "typed-dict"),
)
def test_boolean_tag_supports_dataclass_and_omittable_typed_dict_fields(declaration: str) -> None:
    [finding] = _check(f"{declaration}Batch(phase=False)\nBatch(phase=True, items=[1])\n")
    assert "`items` with `phase` in {True}" in finding.message


@pytest.mark.parametrize(
    "extra",
    [
        "Batch(phase='completed')\n",
        "Batch(phase=phase, items=[1])\n",
        "Batch(phase='stopped', items=possibly_none)\n",
        "Batch(phase='stopped', items=maybe_items())\n",
        "Batch(**keywords)\n",
        "Batch('stopped')\n",
        "Batch.model_validate_json(data)\n",
        "Batch.model_construct(phase='completed')\n",
        "def update(b: Batch):\n    return b.model_copy(update={'phase': 'stopped'})\n",
        "def update(b: Batch):\n    return b.ｍodel_copy(update={'phase': 'stopped'})  # replace\n",
        "class Override(Batch):\n    pass\n",
        "Alias = Batch\nAlias(phase='completed')\n",
        "def construct(Batch):\n    return Batch(phase='completed')\n",
    ],
    ids=(
        "independent-optional",
        "dynamic-tag",
        "unknown-name",
        "opaque-call",
        "unpacking",
        "positional",
        "validation",
        "unchecked-construction",
        "replacement",
        "normalized-replacement",
        "subclass",
        "escaped-constructor",
        "shadowed",
    ),
)
def test_incomplete_constructor_evidence_abstains(extra: str) -> None:
    assert _check(_CONSTRUCTOR_MODEL + _CONSTRUCTORS + extra) == []


@pytest.mark.parametrize(
    ("model", "calls", "reports"),
    [
        (_CONSTRUCTOR_MODEL, "", False),
        (_CONSTRUCTOR_MODEL, "Batch(phase='completed', items=[1])\n", False),
        (_CONSTRUCTOR_MODEL, "Batch(phase=phase, items=[1])\n", False),
        (_CONSTRUCTOR_MODEL + _CONSTRUCTOR_PROPERTY, _OPAQUE_CONSTRUCTORS, True),
        (_CONSTRUCTOR_MODEL + _CONSTRUCTOR_PROPERTY.removeprefix("    @property\n"), _OPAQUE_CONSTRUCTORS, False),
        (_CONSTRUCTOR_MODEL, _CONSTRUCTORS.replace("items=[1]", "items=None"), False),
        (_CONSTRUCTOR_MODEL, _OPAQUE_CONSTRUCTORS.replace("items=None", "items=items"), False),
        (_PARTIAL_DOMAIN_MODEL, _OPAQUE_CONSTRUCTORS, False),
        (_CONSTRUCTOR_MODEL + "    counts: tuple[int, ...] = ()\n", _CONSTRUCTORS, True),
        (_CONSTRUCTOR_MODEL + "    counts: tuple[int, ...] = (1,)\n", _CONSTRUCTORS, False),
        (_CONSTRUCTOR_MODEL, _CONSTRUCTORS + "isinstance(value, Batch)\n", True),
        (_CONSTRUCTOR_MODEL, _CONSTRUCTORS + "isinstance(value, (Batch, str))\n", True),
        (_CONSTRUCTOR_MODEL, _CONSTRUCTORS + "match value:\n    case Batch():\n        pass\n", True),
        (_CONSTRUCTOR_MODEL, _CONSTRUCTORS + "match value:\n    case Batch(phase='stopped'):\n        pass\n", True),
        (_CONSTRUCTOR_MODEL, _CONSTRUCTORS + "kind = Batch\n", False),
        (_CONSTRUCTOR_MODEL.replace(" = None", ""), _OPAQUE_CONSTRUCTORS, True),
        (_FIELD_MODEL.replace("= None", "= Field(description='Items')"), _OPAQUE_CONSTRUCTORS, True),
        (_FIELD_MODEL.replace("= None", "= Field(...)"), _OPAQUE_CONSTRUCTORS, True),
        (_FIELD_MODEL.replace("= None", "= Field(default=[1])"), _OPAQUE_CONSTRUCTORS, False),
        (
            _FIELD_MODEL.replace("import Literal", "import Annotated, Literal").replace(
                "list[int] | None = None", "Annotated[list[int] | None, Field(default=[1])]"
            ),
            _OPAQUE_CONSTRUCTORS,
            False,
        ),
        (_CONSTRUCTOR_MODEL, _OPAQUE_CONSTRUCTORS.replace("items=items", "items=items if previous else None"), False),
    ],
    ids=(
        "no-calls",
        "one-observed-tag",
        "dynamic-tag",
        "read-only-property",
        "ordinary-method",
        "explicit-none-only",
        "keyword-on-every-tag",
        "partial-domain-opaque",
        "empty-tuple-default",
        "nonempty-tuple-default",
        "isinstance",
        "isinstance-tuple",
        "match-class-pattern",
        "match-class-pattern-with-keywords",
        "class-alias-escape",
        "required-nullable",
        "required-nullable-field-call",
        "required-nullable-ellipsis",
        "non-null-default",
        "non-null-annotated-default",
        "conditional-none",
    ),
)
def test_constructor_payload_evidence(model: str, calls: str, *, reports: bool) -> None:
    findings = _check(model + calls)
    if reports:
        [finding] = findings
        assert "`items` with `phase` in {'completed'}" in finding.message
    else:
        assert findings == []


@pytest.mark.parametrize(
    ("base_body", "reports"),
    [
        ("    model_config = ConfigDict(frozen=True)\n", True),
        ("    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)\n", True),
        ("    inherited: int = 0\n", False),
    ],
    ids=("plain-config", "annotated-config", "inherited-field"),
)
def test_constructor_proof_for_local_pydantic_base(base_body: str, *, reports: bool) -> None:
    source = (
        "from typing import ClassVar, Literal\n"
        "from pydantic import BaseModel, ConfigDict, Field\n"
        f"class BatchBase(BaseModel):\n{base_body}"
        "class Batch(BatchBase):\n"
        "    phase: Literal['stopped', 'completed']\n"
        "    items: list[int] | None = Field(default=None)\n"
    )
    findings = _check(f"{source}{_CONSTRUCTORS}")
    if reports:
        [finding] = findings
        assert "`items` with `phase` in {'completed'}" in finding.message
    else:
        assert findings == []


@pytest.mark.parametrize(
    ("operation", "reports"),
    [
        ("from dataclasses import replace as evolve\nevolve(batch, phase='completed')\n", False),
        ("def update(batch: Batch):\n    import copy as cp\n    cp.replace(batch, phase='completed')\n", False),
        ("class Service:\n    def replace(self, record): ...\nService().replace(batch)\n", True),
    ],
    ids=("imported-alias", "nested-module-alias", "unrelated-method"),
)
def test_constructor_replacements_require_resolved_imports(operation: str, *, reports: bool) -> None:
    source = (
        "from dataclasses import dataclass\n"
        "from typing import Literal\n@dataclass\nclass Batch:\n"
        "    phase: Literal['stopped', 'completed']\n    items: list[int] | None = None\n"
    )
    findings = _check(source + _CONSTRUCTORS + "batch = Batch(phase='stopped')\n" + operation)
    assert [finding.code for finding in findings] == ([PreferDiscriminatedModelUnion.code] if reports else [])


@pytest.mark.parametrize("owner_first", [True, False])
def test_outcome_owner_takes_precedence(*, owner_first: bool) -> None:
    source = (
        "from pydantic import BaseModel\nclass CanaryResult(BaseModel, frozen=True):\n"
        "    passed: bool\n    error: str | None = None\n"
        "CanaryResult(passed=True)\nCanaryResult(passed=False, error='stopped')\n"
    )
    names = ("prefer-outcome-variants", PreferDiscriminatedModelUnion.id)
    rules = [REGISTRY[name]() for name in (names if owner_first else reversed(names))]
    assert [finding.code for finding in check_source(rules, Path("app/canary.py"), source)] == ["SARJ571"]


def test_validator_error_takes_precedence_over_constructor_finding() -> None:
    source = _BASE + "Delivery(kind='email', address='person@example.com')\nDelivery(kind='pickup')\n"
    [finding] = _check(source)
    assert finding.severity is Severity.ERROR
    assert finding.line == 8


def test_constructor_finding_respects_suppression_on_record() -> None:
    source = _CONSTRUCTOR_MODEL.replace(
        "class Batch(BaseModel):", "class Batch(BaseModel):  # sarj-noqa: SARJ510 -- Public batch wire format."
    )
    assert _check(source + _CONSTRUCTORS) == []


def test_constructor_proof_requires_resolvable_modules_in_a_multi_file_project(tmp_path: Path) -> None:
    model, other = tmp_path / "model.py", tmp_path / "other.py"
    model.write_text(_CONSTRUCTOR_MODEL + _CONSTRUCTORS)
    other.write_text("import model\n")
    assert analyze([PreferDiscriminatedModelUnion.id], [model, other], root=tmp_path) == []


_GENERIC_OUTCOME = """from typing import Annotated, Literal
from pydantic import BaseModel, Field
class Success[T](BaseModel):
    value: T
class Error[E](BaseModel):
    error: E
type Result[T, E] = Success[T] | Error[E]
"""


@pytest.mark.parametrize(
    "alias", ["type Result[T, E] = Success[T] | Error[E]", "type Result = Success[str] | Error[int]"]
)
def test_generic_data_union_requires_discriminator(alias: str) -> None:
    source = _GENERIC_OUTCOME.replace("type Result[T, E] = Success[T] | Error[E]", alias)
    assert len(_check(source)) == 1


@pytest.mark.parametrize("boolean", [False, True])
@pytest.mark.parametrize("codec_metadata", [False, True])
def test_generic_disjoint_payload_independent_tags(*, boolean: bool, codec_metadata: bool) -> None:
    source = _GENERIC_OUTCOME.replace("    value: T", "    kind: Literal['success'] = 'success'\n    value: T")
    source = source.replace("    error: E", "    kind: Literal['error'] = 'error'\n    error: E")
    if boolean:
        source = source.replace("'success'", "True").replace("'error'", "False")
    if codec_metadata:
        source = source.replace(
            "= Success[T] | Error[E]", "= Annotated[Success[T] | Error[E], Field(discriminator='kind')]"
        )
    assert _check(source) == []


@pytest.mark.parametrize(
    "change",
    [
        ("Success[T] | Error[E]", "Success | Error[E]"),
        ("Success[T] | Error[E]", "Success[T, E] | Error[E]"),
        ("Success[T] | Error[E]", "T | Error[E]"),
        ("Result[T, E]", "Result[Success, E]"),
        ("type Result[T, E] = Success[T] | Error[E]", "type Result[Success, E] = 'Success[str] | Error[E]'"),
        ("Success[T](BaseModel)", "Success[BaseModel](BaseModel)"),
        ("Success[T](BaseModel)", "Success[T: str](BaseModel)"),
        ("Success[T](BaseModel)", "Success[T = str](BaseModel)"),
        ("Success[T](BaseModel)", "Success[*T](BaseModel)"),
        ("Result[T, E]", "Result[T: str, E]"),
        ("Result[T, E]", "Result[*T, E]"),
        ("Success[T] | Error[E]", "Success[T] | str"),
        ("Success[T] | Error[E]", "list[Success[T]] | Error[E]"),
    ],
    ids=(
        "bare-record",
        "record-arity",
        "parameter-variant",
        "alias-head-shadow",
        "quoted-alias-shadow",
        "base-shadow",
        "bounded-record",
        "defaulted-record",
        "variadic-record",
        "bounded-alias",
        "variadic-alias",
        "scalar-variant",
        "container-variant",
    ),
)
def test_unproven_generic_data_union_abstains(change: tuple[str, str]) -> None:
    assert _check(_GENERIC_OUTCOME.replace(*change)) == []


@pytest.mark.parametrize("annotation", ["T", "Literal[T]", "'T'", "Annotated[T, 'tag']"])
def test_parameter_dependent_tags_remain_uncertain(annotation: str) -> None:
    source = _GENERIC_OUTCOME.replace("    value: T", f"    kind: {annotation}\n    value: T")
    source = source.replace("    error: E", "    kind: Literal['error']\n    error: E")
    assert _check(source) == []


def test_generic_parameter_shadows_module_literal_import() -> None:
    source = _GENERIC_OUTCOME.replace("class Success[T]", "class Success[Literal]")
    source = source.replace("    value: T", "    kind: Literal['success']\n    value: T")
    source = source.replace("    error: E", "    kind: Literal['error']\n    error: E")
    assert _check(source) == []


def test_generic_parameter_dependent_discriminator_metadata_abstains() -> None:
    source = _GENERIC_OUTCOME.replace(
        "type Result[T, E] = Success[T] | Error[E]",
        "type Result[T, E, Field] = Annotated[Success[T] | Error[E], Field(discriminator='kind')]",
    )
    assert _check(source) == []


def test_generic_data_union_suppression_and_no_autofix() -> None:
    source = _GENERIC_OUTCOME.replace(
        "= Success[T] | Error[E]", "= Success[T] | Error[E]  # sarj-noqa: SARJ510 -- nominal contract"
    )
    assert _check(source) == []
    findings = _check(_GENERIC_OUTCOME)
    assert len(findings) == 1
    assert not findings[0].fixes


_CASES = (
    ("dependent-payload", _BASE, True),
    (
        "optional-independent",
        _BASE.replace(
            "        if self.kind == 'email' and self.address is None:\n            raise ValueError('Email requires an address')\n",
            "",
        ),
        False,
    ),
    ("open-tag", _BASE.replace("Literal['email', 'pickup']", "str"), False),
    ("one-tag", _BASE.replace("Literal['email', 'pickup']", "Literal['email']"), False),
    ("duplicate-tags", _BASE.replace("Literal['email', 'pickup']", "Literal['email', 'email']"), False),
    ("non-string-tag", _BASE.replace("Literal['email', 'pickup']", "Literal['email', 1]"), False),
    ("unknown-literal", _BASE.replace("== 'email'", "== 'courier'"), False),
    ("computed-tag", _BASE.replace("self.kind == 'email'", "self.kind.lower() == 'email'"), False),
    ("computed-value", _BASE.replace("== 'email'", "== EMAIL"), False),
    ("computed-payload", _BASE.replace("self.address is None", "getattr(self, 'address') is None"), False),
    ("nonnull-payload", _BASE.replace("str | None = None", "str"), False),
    ("missing-payload", _BASE.replace("    address: str | None = None\n", ""), False),
    ("missing-tag", _BASE.replace("    kind: Literal['email', 'pickup']\n", ""), False),
    ("falsey-is-not-absent", _BASE.replace("self.address is None", "not self.address"), False),
    ("equals-none", _BASE.replace("self.address is None", "self.address == None"), False),
    ("disjunction", _BASE.replace("'email' and", "'email' or"), False),
    ("third-condition", _BASE.replace("self.address is None:", "self.address is None and self.enabled:"), False),
    (
        "helper-validator",
        _BASE.replace(
            "        if self.kind == 'email' and self.address is None:\n            raise ValueError('Email requires an address')",
            "        check_delivery(self)",
        ),
        False,
    ),
    (
        "nested-guard",
        _BASE.replace("        if self.kind", "        if enabled:\n            if self.kind").replace(
            "            raise", "                raise"
        ),
        False,
    ),
    (
        "caught-rejection",
        _BASE.replace("        if self.kind", "        try:\n            if self.kind")
        .replace("            raise", "                raise")
        .replace("        return self", "        except ValueError:\n            pass\n        return self"),
        False,
    ),
    (
        "mutating-validator",
        _BASE.replace("        return self", "        self.address = fallback\n        return self"),
        False,
    ),
    ("noninstance-return", _BASE.replace("return self", "return other"), False),
    ("before-validator", _BASE.replace("mode='after'", "mode='before'"), False),
    ("wrap-validator", _BASE.replace("mode='after'", "mode='wrap'"), False),
    ("unknown-mode", _BASE.replace("mode='after'", "mode=MODE"), False),
    (
        "another-validator",
        _BASE.replace(
            "        return self",
            "        return self\n    @model_validator(mode='before')\n    @classmethod\n    def normalize(cls, values):\n        return values",
        ),
        False,
    ),
    ("other-method", _BASE + "    def render(self):\n        return self.kind\n", False),
    ("property-tag", _BASE + "    @property\n    def kind(self):\n        return 'email'\n", False),
    ("repeated-field", _BASE.replace("    @model_validator", "    address: str\n    @model_validator"), False),
    (
        "inherited-model",
        _BASE.replace("class Delivery(BaseModel):", "class Parent(BaseModel): pass\nclass Delivery(Parent):"),
        False,
    ),
    (
        "non-pydantic-base",
        _BASE.replace(
            "from pydantic import BaseModel, model_validator",
            "from another_framework import BaseModel, model_validator",
        ),
        False,
    ),
    (
        "non-pydantic-validator",
        _BASE.replace(
            "from pydantic import BaseModel, model_validator",
            "from pydantic import BaseModel\nfrom another_framework import model_validator",
        ),
        False,
    ),
    (
        "non-typing-literal",
        _BASE.replace(
            "from typing import Literal, Self", "from typing import Self\nfrom another_framework import Literal"
        ),
        False,
    ),
    ("model-decorator", _BASE.replace("class Delivery", "@adapt\nclass Delivery"), False),
    ("validator-decorator", _BASE.replace("    @model_validator", "    @adapt\n    @model_validator"), False),
    ("validator-extra-parameter", _BASE.replace("validate_address(self)", "validate_address(self, info)"), False),
    ("validator-variadic", _BASE.replace("validate_address(self)", "validate_address(self, **kwargs)"), False),
    ("async-validator", _BASE.replace("    def validate_address", "    async def validate_address"), False),
    ("rebound-import", _BASE.replace("class Delivery", "model_validator = custom\nclass Delivery"), False),
    ("class-import-shadow", _BASE.replace("    kind:", "    Literal: ClassVar = custom\n    kind:"), False),
    ("exception-shadow", _BASE.replace("class Delivery", "ValueError = custom\nclass Delivery"), False),
    ("local-import-shadow", _BASE + "def helper(Literal): pass\n", False),
    ("wildcard", "from other import *\n" + _BASE, False),
    ("dynamic-namespace", _BASE + "globals()['Delivery'] = custom\n", False),
    ("generated", "# @generated\n" + _BASE, False),
    ("malformed", "class Broken(:", False),
    ("comment", "# " + _BASE.replace("\n", "\n# "), False),
    ("string", repr(_BASE), False),
    ("reversed-tag", _BASE.replace("self.kind == 'email'", "'email' == self.kind"), True),
    ("reversed-none", _BASE.replace("self.address is None", "None is self.address"), True),
    (
        "reversed-conjunction",
        _BASE.replace("self.kind == 'email' and self.address is None", "self.address is None and self.kind == 'email'"),
        True,
    ),
    ("other-instance-name", _BASE.replace("self", "record"), True),
    ("reverse-union", _BASE.replace("str | None", "None | str"), True),
    ("larger-union", _BASE.replace("str | None", "str | int | None"), True),
    (
        "optional-import",
        _BASE.replace("Literal, Self", "Literal, Optional, Self").replace("str | None", "Optional[str]"),
        True,
    ),
    (
        "import-aliases",
        _BASE.replace("Literal, Self", "Literal as Tag, Self")
        .replace("Literal[", "Tag[")
        .replace("BaseModel, model_validator", "BaseModel as Model, model_validator as validate")
        .replace("(BaseModel)", "(Model)")
        .replace("@model_validator", "@validate"),
        True,
    ),
    (
        "module-aliases",
        _BASE.replace("from typing import Literal, Self", "import typing as t")
        .replace("from pydantic import BaseModel, model_validator", "import pydantic as p")
        .replace("Literal[", "t.Literal[")
        .replace("-> Self", "-> t.Self")
        .replace("(BaseModel)", "(p.BaseModel)")
        .replace("@model_validator", "@p.model_validator"),
        True,
    ),
    ("typing-extensions", _BASE.replace("from typing import", "from typing_extensions import"), True),
    (
        "functional-validator-import",
        _BASE.replace(
            "from pydantic import BaseModel, model_validator",
            "from pydantic import BaseModel\nfrom pydantic.functional_validators import model_validator",
        ),
        True,
    ),
    ("docstring", _BASE.replace("        if self.kind", '        "Validate delivery."\n        if self.kind'), True),
    ("assertion-error", _BASE.replace("raise ValueError", "raise AssertionError"), True),
    (
        "suppressed",
        _BASE.replace(
            "self.address is None:", "self.address is None:  # sarj-noqa: SARJ510 -- wire contract remains fixed"
        ),
        False,
    ),
    (
        "unrelated-suppression",
        _BASE.replace("self.address is None:", "self.address is None:  # sarj-noqa: SARJ542 -- independent advisory"),
        True,
    ),
)


@pytest.mark.parametrize(("label", "source", "matches"), _CASES, ids=[case[0] for case in _CASES])
def test_labeled_domain_states(label: str, source: str, *, matches: bool) -> None:
    case = EvaluationCase(
        label,
        Language.PYTHON,
        source,
        ExpectedOutcome.MATCH if matches else ExpectedOutcome.NO_MATCH,
        relative_path("app/models.py"),
    )
    findings = _check(case.source)
    assert len(findings) == int(case.expected is ExpectedOutcome.MATCH)


def test_native_spec_and_public_examples() -> None:
    assert _PROBLEM.bad_examples == (_BASE,)
    assert verify_native_rule(PreferDiscriminatedModelUnion, analyze) == 11


def test_multiple_variant_requirements_produce_one_model_review() -> None:
    source = _BASE.replace("    @model_validator", "    location: str | None = None\n    @model_validator").replace(
        "        return self",
        "        if self.kind == 'pickup' and self.location is None:\n"
        "            raise ValueError('Pickup requires a location')\n        return self",
    )
    [finding] = _check(source)
    assert finding.line == 9
    assert finding.col == 9
    assert finding.severity is Severity.ERROR
    assert "preserve every other accepted combination" in finding.message


@pytest.mark.parametrize(
    ("tags", "condition"),
    [
        ("1, 2", "self.kind == 1"),
        ("-1, 2", "self.kind == -1"),
        ("True, False", "self.kind is True"),
        ("True, False", "self.kind == False"),
        ("'email', 'sms', 'pickup'", "self.kind in ('email', 'sms')"),
        ("'email', 'sms', 'pickup'", "self.kind != 'pickup'"),
        ("'email', 'sms', 'pickup'", "self.kind not in ['pickup']"),
        ("'email', 'sms', 'pickup'", "self.kind == 'email' or self.kind == 'sms'"),
        ("'email', 'sms', 'pickup'", "not (self.kind == 'pickup')"),
    ],
)
def test_finite_scalar_tag_subsets(tags: str, condition: str) -> None:
    source = _BASE.replace("'email', 'pickup'", tags).replace("self.kind == 'email'", f"({condition})")
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "condition",
    [
        "(self.kind == 'email' and self.address is None)",
        "not (self.kind != 'email' or self.address is not None)",
        "self.kind == 'email' and (self.address is None or self.subject is None)",
        "(self.kind == 'email' and self.address is None) or (self.kind == 'pickup' and self.subject is None)",
    ],
)
def test_exact_rejection_region_algebra(condition: str) -> None:
    source = _BASE.replace("    @model_validator", "    subject: str | None = None\n    @model_validator")
    source = source.replace("self.kind == 'email' and self.address is None", condition)
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "        if self.kind == 'email':\n            if self.address is None:\n                raise ValueError('required')\n        return self\n",
        "        if self.kind != 'email' or self.address is not None:\n            return self\n        raise ValueError('required')\n",
        "        if self.kind == 'email' and self.address is None:\n            raise ValueError('required')\n        else:\n            return self\n",
        "        if self.kind == 'email':\n            if self.address is not None:\n                return self\n            raise ValueError('required')\n        return self\n",
    ],
)
def test_nested_and_accepted_paths_prove_the_same_requirement(body: str) -> None:
    source = _BASE[: _BASE.index("        if self.kind")] + body
    assert len(_check(source)) == 1


def test_independent_pure_after_validators_and_common_constraints() -> None:
    source = _BASE.replace("    @model_validator", "    subject: str | None = None\n    @model_validator")
    source += (
        "    @model_validator(mode='after')\n    def validate_subject(self) -> Self:\n"
        "        if self.kind == 'pickup' and self.subject is None:\n"
        "            raise ValueError('required')\n        return self\n"
    )
    assert len(_check(source)) == 1
    common = source.replace("self.kind == 'pickup' and self.subject", "self.kind == 'pickup' and self.address")
    assert _check(common) == []


@pytest.mark.parametrize(
    "condition",
    [
        "self.kind == 'email' and self.address is None and self.subject is None",
        "self.kind == 'email' and self.address is None and self.subject is not None",
        "self.kind == 'email' and (self.address is None or helper())",
        "self.kind == 'email' and self.address is None and enabled",
        "self.kind == 'email' and self.other_kind == 'email' and self.address is None",
        "self.kind == 'email' and self.address == None",
        "self.kind == 'email' and not self.address",
        "self.kind in allowed and self.address is None",
        "self.kind in ('email', unknown) and self.address is None",
    ],
)
def test_unknown_or_jointly_missing_conditions_do_not_invent_individual_requirements(condition: str) -> None:
    source = _BASE.replace(
        "    @model_validator",
        "    subject: str | None = None\n    other_kind: Literal['email', 'pickup']\n    @model_validator",
    ).replace("self.kind == 'email' and self.address is None", condition)
    assert _check(source) == []


@pytest.mark.parametrize(
    ("annotation", "condition"),
    [
        ("Literal[True, 1, 'pickup']", "self.kind == True"),
        ("Literal[1, 'pickup']", "self.kind == 1"),
        ("Literal[1.5, 2.5]", "self.kind == 1.5"),
        ("Literal[1, 2]", "self.kind == True"),
        ("Literal[True, False]", "self.kind == 1"),
        ("Literal['email', 'pickup']", "self.kind in 'email'"),
        ("Literal['email', 'pickup']", "self.kind is 'email'"),
    ],
)
def test_tag_equality_identity_and_literal_domain_boundaries(annotation: str, condition: str) -> None:
    source = _BASE.replace("Literal['email', 'pickup']", annotation).replace("self.kind == 'email'", condition)
    assert _check(source) == []


@pytest.mark.parametrize("option", ["min_length=2, max_length=1", "pattern='(?!)'", "gt=3, lt=2"])
def test_field_constraints_cannot_supply_a_non_none_inhabitance_proof(option: str) -> None:
    source = _BASE.replace("from pydantic import", "from pydantic import Field,").replace(
        "address: str | None = None", f"address: str | None = Field(default=None, {option})"
    )
    assert _check(source) == []


@pytest.mark.parametrize("option", ["alias='destination'", "description='Wire address'", "default='ready'"])
def test_passive_field_metadata_and_defaults_preserve_the_requirement(option: str) -> None:
    source = _BASE.replace("from pydantic import", "from pydantic import Field,").replace(
        "address: str | None = None", f"address: str | None = Field({option})"
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "suffix",
    [
        "Delivery.model_fields['kind'].annotation = Literal['pickup']\nDelivery.model_rebuild(force=True)\n",
        "configure(Delivery)\n",
        "Alias = Delivery\n",
        "Delivery = other\n",
        "Delivery.validate_address = replacement\n",
        "alias: object = Delivery\n",
    ],
)
def test_mutated_rebuilt_escaped_or_rebound_models_abstain(suffix: str) -> None:
    assert _check(_BASE + suffix) == []


def test_direct_validated_construction_and_type_annotations_preserve_model_identity() -> None:
    source = _BASE + "value: Delivery = Delivery.model_validate({'kind': 'pickup'})\n"
    assert len(_check(source)) == 1


def test_overridden_validator_definitions_and_implicit_class_binding_abstain() -> None:
    duplicate = _BASE + (
        "    @model_validator(mode='after')\n    def validate_address(self) -> Self:\n        return self\n"
    )
    assert _check(duplicate) == []
    assert _check(_BASE.replace("self", "cls")) == []


@pytest.mark.parametrize(
    "annotation", ["tuple[str, int] | None", "tuple[None] | None", "tuple[list[str], tuple[int, bool]] | None"]
)
def test_fixed_tuple_payloads_have_a_concrete_non_none_witness(annotation: str) -> None:
    assert len(_check(_BASE.replace("str | None", annotation))) == 1


def test_canonical_union_payload_and_imported_builtin_rejection() -> None:
    source = _BASE.replace("Literal, Self", "Literal, Self, Union").replace("str | None", "Union[str, None]")
    source = "from builtins import ValueError as Rejected\n" + source.replace("raise ValueError", "raise Rejected")
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "annotation",
    ["Literal['email'] | Literal['pickup']", "Union[Literal['email'], Literal['pickup']]", "Literal['email', None]"],
)
def test_composed_literal_domains_and_explicit_null_tag_state(annotation: str) -> None:
    source = "from typing import Union\n" + _BASE.replace("Literal['email', 'pickup']", annotation)
    assert len(_check(source)) == 1


def test_null_tag_identity_is_not_missing_input() -> None:
    source = _BASE.replace("Literal['email', 'pickup']", "Literal['email', None]").replace(
        "self.kind == 'email'", "self.kind is None"
    )
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "annotation",
    ["Literal['email'] | str", "Literal[True] | Literal[1]", "Literal['email'] | Literal['email']", "TagAlias"],
)
def test_composed_tag_domains_keep_open_collision_duplicate_and_alias_boundaries(annotation: str) -> None:
    assert _check(_BASE.replace("Literal['email', 'pickup']", annotation)) == []


def test_many_literal_tags_and_boolean_regions_are_bounded() -> None:
    tags = ",".join(repr(str(index)) for index in range(2000))
    source = _BASE.replace("Literal['email', 'pickup']", f"Literal[{tags}]").replace("== 'email'", "== '0'")
    assert _check(source) == []


def test_rejection_region_complexity_abstains_without_changing_ordinary_cases() -> None:
    alternatives = " or ".join("self.address is None" for _ in range(256))
    source = _BASE.replace("self.address is None:", f"({alternatives}):")
    assert _check(source) == []
    nested = "not " * 80 + "(self.address is None)"
    assert _check(_BASE.replace("self.address is None", nested)) == []
    assert len(_check(_BASE)) == 1


def test_payload_required_for_every_tag_is_a_common_field_constraint() -> None:
    source = _BASE.replace(
        "        return self",
        "        if self.kind == 'pickup' and self.address is None:\n"
        "            raise ValueError('Pickup requires an address')\n        return self",
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    ("message", "matches"),
    [
        ("message = 'Email requires an address'\n            raise ValueError(message)", True),
        ("message = 'Email requires an address'\n            raise AssertionError(message)", True),
        ("message = translated_message()\n            raise ValueError(message)", False),
        ("message = 'Email requires an address'\n            raise ValueError(other)", False),
        ("self.message = 'Email requires an address'\n            raise ValueError(self.message)", False),
        (
            "message = 'Email requires an address'\n            normalize(self)\n            raise ValueError(message)",
            False,
        ),
    ],
)
def test_local_message_assignment_respects_existing_exception_style(message: str, *, matches: bool) -> None:
    source = _BASE.replace("raise ValueError('Email requires an address')", message)
    assert len(_check(source)) == int(matches)


def test_common_requirement_does_not_hide_an_independent_variant_dependency() -> None:
    source = _BASE.replace("    @model_validator", "    location: str | None = None\n    @model_validator").replace(
        "        return self",
        "        if self.kind == 'pickup' and self.address is None:\n"
        "            raise ValueError('Pickup requires an address')\n"
        "        if self.kind == 'pickup' and self.location is None:\n"
        "            raise ValueError('Pickup requires a location')\n        return self",
    )
    [finding] = _check(source)
    assert "`location`" in finding.message
    assert finding.line == 13


_ENUM_TAGGED = """\
from enum import StrEnum
from typing import Self
from pydantic import BaseModel, model_validator
class _Open(StrEnum):
    @classmethod
    def _missing_(cls, value: object) -> Self:
        return cls('unknown')
class Status(_Open):
    DONE = 'done'
    WAITING = 'waiting'
    UNKNOWN = 'unknown'
class Application(BaseModel):
    reference: str
class Call(BaseModel):
    status: Status
    application: Application | None = None
    @model_validator(mode='after')
    def check(self) -> Self:
        if self.status == Status.DONE and self.application is None:
            raise ValueError('A finished call has an application')
        return self
"""


def test_enum_tag_requires_a_payload_in_some_states(subtests: pytest.Subtests) -> None:
    cases = (
        ("", "", True),
        ("self.status == Status.DONE", "self.status is Status.DONE", True),
        ("self.status == Status.DONE", "self.status in {Status.DONE, Status.UNKNOWN}", True),
        ("self.status == Status.DONE", "self.status is not Status.WAITING", True),
        ("application: Application | None", "application: str | None", True),
        ("self.status == Status.DONE", "self.status == 'done'", False),
        ("self.status == Status.DONE", "self.status == Status.mro", False),
        ("self.status == Status.DONE", "self.status in {Status.DONE, Status.WAITING, Status.UNKNOWN}", False),
        ("    WAITING = 'waiting'\n", "    WAITING = 'done'\n", False),
        ("    WAITING = 'waiting'\n", "    WAITING = 'done'\n    __doc__ = 'call state'\n", False),
        ("class Status(_Open):", "class Status:", False),
        ("application: Application | None", "application: Missing | None", False),
    )
    for old, new, matches in cases:
        with subtests.test(new=new):
            assert old in _ENUM_TAGGED
            assert bool(_check(_ENUM_TAGGED.replace(old, new) if old else _ENUM_TAGGED)) is matches


def test_enum_tag_and_model_payload_resolve_across_modules(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'app'\nversion = '0.0.0'\n")
    declarations, call = _ENUM_TAGGED.split("class Call(", 1)
    (tmp_path / "status.py").write_text(declarations)
    model = tmp_path / "models.py"
    model.write_text(
        "from typing import Self\nfrom pydantic import BaseModel, model_validator\nfrom status import Application, Status\n"
        f"class Call({call}"
    )
    [finding] = analyze([PreferDiscriminatedModelUnion.id], [model], root=tmp_path)
    assert "`Call` requires nullable `application` when `status` is 'DONE'" in finding.message


@pytest.mark.parametrize(
    ("payload", "matches"),
    [
        ("None | None", False),
        ("Optional[None]", False),
        ("Optional[Optional[None]]", False),
        ("Never | None", False),
        ("NoReturn | None", False),
        ("Optional[Never]", False),
        ("Optional[NoReturn]", False),
        ("Literal[None] | None", False),
        ("Any | None", False),
        ("object | None", False),
        ("UnknownPayload | None", False),
        ("str | UnknownPayload | None", False),
        ("str | Any | None", False),
        ("str | object | None", False),
        ("tuple[Never] | None", False),
        ("str | Never | None", False),
        ("Optional[str | None]", True),
        ("list[str] | None", True),
        ("dict[str, str] | None", True),
        ("set[int] | None", True),
        ("tuple[str, ...] | None", True),
        ("tuple[()] | None", True),
    ],
)
def test_nullable_payload_needs_a_source_proven_non_none_member(payload: str, *, matches: bool) -> None:
    source = "from typing import Any, Never, NoReturn, Optional\n" + _BASE.replace("str | None", payload)
    assert len(_check(source)) == int(matches)


@pytest.mark.parametrize("name", ["Literal", "BaseModel", "model_validator", "str"])
def test_class_scope_shadowing_abstains(name: str) -> None:
    source = _BASE.replace("    kind:", f"    {name}: ClassVar = custom\n    kind:")
    assert _check(source) == []


def test_nfkc_normalized_validator_import_keeps_alias_evidence() -> None:
    source = _BASE.replace(
        "BaseModel, model_validator", "BaseModel, ｍｏｄｅｌ_ｖａｌｉｄａｔｏｒ as validate"
    ).replace("@model_validator", "@validate")
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    ("keyword", "mode", "matches"),
    [
        ("mode", r"'a\x66ter'", True),
        ("mode", r"'\u0061fter'", True),
        ("mode", "'af' 'ter'", True),
        ("ｍｏｄｅ", "'af' 'ter'", True),
        ("mode", "'be' 'fore'", False),
        ("mode", r"'a\x66ters'", False),
    ],
)
def test_validator_mode_uses_native_literal_and_keyword_identity(keyword: str, mode: str, *, matches: bool) -> None:
    source = _BASE.replace("mode='after'", f"{keyword}={mode}")
    assert len(_check(source)) == int(matches)


@pytest.mark.parametrize("member", ["str", "UnknownPayload"])
def test_deep_payload_union_keeps_proven_scalar_and_unknown_member_boundaries(member: str) -> None:
    annotation = " | ".join(["str"] * 3000 + [member, "None"])
    source = _BASE.replace("str | None", annotation)
    assert len(_check(source)) == int(member == "str")


@pytest.mark.parametrize("scalar_count", [501, 3001])
def test_supported_deep_union_preserves_the_error_under_the_complete_profile(tmp_path: Path, scalar_count: int) -> None:
    annotation = " | ".join(["str"] * scalar_count + ["None"])
    path = tmp_path / "models.py"
    path.write_text(_BASE.replace("str | None", annotation), encoding="utf-8", newline="")
    findings = analyze(list(REGISTRY), [path])
    warnings = [finding for finding in findings if finding.code == PreferDiscriminatedModelUnion.code]
    assert len(warnings) == 1
    assert warnings[0].severity is Severity.ERROR


def test_nearby_type_rules_keep_one_deterministic_model_review() -> None:
    selectors = (
        PreferDiscriminatedModelUnion.id,
        "prefer-str-enum",
        "prefer-nominal-id-types",
        "prefer-match-assert-never",
    )
    for order in (selectors, tuple(reversed(selectors))):
        rules = [REGISTRY[name]() for name in order]
        findings = check_source(rules, Path("app/models.py"), _BASE)
        assert [finding.code for finding in findings] == ["SARJ510"]
        assert check_source(rules, Path("app/models.py"), _BASE) == findings
        replacement = tuple(PreferDiscriminatedModelUnion.public_examples().values())[1].focus_source
        assert check_source(rules, Path("app/models.py"), replacement) == []


def test_error_registration_suppression_and_exit_behavior(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    result = check_source([PreferDiscriminatedModelUnion()], Path("app/models.py"), _BASE)
    assert len(result) == 1
    assert result[0].code == "SARJ510"
    path = tmp_path / "delivery.py"
    path.write_text(_BASE)
    assert main(["check", "--rule", PreferDiscriminatedModelUnion.id, str(path)]) == 1
    output = capsys.readouterr().out
    assert "SARJ510" in output
    assert "warning:" not in output
    assert _check(_BASE, "tests/test_delivery.py") == []


class _ValidatedDelivery(BaseModel):
    kind: Literal["email", "pickup"]
    address: str | None = None

    @model_validator(mode="after")
    def validate_address(self) -> Self:
        if self.kind == "email" and self.address is None:
            message = "Email requires an address"
            raise ValueError(message)
        return self


class _EmailDelivery(BaseModel):
    kind: Literal["email"]
    address: str


class _PickupDelivery(BaseModel):
    kind: Literal["pickup"]
    address: str | None = None


class _VariantDelivery(RootModel[Annotated[_EmailDelivery | _PickupDelivery, Field(discriminator="kind")]]):
    pass


class _AliasedValidatedDelivery(_ValidatedDelivery):
    address: str | None = Field(default="default@example.com", alias="destination")


class _AliasedEmailDelivery(_EmailDelivery):
    address: str = Field(default="default@example.com", alias="destination")


class _AliasedPickupDelivery(_PickupDelivery):
    address: str | None = Field(default="default@example.com", alias="destination")


class _AliasedVariantDelivery(
    RootModel[Annotated[_AliasedEmailDelivery | _AliasedPickupDelivery, Field(discriminator="kind")]]
):
    pass


@pytest.mark.parametrize(
    ("original_model", "variant_model", "address_key"),
    [
        (_ValidatedDelivery, _VariantDelivery, "address"),
        (_AliasedValidatedDelivery, _AliasedVariantDelivery, "destination"),
    ],
    ids=["nullable-default", "aliased-nonnullable-default"],
)
@pytest.mark.parametrize("kind", ["email", "pickup", "unknown"])
@pytest.mark.parametrize(
    "payload",
    [{}, {"address": None}, {"address": ""}, {"address": "user@example.com"}],
    ids=["omitted", "null", "empty", "supplied"],
)
def test_variant_example_preserves_every_wire_state(
    original_model: type[BaseModel],
    variant_model: type[BaseModel],
    address_key: str,
    kind: str,
    payload: dict[str, str | None],
) -> None:
    wire = {"kind": kind, **{address_key if key == "address" else key: value for key, value in payload.items()}}
    try:
        original = original_model.model_validate(wire)
    except ValidationError:
        with pytest.raises(ValidationError):
            variant_model.model_validate(wire)
    else:
        variant = variant_model.model_validate(wire)
        assert variant.model_dump() == original.model_dump()
        assert variant.model_dump(by_alias=True) == original.model_dump(by_alias=True)
        assert variant.model_dump(exclude_unset=True) == original.model_dump(exclude_unset=True)


_FLATTENED = """\
from enum import StrEnum
from typing import Annotated, Literal
from pydantic import BaseModel, Field
class Outcome(StrEnum):
    WON = 'won'
    UNDECIDED = 'undecided'
class Verdict(BaseModel):
    outcome: Outcome
    reason: str | None = None
    vetoes: list[str]
class _Won(BaseModel):
    outcome: Literal[Outcome.WON]
    vetoes: list[str]
class _Undecided(BaseModel):
    outcome: Literal[Outcome.UNDECIDED]
    reason: str
    vetoes: list[str]
type _Decision = Annotated[_Won | _Undecided, Field(discriminator='outcome')]
def decide(decision: _Decision) -> Verdict:
    return Verdict.model_validate(decision.model_dump(exclude_unset=True))
"""


def test_flat_copy_of_declared_tagged_union() -> None:
    [finding] = _check(_FLATTENED)
    assert finding.line == 7
    assert "flattens the tagged union `_Decision`: `reason` is required in `_Undecided`" in finding.message


def test_flat_copy_of_union_sharing_a_literal_tag() -> None:
    source = (
        _FLATTENED.replace(", Field(discriminator='outcome')", "")
        .replace("Annotated[", "(")
        .replace("]\ndef", ")\ndef")
    )
    [finding] = [finding for finding in _check(source) if "flattens" in finding.message]
    assert "`reason` is required in `_Undecided`" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        _FLATTENED.replace("    reason: str\n", "    reason: str | None = None\n"),
        _FLATTENED.replace("    vetoes: list[str]\n", "    vetoes: list[str]\n    note: str | None = None\n", 1),
        _FLATTENED.replace("    outcome: Outcome\n", ""),
        _FLATTENED.replace(
            "type _Decision = Annotated[_Won | _Undecided, Field(discriminator='outcome')]",
            "type _Decision = _Undecided",
        ),
    ],
    ids=("nullable-in-variant", "extra-flat-field", "no-tag-field", "dump-of-a-single-model"),
)
def test_flat_record_without_variant_dependency_is_not_a_flattened_union(source: str) -> None:
    assert [finding for finding in _check(source) if "flattens" in finding.message] == []
