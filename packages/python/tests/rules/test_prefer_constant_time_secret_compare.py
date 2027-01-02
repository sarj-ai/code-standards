import ast
from pathlib import Path
import textwrap
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import main
from sarj_python_lint.rule_base import RuleExample, Severity
import sarj_python_lint.rules.prefer_constant_time_secret_compare as secret_compare
from sarj_python_lint.rules.prefer_constant_time_secret_compare import PreferConstantTimeSecretCompare


if TYPE_CHECKING:
    from _pytest.capture import CaptureFixture

    from sarj_python_lint.rule_base import Diagnostic
    from sarj_python_lint.rules.prefer_constant_time_secret_compare import _Roles  # pyright: ignore[reportPrivateUsage]  # sarj-noqa: SARJ048 -- Counter preserves the intercepted _roles_for_scope result type.


_PATH = Path("app/auth.py")


def _check(source: str, path: Path = _PATH) -> list[Diagnostic]:
    return PreferConstantTimeSecretCompare().check(path, textwrap.dedent(source))


_PUBLIC_EXAMPLES = PreferConstantTimeSecretCompare.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(PreferConstantTimeSecretCompare().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


@pytest.mark.parametrize("operator", ["==", "!="])
def test_request_header_compared_to_settings_secret_fires(operator: str) -> None:
    source = f'def auth(request, settings):\n    return request.headers["X-API-Key"] {operator} settings.api_key\n'
    [diagnostic] = _check(source)
    assert diagnostic.code == "SARJ011"
    assert diagnostic.severity is Severity.ERROR
    assert "compare_digest" in diagnostic.message


@pytest.mark.parametrize(
    "lookup",
    [
        'request.headers.get("Authorization")',
        'request.cookies.get("access_token")',
        'request.query_params.get("api_key")',
        'request.path_params.get("token")',
        'headers["X-Secret-Key"]',
    ],
)
def test_external_authentication_lookups_fire(lookup: str) -> None:
    source = f"def auth(request, headers, expected_token):\n    return {lookup} == expected_token\n"
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "def auth(provided_token, expected_token):\n    return provided_token == expected_token\n",
        "def auth(presented_api_key, stored_api_key):\n    return presented_api_key == stored_api_key\n",
        "def auth(submitted_password, self):\n    return submitted_password == self.password\n",
        'def auth(auth_header, configured_token):\n    return auth_header == f"Bearer {configured_token}"\n',
    ],
)
def test_role_shaped_names_fire(source: str) -> None:
    assert len(_check(source)) == 1


def test_header_and_settings_aliases_fire() -> None:
    source = """
        def auth(request, settings):
            provided = request.headers.get("X-API-Key")
            expected = settings.api_key
            return provided == expected
    """
    assert len(_check(source)) == 1


def test_scope_roles_are_reused_across_comparisons(monkeypatch: pytest.MonkeyPatch) -> None:
    # Count internal scope fact construction without replacing its behavior.
    original = secret_compare._roles_for_scope  # pyright: ignore[reportPrivateUsage]  # ruff: ignore[private-member-access] -- exercise the internal _roles_for_scope contract directly with controlled fixture data.
    built: list[ast.Module | ast.FunctionDef | ast.AsyncFunctionDef] = []

    def counted(scope: ast.Module | ast.FunctionDef | ast.AsyncFunctionDef, names: frozenset[str]) -> _Roles:
        built.append(scope)
        return original(scope, names)

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- Interception counts cache builds; injection would bypass the cache under test.
        secret_compare, "_roles_for_scope", counted
    )
    source = """
        def first(request, settings):
            accepted = request.headers["X-API-Key"] == settings.api_key
            return request.cookies["token"] == settings.token

        def second(request, settings):
            return request.headers["X-API-Key"] != settings.api_key
    """

    diagnostics = _check(source)

    assert len(diagnostics) == 2
    assert all(finding.code == "SARJ011" for finding in diagnostics)
    assert len(built) == 2
    assert {scope.name for scope in built if isinstance(scope, ast.FunctionDef)} == {"first", "second"}


