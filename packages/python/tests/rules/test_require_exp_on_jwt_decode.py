from pathlib import Path
from typing import TYPE_CHECKING

from sarj_python_lint.rules.require_exp_on_jwt_decode import RequireExpOnJwtDecode


if TYPE_CHECKING:
    import pytest


def _lines(source: str, path: str = "auth.py") -> list[int]:
    return [finding.line for finding in RequireExpOnJwtDecode().check(Path(path), source)]


def _messages(source: str, path: str = "auth.py") -> list[str]:
    return [finding.message for finding in RequireExpOnJwtDecode().check(Path(path), source)]


_MISSING_EXP_CASES: dict[str, str] = {
    "positional-algorithm": "import jwt\njwt.decode(token, key, 'HS256')\n",
    "no-options": "import jwt\njwt.decode(token, key, algorithms=['HS256'], audience='a')\n",
    "options-none": "import jwt\njwt.decode(token, key, options=None)\n",
    "no-require": "import jwt\njwt.decode(token, key, options={'verify_exp': True})\n",
    "require-without-exp": "import jwt\njwt.decode(token, key, options={'require': ['iat']})\n",
    "dict-without-exp": "import jwt\njwt.decode(token, key, options=dict(require=['iat']))\n",
    "positional-options-no-exp": "import jwt\njwt.decode(token, key, ['HS256'], {'require': ['iat']})\n",
    "alias-complete": "import jwt as pyjwt\npyjwt.decode_complete(token, key)\n",
    "from-import": "from jwt import decode\ndecode(token, key)\n",
    "api-module": "from jwt.api_jwt import decode\ndecode(token, key)\n",
    "direct-pyjwt": "import jwt\njwt.PyJWT().decode(token, key, algorithms=['HS256'])\n",
    "from-pyjwt-complete": "from jwt import PyJWT\nPyJWT().decode_complete(token, key, algorithms=['HS256'])\n",
    "aliased-api-pyjwt": "from jwt.api_jwt import PyJWT as Decoder\nDecoder().decode(token, key, algorithms=['HS256'])\n",
    "call-overrides-instance-require": (
        "from jwt import PyJWT\nPyJWT(options={'require': ['exp']}).decode(token, key, options={'require': []})\n"
    ),
}

_DISABLED_EXP_CASES: dict[str, str] = {
    "require-exp-with-verify-exp-false": (
        "import jwt\njwt.decode(token, key, algorithms=['HS256'], options={'require': ['exp'], 'verify_exp': False})\n"
    ),
    "require-exp-with-verify-exp-zero": (
        "import jwt\njwt.decode(token, key, algorithms=['HS256'], options={'require': ['exp'], 'verify_exp': 0})\n"
    ),
    "require-exp-with-verify-exp-none": (
        "import jwt\njwt.decode(token, key, algorithms=['HS256'], options={'require': ['exp'], 'verify_exp': None})\n"
    ),
    "verify-exp-false-alone": (
        "import jwt\njwt.decode(token, key, algorithms=['HS256'], options={'verify_exp': False})\n"
    ),
    "positional-options-verify-exp-false": (
        "import jwt\njwt.decode(token, key, ['HS256'], {'require': ['exp'], 'verify_exp': False})\n"
    ),
    "dict-call-verify-exp-false": (
        "import jwt\njwt.decode(token, key, options=dict(require=['exp'], verify_exp=False))\n"
    ),
    "trailing-verify-exp-false-after-spread": (
        "import jwt\njwt.decode(token, key, options={**BASE, 'verify_exp': False})\n"
    ),
    "instance-verify-exp-false": (
        "from jwt import PyJWT\nPyJWT(options={'verify_exp': False}).decode(token, key, options={'require': ['exp']})\n"
    ),
    "call-verify-exp-false-on-instance": (
        "from jwt import PyJWT\nPyJWT(options={'require': ['exp']}).decode(token, key, options={'verify_exp': False})\n"
    ),
    "instance-verify-signature-false-disables-exp": (
        "from jwt import PyJWT\nPyJWT(options={'verify_signature': False}).decode(token, key, options={'require': ['exp']})\n"
    ),
}

