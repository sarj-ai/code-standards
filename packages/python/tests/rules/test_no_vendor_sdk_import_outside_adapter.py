from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.no_vendor_sdk_import_outside_adapter import NoVendorSdkImportOutsideAdapter
from sarj_python_lint.vendor_boundary_options import VendorBoundaryOptions, parse_vendor_boundary_options


_MANIFEST = (
    "[python.no-vendor-sdk-import-outside-adapter.vendors]\n"
    'posthog = ["app/adapters/posthog_sink.py"]\n'
    '"google.cloud.storage" = ["app/adapters/storage/"]\n'
    "twilio = []\n"
)


def _analyze_with_manifest(tmp_path: Path, rel_path: str, source: str, *, manifest: str | None = _MANIFEST):
    if manifest is not None:
        (tmp_path / ".sarj-standards.toml").write_text(manifest, encoding="utf-8")
    target = tmp_path / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    return analyze(["no-vendor-sdk-import-outside-adapter"], [target])


def test_documented_examples() -> None:
    verify_native_rule(NoVendorSdkImportOutsideAdapter, analyze)


def test_warning_without_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY["no-vendor-sdk-import-outside-adapter"]
    assert rule is NoVendorSdkImportOutsideAdapter
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.WARNING
    assert rule.documentation.autofix is AutofixPolicy.NONE


@pytest.mark.parametrize(
    ("rel_path", "source", "vendor"),
    [
        ("app/services/analytics.py", "import posthog\n", "posthog"),
        ("app/services/analytics.py", "import posthog.client\n", "posthog"),
        ("app/services/analytics.py", "from posthog import Posthog\n", "posthog"),
        ("app/services/analytics.py", "from posthog import *\n", "posthog"),
        ("app/services/files.py", "import google.cloud.storage\n", "google.cloud.storage"),
        ("app/services/files.py", "from google.cloud import storage\n", "google.cloud.storage"),
        ("app/services/files.py", "from google.cloud.storage import Client\n", "google.cloud.storage"),
        ("app/routers/calls.py", "from twilio.rest import Client\n", "twilio"),
        ("app/adapters/posthog_sink.py.bak", "from posthog import Posthog\n", "posthog"),
        ("app/adapters/storage_extra/gcs.py", "from google.cloud import storage\n", "google.cloud.storage"),
    ],
    ids=[
        "import-posthog",
        "import-posthog-dotted",
        "from-posthog",
        "from-posthog-star",
        "import-gcs-dotted",
        "from-gcs-parent",
        "from-gcs-module",
        "empty-allowlist-twilio",
        "similar-file-prefix-outside-boundary",
        "similar-dir-prefix-outside-boundary",
    ],
)
def test_reports_vendor_sdk_outside_adapter(tmp_path: Path, rel_path: str, source: str, vendor: str) -> None:
    [finding] = _analyze_with_manifest(tmp_path, rel_path, source)
    assert (finding.line, finding.code, finding.severity) == (1, "SARJ758", Severity.WARNING)
    assert vendor in finding.message


def test_reports_vendor_sdk_in_deeply_nested_elif_blocks(tmp_path: Path) -> None:
    elif_count = 1_200
    source = "if condition:\n    pass\n" + "elif condition:\n    pass\n" * elif_count + "else:\n    import posthog\n"
    [finding] = _analyze_with_manifest(tmp_path, "app/services/analytics.py", source)
    assert (finding.line, finding.col, finding.code) == (2 * elif_count + 4, 5, "SARJ758")


@pytest.mark.parametrize(
    ("rel_path", "source"),
    [
        ("app/adapters/posthog_sink.py", "from posthog import Posthog\n"),
        ("app/adapters/storage/gcs.py", "from google.cloud import storage\n"),
        ("app/services/unrelated.py", "import posthog_helper\n"),
        ("app/services/pubsub.py", "from google.cloud import pubsub_v1\n"),
        ("app/services/wildcard.py", "from google.cloud import *\n"),
        ("app/services/relative.py", "from . import posthog\nfrom .posthog import Posthog\n"),
        ("app/tests/test_analytics.py", "from posthog import Posthog\n"),
        ("app/tests/fakes/posthog.py", "from posthog import Posthog\n"),
    ],
    ids=[
        "exact-adapter-file",
        "adapter-directory-prefix",
        "unrelated-prefix-module",
        "different-gcs-sibling",
        "parent-wildcard-does-not-match-submodule",
        "relative-imports",
        "test-file",
        "test-fake-file",
    ],
)
def test_allows_configured_adapters_unrelated_modules_and_tests(tmp_path: Path, rel_path: str, source: str) -> None:
    assert _analyze_with_manifest(tmp_path, rel_path, source) == []


def test_inactive_without_manifest_config(tmp_path: Path) -> None:
    assert _analyze_with_manifest(tmp_path, "app/services/analytics.py", "import posthog\n", manifest=None) == []


def test_parse_vendor_boundary_options_normalizes_and_matches_paths() -> None:
    parsed = parse_vendor_boundary_options(
        {
            "vendors": {
                "posthog": ["./app/adapters/posthog_sink.py", ".tools/adapter.py"],
                "google.cloud.storage": ["app/adapters/storage/"],
            }
        }
    )
    assert parsed is not None
    assert parsed == VendorBoundaryOptions(
        vendors={
            "posthog": ("app/adapters/posthog_sink.py", ".tools/adapter.py"),
            "google.cloud.storage": ("app/adapters/storage/",),
        }
    )
    assert parsed.path_allowed("posthog", "app/adapters/posthog_sink.py") is True
    assert parsed.path_allowed("posthog", ".tools/adapter.py") is True
    assert parsed.path_allowed("posthog", "tools/adapter.py") is False
    assert parsed.path_allowed("google.cloud.storage", "app/adapters/storage/gcs.py") is True
    assert parsed.path_allowed("google.cloud.storage", "app/adapters/storage") is False
    assert parse_vendor_boundary_options({}) is None


@pytest.mark.parametrize(
    ("raw_table", "pattern"),
    [
        ({"extra": True}, "does not support"),
        ({"vendors": {}}, "nonempty table"),
        ({"vendors": {"posthog": "app/a.py"}}, "array of repository-relative paths"),
        ({"vendors": {"posthog": ["../escape.py"]}}, "relative POSIX paths"),
        ({"vendors": {"posthog": ["   "]}}, "relative POSIX paths"),
        ({"vendors": {"posthog": ["./app/a.py", "app/a.py"]}}, "duplicate paths"),
        ({"vendors": {"posthog": ["app/adapters/storage", "app/adapters/storage/"]}}, "duplicate paths"),
        ({"vendors": {"not-a-module": ["app/a.py"]}}, "dotted Python module"),
    ],
    ids=[
        "unknown-key",
        "empty-vendors",
        "non-array-paths",
        "parent-traversal",
        "whitespace-path",
        "duplicate-dot-slash",
        "duplicate-trailing-slash",
        "invalid-module-name",
    ],
)
def test_parse_vendor_boundary_options_rejects_invalid_inputs(
    raw_table: dict[str, object],
    pattern: str,
) -> None:
    with pytest.raises(ValueError, match=pattern):
        parse_vendor_boundary_options(raw_table)


def test_dot_prefixed_adapter_does_not_bypass_unprefixed_boundary() -> None:
    parsed = parse_vendor_boundary_options({"vendors": {"posthog": ["tools/adapter.py"]}})
    assert parsed is not None
    assert parsed.path_allowed("posthog", "tools/adapter.py") is True
    assert parsed.path_allowed("posthog", ".tools/adapter.py") is False
