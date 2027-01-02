from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_rule_contracts import RuleId

from sarj_python_lint.rules._rule_prefilter import filter_applicable_rule_ids
from sarj_python_lint.rules.no_cors_wildcard_with_credentials import (
    NoCorsWildcardWithCredentials,
)


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


def _check(source: str) -> list[Diagnostic]:
    if "middleware.cors import CORSMiddleware" not in source:
        source = f"from fastapi.middleware.cors import CORSMiddleware\n{source}"
    return NoCorsWildcardWithCredentials().check(Path("app.py"), source)


def _count(source: str) -> int:
    return len(_check(source))


_PUBLIC_EXAMPLES = NoCorsWildcardWithCredentials.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(NoCorsWildcardWithCredentials().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


# Positive: `"*"` in allow_origins + allow_credentials=True.


def test_flags_bare_wildcard_list():
    src = 'app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
    diags = _check(src)
    assert len(diags) == 1
    assert diags[0].code == "SARJ028"


def test_flags_ifexp_else_wildcard_branch():
    src = (
        "app.add_middleware(\n"
        "    CORSMiddleware,\n"
        '    allow_origins=allowed if cors_enforce else ["*"],\n'
        "    allow_credentials=True,\n"
        ")\n"
    )
    assert _count(src) == 1


def test_flags_ifexp_wildcard_in_then_branch():
    src = 'app.add_middleware(CORSMiddleware, allow_origins=["*"] if debug else allowed, allow_credentials=True)\n'
    assert _count(src) == 1


def test_flags_wildcard_bound_variable_free_list():
    src = 'app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
    assert _count(src) == 1


def test_flags_wildcard_tuple():
    src = 'app.add_middleware(CORSMiddleware, allow_origins=("*",), allow_credentials=True)\n'
    assert _count(src) == 1


def test_flags_wildcard_alongside_explicit_origins():
    src = 'app.add_middleware(CORSMiddleware, allow_origins=["https://x", "*"], allow_credentials=True)\n'
    assert _count(src) == 1


def test_flags_when_credentials_before_origins():
    src = 'app.add_middleware(CORSMiddleware, allow_credentials=True, allow_origins=["*"])\n'
    assert _count(src) == 1


def test_allows_nested_non_string_origin_element():
    src = 'app.add_middleware(CORSMiddleware, allow_origins=[extra, ["*"]], allow_credentials=True)\n'
    assert _check(src) == []


@pytest.mark.parametrize(
    "arguments",
    [
        '**{"allow_origins": ["*"], "allow_credentials": True}',
        '**{**{"allow_credentials": False}, "allow_credentials": True, "allow_origins": ["*"]}',
        '**{"allow_origin_regex": ".*", "allow_credentials": True}',
        'allow_origins=[*["*"]], allow_credentials=True',
        'allow_origins=trusted or ["*"], allow_credentials=True',
    ],
)
def test_reports_literal_unpacking_and_origin_value_branches(arguments: str) -> None:
    assert _count(f"app.add_middleware(CORSMiddleware, {arguments})\n") == 1


@pytest.mark.parametrize(
    "arguments",
    [
        'allow_origins=[origin for origin in trusted if origin != "*"], allow_credentials=True',
        'allow_origins=normalize("*"), allow_credentials=True',
        'allow_origins={"ignored": "*"}, allow_credentials=True',
        '**{"allow_origins": ["*"], "allow_credentials": True, "allow_credentials": False}',
        '**{"allow_origins": ["*"], "allow_credentials": True, **unknown}',
    ],
)
def test_preserves_effective_keyword_values_and_origin_membership(arguments: str) -> None:
    assert _check(f"app.add_middleware(CORSMiddleware, {arguments})\n") == []


def test_message_mentions_credentials():
    diags = _check('app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n')
    assert len(diags) == 1
    assert "allow_credentials" in diags[0].message


def test_flags_explicit_cors_middleware_callee():
    src = 'CORSMiddleware(app, allow_origins=["*"], allow_credentials=True)\n'
    assert _count(src) == 1


@pytest.mark.parametrize("pattern", [".*", "^.*$", "(?:.*)", "(?s:.*)", r"\A.*\Z"])
def test_flags_universal_origin_regex_with_credentials(pattern: str):
    src = f'CORSMiddleware(app, allow_origin_regex=r"{pattern}", allow_credentials=True)\n'
    assert _count(src) == 1


# Negative: must NOT fire.


def test_allows_explicit_origins_with_credentials():
    src = 'add_middleware(allow_origins=["https://x"], allow_credentials=True)\n'
    assert _check(src) == []


def test_allows_wildcard_with_credentials_false():
    src = 'add_middleware(allow_origins=["*"], allow_credentials=False)\n'
    assert _check(src) == []


def test_allows_wildcard_without_credentials_kwarg():
    src = 'add_middleware(allow_origins=["*"])\n'
    assert _check(src) == []


def test_allows_dynamic_origins_variable():
    src = "add_middleware(allow_origins=origins_var, allow_credentials=True)\n"
    assert _check(src) == []


def test_allows_restricted_origin_regex_with_credentials():
    src = 'CORSMiddleware(app, allow_origin_regex=r"https://.*[.]example[.]com", allow_credentials=True)\n'
    assert _check(src) == []


def test_allows_dynamic_origin_regex_with_credentials():
    src = "CORSMiddleware(app, allow_origin_regex=origin_pattern, allow_credentials=True)\n"
    assert _check(src) == []


def test_unrelated_constructor_with_cors_shaped_keywords_is_not_flagged():
    src = 'Policy(allow_origin_regex=".*", allow_credentials=True)\n'
    assert _check(src) == []


def test_locally_rebound_cors_middleware_is_not_flagged():
    src = """\
from fastapi.middleware.cors import CORSMiddleware
CORSMiddleware = Policy
CORSMiddleware(app, allow_origin_regex=".*", allow_credentials=True)
"""
    assert _check(src) == []


def test_allows_dynamic_origins_comprehension_no_star():
    src = "add_middleware(allow_origins=[str(o) for o in allowed_origins], allow_credentials=True)\n"
    assert _check(src) == []


def test_allows_credentials_true_but_no_origins_kwarg():
    src = "add_middleware(allow_credentials=True)\n"
    assert _check(src) == []


def test_allows_star_in_unrelated_call():
    src = 'print("*")\n'
    assert _check(src) == []


def test_allows_star_in_unrelated_kwarg():
    src = 'add_middleware(allow_methods=["*"], allow_origins=["https://x"], allow_credentials=True)\n'
    assert _check(src) == []


def test_allows_credentials_truthy_int_not_literal_true():
    src = 'add_middleware(allow_origins=["*"], allow_credentials=1)\n'
    assert _check(src) == []


def test_allows_credentials_dynamic_expression():
    src = 'add_middleware(allow_origins=["*"], allow_credentials=flag)\n'
    assert _check(src) == []


def test_allows_bytes_star_not_string_star():
    src = 'add_middleware(allow_origins=[b"*"], allow_credentials=True)\n'
    assert _check(src) == []


# Edge cases.


def test_empty_source():
    assert _check("") == []


def test_whitespace_only_source():
    assert _check("\n\n   \n") == []


def test_syntax_error_returns_empty():
    assert _check("add_middleware(allow_origins=[\n") == []


def test_multiple_calls_each_flagged():
    src = (
        'app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
        'app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
    )
    diags = _check(src)
    assert len(diags) == 2
    assert [d.line for d in diags] == [2, 3]


def test_mixed_flagged_and_clean_calls():
    src = (
        'app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False)\n'
        'app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
    )
    diags = _check(src)
    assert [d.line for d in diags] == [3]


# Line / column precision (reported at the Call).


def test_line_and_col_module_level():
    [diag] = _check('app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n')
    assert diag.line == 2
    assert diag.col == 1


def test_line_and_col_indented_call():
    src = 'def build():\n    return app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
    [diag] = _check(src)
    assert diag.line == 3
    assert diag.col == 12


def test_flags_middleware_wrapper_and_positional_cors_calls(subtests: pytest.Subtests) -> None:
    cases = (
        (
            "starlette-app-middleware",
            (
                "from starlette.applications import Starlette\n"
                "from starlette.middleware import Middleware\n"
                "from starlette.middleware.cors import CORSMiddleware\n"
                'app = Starlette(middleware=[Middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)])\n'
            ),
        ),
        (
            "starlette-middleware",
            (
                "from starlette.middleware import Middleware\n"
                "from starlette.middleware.cors import CORSMiddleware\n"
                'mw = Middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
            ),
        ),
        (
            "fastapi-middleware-cls-kwarg",
            (
                "from fastapi.middleware import Middleware\n"
                "from fastapi.middleware.cors import CORSMiddleware\n"
                'mw = Middleware(cls=CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
            ),
        ),
        (
            "aliased-middleware-regex",
            (
                "from fastapi.middleware import Middleware as Mw\n"
                "from fastapi.middleware.cors import CORSMiddleware as Cors\n"
                'mw = Mw(Cors, allow_origin_regex=r"https?://.*", allow_credentials=True)\n'
            ),
        ),
        (
            "add-middleware-kwarg",
            (
                "from fastapi.middleware.cors import CORSMiddleware\n"
                'app.add_middleware(middleware_class=CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
            ),
        ),
        (
            "positional-cors-direct",
            'from fastapi.middleware.cors import CORSMiddleware\nCORSMiddleware(app, ["*"], ["GET"], ["*"], True)\n',
        ),
        (
            "positional-middleware-wrapper",
            (
                "from starlette.middleware import Middleware\n"
                "from starlette.middleware.cors import CORSMiddleware\n"
                'Middleware(CORSMiddleware, ["*"], ["GET"], ["*"], True)\n'
            ),
        ),
        (
            "positional-add-middleware-regex",
            (
                "from fastapi.middleware.cors import CORSMiddleware\n"
                'app.add_middleware(CORSMiddleware, (), ("GET",), (), True, r"https?://.+")\n'
            ),
        ),
    )
    for case_name, source in cases:
        with subtests.test(case=case_name):
            diags = NoCorsWildcardWithCredentials().check(Path("app.py"), source)
            assert len(diags) == 1
            assert diags[0].code == "SARJ028"


def test_allows_middleware_wrapper_without_credentials() -> None:
    source = (
        "from starlette.middleware import Middleware\n"
        "from starlette.middleware.cors import CORSMiddleware\n"
        'mw = Middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"])\n'
    )
    assert NoCorsWildcardWithCredentials().check(Path("app.py"), source) == []


def test_allows_unimported_middleware_wrapper() -> None:
    source = (
        "from starlette.middleware.cors import CORSMiddleware\n"
        'mw = Middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
    )
    assert NoCorsWildcardWithCredentials().check(Path("app.py"), source) == []


def test_allows_locally_shadowed_cors_or_middleware() -> None:
    source = (
        "from starlette.middleware import Middleware\n"
        "from starlette.middleware.cors import CORSMiddleware\n"
        "def build(CORSMiddleware):\n"
        '    return Middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
        "def build_mw():\n"
        "    Middleware = CustomMiddleware\n"
        '    return Middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True)\n'
    )
    assert NoCorsWildcardWithCredentials().check(Path("app.py"), source) == []


def test_allows_starred_positional_args_before_credentials() -> None:
    src = 'CORSMiddleware(app, *extra, ["*"], ["GET"], ["*"], True)\n'
    assert _check(src) == []


def test_flags_constant_bindings_and_dict_unpacks(subtests: pytest.Subtests) -> None:
    cases = (
        (
            "module-constants",
            (
                'ORIGINS = ["*"]\n'
                "CREDS = True\n"
                "app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=CREDS)\n"
            ),
        ),
        (
            "star-element-constant",
            (
                'STAR = "*"\n'
                'ORIGINS = ["https://app.example.com", STAR]\n'
                "app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True)\n"
            ),
        ),
        (
            "starred-origin-tuple",
            (
                'EXTRA = ("*",)\n'
                'app.add_middleware(CORSMiddleware, allow_origins=["https://app.example.com", *EXTRA], allow_credentials=True)\n'
            ),
        ),
        (
            "list-concat",
            (
                'BASE = ["https://app.example.com"]\n'
                'WILDCARD = ["*"]\n'
                "app.add_middleware(CORSMiddleware, allow_origins=BASE + WILDCARD, allow_credentials=True)\n"
            ),
        ),
        (
            "frozenset-origin",
            'app.add_middleware(CORSMiddleware, allow_origins=frozenset({"*"}), allow_credentials=True)\n',
        ),
        (
            "list-concat-builtin",
            'app.add_middleware(CORSMiddleware, allow_origins=["https://app.example.com"] + list("*"), allow_credentials=True)\n',
        ),
        (
            "const-dict-literal",
            (
                'CORS_OPTS = {"allow_origins": ["*"], "allow_credentials": True}\n'
                "app.add_middleware(CORSMiddleware, **CORS_OPTS)\n"
            ),
        ),
        (
            "const-dict-call",
            (
                'CORS_OPTS = dict(allow_origins=["*"], allow_credentials=True)\n'
                "app.add_middleware(CORSMiddleware, **CORS_OPTS)\n"
            ),
        ),
        (
            "dict-call-base-merge",
            (
                'BASE_OPTS = {"allow_origins": ["*"]}\n'
                "app.add_middleware(CORSMiddleware, **dict(BASE_OPTS, allow_credentials=True))\n"
            ),
        ),
        (
            "local-function-constants",
            (
                "def configure(app):\n"
                '    origins = ["*"]\n'
                "    creds = True\n"
                "    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=creds)\n"
            ),
        ),
        (
            "aliased-cors-class",
            'cors_cls = CORSMiddleware\napp.add_middleware(cors_cls, allow_origins=["*"], allow_credentials=True)\n',
        ),
    )
    for case_name, source in cases:
        with subtests.test(case=case_name):
            assert _count(source) == 1


def test_allows_reassigned_mutated_shadowed_or_non_wildcard_bindings(subtests: pytest.Subtests) -> None:
    cases = (
        (
            "reassigned-origins",
            (
                'ORIGINS = ["*"]\n'
                'ORIGINS = ["https://app.example.com"]\n'
                "app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True)\n"
            ),
        ),
        (
            "mutated-origins-direct",
            (
                'ORIGINS = ["*"]\n'
                "ORIGINS.clear()\n"
                "app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True)\n"
            ),
        ),
        (
            "mutated-origins-nested",
            (
                'ORIGINS = ["*"]\n'
                "def reset():\n"
                "    ORIGINS.clear()\n"
                "app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True)\n"
            ),
        ),
        (
            "mutated-dict-subscript",
            (
                'CORS_OPTS = {"allow_origins": ["*"], "allow_credentials": True}\n'
                'CORS_OPTS["allow_credentials"] = False\n'
                "app.add_middleware(CORSMiddleware, **CORS_OPTS)\n"
            ),
        ),
        (
            "shadowed-in-function",
            (
                'ORIGINS = ["*"]\n'
                "def configure(app):\n"
                '    ORIGINS = ["https://app.example.com"]\n'
                "    app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True)\n"
            ),
        ),
        (
            "string-concat-not-wildcard",
            'app.add_middleware(CORSMiddleware, allow_origins="https://" + "*", allow_credentials=True)\n',
        ),
        (
            "shadowed-dict-builtin",
            (
                "dict = custom_dict\n"
                'app.add_middleware(CORSMiddleware, **dict(allow_origins=["*"], allow_credentials=True))\n'
            ),
        ),
        (
            "class-scope-does-not-enclose-method",
            (
                'ORIGINS = ["https://app.example.com"]\n'
                "class Config:\n"
                '    ORIGINS = ["*"]\n'
                "    def configure(self, app):\n"
                "        app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True)\n"
            ),
        ),
        (
            "lexical-scope-outer-constant-not-dynamically-shadowed",
            (
                'DEFAULT_ORIGIN = "https://app.example.com"\n'
                "ORIGINS = [DEFAULT_ORIGIN]\n"
                "def configure(app):\n"
                '    DEFAULT_ORIGIN = "*"\n'
                "    app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True)\n"
            ),
        ),
        (
            "comprehension-target-shadows-outer-constant",
            (
                "from starlette.middleware import Middleware\n"
                'ORIGINS = ["*"]\n'
                "middlewares = [\n"
                "    Middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True)\n"
                '    for ORIGINS in [["https://app.example.com"]]\n'
                "]\n"
            ),
        ),
        (
            "match-capture-rebinds-constant",
            (
                'ORIGINS = ["*"]\n'
                "match get_config():\n"
                '    case {"origins": ORIGINS}:\n'
                "        app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True)\n"
            ),
        ),
        (
            "nested-container-mutating-method",
            (
                'CORS_OPTS = {"allow_origins": ["*"], "allow_credentials": True}\n'
                'CORS_OPTS["allow_origins"].clear()\n'
                "app.add_middleware(CORSMiddleware, **CORS_OPTS)\n"
            ),
        ),
        (
            "nested-container-subscript-write",
            (
                'CORS_OPTS = {"allow_origins": ["*"], "allow_credentials": True}\n'
                'CORS_OPTS["allow_origins"][0] = "https://app.example.com"\n'
                "app.add_middleware(CORSMiddleware, **CORS_OPTS)\n"
            ),
        ),
    )
    for case_name, source in cases:
        with subtests.test(case=case_name):
            assert _check(source) == []


def test_flags_broader_universal_origin_regexes(subtests: pytest.Subtests) -> None:
    patterns = (
        ".+",
        "^.+$",
        "(?:.+)",
        "(?s:.+)",
        r"\A.+\Z",
        "(.*)",
        "^(.*)$",
        "^(?:.*)$",
        "https?://.*",
        "^https?://.*$",
        "https?://.+",
        "^https?://.+$",
        "https://.*",
        "^https://.*$",
        "https://.+",
        r"\Ahttps?://.+\Z",
        "(?i)^https?://.*$",
        "^(?i)https?://.*$",
        "(?i:^https?://.*$)",
        "https?://(?:.*)",
        "https?://[^/]+",
        "^https://[^/]+$",
        "(http|https)://.*",
        "(?:http|https)://.+",
    )
    for pattern in patterns:
        with subtests.test(pattern=pattern):
            src = f'CORSMiddleware(app, allow_origin_regex=r"{pattern}", allow_credentials=True)\n'
            assert _count(src) == 1


def test_flags_constant_compiled_and_branched_universal_origin_regex(subtests: pytest.Subtests) -> None:
    cases = (
        (
            "constant-regex",
            (
                'ANY_ORIGIN = r"^https?://.+$"\n'
                "app.add_middleware(CORSMiddleware, allow_origin_regex=ANY_ORIGIN, allow_credentials=True)\n"
            ),
        ),
        (
            "re-compile",
            (
                "import re\n"
                'app.add_middleware(CORSMiddleware, allow_origin_regex=re.compile(r"https?://.*"), allow_credentials=True)\n'
            ),
        ),
        (
            "ifexp-branch",
            'app.add_middleware(CORSMiddleware, allow_origin_regex=trusted_re if enforce else r".+", allow_credentials=True)\n',
        ),
        (
            "boolop-fallback",
            'app.add_middleware(CORSMiddleware, allow_origin_regex=trusted_re or r"https://.*", allow_credentials=True)\n',
        ),
    )
    for case_name, source in cases:
        with subtests.test(case=case_name):
            assert _count(source) == 1


def test_allows_restricted_or_non_universal_origin_regexes(subtests: pytest.Subtests) -> None:
    patterns = (
        r"[^/]+",
        r"https://.*[.]example[.]com",
        r"https://.*\.example\.com",
        r"https://[^/]+\.example\.com",
        r"http://localhost(:\d+)?",
        r"(?!https://evil\.example).*",
        r"(?:https://a\.example\.com)|(?:https://b\.example\.com)",
        r"^\$",
    )
    for pattern in patterns:
        with subtests.test(pattern=pattern):
            src = f'CORSMiddleware(app, allow_origin_regex=r"{pattern}", allow_credentials=True)\n'
            assert _check(src) == []


def test_prefilter_retains_positional_cors_file() -> None:
    source = 'from fastapi.middleware.cors import CORSMiddleware\nCORSMiddleware(app, ["*"], ["GET"], ["*"], True)\n'
    kept = filter_applicable_rule_ids([RuleId("no-cors-wildcard-with-credentials")], {Path("app.py"): source})
    assert kept == [RuleId("no-cors-wildcard-with-credentials")]
