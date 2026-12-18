from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_discarded_tagged_outcome import NoDiscardedTaggedOutcome


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


P = Path("app/outcomes.py")
_BASE = """from typing import Literal
from pydantic import BaseModel
class Accepted(BaseModel):
    kind: Literal['accepted']
    value: str
class Rejected(BaseModel):
    kind: Literal['rejected']
    reason: str
type Outcome = Accepted | Rejected
def check(value: str) -> Outcome:
    return Accepted(kind='accepted', value=value)
"""


def _check(source: str) -> list[Diagnostic]:
    return NoDiscardedTaggedOutcome().check(P, source)


def test_documented_examples() -> None:
    verify_native_rule(NoDiscardedTaggedOutcome, analyze)


@pytest.mark.parametrize(
    "call",
    [
        "check('value')",
        "_ = check('value')",
        "_: Outcome = check('value')",
        "def save():\n    check('value')",
        "if ready:\n    check('value')",
    ],
)
def test_discarded_closed_outcome(call: str) -> None:
    findings = _check(_BASE + call + "\n")
    assert len(findings) == 1
    assert findings[0].severity is Severity.ERROR
    assert findings[0].code == "SARJ548"


@pytest.mark.parametrize(
    "call",
    [
        "result = check('value')",
        "result = _ = check('value')",
        "def save():\n    return check('value')",
        "consume(check('value'))",
        "if check('value'):\n    use()",
        "for result in check('value'):\n    consume(result)",
        "assert check('value')",
        "def save(check):\n    check('value')",
        "class Namespace:\n    check('value')",
        "def save(receiver):\n    receiver.check('value')",
    ],
)
def test_consumed_or_unproven_call_is_preserved(call: str) -> None:
    assert _check(_BASE + call + "\n") == []


def test_awaited_async_outcome() -> None:
    source = _BASE.replace("def check(value", "async def check(value")
    assert len(_check(source + "async def save():\n    await check('value')\n")) == 1
    assert _check(source + "async def save():\n    check('value')\n") == []
    assert _check(source + "async def save():\n    result = await check('value')\n") == []
    assert len(_check(source + "async def save():\n    _ = await check('value')\n")) == 1
    assert len(_check(source + "async def save():\n    _: Outcome = await check('value')\n")) == 1


@pytest.mark.parametrize(
    "annotation",
    [
        "'Outcome'",
        "Accepted | Rejected",
        "Union[Accepted, Rejected]",
        "Annotated[Outcome, 'outcome']",
    ],
)
def test_supported_return_annotations(annotation: str) -> None:
    source = "from typing import Annotated, Union\n" + _BASE.replace("-> Outcome", f"-> {annotation}")
    assert len(_check(source + "check('value')\n")) == 1


@pytest.mark.parametrize("annotation", ["Outcome | None", "Accepted | str", "list[Outcome]", "Accepted", "object"])
def test_non_closed_record_union_is_preserved(annotation: str) -> None:
    assert _check(_BASE.replace("-> Outcome", f"-> {annotation}") + "check('value')\n") == []


@pytest.mark.parametrize(
    "change",
    [
        ("Literal['rejected']", "Literal['accepted']"),
        ("kind: Literal['rejected']", "other: Literal['rejected']"),
        ("kind: Literal['rejected']", "kind: str"),
        ("kind: Literal['rejected']", "kind: Literal[1]"),
        ("class Accepted(BaseModel):", "@rewrites_fields\nclass Accepted(BaseModel):"),
        ("class Accepted(BaseModel):", "class Accepted(UnknownBase):"),
        ("def check(value", "@rewrites_result\ndef check(value"),
        ("type Outcome = Accepted | Rejected", "type Outcome = Accepted | Accepted"),
        ("type Outcome = Accepted | Rejected", "type Outcome = Other\nOther = Outcome"),
    ],
    ids=(
        "overlap",
        "different-fields",
        "open-tag",
        "non-string-tag",
        "decorated-record",
        "unknown-base",
        "decorated-callable",
        "single-variant",
        "uncertain-alias",
    ),
)
def test_near_miss_contracts(change: tuple[str, str]) -> None:
    assert _check(_BASE.replace(*change) + "check('value')\n") == []


@pytest.mark.parametrize(
    "mutation",
    [
        "check = command",
        "check.__annotations__ = {}",
        "Accepted.kind = str",
        "Rejected = Other",
        "from opaque import *",
        "def reset():\n    global check\n    check = command",
    ],
)
def test_mutation_invalidates_contract(mutation: str) -> None:
    assert _check(_BASE + mutation + "\ncheck('value')\n") == []


def test_two_independent_outcomes_have_original_locations() -> None:
    source = _BASE + "check('one')\ncheck('two')\n"
    findings = _check(source)
    assert [(item.line, item.col) for item in findings] == [(12, 1), (13, 1)]


def test_exact_suppression_and_generated_source() -> None:
    assert _check(_BASE + "check('value')  # sarj-noqa: SARJ548 -- intentionally observe side effects only\n") == []
    assert NoDiscardedTaggedOutcome().check(Path("generated/outcomes.py"), _BASE + "check('value')\n") == []


