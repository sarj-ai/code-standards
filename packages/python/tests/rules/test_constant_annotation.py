from pathlib import Path
import subprocess
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.autofix import fix_source


if TYPE_CHECKING:
    from collections.abc import Mapping


_PATH = Path("app/pricing.py")
_CONSTANT = "prefer-immutable-module-constant"
_MAPPING = "prefer-read-only-mapping-constant"
_READ = "\n\ndef read(key):\n    return _RATES[key]\n"


def _fixed(source: str, rule: str) -> str:
    fixed = fix_source(_PATH, source, rule_ids=[rule])
    assert fix_source(_PATH, fixed, rule_ids=[rule]) == fixed
    return fixed


def test_constants_are_declared_final(subtests: pytest.Subtests) -> None:
    for case, source, expected in [
        (
            "list-keeps-its-inferred-type",
            "from typing import Any\n\nNAMES = ['a', 'b']  # shown in order\n",
            "from typing import Any, Final\n\nNAMES: Final = ['a', 'b']  # shown in order\n",
        ),
        (
            "annotated-set-keeps-its-annotation",
            "from typing import TYPE_CHECKING, NamedTuple\n\nNAMES: set[str] = {'a'}\n",
            "from typing import TYPE_CHECKING, Final, NamedTuple\n\nNAMES: Final[set[str]] = {'a'}\n",
        ),
        (
            "crlf",
            "import re\r\n\r\nNAMES = [\r\n    'a',  # first\r\n]\r\n",
            "import re\r\nfrom typing import Final\r\n\r\nNAMES: Final = [\r\n    'a',  # first\r\n]\r\n",
        ),
        (
            "private-dictionary",
            f"import re\n\n_RATES = {{'a': 1.5, 'b': -2.0}}\n{_READ}",
            (
                "from collections.abc import Mapping\nimport re\nfrom typing import Final\n\n"
                f"_RATES: Final[Mapping[str, float]] = {{'a': 1.5, 'b': -2.0}}\n{_READ}"
            ),
        ),
        (
            "annotated-dictionary-and-two-imports-in-one-place",
            f"from __future__ import annotations\n\n_RATES: dict[str, int] = {{'a': 1}}\n{_READ}",
            (
                "from __future__ import annotations\n\nfrom collections.abc import Mapping\nfrom typing import Final\n\n"
                f"_RATES: Final[Mapping[str, int]] = {{'a': 1}}\n{_READ}"
            ),
        ),
        (
            "two-imports-above-a-first-party-import",
            f"import app\n\n_RATES = {{'a': 1}}\n{_READ}",
            (
                "from collections.abc import Mapping\nfrom typing import Final\n\nimport app\n\n"
                f"_RATES: Final[Mapping[str, int]] = {{'a': 1}}\n{_READ}"
            ),
        ),
        (
            "dictionary-that-needs-its-concrete-type",
            "from typing import Final\n\n_RATES = {'a': rate()}\nALL = _RATES | extra\n",
            "from typing import Final\n\n_RATES: Final = {'a': rate()}\nALL = _RATES | extra\n",
        ),
        (
            "conditional",
            "from typing import Final\n\nif fast:\n    NAMES = ['a']\n",
            "from typing import Final\n\nif fast:\n    NAMES: Final = ['a']\n",
        ),
    ]:
        with subtests.test(case):
            assert _fixed(source, _CONSTANT) == expected


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("import re\n\nRATES = {'a': 1}\n", id="public-dictionary"),
        pytest.param(f"import re\n\n_RATES = {{'a': rate()}}\n{_READ}", id="unknown-value-type"),
        pytest.param(f"import re\n\n_RATES = {{'a': 1, 'b': 'x'}}\n{_READ}", id="two-value-types"),
        pytest.param(f"import re\n\n_RATES = {{'a': 1, 'b': True}}\n{_READ}", id="bool-beside-int"),
        pytest.param(f"import re\n\n_RATES = {{**base, 'a': 1}}\n{_READ}", id="spread"),
        pytest.param(f"import re\n\n__all__ = ['_RATES']\n_RATES = {{'a': 1}}\n{_READ}", id="exported"),
        pytest.param(f"import re\n\nclass str: ...\n\n_RATES = {{'a': 1}}\n{_READ}", id="shadowed-builtin"),
        pytest.param("import re\n\n(NAMES) = ['a']\n", id="parenthesized-target"),
        pytest.param("import re\n\nNAMES \\\n    = ['a']\n", id="continued-target"),
        pytest.param("import re\n\nNAMES = ['a']\nfor NAMES in rows:\n    pass\n", id="bound-by-a-loop"),
        pytest.param("import re\n\nNAMES = ['a']\n\n\ndef NAMES(): ...\n", id="bound-by-a-function"),
        pytest.param("import re\n\nNAMES = ['a']\ndel NAMES\n", id="deleted"),
        pytest.param("import re\n\nNAMES: 'list[str]' = ['a']\n", id="quoted-annotation"),
        pytest.param("import re\n\nNAMES = ['a']\nHINTS = __annotations__\n", id="annotations-are-read"),
        pytest.param("from names import *\n\nNAMES = ['a']\n", id="wildcard-import"),
        pytest.param("from app import Final\n\nNAMES = ['a']\n", id="another-final"),
        pytest.param("import re\n\n\ndef f(Final): ...\n\n\nNAMES = ['a']\n", id="final-is-a-parameter"),
        pytest.param("NAMES = ['a']\n", id="no-imports"),
        pytest.param(
            "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from typing import Final\n\nNAMES = ['a']\n",
            id="import-only-for-type-checking",
        ),
        pytest.param("NAMES = ['a']\n\nfrom typing import Final\n", id="import-below"),
    ],
)
def test_uncertain_constants_are_left_alone(source: str, tmp_path: Path) -> None:
    assert fix_source(tmp_path / _PATH, source, rule_ids=[_CONSTANT]) == source


