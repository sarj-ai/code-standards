from __future__ import annotations

import math
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError
import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language, relative_path
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze, check_source
from sarj_python_lint.rules.invalid_pydantic_field_default import InvalidPydanticFieldDefault
from sarj_python_lint.rules.no_impossible_pydantic_field_bounds import NoImpossiblePydanticFieldBounds


_PREFIX = "from pydantic import BaseModel, Field\nfrom typing import Annotated\n"


@pytest.mark.parametrize(
    ("configuration", "matches"),
    [
        ("ConfigDict(strict=True, extra='forbid')", True),
        ("{'frozen': True, 'validate_default': True}", True),
        ("ConfigDict(strict=False, extra='allow')", True),
        ("ConfigDict(str_max_length=1)", False),
        ("ConfigDict(**settings)", False),
    ],
)
def test_passive_model_configuration_does_not_hide_empty_domains(configuration: str, *, matches: bool) -> None:
    source = (
        "from pydantic import BaseModel, ConfigDict, Field\n"
        "class Model(BaseModel):\n"
        f"    model_config = {configuration}\n"
        "    value: int = Field(gt=0, lt=1)\n"
    )
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == int(matches)
    feasible = source.replace("lt=1", "le=1")
    assert NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), feasible) == []


@pytest.mark.parametrize(
    ("declaration", "matches"),
    [
        ("Field(ge=1, le=2, multiple_of=3)", True),
        ("Field(gt=-3, lt=0, multiple_of=3)", True),
        ("Field(ge=9007199254740993, le=9007199254740994, multiple_of=5)", True),
        ("Field(ge=1, le=3, multiple_of=3)", False),
        ("Field(ge=-6, le=-4, multiple_of=3)", False),
        ("Field(gt=-1, lt=1, multiple_of=2)", False),
        ("Field(ge=1, multiple_of=3)", False),
        ("Field(ge=1, le=2, multiple_of=3.0)", False),
        ("Field(ge=1, le=2, multiple_of=0)", False),
        ("Field(ge=1, le=2, multiple_of=step)", False),
    ],
)
def test_integer_multiples_must_intersect_the_bounded_domain(declaration: str, *, matches: bool) -> None:
    source = _PREFIX + f"class Model(BaseModel):\n    value: int = {declaration}\n"
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == int(matches)


@pytest.mark.parametrize(
    ("lower", "upper", "lower_name", "upper_name", "witness"),
    [
        (1.0, math.nextafter(1.0, math.inf), "gt", "lt", None),
        (0.0, math.nextafter(0.0, math.inf), "gt", "lt", None),
        (math.nextafter(-1.0, -math.inf), -1.0, "gt", "lt", None),
        (1.0, math.nextafter(1.0, math.inf), "ge", "lt", 1.0),
        (1.0, math.nextafter(1.0, math.inf), "gt", "le", math.nextafter(1.0, math.inf)),
    ],
)
def test_adjacent_float_bounds_follow_native_float_validation(
    lower: float, upper: float, lower_name: str, upper_name: str, witness: float | None
) -> None:
    class BoundedFloat(BaseModel):
        value: float = Field(
            gt=lower if lower_name == "gt" else None,
            ge=lower if lower_name == "ge" else None,
            lt=upper if upper_name == "lt" else None,
            le=upper if upper_name == "le" else None,
        )

    source = (
        _PREFIX + f"class Model(BaseModel):\n    value: float = Field({lower_name}={lower!r}, {upper_name}={upper!r})\n"
    )
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == int(witness is None)
    if witness is None:
        for endpoint in (lower, upper):
            with pytest.raises(ValidationError):
                BoundedFloat.model_validate({"value": endpoint})
    else:
        assert BoundedFloat.model_validate({"value": witness}).value == witness


@pytest.mark.parametrize("member_value", ["Descriptor()", "guard", "guards[0]"])
def test_class_creation_descriptor_can_replace_an_apparently_impossible_field(member_value: str) -> None:
    source = (
        "from pydantic import BaseModel, Field\nfrom typing import ClassVar\n"
        "class Descriptor:\n    def __set_name__(self, owner, name): owner.value = Field(gt=0, lt=2)\n"
        "guard = Descriptor()\nguards = [guard]\n"
        "class Record(BaseModel):\n    value: int = Field(gt=0, lt=1)\n"
        f"    marker: ClassVar[Descriptor] = {member_value}\n"
    )
    assert NoImpossiblePydanticFieldBounds().check(Path("app/records.py"), source) == []