def test_dataclass_variants() -> None:
    source = _BASE.replace("from pydantic import BaseModel", "from dataclasses import dataclass")
    source = source.replace("class Accepted(BaseModel):", "@dataclass(frozen=True)\nclass Accepted:")
    source = source.replace("class Rejected(BaseModel):", "@dataclass(frozen=True)\nclass Rejected:")
    assert len(_check(source + "check('value')\n")) == 1


def test_required_typeddict_variants() -> None:
    source = _BASE.replace("from pydantic import BaseModel", "from typing import TypedDict as BaseModel")
    assert len(_check(source + "check('value')\n")) == 1
    assert (
        _check(
            source.replace("class Rejected(BaseModel):", "class Rejected(BaseModel, total=False):") + "check('value')\n"
        )
        == []
    )


def test_distinct_names_do_not_define_outcome_policy() -> None:
    source = _BASE.replace("Accepted", "Left").replace("Rejected", "Right").replace("Outcome", "Choice")
    assert len(_check(source + "check('value')\n")) == 1


def test_imported_function_and_type_aliases(tmp_path: Path) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='outcomes'\nversion='0.0.0'\n")
    provider = package / "models.py"
    provider.write_text(_BASE)
    consumer = package / "consumer.py"
    consumer.write_text("from app.models import check as inspect_value\ninspect_value('value')\n")
    findings = analyze([NoDiscardedTaggedOutcome.id], [provider, consumer])
    assert [(item.path, item.line) for item in findings] == [(consumer, 2)]


def test_malformed_source_abstains() -> None:
    assert _check("def check(:") == []


_GENERIC = """from typing import Annotated, Literal
from pydantic import BaseModel, Field
class Success[T](BaseModel):
    kind: Literal['success'] = 'success'
    value: T
class Error[E](BaseModel):
    kind: Literal['error'] = 'error'
    error: E
type Result[T, E] = Annotated[Success[T] | Error[E], Field(discriminator='kind')]
def save() -> Result[str, str]:
    return Success(kind='success', value='saved')
"""


@pytest.mark.parametrize(
    "annotation",
    ["Result[str, str]", "Success[str] | Error[str]", "'Result[str, str]'", "Annotated[Result[str, str], 'wire']"],
)
@pytest.mark.parametrize("call", ["save()", "_ = save()", "_: Result[str, str] = save()"])
def test_discarded_specialized_generic_outcome(annotation: str, call: str) -> None:
    source = _GENERIC.replace("def save() -> Result[str, str]", f"def save() -> {annotation}")
    assert len(_check(source + call + "\n")) == 1


@pytest.mark.parametrize("record", ["pydantic", "dataclass", "typeddict"])
@pytest.mark.parametrize("boolean", [False, True])
def test_generic_record_conventions_and_wire_tags(record: str, *, boolean: bool) -> None:
    source = _GENERIC
    if record == "dataclass":
        source = source.replace("from pydantic import BaseModel, Field", "from dataclasses import dataclass")
        source = source.replace("(BaseModel):", ":").replace(
            "class Success", "@dataclass(frozen=True, kw_only=True)\nclass Success"
        )
        source = source.replace("class Error", "@dataclass(frozen=True, kw_only=True)\nclass Error")
        source = source.replace(
            "Annotated[Success[T] | Error[E], Field(discriminator='kind')]", "Success[T] | Error[E]"
        )
    elif record == "typeddict":
        source = source.replace("from pydantic import BaseModel, Field", "from typing import TypedDict as BaseModel")
        source = source.replace(
            "Annotated[Success[T] | Error[E], Field(discriminator='kind')]", "Success[T] | Error[E]"
        )
        source = source.replace(" = 'success'", "").replace(" = 'error'", "")
    if boolean:
        source = source.replace("'success'", "True").replace("'error'", "False")
    assert len(_check(source + "save()\n")) == 1


@pytest.mark.parametrize(
    "change",
    [
        ("Result[str, str]:", "Result:"),
        ("Result[str, str]:", "Result[str]:"),
        ("Success[T] | Error[E]", "Success | Error[E]"),
        ("Success[T] | Error[E]", "Success[T, E] | Error[E]"),
        ("Success[T] | Error[E]", "T | Error[E]"),
        ("Result[T, E]", "Result[Success, E]"),
        ("Success[T](BaseModel)", "Success[Literal](BaseModel)"),
        ("Success[T](BaseModel)", "Success[BaseModel](BaseModel)"),
        ("kind: Literal['success']", "kind: T"),
        ("kind: Literal['success']", "kind: Literal[T]"),
        ("Success[T](BaseModel)", "Success[T: str](BaseModel)"),
        ("Success[T](BaseModel)", "Success[T = str](BaseModel)"),
        ("Success[T](BaseModel)", "Success[*T](BaseModel)"),
        ("Result[T, E]", "Result[T: str, E]"),
        ("Result[T, E]", "Result[T = str, E = str]"),
        ("Result[T, E]", "Result[*T, E]"),
        ("Result[str, str]:", "Result[*types]:"),
        ("kind: Literal['error']", "kind: Literal['success']"),
        ("kind: Literal['error']", "kind: str"),
        ("type Result[T, E]", "Success.kind = str\ntype Result[T, E]"),
        ("def save()", "Result = Other\ndef save()"),
        ("def save()", "@decorator\ndef save()"),
        ("def save()", "def save[T: str]()"),
    ],
    ids=(
        "bare-result",
        "alias-arity",
        "bare-record",
        "record-arity",
        "parameter-variant",
        "alias-head-shadow",
        "literal-shadow",
        "base-shadow",
        "parameter-tag",
        "literal-parameter-tag",
        "bounded-record",
        "defaulted-record",
        "variadic-record",
        "bounded-alias",
        "defaulted-alias",
        "variadic-alias",
        "spread-arguments",
        "overlapping-tags",
        "open-tag",
        "mutated-record",
        "rebound-alias",
        "decorated-function",
        "bounded-generic-function",
    ),
)
def test_unproven_generic_contract_abstains(change: tuple[str, str]) -> None:
    assert _check(_GENERIC.replace(*change) + "save()\n") == []


