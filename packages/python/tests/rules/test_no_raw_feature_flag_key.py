from pathlib import Path
from typing import Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.no_raw_feature_flag_key import NoRawFeatureFlagKey


_CLIENT_IMPORTS: Final = "from openfeature import api\nimport posthog\nclient = api.get_client()\n"


def _analyze_source(tmp_path: Path, rel_path: str, source: str):
    target = tmp_path / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    assert target.write_text(source, encoding="utf-8") == len(source)
    return analyze([NoRawFeatureFlagKey.id], [target])


def test_documented_examples() -> None:
    assert verify_native_rule(NoRawFeatureFlagKey, analyze) == 4


def test_warning_without_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY[NoRawFeatureFlagKey.id]
    assert rule is NoRawFeatureFlagKey
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.WARNING
    assert rule.documentation.autofix is AutofixPolicy.NONE


@pytest.mark.parametrize(
    ("source", "method"),
    [
        ('client.get_boolean_value("new-checkout", False)\n', "get_boolean_value"),
        ('client.get_boolean_details("new-checkout", False, ctx)\n', "get_boolean_details"),
        ('client.get_string_value(flag_key="variant-a", default_value="off")\n', "get_string_value"),
        ('client.get_integer_details(flag_key=f"limit-{tier}", default_value=10)\n', "get_integer_details"),
        ('client.get_float_value("ratio-" + suffix, 0.5)\n', "get_float_value"),
        ('client.get_object_details("config-json", {})\n', "get_object_details"),
        ('client.get_boolean_value_async("new-checkout", False)\n', "get_boolean_value_async"),
        ('posthog.feature_enabled("beta-ui", user_id)\n', "feature_enabled"),
        ('posthog.feature_enabled(*options, key="beta-ui", distinct_id=user_id)\n', "feature_enabled"),
        ('posthog.get_feature_flag(key="beta-ui", distinct_id=user_id)\n', "get_feature_flag"),
        ('posthog.get_feature_flag_payload("beta-ui", user_id)\n', "get_feature_flag_payload"),
        ('posthog.get_feature_flag_result("beta-ui", user_id)\n', "get_feature_flag_result"),
        ('posthog.evaluate_flags(user_id).is_enabled("beta-ui")\n', "is_enabled"),
        (
            'flags = posthog.Posthog(api_key).evaluate_flags(user_id)\nflags.get_flag_payload(key="beta-ui")\n',
            "get_flag_payload",
        ),
        ('from posthog import feature_enabled as enabled\nenabled("beta-ui", user_id)\n', "feature_enabled"),
        (
            'from openfeature import client as sdk\ndef check(client: "sdk.OpenFeatureClient"):\n    return client.get_boolean_value("new-checkout", False)\n',
            "get_boolean_value",
        ),
    ],
    ids=[
        "openfeature-boolean-value",
        "openfeature-boolean-details",
        "openfeature-string-keyword",
        "openfeature-fstring-keyword",
        "openfeature-string-concat",
        "openfeature-object-details",
        "openfeature-async",
        "posthog-feature-enabled",
        "posthog-keyword-after-starred-argument",
        "posthog-get-feature-flag-keyword",
        "posthog-get-feature-flag-payload",
        "posthog-get-feature-flag-result",
        "posthog-evaluation-inline",
        "posthog-evaluation-assignment",
        "aliased-posthog-function",
        "annotated-openfeature-client",
    ],
)
def test_reports_raw_string_flag_keys(tmp_path: Path, source: str, method: str) -> None:
    [finding] = _analyze_source(tmp_path, "app/checkout.py", _CLIENT_IMPORTS + source)
    assert (finding.code, finding.severity) == ("SARJ779", Severity.WARNING)
    assert method in finding.message


@pytest.mark.parametrize(
    ("source", "method", "line", "column"),
    [
        pytest.param(
            "from posthog.client import Client as Analytics\n"
            'Analytics(project_token).feature_enabled("preview", account)\n',
            "feature_enabled",
            2,
            42,
            id="constructor",
        ),
        pytest.param(
            "from posthog.client import Client as Analytics\n"
            "def active(client: Analytics, account: str) -> bool:\n"
            '    return client.evaluate_flags(account).is_enabled(key="preview")\n',
            "is_enabled",
            3,
            58,
            id="annotated-client-result",
        ),
        pytest.param(
            "import posthog\n"
            "flags = posthog.Client(project_token).evaluate_flags(account)\n"
            'flags.get_flag_payload(key="preview")\n',
            "get_flag_payload",
            3,
            28,
            id="assigned-result",
        ),
        pytest.param(
            "import posthog as settings\n"
            "from posthog import Client\n"
            "settings.project_api_key = project_token\n"
            "client = Client(project_token)\n"
            'client.get_feature_flag("preview", account)\n',
            "get_feature_flag",
            5,
            25,
            id="assigned-client-with-module-configuration",
        ),
    ],
)
def test_reports_posthog_core_client_keys(tmp_path: Path, source: str, method: str, line: int, column: int) -> None:
    [finding] = _analyze_source(tmp_path, "app/checkout.py", source)
    assert (finding.code, finding.severity) == ("SARJ779", Severity.WARNING)
    assert (finding.line, finding.col) == (line, column)
    assert method in finding.message