@pytest.mark.parametrize(
    "annotation",
    [
        "Registration[Model]",
        "'Registration[Model]'",
        "list[Registration[Model]]",
        "list['Registration[Model]']",
        "typing.List['Registration[Model]']",
    ],
)
@pytest.mark.parametrize("configuration", ["", "    model_config = ConfigDict(strict=True)\n"])
def test_opaque_annotation_subscription_can_replace_a_field(annotation: str, configuration: str) -> None:
    source = (
        "from __future__ import annotations\n"
        "import typing\nfrom pydantic import BaseModel, ConfigDict, Field\n"
        "class Registration:\n"
        "    @classmethod\n"
        "    def __class_getitem__(cls, owner):\n"
        "        owner.value = Field(gt=0, lt=2)\n"
        "        return int\n"
        "class Model(BaseModel):\n"
        + configuration
        + "    value: int = Field(gt=0, lt=1)\n"
        + f"    trigger: {annotation} = 0\n"
    )
    assert NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source) == []


@pytest.mark.parametrize(
    "annotation",
    [
        "list[int]",
        "tuple[int, ...]",
        "dict[str, int]",
        "type[int]",
        "typing.List['int']",
        "typing.Literal['Registration[Model]']",
        "typing.Annotated[int, 'Registration[Model]']",
    ],
)
def test_source_proven_annotation_subscriptions_preserve_domain_checks(annotation: str) -> None:
    source = (
        "import typing\nfrom pydantic import BaseModel, Field\n"
        "class Model(BaseModel):\n"
        "    value: int = Field(gt=0, lt=1)\n"
        f"    trigger: {annotation} = 0\n"
    )
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == 1


_CASES = (
    ("reverse-numeric", "value: float = Field(ge=5, le=4)", True),
    ("exclusive-equal", "value: float = Field(gt=1, le=1)", True),
    ("float-rounding", "value: float = Field(ge=9007199254740993, le=9007199254740992)", False),
    ("exact-large-float", "value: float = Field(ge=9007199254740994, le=9007199254740992)", True),
    ("large-int-stays-exact", "value: int = Field(ge=9007199254740993, le=9007199254740992)", True),
    ("float-overflow", "value: float = Field(ge=" + "1" + "0" * 400 + ", le=0)", False),
    ("integer-gap", "value: int = Field(gt=0, lt=1)", True),
    ("negative-gap", "value: int = Field(gt=-2, lt=-1)", True),
    ("length-gap", "value: str = Field(min_length=3, max_length=2)", True),
    ("array-gap", "value: list[str] = Field(min_length=3, max_length=2)", True),
    ("annotated", "value: Annotated[float, Field(ge=5, le=4)]", True),
    ("split-bounds", "value: Annotated[int, Field(gt=0)] = Field(lt=1)", True),
    ("equal-numeric", "value: float = Field(ge=1, le=1)", False),
    ("real-interval", "value: float = Field(gt=0, lt=1)", False),
    ("singleton", "value: int = Field(ge=0, lt=1)", False),
    ("negative-singleton", "value: int = Field(gt=-2, le=-1)", False),
    ("one-bound", "value: int = Field(gt=0)", False),
    ("dynamic", "value: int = Field(gt=limit, lt=0)", False),
    ("metadata-hook", "value: Annotated[int, hook, Field(gt=0, lt=1)]", False),
    ("custom-type", "value: Domain = Field(ge=5, le=4)", False),
    ("nullable", "value: int | None = Field(gt=0, lt=1)", False),
    ("unpacked", "value: int = Field(gt=0, lt=1, **options)", False),
    ("overridden-bound", "value: Annotated[int, Field(gt=10), Field(gt=0), Field(lt=5)]", False),
    ("assignment-override", "value: Annotated[int, Field(gt=0), Field(lt=5)] = Field(gt=10)", False),
    (
        "suppression",
        "value: int = Field(gt=0, lt=1)  # sarj-noqa: SARJ491 -- intentional invalid schema fixture",
        False,
    ),
)


