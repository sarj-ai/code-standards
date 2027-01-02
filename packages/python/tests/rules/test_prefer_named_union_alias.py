from dataclasses import dataclass
from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_named_union_alias import PreferNamedUnionAlias


_PROJECT = '[project]\nname = "example"\n'
_MODELS = """\
class Done: ...


class Refused: ...


class NeedsInput: ...


class Unknown: ...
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
    all_files = {"pyproject.toml": _PROJECT, "app/models.py": _MODELS, **files}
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
        for finding in analyze([PreferNamedUnionAlias.id], paths)
    )


def _sites(root: Path, files: dict[str, str]) -> list[_Site]:
    return [_Site(item.path, item.line) for item in _diagnostics(root, files)]


def test_flags_repeated_union_in_one_module_across_syntax_and_order(tmp_path: Path) -> None:
    source = """\
from typing import Optional, Union

from app.models import Done, NeedsInput, Refused


def first() -> Done | Refused | NeedsInput: ...


def second(x: Union[NeedsInput, Done, Refused]) -> None: ...


def third() -> Optional[Refused | Done | NeedsInput]: ...
"""
    found = _diagnostics(tmp_path, {"app/service.py": source})
    assert [(f.path, f.line, f.severity) for f in found] == [
        ("app/service.py", 6, Severity.WARNING.value),
        ("app/service.py", 9, Severity.WARNING.value),
        ("app/service.py", 12, Severity.WARNING.value),
    ]
    assert all("Name this repeated union" in f.message for f in found)


def test_flags_cross_module_repeats_within_distribution_including_relative_and_dotted_imports(tmp_path: Path) -> None:
    mod_a = """\
from .models import Done, NeedsInput, Refused


def first() -> Done | Refused | NeedsInput: ...
"""
    mod_b = """\
import app.models
import app.other


def second() -> app.models.Refused | app.models.Done | app.models.NeedsInput: ...


def third() -> app.models.Done | app.models.Refused | app.models.NeedsInput | None: ...
"""
    found = _diagnostics(tmp_path, {"app/__init__.py": "", "app/other.py": "", "app/a.py": mod_a, "app/b.py": mod_b})
    assert [_Site(f.path, f.line) for f in found] == [
        _Site("app/a.py", 4),
        _Site("app/b.py", 5),
        _Site("app/b.py", 8),
    ]
    assert all("repeats across modules" in f.message for f in found)


def test_flags_members_that_modules_spell_differently(tmp_path: Path) -> None:
    spelled = {
        "app/a.py": "from .models import Done as D, Refused\n\n\ndef first() -> list[D] | Refused | str: ...\n",
        "app/b.py": (
            "from typing import List, Union\n\nimport app.models as m\n\n\n"
            "def second() -> Union[str, List[m.Done], m.Refused]: ...\n"
        ),
        "app/c.py": (
            "import typing as t\n\nfrom app import models\n\n\n"
            "def third() -> models.Refused | t.List[models.Done] | str: ...\n"
        ),
    }

    assert _sites(tmp_path, {"app/__init__.py": "", **spelled}) == [
        _Site("app/a.py", 4),
        _Site("app/b.py", 6),
        _Site("app/c.py", 6),
    ]


@pytest.mark.parametrize(
    ("variable", "member"),
    [
        pytest.param("Kind", 'dict[Literal["a"], Kind]', id="beside-a-literal"),
        pytest.param("LiteralKind", "LiteralKind", id="named-like-a-literal"),
        pytest.param("Té", "Té", id="not-ascii"),
    ],
)
def test_skips_every_imported_typevar(tmp_path: Path, variable: str, member: str) -> None:
    kinds = f'from typing import TypeVar\n\n{variable} = TypeVar("{variable}")\n'
    user = (
        f"from typing import Literal\n\nfrom .kinds import {variable}\nfrom .models import Done, Refused\n\n\n"
        f"def first() -> Done | Refused | {member}: ...\n\n\n"
        f"def second() -> Done | Refused | {member}: ...\n\n\n"
        f"def third() -> Done | Refused | {member}: ...\n"
    )

    assert _sites(tmp_path, {"app/__init__.py": "", "app/kinds.py": kinds, "app/user.py": user}) == []


@pytest.mark.parametrize("count", [7, 25])
def test_flags_every_one_of_many_modules(tmp_path: Path, count: int) -> None:
    source = "from .models import Done, NeedsInput, Refused\n\n\ndef run() -> Done | Refused | NeedsInput: ...\n"
    modules = {f"app/step_{number}.py": source for number in range(count)}

    assert _sites(tmp_path, {"app/__init__.py": "", **modules}) == [_Site(path, 4) for path in sorted(modules)]


def test_flags_multiline_repeated_unions_including_parenthesized_and_backslashed(tmp_path: Path) -> None:
    source = """\