def test_generic_tag_alias_shadow_is_not_resolved_in_module_scope() -> None:
    source = _GENERIC.replace("class Success[T]", "type Tag = Literal['success']\nclass Success[Tag]")
    source = source.replace("kind: Literal['success']", "kind: Tag")
    assert _check(source + "save()\n") == []


def test_imported_generic_outcome_contract(tmp_path: Path) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (tmp_path / "pyproject.toml").write_text("[project]\nname='outcomes'\nversion='0.0.0'\n")
    provider = package / "models.py"
    provider.write_text(_GENERIC[: _GENERIC.index("def save()")])
    service = package / "service.py"
    service.write_text(
        "from app.models import Result, Success\ndef save() -> Result[str, str]:\n    return Success(value='saved')\n"
    )
    consumer = package / "consumer.py"
    consumer.write_text("from app.service import save\nsave()\n")
    findings = analyze([NoDiscardedTaggedOutcome.id], [provider, service, consumer])
    assert [(item.path, item.line) for item in findings] == [(consumer, 2)]


def test_generic_contract_preserves_consumption_suppression_and_async() -> None:
    for statement in ("value = save()", "consume(save())", "save()  # sarj-noqa: SARJ548 -- deliberately observed"):
        assert _check(_GENERIC + statement + "\n") == []
    asynchronous = _GENERIC.replace("def save()", "async def save()")
    assert len(_check(asynchronous + "async def run():\n    await save()\n")) == 1
    assert _check(asynchronous + "save()\n") == []


def test_bounded_alias_and_union_expansion() -> None:
    aliases = "".join(f"type Deep{index} = Deep{index + 1}\n" for index in range(30))
    source = _BASE + aliases + "type Deep30 = Outcome\n"
    source = source.replace("-> Outcome", "-> Deep0")
    assert _check(source + "check('value')\n") == []
    union = " | ".join(["Accepted"] * 300 + ["Rejected"])
    source = _BASE.replace("-> Outcome", "-> " + union)
    assert _check(source + "check('value')\n") == []


def test_dynamic_dataclass_decorator_abstains() -> None:
    source = _BASE.replace("from pydantic import BaseModel", "from dataclasses import dataclass")
    source = source.replace("class Accepted(BaseModel):", "@dataclass(rewrite())\nclass Accepted:")
    source = source.replace("class Rejected(BaseModel):", "@dataclass\nclass Rejected:")
    assert _check(source + "check('value')\n") == []


@pytest.mark.parametrize(
    "source",
    [
        "import typing\n"
        + _BASE.replace("class Accepted", "typing.Literal = list\nclass Accepted").replace(
            "kind: Literal[", "kind: typing.Literal["
        ),
        _BASE.replace("from pydantic import BaseModel", "import pydantic\npydantic.BaseModel = Other").replace(
            "(BaseModel)", "(pydantic.BaseModel)"
        ),
        "from typing import ClassVar\n"
        + _BASE.replace(
            "class Accepted(BaseModel):",
            "class Accepted(BaseModel):\n    Literal: ClassVar[type] = list",
        ),
        "from typing import ClassVar\n"
        + _BASE.replace(
            "class Accepted(BaseModel):",
            "type Tag = Literal['accepted']\nclass Accepted(BaseModel):\n    Tag: ClassVar[type] = str",
        ).replace("kind: Literal['accepted']", "kind: Tag"),
    ],
    ids=("typing-namespace-write", "pydantic-base-write", "class-literal-shadow", "class-alias-shadow"),
)
def test_native_and_class_annotation_identity_is_required(source: str) -> None:
    assert _check(f"{source}check('value')\n") == []