def test_type_checking_import_is_enough_when_annotations_are_lazy() -> None:
    source = (
        "from __future__ import annotations\n\nfrom typing import TYPE_CHECKING, Final\n\n\n"
        "if TYPE_CHECKING:\n    from collections.abc import Mapping\n\n\n_RATES = {'a': 1}\n"
    )
    assert _fixed(source, _CONSTANT) == source.replace("_RATES =", "_RATES: Final[Mapping[str, int]] =")


_ENUM = (
    "from collections.abc import Mapping\nfrom enum import Enum\nimport typing\nfrom typing import Final\n\n\n"
    "class Kind(Enum):\n    ONE = 1\n    TWO = 2\n    ODD = nonmember(3)\n    RUN = lambda: 1\n    OWN = auto()\n    AGE: int = 5\n\n    @property\n    def label(self): ...\n\n\n"
    "class Side(Enum):\n    LEFT = 1\n    RIGHT = 2\n\n\n"
    "class Config:\n    kind: Kind = Kind.ONE\n\n\nCONFIG = Config()\n"
)


@pytest.mark.parametrize(
    ("literal", "mapping"),
    [
        ("{Side.LEFT: 'x', Side.RIGHT: None}", "Side, str | None"),
        ("{Side.LEFT: 'x'}", None),
        ("{'a': ('x', 1), 'b': ('y', 2)}", None),
        ("{'a': ('x', 'y'), 'b': ('z', 'w')}", None),
        ("{'a': ('x',), 'b': ('y',)}", None),
        ("{'a': ('x',), 'b': ()}", None),
        ("{'a': ('x',), 'b': (), 'c': ('y', 'z')}", None),
        ("{('x',): 1, ('y', 'z'): 2}", None),
        ("{'a': [('x',), ('y', 'z')]}", None),
        ("{'a': {'b': ('x',), 'c': ('y', 'z')}}", None),
        ("{'a': ()}", None),
        ("{'a': (), 'b': 1}", None),
        ("{'a': -True}", None),
        ("{'a': f'{x}'}", "str, str"),
        ("{'a': ('x',), 'b': ('y', 'z')}", None),
        ("{'a': [('x', 'y')], 'b': [('z',)]}", None),
        ("{('a', 1): f'{x}'}", None),
        ("{'a': {'x': 0.5}, 'b': {'y': 1.5}}", "str, dict[str, float]"),
        ("{'a': ['x'], 'b': ['y', None]}", None),
        ("{'a': {'x'}, 'b': {'y'}}", "str, set[str]"),
        ("{'a': None}", None),
        ("{'a': 1, 'b': 2.0}", None),
        ("{'a': ('x',), 'b': (1, 2)}", None),
        ("{'a': ('x',), 'b': None}", None),
        ("{'a': ('x', *rows), 'b': ('y',)}", None),
        ("{'a': (*rows,)}", None),
        ("{'a': []}", None),
        ("{Kind.label: 'x'}", None),
        ("{Kind.MISSING: 'x'}", None),
        ("{Kind.ODD: 'x'}", None),
        ("{Kind.RUN: 'x'}", None),
        ("{Kind.OWN: 'x'}", None),
        ("{Kind.AGE: 'x'}", None),
        ("{'a': CONFIG.kind}", None),
        ("{other.ONE: 'x'}", None),
        ("{key: 'x' for key in rows}", None),
    ],
)
@pytest.mark.parametrize("qualifier", ["Final", "typing.Final"])
def test_bare_final_dictionary_gets_the_type_of_its_literals(literal: str, mapping: str | None, qualifier: str) -> None:
    source = f"{_ENUM}_RATES: {qualifier} = {literal}\n{_READ}"
    annotated = (
        source if mapping is None else source.replace(f": {qualifier} =", f": {qualifier}[Mapping[{mapping}]] =")
    )
    assert _fixed(source, _MAPPING) == annotated


