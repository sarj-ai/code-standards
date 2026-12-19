from types import MappingProxyType
from typing import TYPE_CHECKING

import pytest
from sarj_python_lint.vendor_boundary_options import VendorBoundaryOptions

from sarj_standards import api
from sarj_standards.libs.adoption.manifest import Manifest, load


if TYPE_CHECKING:
    from pathlib import Path


_RULE = "python:no-vendor-sdk-import-outside-adapter"
_OPTIONS = VendorBoundaryOptions(
    vendors=MappingProxyType(
        {
            "posthog": ("app/adapters/posthog_sink.py",),
            "google.cloud.storage": ("app/adapters/storage/",),
        }
    )
)


@pytest.mark.parametrize("options", [None, _OPTIONS], ids=["absent", "configured"])
def test_vendor_sdk_boundary_options_round_trip(tmp_path: Path, options: VendorBoundaryOptions | None) -> None:
    adopted = Manifest(api.__version__, (), ".", ".", vendor_sdk_boundaries=options)
    (tmp_path / ".sarj-standards.toml").write_text(adopted.render(), encoding="utf-8")

    assert load(tmp_path) == adopted


@pytest.mark.parametrize(
    ("section", "message"),
    [
        ("[python.no-vendor-sdk-import-outside-adapter]\nextra = true\n", "does not support: extra"),
        ('[python.no-vendor-sdk-import-outside-adapter.vendors]\nposthog = ["../escape.py"]\n', "relative POSIX paths"),
        ('[python.no-vendor-sdk-import-outside-adapter.vendors]\n"bad-mod" = ["app/a.py"]\n', "dotted Python module"),
    ],
    ids=["unknown-key", "parent-traversal", "invalid-module-name"],
)
def test_malformed_vendor_sdk_boundary_options_are_rejected(tmp_path: Path, section: str, message: str) -> None:
    adopted = Manifest(api.__version__, (), ".", ".")
    (tmp_path / ".sarj-standards.toml").write_text(adopted.render() + f"\n{section}", encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load(tmp_path)


@pytest.mark.parametrize("configured", [False, True], ids=["unconfigured", "configured"])
def test_analysis_reports_only_for_configured_repositories(tmp_path: Path, *, configured: bool) -> None:
    adopted = Manifest(api.__version__, (), ".", ".", vendor_sdk_boundaries=_OPTIONS if configured else None)
    (tmp_path / ".sarj-standards.toml").write_text(adopted.render(), encoding="utf-8")
    (tmp_path / "service.py").write_text("from posthog import Posthog\n", encoding="utf-8")

    report = api.Standards(tmp_path).analyze(["service.py"], rules=[_RULE])

    assert report.completion is api.Completion.COMPLETE
    assert [item.code for item in report.diagnostics] == (["SARJ758"] if configured else [])