@pytest.mark.parametrize(("label", "declaration", "matches"), _CASES, ids=[case[0] for case in _CASES])
def test_labeled_cases(label: str, declaration: str, *, matches: bool) -> None:
    case = EvaluationCase(
        case_id=label,
        language=Language.PYTHON,
        source=_PREFIX + f"class Model(BaseModel):\n    {declaration}\n",
        expected=ExpectedOutcome.MATCH if matches else ExpectedOutcome.NO_MATCH,
        path=relative_path("app/models.py"),
    )
    findings = NoImpossiblePydanticFieldBounds().check(Path(case.path), case.source)
    assert len(findings) == int(case.expected is ExpectedOutcome.MATCH)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("class Model(Parent):\n    value: int = Field(gt=0, lt=1)", id="unknown-parent"),
        pytest.param("@adapt\nclass Model(BaseModel):\n    value: int = Field(gt=0, lt=1)", id="class-wrapper"),
        pytest.param("class Model(BaseModel, metaclass=Meta):\n    value: int = Field(gt=0, lt=1)", id="class-keyword"),
        pytest.param(
            "class Model(BaseModel):\n    value: int = Field(gt=0, lt=1)\n    def __get_pydantic_core_schema__(cls, *args): ...",
            id="schema-hook",
        ),
        pytest.param(
            "class Model(BaseModel):\n    value: int = Field(gt=0, lt=1)\n    value: int = Field(ge=0, le=1)",
            id="overwritten-field",
        ),
        pytest.param(
            "class Model(BaseModel):\n    value: int = Field(gt=0, lt=1)\n    exec(source)", id="dynamic-namespace"
        ),
        pytest.param(
            "def f(Field): ...\nclass Model(BaseModel):\n    value: int = Field(gt=0, lt=1)", id="shadowed-import"
        ),
        pytest.param("# @generated\nclass Model(BaseModel):\n    value: int = Field(gt=0, lt=1)", id="generated"),
        pytest.param("class Model(BaseModel):\n    value: [", id="malformed"),
        pytest.param(
            "class Model(BaseModel):\n    value: Annotated[int, Field(gt=0, lt=1)]\n    __annotations__ = {'value': int}",
            id="replaced-annotations",
        ),
    ],
)
def test_uncertain_contracts(body: str) -> None:
    assert not NoImpossiblePydanticFieldBounds().check(
        Path("app/models.py"),
        ("# @generated\n" + _PREFIX + body.removeprefix("# @generated\n"))
        if body.startswith("# @generated")
        else _PREFIX + body,
    )


def test_documented_examples() -> None:
    verify_native_rule(NoImpossiblePydanticFieldBounds, analyze)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param(
            "class Model(BaseModel):\n    value: int = Field(default=0, gt=0, lt=1)\n",
            ["SARJ491"],
            id="primary-domain",
        ),
        pytest.param(
            "class Model(BaseModel):\n    x: int = Field(gt=0, lt=1); y: int = None\n",
            ["SARJ491", "SARJ400"],
            id="same-line-distinct-fields",
        ),
        pytest.param(
            "class Model(BaseModel):\n    value: int = Field(\n        default=0,\n        gt=0,\n        lt=1,\n    )\n",
            ["SARJ491"],
            id="multiline-field",
        ),
    ],
)
def test_default_diagnostic_precedence(body: str, expected: list[str]) -> None:
    findings = check_source(
        [NoImpossiblePydanticFieldBounds(), InvalidPydanticFieldDefault()], Path("app/models.py"), _PREFIX + body
    )
    assert [finding.code for finding in findings] == expected


def test_mutated_from_import_symbol() -> None:
    source = (
        _PREFIX
        + "from pydantic.fields import FieldInfo\ndef replacement(*args, **kwargs): return FieldInfo()\nField.__code__ = replacement.__code__\nclass Model(BaseModel):\n    value: int = Field(gt=0, lt=1)\n"
    )
    assert not NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)


