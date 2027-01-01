from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sarj_iac_lint.rules.prefer_terraform_data import PreferTerraformData
from sarj_python_lint.rules.no_numbered_row_columns import NoNumberedRowColumns
from sarj_python_lint.rules.no_permissive_pydantic_input_config import NoPermissivePydanticInputConfig
from sarj_python_lint.rules.no_unimplemented_test_double import NoUnimplementedTestDouble
from sarj_python_lint.rules.no_wide_interface import NoWideInterface
from sarj_python_lint.rules.prefer_immutable_module_constant import PreferImmutableModuleConstant

from sarj_standards import api
from sarj_standards.libs.diagnostics import (
    AnalysisReport,
    Completion,
    Diagnostic,
    Location,
    Position,
    Severity,
    ToolReport,
    baseline,
    diagnostic_fingerprint,
)
from sarj_standards.libs.linting.analysis import baseline_alternates, report_from_tools


if TYPE_CHECKING:
    from collections.abc import Callable

    from sarj_python_lint.rule_base import Rule
    from sarj_rule_contracts import RuleId


_PAGE = "app/page.tsx"
_LAST_LINE = 700


def _report(*diagnostics: Diagnostic) -> AnalysisReport:
    return report_from_tools(Path(), (ToolReport("oxlint", Completion.COMPLETE, diagnostics=diagnostics),))


def _max_lines(count: int) -> Diagnostic:
    (finding,) = _report(
        Diagnostic(
            "eslint(max-lines)",
            f"File has too many lines ({count}).",
            Severity.ERROR,
            "oxlint",
            Location(_PAGE, position=Position(_LAST_LINE, 0, 0)),
            rule_id="max-lines",
        )
    ).diagnostics
    return finding


def _barrel(count: int) -> Diagnostic:
    (finding,) = _report(
        Diagnostic(
            "oxc(no-barrel-file)",
            f"Barrel file detected, {count} modules are loaded which exceeds the threshold of 100.",
            Severity.WARNING,
            "oxlint",
            Location("lib/index.ts", position=Position(0, 0, 0)),
            rule_id="oxc/no-barrel-file",
        )
    ).diagnostics
    return finding


def _python(rule: Rule, path: str, source: str) -> Diagnostic:
    (found,) = rule.check(Path(path), source)
    (finding,) = _report(
        Diagnostic(
            found.code,
            found.message,
            Severity(found.severity),
            "sarj-python-lint",
            Location(path, position=Position(found.line - 1, found.col - 1, 0)),
            rule_id=rule.id,
        )
    ).diagnostics
    return finding


def _wide_interface(operations: int, *, name: str = "CallStore", path: str = "calls/store.py") -> Diagnostic:
    methods = "".join(f"    async def read_{index}(self) -> int: ...\n" for index in range(operations))
    source = f"from typing import Protocol\n\n\nclass {name}(Protocol):\n{methods}"
    return _python(NoWideInterface(), path, source)


def _stubbed_double(stubs: int, *, name: str = "FakeCallStore", path: str = "tests/fakes/call_store.py") -> Diagnostic:
    methods = "".join(
        f"    async def read_{index}(self) -> int:\n        raise NotImplementedError\n" for index in range(stubs)
    )
    return _python(NoUnimplementedTestDouble(), path, f"class {name}(CallStore):\n{methods}")


def _budget(*diagnostics: Diagnostic) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in diagnostics:
        assert item.fingerprint is not None
        counts[item.fingerprint] = counts.get(item.fingerprint, 0) + 1
    return counts


def _visible(
    current: Diagnostic, accepted: Diagnostic, scope: baseline.ChangedLineScope | None = None
) -> tuple[Diagnostic, ...]:
    return api._without_baselined_diagnostics(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.
        _report(current), _budget(accepted), changed_scope=scope
    ).diagnostics


@pytest.mark.parametrize(
    ("current", "accepted"),
    [
        pytest.param(684, True, id="shrink"),
        pytest.param(685, True, id="same"),
        pytest.param(686, False, id="growth"),
    ],
)
def test_measured_count_is_a_ratchet_against_its_baselined_row(*, current: int, accepted: bool) -> None:
    visible = _visible(_max_lines(current), _max_lines(685))

    assert visible == (() if accepted else (_max_lines(current),))


