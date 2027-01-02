from dataclasses import dataclass
from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_named_field_constraint_alias import PreferNamedFieldConstraintAlias


_PROJECT = '[project]\nname = "example"\n'
_DOMAIN = """\
from enum import StrEnum


class Language(StrEnum):
    EN = "en"
    AR = "ar"


MAX_KEY_LEN = 256
"""


@dataclass(frozen=True, slots=True, order=True)
class _Found:
    path: str
    line: int
    severity: str
    message: str


@dataclass(frozen=True, slots=True, order=True)
class _Site:
    path: str
    line: int


def _diagnostics(root: Path, files: dict[str, str]) -> list[_Found]:
    if not (root / ".git").exists():
        (root / ".git").mkdir()
    all_files = {"pyproject.toml": _PROJECT, "app/domain.py": _DOMAIN, **files}
    paths: list[Path] = []
    for name, content in all_files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        if path.suffix in {".py", ".pyi"}:
            paths.append(path)
    return sorted(
        _Found(
            finding.path.relative_to(root).as_posix(),
            finding.line,
            finding.severity.value,
            finding.message,
        )
        for finding in analyze([PreferNamedFieldConstraintAlias.id], paths)
    )


def test_flags_within_module_repeated_rhs_and_annotated_constraints(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "app/models.py": (
                "from typing import Annotated\n"
                "from pydantic import BaseModel, Field\n"
                "from app.domain import MAX_KEY_LEN\n\n"
                "class A(BaseModel):\n"
                "    first: str = Field(min_length=1, max_length=MAX_KEY_LEN)\n\n"
                "class B(BaseModel):\n"
                "    second: str | None = Field(default=None, min_length=1, max_length=MAX_KEY_LEN, description='x')\n\n"
                "class C(BaseModel):\n"
                "    third: Annotated[str, Field(min_length=1, max_length=MAX_KEY_LEN)]\n"
            )
        },
    )
    assert [(f.path, f.line, f.severity) for f in findings] == [
        ("app/models.py", 6, Severity.WARNING.value),
        ("app/models.py", 9, Severity.WARNING.value),
        ("app/models.py", 12, Severity.WARNING.value),
    ]
    assert all("`Annotated` alias" in f.message for f in findings)


def test_normalizes_int_float_and_string_constraints(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "app/models.py": (
                "from typing import Annotated\n"
                "from pydantic import BaseModel, Field, NonNegativeFloat, StringConstraints\n\n"
                "class Scores(BaseModel):\n"
                "    a: NonNegativeFloat = Field(ge=0.0, le=1.0)\n"
                "    b: NonNegativeFloat = Field(ge=0, le=1)\n"
                "    c: Annotated[NonNegativeFloat, Field(ge=0.0, le=1)] = 0.5\n\n"
                "class Names(BaseModel):\n"
                "    x: Annotated[str, StringConstraints(min_length=1, max_length=80)]\n"
                "    y: str = Field(min_length=1, max_length=80)\n"
                "    z: Annotated[str, Field(min_length=1, max_length=80)]\n"
            )
        },
    )
    assert [_Site(f.path, f.line) for f in findings] == [
        _Site("app/models.py", 5),
        _Site("app/models.py", 6),
        _Site("app/models.py", 7),
        _Site("app/models.py", 10),
        _Site("app/models.py", 11),
        _Site("app/models.py", 12),
    ]