@pytest.mark.parametrize("name", ["RATES", "_EXPORTED"])
def test_public_bare_final_dictionary_is_left_alone(name: str, tmp_path: Path) -> None:
    source = f"from typing import Final\n\n__all__ = ['_EXPORTED']\n{name}: Final = {{'a': 1}}\n"
    assert fix_source(tmp_path / "table.py", source, rule_ids=[_MAPPING]) == source


@pytest.mark.parametrize("rule", [_CONSTANT, _MAPPING])
@pytest.mark.parametrize(("names", "fixes"), [("'sms', 2: 'voice'", False), ("'Text message', 2: 'Call'", True)])
def test_fixed_tokens_that_need_a_literal_are_left_for_review(names: str, rule: str, *, fixes: bool) -> None:
    annotation = ": Final" if rule == _MAPPING else ""
    source = (
        f"from typing import Final\n\n_NAMES{annotation} = {{1: {names}}}\n\n\n"
        "def channel(code: int) -> str:\n    return _NAMES[code]\n"
    )
    assert (_fixed(source, rule) != source) is fixes


@pytest.mark.parametrize(
    "declaration",
    [
        "NAMES = [1]  # type: list[float]",
        "NAMES: Sequence[int | None] = [1]",
        "_RATES: dict[str, int | None] = {'a': 1}",
        "_RATES: dict[str, Rate] = {'a': rate()}",
        "_RATES: typing.Dict[str, int] = {'a': 1}",
    ],
)
def test_types_wider_than_the_literals_are_left_alone(declaration: str) -> None:
    source = f"from collections.abc import Mapping, Sequence\nfrom typing import Final\n\n{declaration}\n"
    assert fix_source(_PATH, source, rule_ids=[_CONSTANT]) == source


def test_import_that_shares_its_last_line_is_left_alone() -> None:
    source = "from typing import (\n    Any,\n    Literal,\n); OTHER = [\n    1,\n]\nNAMES = [1]\n"
    assert fix_source(_PATH, source, rule_ids=[_CONSTANT]) == source


def test_two_token_mappings_that_feed_one_slot_are_left_for_review() -> None:
    source = (
        "from typing import Final\n\n_A = {1: 'sms', 2: 'voice'}\n_B = {1: 'email', 2: 'push'}\n\n\n"
        "def channel(code: int, *, new: bool) -> str:\n    if new:\n        return _B[code]\n    return _A[code]\n"
    )
    assert fix_source(_PATH, source, rule_ids=[_CONSTANT, _MAPPING]) == source


def test_enum_auto_values_are_members() -> None:
    source = (
        "from collections.abc import Mapping\nfrom enum import Enum, auto\nfrom typing import Final\n\n\n"
        "class Kind(Enum):\n    ONE = auto()\n\n\n_RATES = {Kind.ONE: 1}\n"
    )
    assert _fixed(source, _CONSTANT) == source.replace("_RATES =", "_RATES: Final[Mapping[Kind, int]] =")


def _project(root: Path, files: Mapping[str, str], *, python: str = ">=3.14") -> Path:
    (root / "pyproject.toml").write_text(f"[project]\nname = 'shop'\nversion = '1'\nrequires-python = '{python}'\n")
    for name, text in files.items():
        path = root / "shop" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
    return root / "shop/table.py"


_CATALOG = (
    "from enum import StrEnum\nfrom typing import Final\n\nfrom vendor import Language\n\n\n"
    "class Tier(StrEnum):\n    LOW = 'low'\n    HIGH = 'high'\n\n\n"
    "AR: Final = Language('ar')\nEN: Final = Language('en')\n"
)
_TITLES = "\n_TITLES: Final[Mapping[Language, str]] = {AR: 'Title'}\n"
_USES_TYPE = "\n\ndef shown(language: Language) -> str:\n    return _RATES[language]\n"