@pytest.mark.parametrize(
    "replacement",
    [
        pytest.param("from .helpers import Field", id="relative"),
        pytest.param("if flag:\n    from helpers import Field", id="conditional"),
        pytest.param("from .helpers import BaseModel", id="relative-base"),
        pytest.param("if flag:\n    from helpers import Annotated", id="conditional-annotation"),
        pytest.param("from .helpers import int", id="relative-builtin"),
        pytest.param("if flag:\n    from helpers import float as int", id="conditional-builtin"),
        pytest.param("globals()['int'] = float", id="global-type-replacement"),
        pytest.param("__builtins__.__dict__['int'] = float", id="implicit-builtin-module"),
        pytest.param("__builtins__['int'] = float", id="implicit-builtin-dictionary"),
        pytest.param("Field.__setattr__('__code__', replacement.__code__)", id="bound-field-setter"),
        pytest.param("alias = Field\nalias.__code__ = replacement.__code__", id="field-alias-mutation"),
        pytest.param("import pydantic as p\nnamespace = p\nnamespace.Field = replacement", id="module-alias-mutation"),
        pytest.param(
            "import pydantic as p\nalias = p.Field\nalias.__code__ = replacement.__code__", id="module-member-escape"
        ),
        pytest.param("import pydantic as p\np.__dict__.update({'Field': replacement})", id="namespace-update"),
        pytest.param("namespace = globals\nnamespace()['int'] = float", id="aliased-global-access"),
        pytest.param("import sys\nsys._getframe().f_globals['int'] = float", id="frame-global-write"),
        pytest.param(
            "class Identity:\n    def __getitem__(self, value): return value\nalias = Identity()[Field]\nalias.__code__ = replacement.__code__",
            id="runtime-indexing-escape",
        ),
        pytest.param("import sys\nsys.modules['pydantic'].Field = replacement", id="module-cache-write"),
        pytest.param("__import__('pydantic').Field = replacement", id="dynamic-import"),
        pytest.param(
            "from importlib import import_module as load\nload('pydantic').Field = replacement",
            id="import-loader-alias",
        ),
    ],
)
def test_uncertain_import_replacements(replacement: str) -> None:
    source = _PREFIX + replacement + "\nclass Model(BaseModel):\n    value: int = Field(gt=0, lt=1)\n"
    assert not NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)


def test_nested_canonical_alias_can_replace_the_module_field() -> None:
    source = "import pydantic as p\nclass Holder:\n    import pydantic as local_p\n    local_p.Field = lambda **kwargs: None\nclass Model(p.BaseModel):\n    value: int = p.Field(gt=0, lt=1)\n"
    assert not NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from pydantic import BaseModel as Model, Field as F\nclass Example(Model):\n    value: int = F(gt=0, lt=1)\n",
            id="named-alias",
        ),
        pytest.param(
            "import pydantic as p\nclass Example(p.BaseModel):\n    value: int = p.Field(gt=0, lt=1)\n",
            id="namespace-alias",
        ),
        pytest.param(
            "from pydantic import BaseModel, Field\nfrom pydantic import Field\nclass Example(BaseModel):\n    value: int = Field(gt=0, lt=1)\n",
            id="same-origin-repeat",
        ),
    ],
)
def test_proven_import_aliases(source: str) -> None:
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == 1


@pytest.mark.parametrize(
    ("declaration", "matches"),
    [
        ("value: PositiveInt = Field(le=0)", True),
        ("value: PositiveInt = Field(lt=1)", True),
        ("value: PositiveInt = Field(le=1)", False),
        ("value: PositiveInt = Field(le=2, multiple_of=3)", True),
        ("value: PositiveInt = Field(gt=5, lt=3)", True),
        ("value: NonNegativeInt = Field(lt=0)", True),
        ("value: NonNegativeInt = Field(le=0)", False),
        ("value: NegativeInt = Field(ge=0)", True),
        ("value: NegativeInt = Field(ge=-1)", False),
        ("value: NonPositiveInt = Field(gt=0)", True),
        ("value: NonPositiveInt = Field(ge=0)", False),
        ("value: PositiveFloat = Field(le=0.0)", True),
        ("value: PositiveFloat = Field(le=0.5)", False),
        ("value: NonNegativeFloat = Field(lt=0.0)", True),
        ("value: NegativeFloat = Field(ge=0.0)", True),
        ("value: NonPositiveFloat = Field(gt=0.0)", True),
        ("value: FiniteFloat = Field(gt=1.0, lt=0.5)", True),
        ("value: FiniteFloat = Field(ge=0.0, le=1.0)", False),
    ],
)
def test_constrained_pydantic_scalar_types(declaration: str, *, matches: bool) -> None:
    source = (
        "from pydantic import (\n"
        "    BaseModel,\n"
        "    Field,\n"
        "    FiniteFloat,\n"
        "    NegativeFloat,\n"
        "    NegativeInt,\n"
        "    NonNegativeFloat,\n"
        "    NonNegativeInt,\n"
        "    NonPositiveFloat,\n"
        "    NonPositiveInt,\n"
        "    PositiveFloat,\n"
        "    PositiveInt,\n"
        ")\n"
        f"class Model(BaseModel):\n    {declaration}\n"
    )
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == int(matches)