from app.models import Done, NeedsInput, Refused


def first() -> (
    Done | Refused
) | NeedsInput: ...


def second() -> Done | \\
    Refused | \\
    NeedsInput: ...


def third() -> (
    Done
    | Refused
    | NeedsInput
): ...
"""
    assert _sites(tmp_path, {"app/multi.py": source}) == [
        _Site("app/multi.py", 4),
        _Site("app/multi.py", 9),
        _Site("app/multi.py", 15),
    ]


def test_does_not_group_across_separate_distributions(tmp_path: Path) -> None:
    pkg_a = """\
from shared.models import Done, NeedsInput, Refused


def first() -> Done | Refused | NeedsInput: ...


def second() -> Done | Refused | NeedsInput: ...
"""
    pkg_b = """\
from shared.models import Done, NeedsInput, Refused


def third() -> Done | Refused | NeedsInput: ...
"""
    files = {
        "svc_a/pyproject.toml": '[project]\nname = "svc-a"\n',
        "svc_a/mod.py": pkg_a,
        "svc_b/pyproject.toml": '[project]\nname = "svc-b"\n',
        "svc_b/mod.py": pkg_b,
    }
    assert _sites(tmp_path, files) == []


def test_flags_nested_union_inside_generic_and_annotated_but_ignores_metadata_bitor(tmp_path: Path) -> None:
    source = """\
from collections.abc import AsyncIterator
try:
    from typing import Annotated
except ImportError:
    from typing_extensions import Annotated

from app.models import Done, NeedsInput, Refused

FLAG_A = 1
FLAG_B = 2
FLAG_C = 4


def stream_a() -> AsyncIterator[Done | Refused | NeedsInput]: ...


def stream_b() -> AsyncIterator[Done | Refused | NeedsInput]: ...


def stream_c(item: Annotated[Done | Refused | NeedsInput, FLAG_A | FLAG_B | FLAG_C]) -> None: ...


def flags_a(v: Annotated[int, FLAG_A | FLAG_B | FLAG_C]) -> None: ...


def flags_b(v: Annotated[int, FLAG_A | FLAG_B | FLAG_C]) -> None: ...


def flags_c(v: Annotated[int, FLAG_A | FLAG_B | FLAG_C]) -> None: ...
"""
    assert _sites(tmp_path, {"app/streams.py": source}) == [
        _Site("app/streams.py", 14),
        _Site("app/streams.py", 17),
        _Site("app/streams.py", 20),
    ]


def test_flags_existing_module_alias_bypass_respects_none_shadowing_and_precedence(tmp_path: Path) -> None:
    source = """\
from app.models import Done, NeedsInput, Refused, Unknown

type PrepOutcome = Done | Refused | NeedsInput
type MaybeSettled = Done | Refused | Unknown | None


def bypasses_one() -> Done | Refused | NeedsInput: ...


def bypasses_two() -> Done | Refused | NeedsInput | None: ...


def bypasses_three() -> Done | Refused | NeedsInput: ...