@pytest.mark.parametrize(("current", "accepted"), [(217, True), (216, True), (218, False)])
def test_barrel_module_count_is_a_ratchet(*, current: int, accepted: bool) -> None:
    assert _visible(_barrel(current), _barrel(217)) == (() if accepted else (_barrel(current),))


@pytest.mark.parametrize(("current", "accepted"), [(684, True), (686, False)])
def test_unrelated_line_edit_in_an_over_limit_file_keeps_its_baselined_row(*, current: int, accepted: bool) -> None:
    scope = baseline.KnownChangedLines(frozenset({_PAGE}), {_PAGE: frozenset({12})})

    assert _visible(_max_lines(current), _max_lines(685), scope) == (() if accepted else (_max_lines(current),))


@pytest.mark.parametrize(
    ("finding", "elsewhere"),
    [
        pytest.param(_wide_interface, "tasks/store.py", id="wide-interface"),
        pytest.param(_stubbed_double, "tests/fakes/task_store.py", id="stubbed-double"),
    ],
)
def test_deleting_a_method_keeps_the_accepted_row_of_its_class(
    finding: Callable[..., Diagnostic], elsewhere: str
) -> None:
    accepted = finding(18)

    assert _visible(finding(16), accepted) == ()
    assert _visible(finding(18), accepted) == ()

    grown, other_class, other_module = finding(19), finding(16, name="Other"), finding(16, path=elsewhere)
    assert _visible(grown, accepted) == (grown,)
    assert _visible(other_class, accepted) == (other_class,)
    assert _visible(other_module, accepted) == (other_module,)


@dataclass(frozen=True, slots=True)
class _RecordedBase:
    recorded: AnalysisReport
    asked: list[tuple[frozenset[str], frozenset[RuleId]]] = field(default_factory=list)

    def report(self, files: frozenset[str], python_rules: frozenset[RuleId]) -> AnalysisReport | None:
        self.asked.append((files, python_rules))
        return self.recorded

    def report_with_base_imports(self, files: frozenset[str], python_rules: frozenset[RuleId]) -> AnalysisReport | None:
        self.asked.append((files, python_rules))
        return self.recorded


def _python_finding(path: str, rule: str) -> Diagnostic:
    finding = Diagnostic(
        "SARJ000", rule, Severity.ERROR, "sarj-python-lint", Location(path, position=Position(3, 0, 0)), rule
    )
    return replace(finding, fingerprint=f"{path}:{rule}")


def _python_report(*diagnostics: Diagnostic) -> AnalysisReport:
    return AnalysisReport.from_tools(
        Path(), (ToolReport("sarj-python-lint", Completion.COMPLETE, diagnostics=diagnostics),)
    )


def test_the_base_runs_only_the_rules_and_files_whose_findings_no_row_accepts() -> None:
    accepted, older, unrelated = (
        _python_finding("app.py", "accepted-rule"),
        _python_finding("app.py", "older-rule"),
        _python_finding("elsewhere.py", "unselected-rule"),
    )
    scope = baseline.KnownChangedLines(frozenset({"app.py"}), {"app.py": frozenset({90})})
    base = _RecordedBase(_python_report(older))

    visible = api._without_baselined_diagnostics(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.
        _python_report(accepted, older, unrelated), {"app.py:accepted-rule": 1}, changed_scope=scope, base_analysis=base
    )

    assert visible.diagnostics == (unrelated,)
    assert base.asked == [(frozenset({"app.py"}), frozenset({"older-rule"}))] * 2


@pytest.mark.parametrize("current", [pytest.param(5, id="unchanged"), pytest.param(4, id="shrunk-by-earlier-commit")])
def test_a_new_finding_never_takes_the_row_of_an_older_one(current: int) -> None:
    older, added = _stubbed_double(current), _stubbed_double(2)
    path = older.location.path
    scope = baseline.KnownChangedLines(frozenset({path}), {path: frozenset({90})})

    def analysis(*findings: Diagnostic) -> AnalysisReport:
        tool = ToolReport("sarj-python-lint", Completion.COMPLETE, diagnostics=findings)
        return AnalysisReport.from_tools(Path(), (tool,))

    for order in ((added, older), (older, added)):
        visible = api._without_baselined_diagnostics(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.
            analysis(*order),
            _budget(_stubbed_double(5)),
            changed_scope=scope,
            base_analysis=_RecordedBase(analysis(older)),
        )
        assert visible.diagnostics == (added,)