@pytest.mark.parametrize(
    ("declaration", "matches"),
    [
        ("items: tuple[str, ...] = Field(min_length=3, max_length=2)", True),
        ("items: tuple[str, ...] = Field(min_length=2, max_length=2)", False),
        ("items: tuple[str, int] = Field(min_length=3, max_length=2)", False),
        ("items: Sequence[str] = Field(min_length=4, max_length=1)", True),
        ("items: frozenset[str] = Field(min_length=3, max_length=1)", True),
        ("items: set[str] = Field(min_length=3, max_length=1)", True),
        ("items: dict[str, int] = Field(min_length=3, max_length=1)", True),
        ("items: Mapping[str, int] = Field(min_length=3, max_length=1)", True),
        ("raw: bytes = Field(min_length=5, max_length=2)", True),
        ("text: Annotated[str, StringConstraints(min_length=5, max_length=3)]", True),
        ("text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5)] = Field(max_length=3)", True),
        ("text: Annotated[str, StringConstraints(min_length=1, max_length=3)]", False),
    ],
)
def test_immutable_containers_and_string_constraints(declaration: str, *, matches: bool) -> None:
    source = (
        "from collections.abc import Mapping, Sequence\n"
        "from typing import Annotated\n"
        "from pydantic import BaseModel, ConfigDict, Field, StringConstraints\n"
        "_FROZEN = ConfigDict(frozen=True, extra='forbid', strict=True)\n"
        "class Model(BaseModel):\n"
        "    model_config = _FROZEN\n"
        f"    {declaration}\n"
    )
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == int(matches)


@pytest.mark.parametrize(
    ("declaration", "matches"),
    [
        ("value: Annotated[int, Gt(0), Lt(1)]", True),
        ("value: Annotated[int, Ge(0), Lt(1)]", False),
        ("value: Annotated[int, Gt(gt=5), Le(le=5)]", True),
        ("value: Annotated[int, Interval(gt=0, lt=1)]", True),
        ("value: Annotated[int, Interval(ge=1, le=2), MultipleOf(5)]", True),
        ("value: Annotated[int, Interval(ge=1, le=5), MultipleOf(5)]", False),
        ("value: Annotated[PositiveInt, Lt(1)]", True),
        ("value: Annotated[float, Gt(1.0), Lt(0.5)]", True),
        ("text: Annotated[str, MinLen(5), MaxLen(3)]", True),
        ("text: Annotated[str, MinLen(min_length=1), MaxLen(max_length=3)]", False),
        ("text: Annotated[str, Len(5, 3)]", True),
        ("text: Annotated[str, Len(min_length=5, max_length=3)]", True),
        ("text: Annotated[str, Len(2, None)]", False),
        ("items: Annotated[tuple[str, ...], MinLen(4)] = Field(max_length=2)", True),
        ("value: Annotated[int, Gt(0)] = Field(lt=1)", True),
    ],
)
def test_annotated_types_metadata_bounds(declaration: str, *, matches: bool) -> None:
    source = (
        "from typing import Annotated\n"
        "from annotated_types import Ge, Gt, Interval, Le, Len, Lt, MaxLen, MinLen, MultipleOf\n"
        "from pydantic import BaseModel, Field, PositiveInt\n"
        f"class Model(BaseModel):\n    {declaration}\n"
    )
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == int(matches)


@pytest.mark.parametrize(
    ("declaration", "matches"),
    [
        ("workers: int = Field(gt=0, lt=1)", True),
        ("workers: Annotated[int, Gt(0), Lt(1)]", True),
        ("workers: PositiveInt = Field(le=0)", True),
        ("workers: PositiveInt = Field(le=10)", False),
    ],
)
def test_base_settings_impossible_bounds(declaration: str, *, matches: bool) -> None:
    source = (
        "from typing import Annotated\n"
        "from annotated_types import Gt, Lt\n"
        "from pydantic import Field, PositiveInt\n"
        "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
        "class AppSettings(BaseSettings):\n"
        "    model_config = SettingsConfigDict(env_prefix='APP_', extra='forbid', frozen=True)\n"
        f"    {declaration}\n"
    )
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/settings.py"), source)) == int(matches)