def shadowed_alias(PrepOutcome: int) -> None:
    local: Done | Refused | NeedsInput


def matches_nullable_alias() -> Done | Refused | Unknown | None: ...


def narrower_than_nullable_alias() -> Done | Refused | Unknown: ...
"""
    found = _diagnostics(tmp_path, {"app/alias_use.py": source})
    assert [(f.path, f.line, "Reuse the existing union alias" in f.message) for f in found] == [
        ("app/alias_use.py", 7, True),
        ("app/alias_use.py", 10, True),
        ("app/alias_use.py", 13, True),
        ("app/alias_use.py", 17, False),
        ("app/alias_use.py", 20, True),
    ]


def test_keeps_private_modules_and_nested_private_attrs_unshareable(tmp_path: Path) -> None:
    priv = """\
class Outer:
    class Inner: ...


def a() -> Outer.Inner | int | str: ...


def b() -> Outer.Inner | int | str: ...
"""
    caller = """\
from app._private import Outer


def c() -> Outer.Inner | int | str: ...
"""
    assert _sites(tmp_path, {"app/__init__.py": "", "app/_private.py": priv, "app/caller.py": caller}) == []


def test_comprehension_loop_var_does_not_suppress_enclosing_union_and_negative_literal_matches(tmp_path: Path) -> None:
    source = """\
from typing import Literal
from app.models import Done, NeedsInput, Refused


def outer(items: list[object]) -> None:
    _ = [Done for Done in items]
    a: Done | Refused | NeedsInput
    b: Done | Refused | NeedsInput
    c: Done | Refused | NeedsInput


def neg_a() -> Literal[-1] | Done | Refused: ...


def neg_b() -> Literal[-1] | Done | Refused: ...


def neg_c() -> Literal[-1] | Done | Refused: ...
"""
    assert _sites(tmp_path, {"app/comp.py": source}) == [
        _Site("app/comp.py", 7),
        _Site("app/comp.py", 8),
        _Site("app/comp.py", 9),
        _Site("app/comp.py", 12),
        _Site("app/comp.py", 15),
        _Site("app/comp.py", 18),
    ]


def test_skips_imported_typevars_and_multi_target_typevars(tmp_path: Path) -> None:
    tv_mod = """\
from typing import TypeVar

T = TypeVar("T")
U, V = TypeVar("U"), TypeVar("V")
"""
    user = """\
from app.models import Done, Refused
from app.tv import T, U, V


def a(x: Done | Refused | T) -> T: ...
def b(x: Done | Refused | T) -> T: ...
def c(x: Done | Refused | T) -> T: ...
def d(x: Done | Refused | U) -> U: ...
def e(x: Done | Refused | U) -> U: ...
def f(x: Done | Refused | U) -> U: ...
"""
    assert _sites(tmp_path, {"app/__init__.py": "", "app/tv.py": tv_mod, "app/user.py": user}) == []


@pytest.mark.parametrize(
    "source",
    [
        """\
from types import NoneType
from app.models import Done, Refused

def a() -> Done | Refused | None: ...
def b() -> Done | Refused | NoneType: ...
def c() -> Done | Refused | None: ...
""",
        """\
def a(x: bool | int | str) -> None: ...
def b(x: bool | int | str) -> None: ...
def c(x: bool | int | str) -> None: ...
def d(x: int | str | list[str]) -> None: ...
def e(x: int | str | list[str]) -> None: ...
def f(x: int | str | list[str]) -> None: ...
""",
        """\
from typing import Self
from app.models import Done, Refused

class A:
    def step(self) -> Self | Done | Refused: ...
class B:
    def step(self) -> Self | Done | Refused: ...
class C:
    def step(self) -> Self | Done | Refused: ...
""",
        """\
from app.models import Done, NeedsInput, Refused

type PrepOutcome = Done | Refused | NeedsInput

class Service:
    class Done: ...
    def handle(self) -> Done | Refused | NeedsInput: ...
    if True:
        a: Done | Refused | NeedsInput
        b: Done | Refused | NeedsInput
        c: Done | Refused | NeedsInput