def test_one_row_hides_one_of_two_identical_findings() -> None:
    finding = _stubbed_double(5)

    visible = api._without_baselined_diagnostics(_report(finding, finding), _budget(finding)).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == (finding,)


def test_baseline_update_keeps_the_finding_its_row_was_written_for() -> None:
    accepted, added = _stubbed_double(5), _stubbed_double(2)

    retained = baseline.within_budget(
        (added, accepted), baseline.Budget(_budget(accepted), None), alternates=baseline_alternates
    )

    assert retained == (accepted,)


def test_rows_written_by_earlier_releases_keep_matching_and_ratchet() -> None:
    written = "f0fd6bbd7c656d356dd2ae9ed54d4fc2e62836fec6e8c03de369d25a2366bfc2"
    filtered = api._without_baselined_diagnostics(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.
        _report(_max_lines(685), replace(_max_lines(600), location=Location("other.tsx"))), {written: 1}
    )

    assert _max_lines(685).fingerprint == written
    assert _visible(_max_lines(684), _max_lines(685)) == ()
    assert [item.location.path for item in filtered.diagnostics] == ["other.tsx"]


def test_one_baselined_row_covers_one_finding_and_prefers_the_closest_measure() -> None:
    report = _report(_max_lines(10), replace(_max_lines(20), location=Location(_PAGE, position=Position(1, 0, 0))))
    accepted = _budget(_max_lines(15), _max_lines(30))

    visible = api._without_baselined_diagnostics(report, accepted)  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible.diagnostics == ()
    assert _visible(_max_lines(10), _max_lines(9)) == (_max_lines(10),)


def test_unmeasured_rules_still_match_their_exact_message_only() -> None:
    (finding,) = _report(
        Diagnostic(
            "eslint(no-magic-numbers)",
            "No magic number: 3.",
            Severity.ERROR,
            "oxlint",
            Location(_PAGE),
            rule_id="no-magic-numbers",
        )
    ).diagnostics

    (other,) = _report(replace(finding, message="No magic number: 4.", fingerprint=None)).diagnostics

    assert tuple(baseline_alternates(finding)) == ()
    assert _visible(finding, other) == (finding,)


def test_baseline_update_accepts_a_smaller_measure_and_records_it() -> None:
    budget = baseline.Budget(_budget(_max_lines(685), _barrel(217)), None)

    retained = baseline.within_budget((_max_lines(684), _barrel(218)), budget, alternates=baseline_alternates)

    assert retained == (_max_lines(684),)
    assert f'"fingerprint": "{_max_lines(684).fingerprint}"' in baseline.render(retained)


def test_reworded_rule_keeps_rows_written_with_its_former_message() -> None:
    def wrapper(path: str) -> Diagnostic:
        return Diagnostic(
            "sarj(no-unnecessary-div-wrapper)",
            "This `<div>` wraps a single JSX element without meaningful attributes. Render the child directly if the "
            "wrapper serves no layout or semantic purpose.",
            Severity.ERROR,
            "oxlint",
            Location(path),
            rule_id="@sarj/no-unnecessary-div-wrapper",
        )

    written = "251109d8e276bb270ca9e322e5f2ccb9c8b613d51cb55b696d765493dd818920"
    accepted, added, elsewhere = _report(wrapper(_PAGE), wrapper(_PAGE), wrapper("app/panel.tsx")).diagnostics

    visible = api._without_baselined_diagnostics(_report(accepted, added, elsewhere), {written: 1}).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == (added, elsewhere)


def test_reworded_empty_catch_rule_keeps_rows_written_with_its_former_message() -> None:
    def empty_catch(path: str) -> Diagnostic:
        return Diagnostic(
            "sarj(no-log-only-catch)",
            "Empty catch silently swallows the error. Rethrow it, handle it, or put the call in a function that returns "
            "whether it worked.",
            Severity.ERROR,
            "oxlint",
            Location(path),
            rule_id="@sarj/no-log-only-catch",
        )

    written = "587c8e92fad0438c5297b28a28c5d3bcef1918be81d620d3b7da1ba37fae23d6"
    accepted, added, elsewhere = _report(
        empty_catch(_PAGE), empty_catch(_PAGE), empty_catch("app/panel.tsx")
    ).diagnostics

    visible = api._without_baselined_diagnostics(_report(accepted, added, elsewhere), {written: 1}).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == (added, elsewhere)