def test_settings_call_assignment_keeps_expected_name_role() -> None:
    source = """
        def auth(auth_header):
            expected_token = InstrumentationSettings().metrics.bearer_token
            return auth_header == f"Bearer {expected_token}"
    """
    assert len(_check(source)) == 1


def test_external_path_token_compared_to_uppercase_token_fires() -> None:
    source = """
        import os

        TOKEN = os.environ.get("SARJ_WEBHOOK_TOKEN", "").strip()

        def auth(request):
            return request.path_params.get("token") != TOKEN
    """
    assert len(_check(source)) == 1


def test_dominating_walrus_alias_fires() -> None:
    source = """
        def auth(request, self):
            if secret_key := request.headers.get("X-Secret-Key"):
                if secret_key == self.secret_key:
                    return True
            return False
    """
    assert len(_check(source)) == 1


def test_camel_case_roles_fire() -> None:
    assert len(_check("def auth(providedToken, expectedToken):\n    return providedToken == expectedToken\n")) == 1


@pytest.mark.parametrize(
    "source",
    [
        "def auth(x):\n    return REQUEST_TOKEN == x\n",
        'def auth(combined, provided_token, expected_token):\n    return f"{provided_token}:{expected_token}" == combined\n',
    ],
)
def test_roles_must_be_on_opposite_operands(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        'def auth(request, settings, public_value):\n    provided = request.headers["X-API-Key"]\n    provided = public_value\n    return provided == settings.api_key\n',
        'def auth(request, settings, public_value):\n    expected = settings.api_key\n    expected = public_value\n    return request.headers["X-API-Key"] == expected\n',
        'def auth(request, settings):\n    if False:\n        provided = request.headers["X-API-Key"]\n    return provided == settings.api_key\n',
    ],
)
def test_non_dominating_or_rebound_aliases_are_clean(source: str) -> None:
    assert _check(source) == []


def test_same_line_later_assignment_does_not_flow_backward() -> None:
    source = 'def auth(request, settings):\n    result = provided == settings.api_key; provided = request.headers["X-API-Key"]\n    return result\n'
    assert _check(source) == []


@pytest.mark.parametrize(
    "assignment",
    [
        'EXPECTED_TOKEN = os.environ["TOKEN"]',
        'EXPECTED_TOKEN = os.getenv("TOKEN")',
        'EXPECTED_TOKEN = os.environ.get("TOKEN")',
    ],
)
def test_environment_backed_uppercase_secret_fires(assignment: str) -> None:
    source = f"import os\n{assignment}\n\ndef auth(provided_token):\n    return provided_token == EXPECTED_TOKEN\n"
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        'def auth(provided_token, os):\n    return provided_token == os.getenv("TOKEN")\n',
        'def auth(provided_token, request):\n    return provided_token == request.environ.get("TOKEN")\n',
    ],
)
def test_unproven_environment_sources_are_clean(source: str) -> None:
    assert _check(source) == []


def test_response_headers_are_not_request_input() -> None:
    source = 'def inspect(response, settings):\n    return response.headers["X-API-Key"] == settings.api_key\n'
    assert _check(source) == []


def test_hardcoded_non_sentinel_secret_fires() -> None:
    source = 'def auth(provided_token):\n    return provided_token == "production-secret-value"\n'
    assert len(_check(source)) == 1


@pytest.mark.parametrize("sentinel", ['""', '"PLACEHOLDER"', '"UNSET"', '"MISSING"'])
def test_public_sentinel_literals_are_clean(sentinel: str) -> None:
    source = f"def auth(provided_token):\n    return provided_token == {sentinel}\n"
    assert _check(source) == []


def test_password_comparison_recommends_password_verifier() -> None:
    [diagnostic] = _check("def auth(provided_password, self):\n    return provided_password == self.password\n")
    assert "password-hashing library's verification API" in diagnostic.message
    assert "compare_digest" not in diagnostic.message


def test_aliased_password_recommends_password_verifier() -> None:
    source = """
        def auth(request, settings):
            provided = request.headers["X-Password"]
            expected = settings.password
            return provided == expected
    """
    [diagnostic] = _check(source)
    assert "password-hashing library's verification API" in diagnostic.message