@pytest.mark.parametrize(
    ("declaration", "mutation", "annotation", "implementation"),
    [
        (
            "from app.models import Accepted, Rejected, check as produce\n",
            "Accepted = Other\n",
            "Accepted | Rejected",
            "produce(value)",
        ),
        (
            "from app.models import Outcome, check as produce\n",
            "Outcome = Other\n",
            "Outcome",
            "produce(value)",
        ),
        (
            "import app.models as models\n",
            "models.Outcome = Other\n",
            "models.Outcome",
            "models.check(value)",
        ),
    ],
    ids=("imported-record-rebound", "imported-alias-rebound", "qualified-alias-mutated"),
)
def test_imported_annotation_identity_is_required(
    tmp_path: Path, declaration: str, mutation: str, annotation: str, implementation: str
) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='outcomes'\nversion='0.0.0'\n")
    provider = package / "models.py"
    provider.write_text(_BASE)
    consumer = package / "consumer.py"
    operation = f"def check(value: str) -> {annotation}:\n    return {implementation}\ncheck('value')\n"
    consumer.write_text(declaration + operation)
    assert len(analyze([NoDiscardedTaggedOutcome.id], [provider, consumer])) == 1
    consumer.write_text(declaration + mutation + operation)
    assert analyze([NoDiscardedTaggedOutcome.id], [provider, consumer]) == []


def test_stable_literal_alias_retains_definition_scope() -> None:
    source = _BASE.replace(
        "class Accepted(BaseModel):",
        "type Tag = Literal['accepted']\nclass Accepted(BaseModel):",
    ).replace("kind: Literal['accepted']", "kind: Tag")
    assert len(_check(source + "check('value')\n")) == 1


@pytest.mark.parametrize(
    "escape",
    [
        "rewrite(check)",
        "saved = check\nrewrite(saved)",
        "def factory():\n    return check",
    ],
    ids=("direct", "alias", "returned"),
)
def test_escaped_callable_identity_abstains(escape: str) -> None:
    assert _check(_BASE + escape + "\ncheck('value')\n") == []


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        ("saved = check\nsaved('other')", 2),
        ("saved = check\ndef use(saved):\n    rewrite(saved)", 1),
    ],
    ids=("direct-alias-call", "shadowed-alias-escape"),
)
def test_safe_callable_alias_preserves_original_warning(alias: str, expected: int) -> None:
    assert len(_check(_BASE + alias + "\ncheck('value')\n")) == expected


@pytest.mark.parametrize(
    ("declaration", "implementation", "call"),
    [
        ("def", "yield Accepted(kind='accepted', value=value)", "check('value')"),
        ("def", "yield from (Accepted(kind='accepted', value=value),)", "check('value')"),
        (
            "async def",
            "yield Accepted(kind='accepted', value=value)",
            "async def save():\n    await check('value')",
        ),
        (
            "def",
            "def nested(argument=(yield 1)):\n        return argument\n    return Accepted(kind='accepted', value=value)",
            "check('value')",
        ),
    ],
    ids=("yield", "yield-from", "async-generator", "yield-in-nested-default"),
)
def test_generator_call_is_not_a_returned_outcome(declaration: str, implementation: str, call: str) -> None:
    source = _BASE.replace("def check(value", f"{declaration} check(value")
    source = source.replace("return Accepted(kind='accepted', value=value)", implementation)
    assert _check(source + call + "\n") == []


def test_nested_generator_does_not_hide_the_outer_outcome() -> None:
    source = _BASE.replace(
        "    return Accepted",
        "    def nested():\n        yield 1\n    return Accepted",
    )
    assert len(_check(source + "check('value')\n")) == 1


def test_bounded_callable_alias_graph_abstains() -> None:
    aliases = "saved0 = check\n" + "".join(f"saved{index + 1} = saved{index}\n" for index in range(30))
    assert _check(_BASE + aliases + "check('value')\n") == []