def test_reworded_zod_recovery_rule_keeps_rows_written_with_its_former_messages() -> None:
    def recovery(message: str, path: str) -> Diagnostic:
        return Diagnostic(
            "sarj(no-silent-zod-recovery)",
            message,
            Severity.ERROR,
            "oxlint",
            Location(path),
            rule_id="@sarj/no-silent-zod-recovery",
        )

    def rows(path: str) -> Diagnostic:
        return recovery(
            "Rows that fail this safeParse vanish from the list, so a producer change hides real records. Log the id "
            "and issues of each dropped row, or parse with `z.array(RowSchema)` if one bad row should fail the whole list.",
            path,
        )

    def config(path: str) -> Diagnostic:
        return recovery(
            "`.catch(…)` turns a mistyped configuration value into the fallback. Remove the catch so the settings parse "
            "fails on an invalid value. Check deployed values first, including empty ones, or log the issues in a "
            "`.catch` callback.",
            path,
        )

    written = {
        "1d385f1645298618bdf2bc91e268a6a0a15c631d0538d0ca6ae3735095ccf019": 1,
        "cf84701708b06e959e8ee076061f8ba94d20f174dab020e5966af127c988cc96": 1,
    }
    new_config, old_config, new_rows, old_rows = _report(
        rows("src/rows.ts"), rows("src/other.ts"), config("src/env.ts"), config("src/config.ts")
    ).diagnostics

    report = _report(new_config, old_config, new_rows, old_rows)
    visible = api._without_baselined_diagnostics(report, written).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == (new_config, new_rows)


def test_projection_advice_added_later_keeps_the_recorded_row() -> None:
    projection = Diagnostic(
        "SARJ771",
        "`Target.model_validate` re-validates `source.model_dump()`; use "
        "`Target.model_validate(source, from_attributes=True)`. That skips the source's serializers "
        "and excludes, and a source that is already the target's class is returned without validation.",
        Severity.ERROR,
        "sarj-python-lint",
        Location("app/report.py"),
        rule_id="no-model-dump-revalidate",
    )
    written = {"aa62dc3fb76f9a65a72617169bee4d416e5224e032347cd892ed5f0c4bdebfde": 1}

    report = _report(projection)
    visible = api._without_baselined_diagnostics(report, written).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == ()


def test_direct_json_advice_added_later_keeps_the_recorded_rows() -> None:
    def direct_json(message: str) -> Diagnostic:
        return Diagnostic(
            "SARJ713",
            message,
            Severity.ERROR,
            "sarj-python-lint",
            Location("app/events.py"),
            rule_id="prefer-model-validate-json",
        )

    dumped = direct_json(
        "Use `.model_dump_json(...)` directly instead of `json.dumps(...model_dump(...))`. "
        "Check readers first: the text becomes compact, keeps non-ASCII characters and writes NaN as null."
    )
    loaded = direct_json(
        "Use `.model_validate_json(...)` directly instead of `.model_validate(json.loads(...))`. "
        "Check callers first: broken JSON then raises ValidationError, whose text quotes the input."
    )
    written = {
        "431dba9bbf1aa4aa248360ec3ebf2185b1c2537aa5aa887fcc8a2baaa0f262c1": 1,
        "10bd9afac615f31e148ea334e6efdc5f57e7fd951a28f2b5da56e5450d0246fb": 1,
    }

    visible = api._without_baselined_diagnostics(_report(dumped, loaded), written).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == ()


def test_interface_naming_advice_added_later_keeps_the_recorded_row() -> None:
    recorded = (
        "`HostPolicies` runs PostgreSQL I/O from get without an interface: declare an `abc.ABC` with these abstract "
        "operations and implement it (`class PsqlXStore(XStore)`)."
    )

    def interface(message: str) -> Diagnostic:
        return Diagnostic(
            "SARJ465",
            message,
            Severity.WARNING,
            "sarj-python-lint",
            Location("app/policies.py"),
            rule_id="require-explicit-service-contract",
        )

    advised = interface(
        f"{recorded} Name the ABC `HostPolicies` and the implementation `PsqlHostPolicies`, so consumers and fakes "
        "depend only on the ABC."
    )
    written = {diagnostic_fingerprint(interface(recorded), anchor=recorded): 1}

    visible = api._without_baselined_diagnostics(_report(advised), written).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == ()