def test_sentinel_word_inside_real_secret_is_not_exempt() -> None:
    assert len(_check('def auth(provided_token):\n    return provided_token == "real-not-secret-value"\n')) == 1


@pytest.mark.parametrize("scheme", ['"Bearer"', '"Basic"', '"Digest"'])
def test_authorization_scheme_literals_are_clean(scheme: str) -> None:
    source = f'def auth(request):\n    return request.headers.get("Authorization") == {scheme}\n'
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "def lex(token, kind):\n    return token == kind\n",
        "def stale(cached_hash, token_hash):\n    return cached_hash != token_hash\n",
        "def group(secret, expected):\n    return secret == expected\n",
        "def query(User, password):\n    return User.password == password\n",
        "def compare(secret_wrapper, expected_wrapper):\n    return secret_wrapper == expected_wrapper\n",
        "def payload(token_payload, expected_payload):\n    return token_payload == expected_payload\n",
    ],
)
def test_unproven_authentication_roles_are_clean(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "def parse(token):\n    return token == Punctuation\n",
        "def parse(token):\n    return token == Literal\n",
        "def parse(token):\n    return token == Keyword\n",
    ],
)
def test_lexer_tokens_are_clean(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "comparison",
    [
        "password == password_confirmation",
        "pending_password != confirm_password",
        "self.password == request.password_confirmation",
    ],
)
def test_password_confirmation_is_clean(comparison: str) -> None:
    source = f"def validate(password, password_confirmation, pending_password, confirm_password, self, request):\n    return {comparison}\n"
    assert _check(source) == []


def test_equality_dunder_is_clean() -> None:
    source = """
        class Credential:
            def __eq__(self, other):
                return self.secret == other.secret
    """
    assert _check(source) == []


def test_nested_auth_function_inside_equality_dunder_still_fires() -> None:
    source = """
        class Credential:
            def __eq__(self, other):
                def authenticate(provided_token, expected_token):
                    return provided_token == expected_token
                return authenticate(self.token, other.token)
    """
    assert len(_check(source)) == 1


def test_chained_equality_checks_each_adjacent_pair() -> None:
    assert (
        len(
            _check(
                "def auth(provided_token, expected_token, other):\n    return provided_token == expected_token == other\n"
            )
        )
        == 1
    )


@pytest.mark.parametrize(
    "path",
    [
        Path("test_auth.py"),
        Path("auth_test.py"),
        Path("tests/auth.py"),
        Path("test/auth.py"),
        Path("conftest.py"),
        Path("app/mocks/auth.py"),
        Path("app/fakes/auth.py"),
        Path("app/generated/auth.py"),
        Path("vendor/auth.py"),
    ],
    ids=["prefix-test", "suffix-test", "tests-dir", "test-dir", "conftest", "mocks", "fakes", "generated", "vendor"],
)
def test_excluded_paths_are_clean(path: Path) -> None:
    source = 'def auth(request, settings):\n    return request.headers["X-API-Key"] == settings.api_key\n'
    assert _check(source, path) == []


def test_generated_header_is_clean() -> None:
    source = '# This file is generated. Do not edit.\ndef auth(request, settings):\n    return request.headers["X-API-Key"] == settings.api_key\n'
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        'import hmac\ndef auth(request, settings):\n    return hmac.compare_digest(request.headers["X-API-Key"], settings.api_key)\n',
        'import secrets\ndef auth(request, settings):\n    return secrets.compare_digest(request.headers["X-API-Key"], settings.api_key)\n',
        'import hmac\ndef auth(request, settings):\n    return hmac.compare_digest(request.headers["X-API-Key"].encode("utf-8"), settings.api_key.encode("utf-8"))\n',
    ],
)
def test_constant_time_comparisons_are_clean(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "expression",
    [
        'request.headers["X-API-Key"].encode() == settings.api_key.encode()',
        'request.headers["X-API-Key"].encode("utf-8") != settings.api_key.encode("utf-8")',
        'request.headers["X-API-Key"] == settings.api_key == "allowed"',
        '"allowed" == settings.api_key == request.headers["X-API-Key"]',
    ],
)
def test_reports_encoded_credentials_and_adjacent_chain_pairs(expression: str) -> None:
    assert len(_check(f"def authenticated(request, settings):\n    return {expression}\n")) == 1


