from dataclasses import replace
from pathlib import Path

import pytest

from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import AutofixPolicy, Fix
from sarj_python_lint.rules.prefer_secret_field_type import PreferSecretFieldType


_PATH = Path("app/auth.py")
_PLAIN = "from dataclasses import dataclass"
_WITH_FIELD = "from dataclasses import dataclass, field"


def _fixes(source: str) -> tuple[Fix, ...]:
    (finding,) = PreferSecretFieldType().check(_PATH, source)
    return finding.fixes


def _model(header: str, body: str, *, decorator: str = "dataclass(frozen=True)", name: str = "Token") -> str:
    return f"{header}\n\n\n@{decorator}\nclass {name}:\n    {body}\n"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            _model(_PLAIN, "access_token: str  # raw"),
            _model(_WITH_FIELD, "access_token: str = field(repr=False)  # raw"),
            id="adds-the-import",
        ),
        pytest.param(
            _model("from dataclasses import (\n    dataclass,\n    replace,\n)", "access_token: str"),
            _model(
                "from dataclasses import (\n    dataclass,\n    field, replace,\n)",
                "access_token: str = field(repr=False)",
            ),
            id="multiline-import",
        ),
        pytest.param(
            _model(_WITH_FIELD, "access_token: str | None = None"),
            _model(_WITH_FIELD, "access_token: str | None = field(default=None, repr=False)"),
            id="constant-default",
        ),
        pytest.param(
            _model(_WITH_FIELD, "access_token: (str)"),
            _model(_WITH_FIELD, "access_token: (str) = field(repr=False)"),
            id="parenthesized-annotation",
        ),
        pytest.param(
            _model(_WITH_FIELD, "access_token: bytes = field(kw_only=True)"),
            _model(_WITH_FIELD, "access_token: bytes = field(repr=False, kw_only=True)"),
            id="existing-field-call",
        ),
        pytest.param(
            _model("import dataclasses", "access_token: str", decorator="dataclasses.dataclass"),
            _model(
                "import dataclasses",
                "access_token: str = dataclasses.field(repr=False)",
                decorator="dataclasses.dataclass",
            ),
            id="module-import",
        ),
        pytest.param(
            _model(f"{_PLAIN}\nfrom dataclasses import field", "access_token: str"),
            _model(f"{_PLAIN}\nfrom dataclasses import field", "access_token: str = field(repr=False)"),
            id="two-imports",
        ),
        pytest.param(
            _model("from dataclasses import dataclass, field as __field", "access_token: str"),
            _model(
                "from dataclasses import dataclass, field as __field, field", "access_token: str = field(repr=False)"
            ),
            id="mangled-alias",
        ),
        pytest.param(
            _model("from dataclasses import dataclass, field as column", "access_token: str"),
            _model("from dataclasses import dataclass, field as column", "access_token: str = column(repr=False)"),
            id="aliased-field",
        ),
        pytest.param(
            f"{_model(_PLAIN, 'access_token: str')}\ndef names(rows): return [field for field in rows]\n",
            f"{_model(_WITH_FIELD, 'access_token: str = field(repr=False)')}\ndef names(rows): return [field for field in rows]\n",
            id="field-is-local-to-a-comprehension",
        ),
    ],
)
def test_suggests_hiding_the_credential(before: str, after: str) -> None:
    (fix,) = _fixes(before)
    assert fix.safety is AutofixPolicy.SUGGESTION
    fixed = apply_fixes(before, [replace(fix, safety=AutofixPolicy.SAFE)])
    assert fixed == after
    assert PreferSecretFieldType().check(_PATH, fixed) == []


def test_offers_no_fix_it_cannot_prove(subtests: pytest.Subtests) -> None:
    for case, source in [
        ("inherited-default", _model(_WITH_FIELD, "access_token: str", name="Token(Base)")),
        ("base-class", _model(_WITH_FIELD, "access_token: str = ''", name="Token(Base)")),
        ("metaclass", _model(_WITH_FIELD, "access_token: str", name="Token(metaclass=Meta)")),
        ("another-decorator", _model(_WITH_FIELD, "access_token: str", decorator="dataclass\n@register")),
        ("manual-slots", _model(_WITH_FIELD, "__slots__ = ('access_token',)\n    access_token: str")),
        ("read-by-another-default", _model(_WITH_FIELD, "access_token: str = ''\n    copy: str = access_token")),
        ("parenthesized-target", _model(_WITH_FIELD, "(access_token): str")),
        ("mangled-module", _model("import dataclasses as __dc", "access_token: str", decorator="__dc.dataclass")),
        ("another-helper-named-field", _model(f"{_PLAIN}, replace as field", "access_token: str")),
        ("own-repr", _model(_WITH_FIELD, "access_token: str\n    def __repr__(self): ...")),
        ("private-name", _model(_WITH_FIELD, "__access_token: str = ''\n    copy: str = _Token__access_token")),
        ("conditional-rebinding", _model(f"{_WITH_FIELD}\nif True:\n    from app import field", "access_token: str")),
        ("imported-field-is-a-global", f"{_model(_WITH_FIELD, 'access_token: str')}\ndef run():\n    global field\n"),
        ("default-may-be-a-field", _model(_WITH_FIELD, "access_token: str = HIDDEN")),
        ("explicit-repr", _model(_WITH_FIELD, "access_token: str = field(repr=True)")),
        ("unpacked-options", _model(_WITH_FIELD, "access_token: str = field(**OPTIONS)")),
        ("other-field-function", _model(f"{_PLAIN}\nfrom app import field", "access_token: str = field(kw_only=True)")),
        ("field-is-imported-elsewhere", _model(f"{_PLAIN}\nfrom app import field", "access_token: str")),
        (
            "field-is-a-loop-variable",
            f"{_model(_PLAIN, 'access_token: str')}\ndef run():\n    for field in ():\n        pass\n",
        ),
        ("field-is-a-class-member", _model(_WITH_FIELD, "field: str\n    access_token: str")),
        ("new-import-is-a-class-member", _model(_PLAIN, "field: str\n    access_token: str")),
        ("field-is-a-module-name", f"{_model(_PLAIN, 'access_token: str')}\nfield = 1\n"),
        ("field-is-a-global", f"{_model(_PLAIN, 'access_token: str')}\ndef run():\n    global field\n"),
        ("field-is-a-type-parameter", _model(_WITH_FIELD, "access_token: str", name="Token[field]")),
        ("field-is-another-type-parameter", _model(_PLAIN, "access_token: str", name="Token[field]")),
        ("wildcard-import", _model(f"from app import *\n{_PLAIN}", "access_token: str")),
        (
            "property-replaces-the-field",
            _model(_WITH_FIELD, "access_token: str\n    @property\n    def access_token(self): ..."),
        ),
    ]:
        with subtests.test(case):
            assert _fixes(source) == ()


def test_offers_no_fix_in_a_package_file() -> None:
    source = _model(_PLAIN, "access_token: str")
    (finding,) = PreferSecretFieldType().check(Path("app/__init__.py"), source)
    assert finding.fixes == ()


def test_bulk_fix_never_applies_the_suggestion() -> None:
    source = _model(_PLAIN, "access_token: str")
    assert fix_source(_PATH, source, rule_ids=(PreferSecretFieldType.id,)) == source