def test_reworded_rule_keeps_rows_whose_former_message_names_the_symbol() -> None:
    def double(name: str) -> Diagnostic:
        return Diagnostic(
            "SARJ428",
            f"another module also defines or uses the test double `{name}`; keep one in shared test support and "
            "import it from there",
            Severity.WARNING,
            "sarj-python-lint",
            Location("python/agent/tests/test_language_decision.py"),
            rule_id="fakes-in-shared-location",
        )

    written = "803c310c6a6c77d861a29adb420d9fe9d22149d65fa1aaebd39543fd939cdfd5"
    added, accepted = _report(double("FakeClock"), double("FakeModel")).diagnostics

    visible = api._without_baselined_diagnostics(_report(accepted, added), {written: 1}).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == (added,)


def test_reworded_constant_rule_keeps_rows_written_with_its_former_message() -> None:
    def constant(name: str) -> Diagnostic:
        [finding] = PreferImmutableModuleConstant().check(Path("service.py"), f"{name} = {{'a': 'A'}}")
        return Diagnostic(
            finding.code,
            finding.message,
            Severity.ERROR,
            "sarj-python-lint",
            Location("agent/prompts.py"),
            rule_id="prefer-immutable-module-constant",
        )

    written = "7ef84f67fd1d750ca00af6b6a23382c396f7c5c7c2cb7bb7ce073c5e5464abe8"
    added, accepted = _report(constant("_OTHER"), constant("_STAGES")).diagnostics

    visible = api._without_baselined_diagnostics(_report(accepted, added), {written: 1}).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == (added,)


def test_reworded_speech_rule_keeps_rows_written_with_its_former_message() -> None:
    def speech(action: str) -> Diagnostic:
        return Diagnostic(
            "SARJ651",
            f"This waits for speech and never checks whether it was heard, then `{action}` acts as if it was.",
            Severity.ERROR,
            "sarj-python-lint",
            Location("jobs/speech.py"),
            rule_id="no-uninspected-speech-handle-await",
        )

    written = "c53dba264c54c80a5a6b082e4cc41d4c18e742ed5a1bb33be5c3efd539fbbaf5"
    added, accepted = _report(speech("mark_told"), speech("save_offer")).diagnostics

    visible = api._without_baselined_diagnostics(_report(accepted, added), {written: 1}).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == (added,)


def test_reworded_null_resource_rule_keeps_rows_written_with_its_former_message() -> None:
    [finding] = PreferTerraformData().check(Path("main.tf"), 'resource "null_resource" "build" {}\n')

    def build(path: str) -> Diagnostic:
        return Diagnostic(
            finding.code,
            finding.message,
            Severity.ERROR,
            "sarj-iac-lint",
            Location(path),
            rule_id="prefer-terraform-data",
        )

    written = "6691f1093b878270f8ef55c678db47b7df77115e4320d555195572d975e77261"
    accepted, added = _report(build("infra/main.tf"), build("other/main.tf")).diagnostics

    visible = api._without_baselined_diagnostics(_report(accepted, added), {written: 1}).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == (added,)


def test_reworded_camelcase_rule_keeps_rows_written_with_its_former_message() -> None:
    def key(name: str) -> Diagnostic:
        return Diagnostic(
            "sarj(require-camelcase-properties)",
            f"Property `{name}` must use camelCase. If an external contract fixes this name, quote it.",
            Severity.ERROR,
            "oxlint",
            Location("products/platform/apps/web/src/app/scenarios/(list)/page.tsx"),
            rule_id="@sarj/require-camelcase-properties",
        )

    written = "b5d67a760184fb67d77c620b4b9bd1a25ac9b5a2d802341bf82be64fcb6fbaa0"
    added, accepted = _report(key("live_status"), key("organization_ids")).diagnostics

    visible = api._without_baselined_diagnostics(_report(accepted, added), {written: 1}).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert visible == (added,)