@pytest.mark.parametrize(
    "change",
    [
        (
            "    return Accepted(kind='accepted', value=value)\n",
            "    return Accepted(kind='accepted', value=value)\nrewrite(check)\n",
        ),
        ("return Accepted(kind='accepted', value=value)", "yield Accepted(kind='accepted', value=value)"),
    ],
    ids=("escaped-provider", "generator-provider"),
)
def test_imported_callable_requires_stable_non_generator_provider(tmp_path: Path, change: tuple[str, str]) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='outcomes'\nversion='0.0.0'\n")
    provider = package / "models.py"
    provider.write_text(_BASE.replace(*change))
    consumer = package / "consumer.py"
    consumer.write_text("from app.models import check as inspect_value\ninspect_value('value')\n")
    assert analyze([NoDiscardedTaggedOutcome.id], [provider, consumer]) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "from typing import Literal, Callable\nfrom pydantic import BaseModel\nclass Accepted(BaseModel):\n    kind: Literal['accepted']\n    value: str\nclass Rejected(BaseModel):\n    kind: Literal['rejected']\n    reason: str\ntype Outcome = Accepted | Rejected\ndef check(value: str) -> Outcome:\n    return Accepted(kind='accepted', value=value)\nalias = check\nalias('x')\n",
            1,
        ),
        (
            "from typing import Literal, Callable\nfrom pydantic import BaseModel\nclass Accepted(BaseModel):\n    kind: Literal['accepted']\n    value: str\nclass Rejected(BaseModel):\n    kind: Literal['rejected']\n    reason: str\ntype Outcome = Accepted | Rejected\ndef check(value: str) -> Outcome:\n    return Accepted(kind='accepted', value=value)\nalias: Callable[[str], Outcome] = check\nalias('x')\n",
            1,
        ),
        (
            "from typing import Literal, Callable\nfrom pydantic import BaseModel\nclass Accepted(BaseModel):\n    kind: Literal['accepted']\n    value: str\nclass Rejected(BaseModel):\n    kind: Literal['rejected']\n    reason: str\ntype Outcome = Accepted | Rejected\ndef check(value: str) -> Outcome:\n    return Accepted(kind='accepted', value=value)\nfirst = check\nsecond = first\nsecond('x')\n",
            1,
        ),
        (
            "from typing import Literal, Callable\nfrom pydantic import BaseModel\nclass Accepted(BaseModel):\n    kind: Literal['accepted']\n    value: str\nclass Rejected(BaseModel):\n    kind: Literal['rejected']\n    reason: str\ntype Outcome = Accepted | Rejected\ndef check(value: str) -> Outcome:\n    return Accepted(kind='accepted', value=value)\ndef caller() -> None:\n    alias = check\n    alias('x')\n",
            1,
        ),
        (
            "from typing import Literal, Callable\nfrom pydantic import BaseModel\nclass Accepted(BaseModel):\n    kind: Literal['accepted']\n    value: str\nclass Rejected(BaseModel):\n    kind: Literal['rejected']\n    reason: str\ntype Outcome = Accepted | Rejected\ndef check(value: str) -> Outcome:\n    return Accepted(kind='accepted', value=value)\nalias = check\n_ = alias('x')\n",
            1,
        ),
        (
            "from typing import Literal, Callable\nfrom pydantic import BaseModel\nclass Accepted(BaseModel):\n    kind: Literal['accepted']\n    value: str\nclass Rejected(BaseModel):\n    kind: Literal['rejected']\n    reason: str\ntype Outcome = Accepted | Rejected\ndef check(value: str) -> Outcome:\n    return Accepted(kind='accepted', value=value)\nalias = check\n_: Outcome = alias('x')\n",
            1,
        ),
        (
            "from typing import Literal, Callable\nfrom pydantic import BaseModel\nclass Accepted(BaseModel):\n    kind: Literal['accepted']\n    value: str\nclass Rejected(BaseModel):\n    kind: Literal['rejected']\n    reason: str\ntype Outcome = Accepted | Rejected\ndef check(value: str) -> Outcome:\n    return Accepted(kind='accepted', value=value)\nalias = check\nalias('x')\ncheck('x')\n",
            2,
        ),
        (
            "from typing import Literal\nfrom pydantic import BaseModel\nclass Success[T](BaseModel):\n    kind: Literal['success'] = 'success'\n    value: T\nclass Failure(BaseModel):\n    kind: Literal['error'] = 'error'\n    code: Literal['denied'] = 'denied'\ntype Outcome[T] = Success[T] | Failure\ndef check[T](value: T, *, accepted: bool) -> Outcome[T]:\n    if accepted:\n        return Success[T](value=value)\n    return Failure()\ncheck('x', accepted=False)\n",
            1,
        ),
        (
            "from typing import Literal\nfrom pydantic import BaseModel\nclass Success[T](BaseModel):\n    kind: Literal['success'] = 'success'\n    value: T\nclass Failure(BaseModel):\n    kind: Literal['error'] = 'error'\n    code: Literal['denied'] = 'denied'\ntype Outcome[T] = Success[T] | Failure\ndef check[T](value: T, *, accepted: bool) -> Outcome[T]:\n    if accepted:\n        return Success[T](value=value)\n    return Failure()\nalias = check\nalias('x', accepted=False)\n",
            1,
        ),
        (
            "from typing import Literal\nfrom pydantic import BaseModel\nclass Success[T](BaseModel):\n    kind: Literal['success'] = 'success'\n    value: T\nclass Failure(BaseModel):\n    kind: Literal['error'] = 'error'\n    code: Literal['denied'] = 'denied'\ntype Outcome[T] = Success[T] | Failure\ndef check[T: object](value: T, *, accepted: bool) -> Outcome[T]:\n    if accepted:\n        return Success[T](value=value)\n    return Failure()\ncheck('x', accepted=False)\n",
            0,
        ),
        (
            "from typing import Literal\nfrom pydantic import BaseModel\nclass Success[T](BaseModel):\n    kind: Literal['success'] = 'success'\n    value: T\nclass Failure(BaseModel):\n    kind: Literal['error'] = 'error'\n    code: Literal['denied'] = 'denied'\ntype Outcome[T] = Success[T] | Failure\ndef check[T = str](value: T, *, accepted: bool) -> Outcome[T]:\n    if accepted:\n        return Success[T](value=value)\n    return Failure()\ncheck('x', accepted=False)\n",
            0,
        ),
        (
            "from typing import Literal\nfrom pydantic import BaseModel\nclass Success[T](BaseModel):\n    kind: Literal['success'] = 'success'\n    value: T\nclass Failure(BaseModel):\n    kind: Literal['error'] = 'error'\n    code: Literal['denied'] = 'denied'\ntype Outcome[T] = Success[T] | Failure\ndef check[Outcome](value: T, *, accepted: bool) -> Outcome[T]:\n    if accepted:\n        return Success[T](value=value)\n    return Failure()\ncheck('x', accepted=False)\n",
            0,
        ),
        (
            "from typing import Literal, Callable\nfrom pydantic import BaseModel\nclass Accepted(BaseModel):\n    kind: Literal['accepted']\n    value: str\nclass Rejected(BaseModel):\n    kind: Literal['rejected']\n    reason: str\ntype Outcome = Accepted | Rejected\nasync def check(value: str) -> Outcome:\n    return Accepted(kind='accepted', value=value)\nalias = check\nasync def caller() -> None:\n    await alias('x')\n",
            1,
        ),
    ],
    ids=(
        "module-alias",
        "annotated-alias",
        "chained-alias",
        "local-alias",
        "underscore-alias",
        "annotated-underscore",
        "alias-and-direct",
        "generic-direct",
        "generic-alias",
        "bounded-generic",
        "defaulted-generic",
        "return-head-shadow",
        "awaited-alias",
    ),
)
def test_callable_alias_and_generic_contract(source: str, expected: int) -> None:
    assert len(_check(source)) == expected