def test_flags_cross_module_domain_type_and_shared_constant_only(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "app/a.py": (
                "from pydantic import BaseModel, Field\n"
                "from app.domain import Language, MAX_KEY_LEN\n\n"
                "class Job(BaseModel, strict=True):\n"
                "    language: Language = Field(strict=False)\n"
                "    key: str = Field(min_length=1, max_length=MAX_KEY_LEN)\n"
                "    title: str = Field(min_length=1, max_length=100)\n"
            ),
            "app/b.py": (
                "from typing import Annotated\n"
                "from pydantic import BaseModel, Field\n"
                "from app.domain import Language, MAX_KEY_LEN\n\n"
                "class Run(BaseModel, strict=True):\n"
                "    src: Annotated[Language, Field(strict=False)]\n"
                "    dst: Language | None = Field(default=None, strict=False)\n"
                "    k1: str = Field(min_length=1, max_length=MAX_KEY_LEN)\n"
                "    k2: str | None = Field(default=None, min_length=1, max_length=MAX_KEY_LEN)\n"
                "    label: str = Field(min_length=1, max_length=100)\n"
                "    tag: str = Field(min_length=1, max_length=100)\n"
            ),
        },
    )
    assert [_Site(f.path, f.line) for f in findings] == [
        _Site("app/a.py", 5),
        _Site("app/a.py", 6),
        _Site("app/b.py", 6),
        _Site("app/b.py", 7),
        _Site("app/b.py", 8),
        _Site("app/b.py", 9),
    ]
    assert all("across modules" in f.message for f in findings)


def test_cross_module_does_not_span_separate_distributions_or_private_modules(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "pkg_a/pyproject.toml": '[project]\nname = "pkg-a"\n',
            "pkg_a/models.py": (
                "from uuid import UUID\n"
                "from pydantic import BaseModel, Field\n\n"
                "class A(BaseModel, strict=True):\n"
                "    id1: UUID = Field(strict=False)\n"
                "    id2: UUID = Field(strict=False)\n"
            ),
            "pkg_b/pyproject.toml": '[project]\nname = "pkg-b"\n',
            "pkg_b/models.py": (
                "from uuid import UUID\n"
                "from pydantic import BaseModel, Field\n\n"
                "class B(BaseModel, strict=True):\n"
                "    id3: UUID = Field(strict=False)\n"
            ),
            "app/_internal.py": ("from enum import StrEnum\nclass SecretLang(StrEnum):\n    EN = 'en'\n"),
            "app/p1.py": (
                "from pydantic import BaseModel, Field\n"
                "from app._internal import SecretLang\n"
                "class P1(BaseModel, strict=True):\n"
                "    lang: SecretLang = Field(strict=False)\n"
            ),
            "app/p2.py": (
                "from pydantic import BaseModel, Field\n"
                "from app._internal import SecretLang\n"
                "class P2(BaseModel, strict=True):\n"
                "    a: SecretLang = Field(strict=False)\n"
                "    b: SecretLang = Field(strict=False)\n"
            ),
        },
    )
    assert findings == []


def test_flags_bypass_of_earlier_non_metadata_same_module_alias_preserving_nullability(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "app/models.py": (
                "from typing import Annotated\n"
                "from pydantic import BaseModel, Field\n"
                "from app.domain import Language, MAX_KEY_LEN\n\n"
                "StorageKey = Annotated[str, Field(min_length=1, max_length=MAX_KEY_LEN)]\n"
                "CoercedLang = Annotated[Language, Field(strict=False)]\n"
                "CallerTrait = Annotated[str, Field(min_length=1, max_length=200)]\n"
                "ExcludedLang = Annotated[Language, Field(strict=False, exclude=True)]\n\n"
                "class Record(BaseModel):\n"
                "    key: str = Field(min_length=1, max_length=MAX_KEY_LEN)\n"
                "    lang: Language = Field(strict=False)\n"
                "    model_name: str = Field(min_length=1, max_length=200)\n"
            ),
            "app/nullability.py": (
                "from enum import StrEnum\n"
                "from typing import Annotated\n"
                "from pydantic import BaseModel, Field\n\n"
                "class Region(StrEnum):\n"
                "    EU = 'eu'\n\n"
                "OptRegion = Annotated[Region | None, Field(strict=False)]\n\n"
                "class BeforeAndNull(BaseModel):\n"
                "    required_region: Region = Field(strict=False)\n"
                "    optional_region: Region | None = Field(default=None, strict=False)\n\n"
                "class BeforeLater(BaseModel):\n"
                "    early: str = Field(min_length=1, max_length=LATER_MAX)\n\n"
                "LATER_MAX = 64\n"
                "LaterKey = Annotated[str, Field(min_length=1, max_length=LATER_MAX)]\n"
            ),
        },
    )
    assert [_Site(f.path, f.line) for f in findings] == [
        _Site("app/models.py", 11),
        _Site("app/models.py", 12),
        _Site("app/nullability.py", 12),
    ]
    assert all("existing constrained type alias" in f.message for f in findings)