def test_reworded_permissive_config_rule_keeps_rows_written_with_its_former_messages() -> None:
    source = (
        "from fastapi import APIRouter\n"
        "from pydantic import BaseModel, ConfigDict\n"
        "from pydantic_settings import BaseSettings, SettingsConfigDict\n"
        "router = APIRouter()\n"
        "class Update(BaseModel):\n    name: str = ''\n"
        "class Job(BaseModel):\n    model_config = ConfigDict(use_enum_values=True)\n"
        "class Settings(BaseSettings):\n    model_config = SettingsConfigDict(extra='allow')\n"
        "@router.put('/items')\n"
        "async def update(body: Update) -> None: ...\n"
    )

    def findings(path: str) -> tuple[Diagnostic, ...]:
        return tuple(
            Diagnostic(
                finding.code,
                finding.message,
                Severity.ERROR,
                "sarj-python-lint",
                Location(path),
                rule_id="no-permissive-pydantic-input-config",
            )
            for finding in NoPermissivePydanticInputConfig().check(Path("app/routes.py"), source)
        )

    written = {
        "ecc2e7671bbfc9a971f94d1955e0ed4d21a4d16e43cdebad93721bbc25e01577": 1,
        "8e85127b41b9f68e4a6f76fe0c624f511064fcb4d9b149a0ec055733d2a58cfc": 1,
        "8d5e637136bb819136982baf87c0a40900d72f31a1daeaca84f839df312170ba": 1,
    }
    report = _report(*findings("app/routes.py"), *findings("other/routes.py"))

    visible = api._without_baselined_diagnostics(report, written).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert [item.location.path for item in visible] == ["other/routes.py"] * 3


def test_reworded_row_column_rule_keeps_rows_written_with_its_former_message() -> None:
    source = (
        "def load(client):\n"
        "    row = client.query(QUERY).first_row\n"
        "    return Job(name=row[0], attempts=row[1], failures=row[2])\n"
    )
    [found] = NoNumberedRowColumns().check(Path("app/job_store.py"), source)
    former = (
        "3 values here are named after column numbers of a fetched row, so they are right only while the query keeps "
        "its column order; let the driver match columns by name, for example with `class_row(Model)`."
    )

    def finding(message: str, path: str = "app/job_store.py") -> Diagnostic:
        return Diagnostic(
            found.code,
            message,
            Severity.WARNING,
            "sarj-python-lint",
            Location(path),
            rule_id="no-numbered-row-columns",
        )

    kept, added = finding(found.message), finding(found.message, "app/other_store.py")
    written = {diagnostic_fingerprint(finding(former), anchor=former): 1}

    visible = api._without_baselined_diagnostics(_report(kept, added), written).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert found.message != former
    assert [item.location.path for item in visible] == ["app/other_store.py"]


def test_reworded_load_failure_rule_keeps_rows_written_with_its_former_message() -> None:
    def finding(advice: str, path: str = "src/orders.tsx") -> Diagnostic:
        message = (
            "If this load fails, `orders` is empty and the screen keeps its loading view. After any check for a cancelled "
            "load, store `setOrdersFailed(!answer)`, or the same in an existing failure state. " + advice
        )
        return Diagnostic(
            "no-dropped-load-failure",
            message,
            Severity.WARNING,
            "oxlint",
            Location(path),
            rule_id="@sarj/no-dropped-load-failure",
        )

    reworded = "Show it with a retry, beside older data or instead of the empty or loading view."
    former = finding("Show it with a retry while there is no data.")
    written = {diagnostic_fingerprint(former, anchor=former.message): 1}

    visible = api._without_baselined_diagnostics(  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.
        _report(finding(reworded), finding(reworded, "src/other.tsx")), written
    ).diagnostics

    assert [item.location.path for item in visible] == ["src/other.tsx"]


@pytest.mark.parametrize("baselined", [2, 5])
def test_reworded_test_double_rule_keeps_rows_written_with_its_former_message(baselined: int) -> None:
    source = (
        "class FakeStore(Store):\n"
        "    def get(self):\n        raise NotImplementedError\n"
        "    def put(self):\n        raise NotImplementedError\n"
    )
    [found] = NoUnimplementedTestDouble().check(Path("tests/test_store.py"), source)

    def finding(message: str, path: str = "tests/test_store.py") -> Diagnostic:
        return Diagnostic(
            found.code,
            message,
            Severity.ERROR,
            "sarj-python-lint",
            Location(path),
            rule_id="no-unimplemented-test-double",
        )

    former = (
        f"`FakeStore` stubs {baselined} methods with NotImplementedError; use create_autospec(Contract, instance=True, "
        "spec_set=True) and configure the methods the test uses."
    )
    kept, added = finding(found.message), finding(found.message, "tests/test_other.py")
    written = {diagnostic_fingerprint(finding(former), anchor=former): 1}

    visible = api._without_baselined_diagnostics(_report(kept, added), written).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.

    assert [item.location.path for item in visible] == ["tests/test_other.py"]