@pytest.mark.parametrize(
    ("declaration", "matches"),
    [
        ("value: int = Field(0, gt=5, lt=3)", True),
        ("value: int = Field(..., gt=0, lt=1)", True),
        ("value: int = Field(1, ge=0, lt=2)", False),
        ("value: int = Field(*defaults, gt=5, lt=3)", False),
        ("value: int = Field(0, default=1, gt=5, lt=3)", False),
        ("value: StrictInt = Field(gt=0, lt=1)", True),
        ("value: StrictFloat = Field(ge=1.0, lt=1.0)", True),
        ("value: StrictStr = Field(min_length=4, max_length=2)", True),
        ("value: Annotated[StrictStr, StringConstraints(min_length=4)] = Field(max_length=2)", True),
        ("value: StrictBytes = Field(min_length=4, max_length=2)", True),
        ("value: StrictStr = Field(min_length=1, max_length=4)", False),
    ],
)
def test_positional_field_defaults_and_strict_scalars(declaration: str, *, matches: bool) -> None:
    source = (
        "from typing import Annotated\n"
        "from pydantic import BaseModel, Field, StrictBytes, StrictFloat, StrictInt, StrictStr, StringConstraints\n"
        f"class Model(BaseModel):\n    {declaration}\n"
    )
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == int(matches)


@pytest.mark.parametrize(
    ("header", "declaration", "matches"),
    [
        (
            "Ratio = Annotated[float, Field(ge=0.0, le=1.0)]\n",
            "value: Ratio = Field(gt=1.0)",
            True,
        ),
        (
            "Ratio = Annotated[float, Field(ge=0.0, le=1.0)]\n",
            "value: Annotated[Ratio, Field(lt=0.0)]",
            True,
        ),
        (
            "Ratio = Annotated[float, Field(ge=0.0, le=1.0)]\n",
            "value: Ratio = Field(gt=0.5)",
            False,
        ),
        (
            "type Percent = Annotated[int, Ge(0), Le(100)]\n",
            "value: Percent = Field(gt=100)",
            True,
        ),
        (
            "type Percent = Annotated[int, Ge(0), Le(100)]\n",
            "value: Percent = Field(gt=50)",
            False,
        ),
        (
            "",
            "value: Annotated[Annotated[int, Ge(5)], Le(3)]",
            True,
        ),
        (
            "Rebound = Annotated[int, Field(ge=5)]\nRebound = int\n",
            "value: Rebound = Field(le=3)",
            False,
        ),
    ],
)
def test_nested_annotated_and_module_type_aliases(header: str, declaration: str, *, matches: bool) -> None:
    source = (
        "from typing import Annotated\n"
        "from annotated_types import Ge, Le\n"
        "from pydantic import BaseModel, Field\n" + header + f"class Model(BaseModel):\n    {declaration}\n"
    )
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == int(matches)


@pytest.mark.parametrize(
    ("config_expr", "extra_stmt", "matches"),
    [
        ("BASE | {'strict': True}", "", True),
        ("ConfigDict(frozen=True) | {'extra': 'forbid'}", "", True),
        ("{**BASE, 'strict': True}", "", True),
        ("ConfigDict(**BASE, strict=True)", "", True),
        ("BASE | {'str_max_length': 1}", "", False),
        ("{**BASE, 'str_max_length': 1}", "", False),
        ("BASE | {'strict': True}", "BASE['extra'] = 'ignore'\n", False),
    ],
)
def test_dict_union_and_mutated_module_configs(config_expr: str, extra_stmt: str, *, matches: bool) -> None:
    source = (
        "from pydantic import BaseModel, ConfigDict, Field\n"
        "BASE = ConfigDict(frozen=True)\n"
        + extra_stmt
        + "class Model(BaseModel):\n"
        + f"    model_config = {config_expr}\n"
        + "    value: int = Field(gt=0, lt=1)\n"
    )
    assert len(NoImpossiblePydanticFieldBounds().check(Path("app/models.py"), source)) == int(matches)