def test_preserves_none_in_nested_containers_and_rejects_element_metadata(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "app/models.py": (
                "from typing import Annotated\n"
                "from pydantic import BaseModel, Field\n\n"
                "class NestedNone(BaseModel):\n"
                "    a: list[str] = Field(min_length=1, max_length=10)\n"
                "    b: list[str] = Field(min_length=1, max_length=10)\n"
                "    c: list[str | None] = Field(min_length=1, max_length=10)\n\n"
                "class ElementMeta(BaseModel):\n"
                "    x: list[Annotated[str, Field(min_length=1, max_length=50, description='tag')]]\n"
                "    y: list[Annotated[str, Field(min_length=1, max_length=50, description='code')]]\n"
                "    z: list[Annotated[str, Field(min_length=1, max_length=50, description='slug')]]\n"
            )
        },
    )
    assert findings == []


def test_skips_sarj645_sarj614_sarj891_discriminators_and_extra_metadata(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "app/models.py": (
                "from typing import Annotated, Literal\n"
                "from pydantic import AfterValidator, BaseModel, Field, StringConstraints\n\n"
                "def _strip(v: str) -> str:\n"
                "    return v.strip()\n\n"
                "class A(BaseModel):\n"
                "    kind: Literal['a'] = 'a'\n\n"
                "class B(BaseModel):\n"
                "    kind: Literal['b'] = 'b'\n\n"
                "class C(BaseModel):\n"
                "    kind: Literal['c'] = 'c'\n\n"
                "class M(BaseModel, strict=True):\n"
                "    s1: str = Field(min_length=1)\n"
                "    s2: Annotated[str, Field(min_length=1)]\n"
                "    s3: Annotated[str, StringConstraints(min_length=1)]\n"
                "    lax1: int = Field(strict=False)\n"
                "    lax2: int = Field(strict=False)\n"
                "    lax3: int = Field(strict=False)\n"
                "    u1: A | B | C = Field(strict=False)\n"
                "    u2: A | B | C = Field(strict=False)\n"
                "    u3: A | B | C = Field(strict=False)\n"
                "    d1: A | B = Field(discriminator='kind')\n"
                "    d2: A | B = Field(discriminator='kind')\n"
                "    d3: A | B = Field(discriminator='kind')\n"
                "    v1: Annotated[str, AfterValidator(_strip), Field(min_length=1, max_length=50)]\n"
                "    v2: Annotated[str, AfterValidator(_strip), Field(min_length=1, max_length=50)]\n"
                "    v3: Annotated[str, AfterValidator(_strip), Field(min_length=1, max_length=50)]\n"
            )
        },
    )
    assert findings == []


def test_flags_nested_annotated_inside_containers_and_merges_annotation_with_rhs_field(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "app/models.py": (
                "from typing import Annotated\n"
                "from uuid import UUID\n"
                "from pydantic import BaseModel, Field\n\n"
                "class Batch(BaseModel, strict=True):\n"
                "    a: list[Annotated[UUID, Field(strict=False)]]\n"
                "    b: Annotated[tuple[Annotated[UUID, Field(strict=False)], ...], Field(description='ids')]\n"
                "    c: UUID = Field(strict=False)\n\n"
                "class Merged(BaseModel):\n"
                "    x: Annotated[str, Field(min_length=1)] = Field(max_length=40)\n"
                "    y: Annotated[str, Field(description='y')] = Field(min_length=1, max_length=40)\n"
                "    z: Annotated[str, Field(min_length=1, max_length=40)]\n"
            )
        },
    )
    assert [_Site(f.path, f.line) for f in findings] == [
        _Site("app/models.py", 6),
        _Site("app/models.py", 7),
        _Site("app/models.py", 8),
        _Site("app/models.py", 11),
        _Site("app/models.py", 12),
        _Site("app/models.py", 13),
    ]