@pytest.mark.parametrize(
    ("catalog", "table", "items"),
    [
        pytest.param(
            _CATALOG,
            "from shop.catalog import Tier\n\n\n_RATES: Final = {Tier.LOW: 'Low tier', Tier.HIGH: 'High tier'}\n",
            "Tier, str",
            id="enum-of-another-module",
        ),
        pytest.param(
            _CATALOG,
            "from shop.catalog import Tier\n\n\n_RATES: Final = {Tier.LOW: 'x'}\n",
            None,
            id="table-without-every-member",
        ),
        pytest.param(
            _CATALOG.replace("(StrEnum)", ""),
            "from shop.catalog import Tier\n\n\n_RATES: Final = {Tier.LOW: 'Low tier', Tier.HIGH: 'High tier'}\n",
            None,
            id="plain-class-of-another-module",
        ),
        pytest.param(
            _CATALOG,
            f"from shop.catalog import AR, EN\nfrom vendor import Language\n\n\n_RATES: Final = {{AR: 'x'}}\n{_TITLES}",
            "Language, str",
            id="installed-type-that-a-table-with-the-same-key-declares",
        ),
        pytest.param(
            _CATALOG,
            f"from shop.catalog import AR, EN\nfrom vendor import Language\n\n\n_RATES: Final = {{EN: 'x'}}\n{_TITLES}",
            None,
            id="key-that-no-declared-table-has",
        ),
        pytest.param(
            _CATALOG,
            f"from shop.catalog import AR, EN\nfrom vendor import Language\n\n\n_RATES: Final = {{AR: 'x'}}\n{_TITLES}\nNAMES = [key.label for key in _RATES]\n",
            None,
            id="keys-that-may-have-a-narrower-type",
        ),
        pytest.param(
            _CATALOG,
            f"from shop.catalog import AR, EN\nfrom vendor import Language\n\n\n_RATES: Final = {{'a': AR}}\n{_TITLES}",
            None,
            id="installed-type-as-a-value",
        ),
        pytest.param(
            _CATALOG.replace("HIGH = 'high'", "HIGH = -1"),
            "from shop.catalog import Tier\n\n\n_RATES: Final = {Tier.LOW: 'x'}\n",
            None,
            id="missing-member-with-a-computed-value",
        ),
        pytest.param(
            _CATALOG.replace("HIGH = 'high'", "HIGH: str = 'high'"),
            "from shop.catalog import Tier\n\n\n_RATES: Final = {Tier.LOW: 'x'}\n",
            None,
            id="missing-member-with-an-annotation",
        ),
        pytest.param(
            _CATALOG,
            f"from shop.catalog import AR, EN\nfrom vendor import Language\n\n\n_RATES: Final = {{AR: 'x'}}\n{_USES_TYPE}",
            None,
            id="installed-type-that-may-be-generic",
        ),
        pytest.param(
            _CATALOG,
            f"from shop.catalog import AR, EN\nfrom vendor import Language\n\n\n_RATES: Final = {{AR: 'x'}}\n{_TITLES.replace('Language', 'str')}",
            None,
            id="table-declared-with-a-wider-key",
        ),
        pytest.param(
            _CATALOG,
            f"from shop.catalog import AR, EN\nfrom vendor import Language\n\n\n_RATES: Final = {{Language('ar'): 'x'}}\n{_TITLES}",
            None,
            id="key-built-in-place",
        ),
        pytest.param(
            _CATALOG,
            f"from other import Language\nfrom shop.catalog import AR\n\n\n_RATES: Final = {{AR: 'x'}}\n{_USES_TYPE}",
            None,
            id="another-type-of-the-same-name",
        ),
        pytest.param(
            _CATALOG,
            "from shop.catalog import Tier\n\n\n_RATES: Final = {Tier.LOW: 'Low tier', Tier.HIGH: 'High tier'}\nLOW = _RATES.get(Tier.LOW)\n",
            None,
            id="complete-table-read-with-get",
        ),
        pytest.param(
            _CATALOG.replace("import StrEnum", "import StrEnum, nonmember").replace(
                "HIGH = 'high'\n", "HIGH = 'high'\n    TOP = 'high'\n    LIMIT = nonmember(3)\n"
            ),
            "from shop.catalog import Tier\n\n\n_RATES: Final = {Tier.LOW: 'Low tier', Tier.HIGH: 'High tier'}\n",
            "Tier, str",
            id="enum-with-an-alias-and-a-nonmember",
        ),
    ],
)
def test_keys_declared_in_another_module(tmp_path: Path, catalog: str, table: str, items: str | None) -> None:
    source = f"from collections.abc import Mapping\nfrom typing import Final\n\n{table}"
    path = _project(tmp_path, {"__init__.py": "", "catalog.py": catalog, "table.py": source})
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    expected = source if items is None else source.replace("_RATES: Final =", f"_RATES: Final[Mapping[{items}]] =")
    assert fix_source(path, source, rule_ids=[_MAPPING]) == expected