@pytest.mark.parametrize(
    "mutation",
    ["sdk.Client.feature_enabled = read_preference", "del sdk.Client.feature_enabled"],
    ids=["replacement", "deletion"],
)
def test_allows_posthog_core_client_with_class_mutation(tmp_path: Path, mutation: str) -> None:
    source = (
        "import posthog.client as sdk\n"
        "from posthog import Client as Analytics\n"
        "def read_preference(client: Analytics, key: str, account: str) -> bool:\n"
        '    return key == "editor"\n'
        f"{mutation}\n"
        'Analytics(project_token).feature_enabled("editor", account)\n'
    )
    assert _analyze_source(tmp_path, "app/checkout.py", source) == []


def test_reports_a_deep_string_concatenation(tmp_path: Path) -> None:
    key = '"beta-"' + " + part" * 1050
    [finding] = _analyze_source(
        tmp_path, "app/checkout.py", f"import posthog\nposthog.feature_enabled({key}, user_id)\n"
    )
    assert finding.code == "SARJ779"


@pytest.mark.parametrize(
    ("rel_path", "source"),
    [
        ("app/checkout.py", "client.get_boolean_details(flag.key, flag.default, ctx)\n"),
        ("app/checkout.py", "client.get_boolean_value(NEW_CHECKOUT.key, False)\n"),
        ("app/checkout.py", 'client.get_string_value(flag_key=CHECKOUT.key, default_value="off")\n'),
        ("app/checkout.py", "posthog.feature_enabled(flag_key, user_id)\n"),
        ("app/checkout.py", "posthog.get_feature_flag(key=flag.key, distinct_id=user_id)\n"),
        (
            "app/checkout.py",
            (
                "from posthog.client import Client as Analytics\n"
                "analytics = Analytics(project_token)\n"
                "analytics.get_feature_flag(CHECKOUT.key, account)\n"
                "analytics.evaluate_flags(account).is_enabled(CHECKOUT.key)\n"
                'analytics.capture("event", distinct_id=account)\n'
                'analytics.evaluate_flags(account, flag_keys=["preview"]).only(["preview"])\n'
            ),
        ),
        (
            "app/checkout.py",
            (
                "from posthog.client import Client as Analytics\n"
                'Analytics(project_token).feature_enabled("preview", account)  # sarj-noqa: SARJ779 -- Intentional one-time use.\n'
            ),
        ),
        ("app/checkout.py", 'mapping.get("new-checkout", False)\n'),
        ("app/checkout.py", 'posthog.capture(user_id, "order_placed")\n'),
        ("app/checkout.py", 'client.get_boolean_value(other="new-checkout")\n'),
        ("app/checkout.py", 'settings.get_boolean_value("FEATURE_ENABLED", False)\n'),
        ("app/checkout.py", 'def run(posthog):\n    return posthog.feature_enabled("beta-ui", user_id)\n'),
        ("app/checkout.py", 'def run(client):\n    return client.get_boolean_value("new-checkout", False)\n'),
        (
            "app/checkout.py",
            (
                "from openfeature.client import OpenFeatureClient\n"
                "def outer():\n    from app.settings import Client as OpenFeatureClient\n"
                '    def read(client: OpenFeatureClient):\n        return client.get_boolean_value("local-value", False)\n'
            ),
        ),
        (
            "app/checkout.py",
            (
                "from openfeature.client import OpenFeatureClient\n"
                'def read[OpenFeatureClient](client: OpenFeatureClient):\n    return client.get_boolean_value("local-value", False)\n'
            ),
        ),
        ("app/checkout.py", 'permissions.evaluate_flags(user_id).is_enabled("editor")\n'),
        (
            "app/checkout.py",
            (
                "from openfeature.client import OpenFeatureClient\nfrom app.settings import *\n"
                'def read(client: OpenFeatureClient):\n    return client.get_boolean_value("local-value", False)\n'
            ),
        ),
        (
            "app/checkout.py",
            'sdk = posthog.Posthog(api_key)\nsdk.evaluate_flags = load_permissions\nsdk.evaluate_flags(user_id).is_enabled("editor")\n',
        ),
        ("app/tests/test_checkout.py", 'client.get_boolean_value("new-checkout", False)\n'),
        ("app/tests/fakes/flags.py", 'posthog.feature_enabled("new-checkout", user_id)\n'),
    ],
    ids=[
        "openfeature-flag-attribute",
        "openfeature-catalog-constant-attribute",
        "openfeature-catalog-keyword",
        "posthog-variable-key",
        "posthog-keyword-attribute",
        "posthog-core-client-catalog-and-non-key-arguments",
        "suppressed-posthog-core-client",
        "unrelated-dict-get",
        "posthog-analytics-capture",
        "unrelated-keyword-arg",
        "unrelated-same-name-method",
        "shadowed-posthog-module",
        "shadowed-openfeature-client",
        "annotation-shadowed-in-enclosing-function",
        "annotation-shadowed-by-type-parameter",
        "unrelated-evaluation-result",
        "imports-with-unknown-bindings",
        "replaced-posthog-evaluation-method",
        "test-file-excluded",
        "test-support-file-excluded",
    ],
)
def test_allows_typed_keys_unrelated_calls_and_tests(tmp_path: Path, rel_path: str, source: str) -> None:
    assert _analyze_source(tmp_path, rel_path, _CLIENT_IMPORTS + source) == []