""",
        """\
from app.models import Done, NeedsInput, Refused

def outer(x: object) -> None:
    match x:
        case Done:
            a: Done | Refused | NeedsInput
            b: Done | Refused | NeedsInput
            c: Done | Refused | NeedsInput
""",
        """\
from typing import Union
from app.models import Done, NeedsInput, Refused

def outer() -> None:
    class Union: ...
    a: Union[Done, Refused, NeedsInput]
    b: Union[Done, Refused, NeedsInput]
    c: Union[Done, Refused, NeedsInput]
""",
        """\
from typing import TYPE_CHECKING
from app.models import NeedsInput, Refused

if TYPE_CHECKING:
    from app.models import Done
else:
    class Done: ...

def a() -> Done | Refused | NeedsInput: ...
def b() -> Done | Refused | NeedsInput: ...
def c() -> Done | Refused | NeedsInput: ...
""",
        """\
try:
    from typing import TypeVar
except ImportError:
    from typing_extensions import TypeVar
from app.models import Done, Refused

T = TypeVar("T")
def a(x: Done | Refused | T) -> T: ...
def b(x: Done | Refused | T) -> T: ...
def c(x: Done | Refused | T) -> T: ...
""",
        """\
from app.models import Done, NeedsInput, Refused

def a(x: object) -> bool:
    return isinstance(x, Done | Refused | NeedsInput)
def b(x: object) -> bool:
    return isinstance(x, Done | Refused | NeedsInput)
def c(x: object) -> bool:
    return isinstance(x, Done | Refused | NeedsInput)
""",
        """\
from typing import Literal, TypeAlias
from app.models import Done, NeedsInput, Refused

type First = Done | Refused | NeedsInput
Second: TypeAlias = Done | Refused | NeedsInput
Third = Done | Refused | NeedsInput

def a(x: Literal["a"] | Literal["b"] | Literal["c"]) -> None: ...
def b(x: Literal["a"] | Literal["b"] | Literal["c"]) -> None: ...
def c(x: Literal["a"] | Literal["b"] | Literal["c"]) -> None: ...
""",
        """\
from app.models import Done, NeedsInput, Refused

def a() -> Done | Refused | NeedsInput: ...
def b() -> Done | Refused | NeedsInput: ...
""",
    ],
    ids=[
        "two-non-none-arms-incl-nonetype",
        "pure-builtins-and-builtin-containers",
        "typing-self",
        "class-scope-shadows-method-sig-and-nested-if",
        "match-as-pattern-shadows-module-type",
        "local-shadow-of-typing-union",
        "conditional-import-vs-class-def",
        "typing-extensions-typevar-fallback",
        "runtime-isinstance-bitor",
        "type-alias-defs-and-literal-only",
        "only-two-occurrences",
    ],
)
def test_skips_non_target_unions(tmp_path: Path, source: str) -> None:
    assert _sites(tmp_path, {"app/near_miss.py": source}) == []


def test_skips_tests_stubs_generated_and_suppressed_lines(tmp_path: Path) -> None:
    repeated = """\
from app.models import Done, NeedsInput, Refused

def a() -> Done | Refused | NeedsInput: ...  # sarj-noqa: SARJ891
def b() -> Done | Refused | NeedsInput: ...
def c() -> Done | Refused | NeedsInput: ...
"""
    generated = "# Code generated by openapi. DO NOT EDIT.\n" + repeated.replace("  # sarj-noqa: SARJ891", "")
    files = {
        "app/service.py": repeated,
        "app/service.pyi": repeated.replace("  # sarj-noqa: SARJ891", ""),
        "app/generated.py": generated,
        "tests/test_service.py": repeated.replace("  # sarj-noqa: SARJ891", ""),
    }
    assert _sites(tmp_path, files) == [_Site("app/service.py", 4), _Site("app/service.py", 5)]