@pytest.mark.parametrize(
    ("user", "is_repository", "fixes"),
    [
        ("_RATES = 1\n", True, True),
        ("_RATES = 1\n", False, False),
        ("from shop.table import _RATES\n", True, False),
        ("from shop import table\n\nNAMES = [key.label for key in table._RATES]\n", True, False),
        ("_RATES = (\n", True, False),
    ],
)
def test_installed_key_type_needs_a_table_no_other_file_reads(
    tmp_path: Path, user: str, *, is_repository: bool, fixes: bool
) -> None:
    source = (
        "from collections.abc import Mapping\nfrom typing import Final\n\n"
        f"from shop.catalog import AR\nfrom vendor import Language\n\n\n_RATES: Final = {{AR: 'x'}}\n{_TITLES}"
    )
    path = _project(tmp_path, {"__init__.py": "", "catalog.py": _CATALOG, "table.py": source, "user.py": user})
    if is_repository:
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    expected = source.replace("_RATES: Final =", "_RATES: Final[Mapping[Language, str]] =") if fixes else source
    assert fix_source(path, source, rule_ids=[_MAPPING]) == expected


def test_installed_key_type_needs_a_table_its_file_does_not_read_through_the_module(tmp_path: Path) -> None:
    source = (
        "from collections.abc import Mapping\nfrom typing import Final\n\n"
        "from shop import table\nfrom shop.catalog import AR\nfrom vendor import Language\n\n\n"
        f"_RATES: Final = {{AR: 'x'}}\n{_TITLES}\n\n"
        "def names() -> list[str]:\n    return [key.label for key in table._RATES]\n"
    )
    path = _project(tmp_path, {"__init__.py": "", "catalog.py": _CATALOG, "table.py": source})
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert fix_source(path, source, rule_ids=[_MAPPING]) == source
    alone = source.replace("table._RATES", "()")
    path.write_text(alone)
    assert "_RATES: Final[Mapping[Language, str]] =" in fix_source(path, alone, rule_ids=[_MAPPING])


@pytest.mark.parametrize(("python", "fixes"), [(">=3.14", True), (">=3.13", False)])
def test_type_checking_mapping_is_enough_from_python_314(tmp_path: Path, python: str, *, fixes: bool) -> None:
    source = (
        "from typing import TYPE_CHECKING, ClassVar, Final\n\n\nif TYPE_CHECKING:\n    from collections.abc import Mapping\n\n\n"
        "_RATES: Final[dict[str, int]] = {'a': 1}\n\n\nclass _Box:\n    _SIZES: ClassVar[dict[str, int]] = {'a': 1}\n"
    )
    path = _project(tmp_path, {"table.py": source}, python=python)
    expected = source.replace("_RATES: Final[dict[", "_RATES: Final[Mapping[") if fixes else source
    assert fix_source(path, source, rule_ids=[_MAPPING]) == expected


@pytest.mark.parametrize(
    ("statement", "fixes"),
    [
        ("object.__setattr__(self, 'day', 1)", True),
        ("print(vars(self))", True),
        ("globals()['_RATES'] = {}", False),
        ("vars()['_RATES'] = {}", False),
    ],
)
@pytest.mark.parametrize("annotation", ["Final", "Final[dict[str, int]]"])
def test_only_namespace_access_that_can_rebind_a_name_stops_the_fix(
    statement: str, annotation: str, *, fixes: bool
) -> None:
    source = (
        "from collections.abc import Mapping\nfrom typing import Final\n\n"
        f"_RATES: {annotation} = {{'a': 1}}\n\n\nclass Trip:\n    def move(self) -> None:\n        {statement}\n"
    )
    expected = source.replace(f"_RATES: {annotation} =", "_RATES: Final[Mapping[str, int]] =") if fixes else source
    assert fix_source(_PATH, source, rule_ids=[_MAPPING]) == expected
