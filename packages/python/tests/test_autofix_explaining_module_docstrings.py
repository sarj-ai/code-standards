from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.redundant_module_docstring import RedundantModuleDocstring


if TYPE_CHECKING:
    import pytest


_RULES = ["redundant-module-docstring", "no-unnecessary-docstring"]
_TAIL = "VALUE = 1\n"
_EXPLAINING = (
    ("scripts/release.py", "A failed wait does not prove the job stopped. Recovery is an operator action."),
    ("tests/check_rules.py", "Requires promtool on PATH."),
    ("app/numbers.py", "Speak digits as words: the model reads plain digits badly."),
    ("app/opening.py", "Detect the measured pitch transition in plain speech."),
    ("app/service.py", "Service entry points."),
    ("app/service.py", "Not a service."),
    ("app/service.py", "Service without the app."),
    ("app/service.py", "Service; app."),
    ("app/service.py", "Service 2."),
    ("app/service.py", "Service.\n\nApp."),
    ("app/service.py", "Service `app`."),
    ("app/service.py", "خدمة."),
    ("app/service.py", "Deprecated service."),
    ("app/license.py", "License."),
    ("payments/service.py", "Payments service."),
    ("app/json_to_yaml.py", "Yaml to json."),
    ("app/not_service.py", "Service not."),
    ("app/customer.py", "Custom."),
    ("app/service.py", "The module."),
    ("app/file_loader.py", "Package loader."),
    ("src/__init__.py", "File a package."),
    ("__init__.py", "The package."),
    ("app/خدمة_service.py", "Service."),
)
_RESTATING = (
    ("app/service.py", ""),
    ("app/service.py", "Service"),
    ("app/service.py", "The service module."),
    ("src/utils/__init__.py", "src utils package."),
    ("audio-codec/__init__.py", "Audio codec."),
    ("app/pcm_stream.py", "PCM stream."),
    ("app/file_loader.py", "File loader."),
    ("app/json_to_yaml.py", "Json to yaml."),
)


def test_module_docstring_that_explains_something_is_reported_and_kept(subtests: pytest.Subtests) -> None:
    for name, docstring in _EXPLAINING:
        with subtests.test(name=name, docstring=docstring):
            source = f'"""{docstring}"""\n{_TAIL}'
            findings = RedundantModuleDocstring().check(Path(name), source)
            assert [finding.severity for finding in findings] == [Severity.ERROR]
            assert fix_source(Path(name), source, rule_ids=_RULES) == source


def test_module_docstring_that_repeats_its_path_is_deleted(subtests: pytest.Subtests) -> None:
    for name, docstring in _RESTATING:
        with subtests.test(name=name, docstring=docstring):
            source = f'"""{docstring}"""\n{_TAIL}'
            assert fix_source(Path(name), source, rule_ids=_RULES) == _TAIL


def test_module_docstring_fix_does_not_depend_on_the_checkout_folder() -> None:
    source = f'"""Release run."""\n{_TAIL}'
    assert fix_source(Path("run.py"), source, rule_ids=_RULES) == source
    assert fix_source(Path("/work/release/run.py"), source, rule_ids=_RULES) == source