@pytest.mark.parametrize(
    ("declaration", "call"),
    [
        ("from app.models import check", "check('value', accepted=False)"),
        ("from app.models import check as inspect_value", "inspect_value('value', accepted=False)"),
        ("import app.models as provider", "provider.check('value', accepted=False)"),
    ],
    ids=("direct", "renamed", "namespace"),
)
def test_imported_plain_generic_producer(tmp_path: Path, declaration: str, call: str) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='outcomes'\nversion='0.0.0'\n")
    provider = package / "models.py"
    provider.write_text(
        "from typing import Literal\n"
        "from pydantic import BaseModel\n"
        "class Success[T](BaseModel):\n"
        "    kind: Literal['success'] = 'success'\n"
        "    value: T\n"
        "class Failure(BaseModel):\n"
        "    kind: Literal['error'] = 'error'\n"
        "    code: Literal['denied'] = 'denied'\n"
        "type Outcome[T] = Success[T] | Failure\n"
        "def check[T](value: T, *, accepted: bool) -> Outcome[T]:\n"
        "    if accepted:\n"
        "        return Success[T](value=value)\n"
        "    return Failure()\n"
    )
    consumer = package / "consumer.py"
    consumer.write_text(declaration + "\n" + call + "\n")
    assert len(analyze([NoDiscardedTaggedOutcome.id], [provider, consumer])) == 1
    consumer.write_text(declaration + "\ndef forward():\n    return " + call + "\n")
    assert analyze([NoDiscardedTaggedOutcome.id], [provider, consumer]) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "alias = check\nfrom typing import Literal, Callable\nfrom pydantic import BaseModel\nclass Accepted(BaseModel):\n    kind: Literal['accepted']\n    value: str\nclass Rejected(BaseModel):\n    kind: Literal['rejected']\n    reason: str\ntype Outcome = Accepted | Rejected\ndef check(value: str) -> Outcome:\n    return Accepted(kind='accepted', value=value)\nalias('x')\n",
            0,
        ),
        (
            "from typing import Literal, Callable\nfrom pydantic import BaseModel\nclass Accepted(BaseModel):\n    kind: Literal['accepted']\n    value: str\nclass Rejected(BaseModel):\n    kind: Literal['rejected']\n    reason: str\ntype Outcome = Accepted | Rejected\ndef check(value: str) -> Outcome:\n    return Accepted(kind='accepted', value=value)\nalias=check; alias('x')\n",
            1,
        ),
    ],
    ids=("unbound-future-target", "same-line-assignment"),
)
def test_alias_target_source_order(source: str, expected: int) -> None:
    assert len(_check(source)) == expected