@pytest.mark.parametrize(
    "expression",
    [
        'request.headers["X-API-Key"].encode() == "MISSING".encode()',
        'request.headers["X-API-Key"] is settings.api_key is None',
        'request.headers["X-API-Key"] == "" == settings.api_key',
    ],
)
def test_preserves_sentinel_checks_and_nonadjacent_chain_values(expression: str) -> None:
    assert _check(f"def authenticated(request, settings):\n    return {expression}\n") == []


@pytest.mark.parametrize("source", ["", "# comment\n", "def broken(:\n"])
def test_empty_or_invalid_source_is_clean(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize("suppression", ["", "  # sarj-noqa: SARJ011 — synthetic compatibility boundary"])
def test_error_exit_and_exact_suppression(tmp_path: Path, capsys: CaptureFixture[str], suppression: str) -> None:
    path = tmp_path / "auth.py"
    path.write_text(
        f'def auth(request, settings):\n    return request.headers["X-API-Key"] == settings.api_key{suppression}\n'
    )

    for _ in range(2):
        assert main(["check", "--rule", "prefer-constant-time-secret-compare", str(path)]) == (0 if suppression else 1)
        output = capsys.readouterr()
        assert output.out.count("SARJ011 ") == (0 if suppression else 1)
        assert not output.err


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'def auth(request, settings):\n    return request.headers["X-API-Key"] == settings.api_key.get_secret_value()\n',
            id="secret-str-get-secret-value",
        ),
        pytest.param(
            "def auth(request, settings):\n"
            '    provided = (request.headers.get("Authorization") or "").removeprefix("Bearer ").strip()\n'
            '    expected = "" if settings.api_key is None else settings.api_key.get_secret_value().strip()\n'
            "    return provided == expected\n",
            id="removeprefix-strip-ternary-and-or-empty",
        ),
        pytest.param(
            "def auth(request, settings):\n"
            '    return request.headers["X-Signature"].lower() == settings.webhook_signature.get_secret_value().lower()\n',
            id="case-normalized-signature",
        ),
        pytest.param(
            "def auth(request, settings):\n"
            '    return request.headers["X-API-Key"].encode(encoding="utf-8") == settings.api_key.encode(encoding="utf-8")\n',
            id="encode-keyword-arg",
        ),
        pytest.param(
            "def auth(request, settings):\n"
            '    return request.headers.get("Authorization") == "Bearer " + settings.api_key.get_secret_value()\n',
            id="concat-bearer-prefix",
        ),
        pytest.param(
            "def auth(request, settings):\n"
            '    if request.headers.get("X-API-Key"):\n'
            '        provided = request.headers["X-API-Key"]\n'
            "        expected = settings.api_key.get_secret_value()\n"
            "        return provided == expected\n"
            "    return False\n",
            id="nested-if-block-aliases",
        ),
        pytest.param(
            "def auth(request, settings):\n"
            "    try:\n"
            '        provided = request.headers["X-API-Key"]\n'
            "        expected = settings.api_key\n"
            "        return provided == expected\n"
            "    except KeyError:\n"
            "        return False\n",
            id="nested-try-block-aliases",
        ),
        pytest.param(
            "def auth(request, settings, tracer):\n"
            "    with tracer:\n"
            '        provided = request.headers["X-API-Key"]\n'
            "        return provided == settings.api_key\n",
            id="nested-with-block-alias",
        ),
        pytest.param(
            "def auth(request, settings):\n"
            '    if not (provided := request.headers.get("X-API-Key")):\n'
            "        return False\n"
            "    return provided == settings.api_key\n",
            id="early-exit-unconditional-walrus",
        ),
        pytest.param(
            "def auth(request, settings, use_alt):\n"
            "    if use_alt:\n"
            '        provided = request.headers["X-Alt-API-Key"]\n'
            "    else:\n"
            '        provided = request.headers["X-API-Key"]\n'
            "    return provided == settings.api_key\n",
            id="both-if-else-branches-bind-external",
        ),
        pytest.param(
            "def auth(provided_token, expected_token):\n    return provided_token in {expected_token}\n",
            id="set-literal-membership",
        ),
        pytest.param(
            "def auth(provided_token, settings):\n"
            "    return provided_token not in (settings.api_key.get_secret_value(),)\n",
            id="tuple-literal-not-in",
        ),
        pytest.param(
            "def auth(provided_token, expected_token):\n    return provided_token in frozenset([expected_token])\n",
            id="frozenset-literal-membership",
        ),
        pytest.param(
            'from os import getenv\n\ndef auth(provided_token):\n    return provided_token == getenv("API_TOKEN")\n',
            id="from-os-import-getenv",
        ),
        pytest.param(
            "from os import environ as env\n\n"
            "def auth(provided_token):\n"
            '    return provided_token == env["API_TOKEN"]\n',
            id="from-os-import-environ-alias",
        ),
        pytest.param(
            'import os\n\n_webhook_secret = os.environ["WEBHOOK_SECRET"]\n\n'
            "def auth(provided_token):\n"
            "    return provided_token == _webhook_secret\n",
            id="module-level-lowercase-secret",
        ),
        pytest.param(
            "from typing import Annotated\nfrom fastapi import Header\n\n"
            "def auth(x_api_key: Annotated[str, Header()], app_settings):\n"
            "    return x_api_key == app_settings.api_key.get_secret_value()\n",
            id="fastapi-annotated-header-and-app-settings",
        ),
        pytest.param(
            "from fastapi import Header\n\n"
            'def auth(key: str = Header(alias="X-API-Key")):\n'
            "    return key == get_settings().api_key.get_secret_value()\n",
            id="fastapi-header-alias-and-get-settings-call",
        ),
        pytest.param(
            "from fastapi.security import HTTPAuthorizationCredentials\n\n"
            "def auth(creds: HTTPAuthorizationCredentials, settings):\n"
            "    return creds.credentials == settings.api_key.get_secret_value()\n",
            id="http-authorization-credentials",
        ),
        pytest.param(
            'def auth(websocket, auth_config):\n    return websocket.headers["X-API-Key"] == auth_config.api_key\n',
            id="websocket-headers-and-config-suffix",
        ),
    ],
)
def test_hardened_bypasses_fire(source: str) -> None:
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            'def auth(request):\n    return request.headers.get("Authorization") in {"Bearer", "Basic", ""}\n',
            id="sentinel-only-set-membership",
        ),
        pytest.param(
            'def auth(request, allowed_hosts):\n    return request.headers.get("X-API-Key") in allowed_hosts\n',
            id="non-literal-membership-target",
        ),
        pytest.param(
            'from os import getenv\n\ndef auth(provided_token, getenv):\n    return provided_token == getenv("TOKEN")\n',
            id="shadowed-from-os-getenv",
        ),
        pytest.param(
            "def auth(request, settings, cond, public_value):\n"
            '    provided = request.headers["X-API-Key"]\n'
            "    if cond:\n"
            "        provided = public_value\n"
            "    return provided == settings.api_key\n",
            id="rebound-in-one-branch-neutralizes",
        ),
        pytest.param(
            "def validate(password, password_confirmation):\n"
            "    return password.strip() == password_confirmation.strip()\n",
            id="normalized-password-confirmation",
        ),
        pytest.param(
            'from fastapi import Query\n\ndef paginate(token: str = Query("")):\n    return token == "next_page"\n',
            id="bare-query-pagination-token",
        ),
        pytest.param(
            'def auth(flag, provided_token):\n    label = flag or "default-mode"\n    return label == "default-mode"\n',
            id="or-default-literal-not-secret",
        ),
    ],
)
def test_hardened_near_misses_are_clean(source: str) -> None:
    assert _check(source) == []