def test_skips_rebound_shadowed_private_attr_and_annotated_final(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "app/rebound.py": (
                "from pydantic import BaseModel, Field, PrivateAttr\n"
                "from typing import Annotated, Final\n"
                "from app.domain import Language\n\n"
                "def Field(**kw):\n"
                "    return None\n\n"
                "class ReboundField(BaseModel):\n"
                "    a: str = Field(min_length=1, max_length=50)\n"
                "    b: str = Field(min_length=1, max_length=50)\n"
                "    c: str = Field(min_length=1, max_length=50)\n"
            ),
            "app/private_and_final.py": (
                "from pydantic import BaseModel, Field, PrivateAttr\n"
                "from typing import Annotated, Final\n"
                "from app.domain import Language\n\n"
                "class M(BaseModel):\n"
                "    _a: Annotated[str, Field(min_length=1, max_length=50)] = PrivateAttr(default='x')\n"
                "    _b: Annotated[str, Field(min_length=1, max_length=50)] = PrivateAttr(default='y')\n"
                "    _c: Annotated[str, Field(min_length=1, max_length=50)] = PrivateAttr(default='z')\n"
                "    f1: Annotated[Final[str], Field(min_length=1, max_length=50)] = 'a'\n"
                "    f2: Annotated[Final[str], Field(min_length=1, max_length=50)] = 'b'\n"
                "    f3: Annotated[Final[str], Field(min_length=1, max_length=50)] = 'c'\n"
                "    if True:\n"
                "        def Language(self) -> None: ...\n"
                "    l1: Language = Field(strict=False)\n"
                "    l2: Language = Field(strict=False)\n"
                "    l3: Language = Field(strict=False)\n"
            ),
        },
    )
    assert findings == []


def test_skips_tuple_unpacked_typevars_and_handles_dotted_and_init_imports(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "app/constants.py": "MAX_LEN = 120\n",
            "app/other.py": "OTHER = 1\n",
            "app/tv.py": (
                "from typing import Generic, TypeVar\n"
                "from pydantic import BaseModel, Field\n\n"
                "T, U = TypeVar('T'), TypeVar('U')\n\n"
                "class Box(BaseModel, Generic[T, U]):\n"
                "    a: T = Field(strict=False)\n"
                "    b: T = Field(strict=False)\n"
                "    c: T = Field(strict=False)\n"
            ),
            "app/dotted.py": (
                "import app.constants\n"
                "import app.other\n"
                "from pydantic import BaseModel, Field\n\n"
                "class M(BaseModel):\n"
                "    a: str = Field(min_length=1, max_length=app.constants.MAX_LEN)\n"
                "    b: str = Field(min_length=1, max_length=app.constants.MAX_LEN)\n"
                "    c: str = Field(min_length=1, max_length=app.constants.MAX_LEN)\n"
            ),
            "app/__init__.py": (
                "from pydantic import BaseModel, Field\n"
                "from .domain import Language\n\n"
                "class InitModel(BaseModel, strict=True):\n"
                "    lang: Language = Field(strict=False)\n"
            ),
            "app/peer.py": (
                "from pydantic import BaseModel, Field\n"
                "from app.domain import Language\n\n"
                "class PeerModel(BaseModel, strict=True):\n"
                "    a: Language = Field(strict=False)\n"
                "    b: Language = Field(strict=False)\n"
            ),
        },
    )
    assert [_Site(f.path, f.line) for f in findings] == [
        _Site("app/__init__.py", 5),
        _Site("app/dotted.py", 6),
        _Site("app/dotted.py", 7),
        _Site("app/dotted.py", 8),
        _Site("app/peer.py", 5),
        _Site("app/peer.py", 6),
    ]


def test_single_file_snippet_mode_reports_within_module_repeats(tmp_path: Path) -> None:
    source = (
        "from pydantic import BaseModel, Field\n\n"
        "class M(BaseModel):\n"
        "    a: str = Field(min_length=1, max_length=80)\n"
        "    b: str = Field(min_length=1, max_length=80)\n"
        "    c: str = Field(min_length=1, max_length=80)\n"
    )
    context = PythonFileContext(tmp_path / "snippet.py", source, AnalysisSession())
    diagnostics = PreferNamedFieldConstraintAlias().check_context(context)
    assert [d.line for d in diagnostics] == [4, 5, 6]