def test_discarded_method_outcome_on_annotated_receivers_reports_warning(tmp_path: Path) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='outcomes'\nversion='0.0.0'\n", encoding="utf-8")
    models = package / "models.py"
    models.write_text(
        "from typing import Annotated, Literal\n"
        "from pydantic import BaseModel, Field\n"
        "class Ok[T](BaseModel):\n"
        "    status: Literal['ok'] = 'ok'\n"
        "    data: T\n"
        "class Err[E](BaseModel):\n"
        "    status: Literal['error'] = 'error'\n"
        "    error: E\n"
        "class ApiError(BaseModel):\n"
        "    code: str\n"
        "type Result[T, E] = Annotated[Ok[T] | Err[E], Field(discriminator='status')]\n",
        encoding="utf-8",
    )
    stores = package / "stores.py"
    stores.write_text(
        "from abc import ABC, abstractmethod\n"
        "from typing import Protocol\n"
        "from app.models import ApiError, Result\n"
        "class JobQueue(ABC):\n"
        "    @abstractmethod\n"
        "    async def complete(self, job_id: str) -> Result[None, ApiError]: ...\n"
        "class ChannelStore(Protocol):\n"
        "    async def upsert(self, channel_id: str) -> Result[None, ApiError]: ...\n",
        encoding="utf-8",
    )
    worker = package / "worker.py"
    worker.write_text(
        "from app.models import ApiError, Err, Ok, Result\n"
        "from app.stores import ChannelStore, JobQueue\n"
        "class Worker:\n"
        "    def __init__(self, queue: JobQueue, store: ChannelStore) -> None:\n"
        "        self._queue: JobQueue = queue\n"
        "        self._store: ChannelStore = store\n"
        "    async def finish(self, job_id: str, channel_id: str) -> None:\n"
        "        await self._queue.complete(job_id)\n"
        "        await self._store.upsert(channel_id)\n"
        "    async def handled(self, channel_id: str) -> Result[None, ApiError]:\n"
        "        match await self._store.upsert(channel_id):\n"
        "            case Ok() as ok_res:\n"
        "                return ok_res\n"
        "            case Err() as err_res:\n"
        "                return err_res\n"
        "async def run_param(store: ChannelStore, cid: str) -> None:\n"
        "    await store.upsert(cid)\n"
        "async def run_local(raw: object, cid: str) -> None:\n"
        "    store: ChannelStore = raw  # type: ignore[assignment]\n"
        "    await store.upsert(cid)\n",
        encoding="utf-8",
    )

    findings = analyze([NoDiscardedTaggedOutcome.id], [models, stores, worker])

    assert [(item.path, item.line, item.severity) for item in findings] == [
        (worker, 8, Severity.ERROR),
        (worker, 9, Severity.ERROR),
        (worker, 17, Severity.ERROR),
        (worker, 20, Severity.ERROR),
    ]


def test_method_outcome_abstentions_and_test_path_exclusion() -> None:
    source = (
        "from typing import Literal\n"
        "from pydantic import BaseModel\n"
        "class Ok(BaseModel):\n"
        "    kind: Literal['ok'] = 'ok'\n"
        "class Err(BaseModel):\n"
        "    kind: Literal['err'] = 'err'\n"
        "type Outcome = Ok | Err\n"
        "class Store:\n"
        "    @custom_wrap\n"
        "    def decorated(self) -> Outcome:\n"
        "        return Ok()\n"
        "    def plain(self) -> Outcome:\n"
        "        return Ok()\n"
        "def caller(untyped, store: Store) -> None:\n"
        "    untyped.plain()\n"
        "    store.decorated()\n"
    )
    assert _check(source) == []
    assert (
        NoDiscardedTaggedOutcome().check(
            Path("tests/test_worker.py"),
            source + "def setup(store: Store) -> None:\n    store.plain()\n",
        )
        == []
    )


def test_flat_layout_package_with_pyproject_and_init_resolves_method_outcome(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    pkg = tmp_path / "python" / "shared"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "pyproject.toml").write_text('[project]\nname = "shared"\nversion = "0.1.0"\n', encoding="utf-8")
    models = pkg / "models.py"
    models.write_text(
        "from typing import Annotated, Literal\n"
        "from pydantic import BaseModel, Field\n"
        "class Ok[T](BaseModel):\n"
        "    status: Literal['ok'] = 'ok'\n"
        "    data: T\n"
        "class Err[E](BaseModel):\n"
        "    status: Literal['error'] = 'error'\n"
        "    error: E\n"
        "type Result[T, E] = Annotated[Ok[T] | Err[E], Field(discriminator='status')]\n",
        encoding="utf-8",
    )
    store = pkg / "store.py"
    store.write_text(
        "from abc import ABC, abstractmethod\n"
        "from shared.models import Result\n"
        "class Store(ABC):\n"
        "    @abstractmethod\n"
        "    async def upsert(self) -> Result[None, str]: ...\n",
        encoding="utf-8",
    )
    worker = pkg / "worker.py"
    worker.write_text(
        "from shared.store import Store\n"
        "class Worker:\n"
        "    def __init__(self, store: Store) -> None:\n"
        "        self._store: Store = store\n"
        "    async def run(self) -> None:\n"
        "        await self._store.upsert()\n",
        encoding="utf-8",
    )

    findings = analyze([NoDiscardedTaggedOutcome.id], [models, store, worker])

    assert [(item.path, item.line, item.severity) for item in findings] == [(worker, 6, Severity.ERROR)]


_LOOP = """from typing import Literal
from pydantic import BaseModel
class Ok(BaseModel):
    kind: Literal['ok'] = 'ok'
class Err(BaseModel):
    kind: Literal['err'] = 'err'
type Outcome = Ok | Err
class Probe:
    def check(self, name: str) -> Outcome:
        return Ok()
def run(probes: dict[str, Probe], names: list[str]) -> None:
    checks: list[tuple[Probe, str]] = []
    for name in names:
        if (probe := probes.get(name)) is not None:
            checks.append((probe, name))
    for probe, name in checks:
        probe.check(name)
"""