_ALLOWED_CASES: dict[str, str] = {
    "required": "import jwt\njwt.decode(token, key, options={'require': ['exp', 'iat']})\n",
    "tuple-required": "import jwt\njwt.decode(token, key, options={'require': ('exp',)})\n",
    "positional-required": "import jwt\njwt.decode(token, key, ['HS256'], {'require': ['exp']})\n",
    "dict-required": "import jwt\njwt.decode(token, key, options=dict(require=['exp']))\n",
    "verify-exp-true": "import jwt\njwt.decode(token, key, options={'require': ['exp'], 'verify_exp': True})\n",
    "named-options": "import jwt\njwt.decode(token, key, options=OPTIONS)\n",
    "named-require": "import jwt\njwt.decode(token, key, options={'require': REQUIRED})\n",
    "starred-require": "import jwt\njwt.decode(token, key, options={'require': [*BASE_CLAIMS]})\n",
    "dynamic-require-item": "import jwt\njwt.decode(token, key, options={'require': [CLAIM]})\n",
    "spread-options": "import jwt\njwt.decode(token, key, options={**BASE})\n",
    "spread-after-verify-exp-false": "import jwt\njwt.decode(token, key, options={'verify_exp': False, **BASE})\n",
    "keyword-unpack": "import jwt\njwt.decode(token, key, **settings)\n",
    "starred-args": "import jwt\njwt.decode(token, *args)\n",
    "unverified-claims-read": "import jwt\njwt.decode(token, options={'verify_signature': False})\n",
    "unverified-claims-read-explicit-exp-false": (
        "import jwt\njwt.decode(token, options={'verify_signature': False, 'verify_exp': False})\n"
    ),
    "dynamic-verify-signature": "import jwt\njwt.decode(token, key, options={'verify_signature': check_sig})\n",
    "pyjwt-instance-options-require-exp": (
        "from jwt import PyJWT\nPyJWT(options={'require': ['exp']}).decode(token, key, algorithms=['HS256'])\n"
    ),
    "pyjwt-positional-options-require-exp": (
        "from jwt import PyJWT\nPyJWT({'require': ['exp']}).decode(token, key, algorithms=['HS256'])\n"
    ),
    "call-reenables-verify-exp": (
        "from jwt import PyJWT\nPyJWT(options={'verify_exp': False}).decode(token, key, options={'require': ['exp'], 'verify_exp': True})\n"
    ),
    "pyjwt-opaque-options": "from jwt import PyJWT\nPyJWT(options=OPTS).decode(token, key)\n",
    "mutated-instance-options": (
        "from jwt import PyJWT\ndecoder = PyJWT()\ndecoder.options['require'] = ['exp']\ndecoder.decode(token, key)\n"
    ),
    "mutated-options-dict": (
        "import jwt\nopts = {'require': ['iat']}\nopts['require'] = ['exp']\njwt.decode(token, key, options=opts)\n"
    ),
    "shadowed-param": (
        "from jwt import PyJWT\ndecoder = PyJWT()\ndef f(decoder):\n    return decoder.decode(token, key)\n"
    ),
    "python-jose": "from jose import jwt\njwt.decode(token, key)\n",
    "other-decode": "import base64\nbase64.decode(token, key)\n",
    "unresolved": "decode(token, key)\n",
}


def test_reports_decode_without_required_exp(subtests: pytest.Subtests) -> None:
    for case_id, source in _MISSING_EXP_CASES.items():
        with subtests.test(case_id):
            assert _lines(source) == [2]


def test_reports_decode_with_verify_exp_disabled(subtests: pytest.Subtests) -> None:
    for case_id, source in _DISABLED_EXP_CASES.items():
        with subtests.test(case_id):
            findings = RequireExpOnJwtDecode().check(Path("auth.py"), source)
            assert [finding.line for finding in findings] == [2]
            assert "verify_exp" in findings[0].message


def test_tracks_single_assigned_pyjwt_and_constant_options() -> None:
    source = (
        "from jwt import PyJWT\n"
        "import jwt\n"
        "_BAD_OPTS = {'require': ['iat']}\n"
        "_DISABLED_EXP = {'require': ['exp'], 'verify_exp': False}\n"
        "_GOOD_OPTS = {'require': ['exp']}\n"
        "_DEC = PyJWT()\n"
        "_SAFE_DEC = PyJWT(options=_GOOD_OPTS)\n"
        "def verify(token: str, key: str) -> None:\n"
        "    jwt.decode(token, key, options=_BAD_OPTS)\n"
        "    jwt.decode(token, key, options=_DISABLED_EXP)\n"
        "    jwt.decode(token, key, options=_GOOD_OPTS)\n"
        "    _DEC.decode(token, key)\n"
        "    _SAFE_DEC.decode(token, key)\n"
        "    _SAFE_DEC.decode(token, key, options={'verify_exp': False})\n"
    )
    assert _lines(source) == [9, 10, 12, 14]
    messages = _messages(source)
    assert "without an exp claim" in messages[0]
    assert "verify_exp" in messages[1]
    assert "without an exp claim" in messages[2]
    assert "verify_exp" in messages[3]


def test_tracks_constant_verify_exp_and_require_list() -> None:
    source = (
        "import jwt\n"
        "VERIFY_EXP = False\n"
        "REQUIRED = ('iat', 'sub')\n"
        "jwt.decode(token, key, options={'require': ['exp'], 'verify_exp': VERIFY_EXP})\n"
        "jwt.decode(token, key, options={'require': REQUIRED})\n"
    )
    assert _lines(source) == [4, 5]


def test_allows_required_exp_or_unresolved_calls(subtests: pytest.Subtests) -> None:
    for case_id, source in _ALLOWED_CASES.items():
        with subtests.test(case_id):
            assert _lines(source) == []


def test_skips_test_modules() -> None:
    assert _lines("import jwt\njwt.decode(token, key)\n", path="tests/test_auth.py") == []