def test_supports_timedelta_and_negated_const_bounds_and_suppression(tmp_path: Path) -> None:
    findings = _diagnostics(
        tmp_path,
        {
            "app/settings.py": (
                "from datetime import timedelta\n"
                "from pydantic import Field\n"
                "from pydantic_settings import BaseSettings\n\n"
                "MIN_DELAY = 1\n"
                "MAX_DELTA = 10\n\n"
                "class PollSettings(BaseSettings):\n"
                "    a: timedelta = Field(default=timedelta(seconds=5), ge=timedelta(seconds=MIN_DELAY))\n"
                "    b: timedelta = Field(default=timedelta(seconds=10), ge=timedelta(seconds=MIN_DELAY))\n"
                "    c: timedelta = Field(default=timedelta(seconds=15), ge=timedelta(seconds=MIN_DELAY))\n"
                "    d1: int = Field(ge=-MAX_DELTA, le=MAX_DELTA)  # sarj-noqa: SARJ893\n"
                "    d2: int = Field(ge=-MAX_DELTA, le=MAX_DELTA)\n"
                "    d3: int = Field(ge=-MAX_DELTA, le=MAX_DELTA)\n"
            )
        },
    )
    assert [_Site(f.path, f.line) for f in findings] == [
        _Site("app/settings.py", 9),
        _Site("app/settings.py", 10),
        _Site("app/settings.py", 11),
        _Site("app/settings.py", 13),
        _Site("app/settings.py", 14),
    ]


@pytest.mark.parametrize(
    "below_threshold_source",
    [
        (
            "from pydantic import BaseModel, Field\n"
            "class M(BaseModel):\n"
            "    a: str = Field(min_length=1, max_length=80)\n"
            "    b: str = Field(min_length=1, max_length=80)\n"
        ),
        (
            "from pydantic import BaseModel, Field\n"
            "class M(BaseModel):\n"
            "    a: str = Field(default='x', description='a')\n"
            "    b: str = Field(default='y', description='b')\n"
            "    c: str = Field(default='z', description='c')\n"
        ),
    ],
)
def test_does_not_flag_below_threshold_or_metadata_only_fields(tmp_path: Path, below_threshold_source: str) -> None:
    assert _diagnostics(tmp_path, {"app/models.py": below_threshold_source}) == []


def test_one_selected_module_is_compared_with_the_modules_that_name_the_same_type(tmp_path: Path) -> None:
    focus = (
        "from pydantic import BaseModel, Field\n"
        "from app.domain import MAX_KEY_LEN, Language\n"
        "from app.kinds import Kind\n\n"
        "class Job(BaseModel):\n"
        "    language: Language = Field(strict=True)\n"
        "    key: str = Field(max_length=MAX_KEY_LEN, pattern='a')\n"
        "    kind: list[Kind] = Field(min_length=2)\n"
        "    other_kind: list[Kind] = Field(min_length=2)\n"
        "    last_kind: list[Kind] = Field(min_length=2)\n"
    )
    other = (
        "import app.domain as rules\n"
        "from app.domain import Language as Tongue\n"
        "from pydantic import BaseModel, Field\n\n"
        "class {name}(BaseModel):\n"
        "    spoken: Tongue = Field(strict=True)\n"
        "    key: str = Field(max_length=rules.MAX_KEY_LEN, pattern='\\x61')\n"
    )
    files = {
        "pyproject.toml": _PROJECT,
        "app/domain.py": _DOMAIN,
        "app/kinds.py": "from typing import TypeVar\n\nKind = TypeVar('Kind')\n",
        "app/first.py": other.format(name="First"),
        "app/second.py": other.format(name="Second"),
        "app/job.py": focus,
    }
    (tmp_path / "app").mkdir()
    for name, content in files.items():
        (tmp_path / name).write_text(content, encoding="utf-8")

    found = analyze([PreferNamedFieldConstraintAlias.id], [tmp_path / "app/job.py"])

    assert [(item.line, "across modules" in item.message) for item in found] == [(6, True), (7, True)]