@pytest.mark.parametrize(
    "changes",
    [
        [],
        [("        probe.check(name)", "        _ = probe.check(name)")],
        [("tuple[Probe, str]", "tuple[str, Probe]"), ("for probe, name in", "for name, probe in")],
        [("probe", "prober"), ("Probe", "Checker"), ("checks", "pairs")],
        [
            ("names: list[str])", "names: list[str], checks: list[tuple[Probe, str]])"),
            ("    checks: list[tuple[Probe, str]] = []\n", ""),
        ],
        [("    for probe, name in checks:", "    for (probe, name) in checks:")],
    ],
    ids=("bare", "underscore", "reversed-positions", "renamed", "parameter", "parenthesized"),
)
def test_discarded_method_outcome_on_unpacked_loop_receiver(changes: list[tuple[str, str]]) -> None:
    source = _LOOP
    for old, new in changes:
        source = source.replace(old, new)

    assert [(item.line, item.col, item.severity) for item in _check(source)] == [
        (len(source.splitlines()), 9, Severity.ERROR)
    ]


@pytest.mark.parametrize(
    "change",
    [
        ("for probe, name in checks", "for probe, *name in checks"),
        ("for probe, name in checks", "for name, probe in checks"),
        ("tuple[Probe, str]", "tuple[Probe, str, int]"),
        ("tuple[Probe, str]", "tuple[Probe, ...]"),
        ("checks: list[tuple[Probe, str]] = []", "checks = []"),
        ("checks: list[tuple[Probe, str]] = []", "checks: list[tuple[Probe, str]] = []\n    checks = list(checks)"),
        ("def run(", "list = tuple\ndef run("),
        ("    for probe, name in checks:\n", "    for probe, name in checks:\n        probe = Probe()\n"),
        (
            "    for probe, name in checks:\n",
            "    for probe, name in checks:\n        if (probe := None) is None: pass\n",
        ),
        ("        probe.check(name)", "        def inner() -> None:\n            probe.check(name)"),
        ("        probe.check(name)", "        pass\n    probe.check(name)"),
        ("        probe.check(name)", "        outcome = probe.check(name)\n        print(outcome)"),
        ("        probe.check(name)", "        [probe.check(name) for _ in range(1)]"),
        ("    for probe, name in checks:", "    for probe, name in checks or []:"),
        ("    for probe, name in checks:", "    for probe, name in checks:\n        pass\n    else:"),
    ],
    ids=(
        "starred",
        "mismatched-position",
        "mismatched-arity",
        "variadic-tuple",
        "unannotated-iterable",
        "conflicting-iterable",
        "shadowed-builtin",
        "rebound-in-body",
        "walrus-in-body",
        "nested-function",
        "post-loop",
        "consumed",
        "comprehension",
        "opaque-iterable",
        "loop-else",
    ),
)
def test_unproven_loop_receiver_abstains(change: tuple[str, str]) -> None:
    assert _check(_LOOP.replace(*change)) == []


def test_async_unpacked_loop_receiver_in_project_layout(tmp_path: Path) -> None:
    package = tmp_path / "app"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='outcomes'\nversion='0.0.0'\n", encoding="utf-8")
    result = package / "result.py"
    result.write_text(
        "from dataclasses import dataclass\n"
        "from typing import Literal\n"
        "@dataclass(frozen=True)\n"
        "class Success[T]:\n"
        "    value: T\n"
        "    kind: Literal['success'] = 'success'\n"
        "@dataclass(frozen=True)\n"
        "class Failure[E]:\n"
        "    error: E\n"
        "    kind: Literal['failure'] = 'failure'\n"
        "type Result[T, E] = Success[T] | Failure[E]\n",
        encoding="utf-8",
    )
    probe = package / "probe.py"
    probe.write_text(
        "import abc\n"
        "from typing import TYPE_CHECKING\n"
        "from app.result import Result\n"
        "if TYPE_CHECKING:\n"
        "    from app.drafts import Draft\n"
        "class Probe(abc.ABC):\n"
        "    @abc.abstractmethod\n"
        "    async def check(self, draft: Draft) -> Result[None, str]: ...\n",
        encoding="utf-8",
    )
    service = package / "service.py"
    service.write_text(
        "from app.probe import Probe\n"
        "from app.result import Failure, Success\n"
        "async def create_many(probes: dict[str, Probe], drafts: list[str]) -> None:\n"
        "    checks: list[tuple[Probe, str]] = []\n"
        "    for draft in drafts:\n"
        "        if (probe := probes.get(draft)) is None:\n"
        "            return\n"
        "        checks.append((probe, draft))\n"
        "    for probe, draft in checks:\n"
        "        await probe.check(draft)\n"
        "    for probe, draft in checks:\n"
        "        match await probe.check(draft):\n"
        "            case Failure():\n"
        "                return\n"
        "            case Success():\n"
        "                pass\n",
        encoding="utf-8",
    )

    findings = analyze([NoDiscardedTaggedOutcome.id], [result, probe, service])

    assert [(item.path, item.line, item.col, item.severity) for item in findings] == [(service, 10, 9, Severity.ERROR)]
