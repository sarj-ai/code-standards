from __future__ import annotations

from pathlib import Path

import pytest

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
from sarj_standards.libs.linting.external import redact_message


_COPY = "apps/web/src/a.ts"
_DUPLICATE_RULE = "@sarj/no-duplicate-type-declaration"


def _report(*diagnostics: Diagnostic) -> AnalysisReport:
    return report_from_tools(Path(), (ToolReport("oxlint", Completion.COMPLETE, diagnostics=diagnostics),))


def _duplicate(name: str = "Invoice", other: str = "apps/web/src/b.ts:12") -> Diagnostic:
    (finding,) = _report(
        Diagnostic(
            "sarj(no-duplicate-type-declaration)",
            f"`{name}` repeats the declaration in {other}. Import that declaration (export it if needed) instead of "
            "keeping a copy that can drift.",
            Severity.ERROR,
            "oxlint",
            Location(_COPY, position=Position(4, 6, 0)),
            rule_id=_DUPLICATE_RULE,
        )
    ).diagnostics
    return finding


def _visible(current: Diagnostic, accepted: dict[str, int]) -> tuple[Diagnostic, ...]:
    return api._without_baselined_diagnostics(_report(current), accepted).diagnostics  # ruff: ignore[private-member-access]  # pyright: ignore[reportPrivateUsage] -- exercise the internal baseline filter with controlled fixture data.


def _row(diagnostic: Diagnostic) -> dict[str, int]:
    assert diagnostic.fingerprint is not None
    return {diagnostic.fingerprint: 1}


def test_moving_the_cited_declaration_keeps_the_baselined_row() -> None:
    assert _duplicate().fingerprint == _duplicate(other="apps/web/src/b.ts:13").fingerprint
    assert _visible(_duplicate(other="apps/web/src/b.ts:40"), _row(_duplicate())) == ()


@pytest.mark.parametrize(
    "current",
    [
        pytest.param(_duplicate(name="Receipt"), id="renamed-type"),
        pytest.param(_duplicate(other="apps/web/src/c.ts:12"), id="other-copy"),
    ],
)
def test_another_type_or_cited_copy_is_new(current: Diagnostic) -> None:
    assert _visible(current, _row(_duplicate())) == (current,)


@pytest.mark.parametrize("line", [12, 11, 13, 400])
def test_rows_written_with_the_cited_line_keep_matching(line: int) -> None:
    written = "cf12666912b023976664a108791d574626a45a4b40e3d2d6ba5291811f03a8ba"

    assert _visible(_duplicate(other=f"apps/web/src/b.ts:{line}"), {written: 1}) == ()
    assert _visible(_duplicate(name="Receipt", other=f"apps/web/src/b.ts:{line}"), {written: 1}) != ()


def _brand(other: str) -> Diagnostic:
    (finding,) = _report(
        Diagnostic(
            "sarj(no-redeclared-zod-brand)",
            f'Brand "OrderId" is also declared in {other} over a different schema.',
            Severity.ERROR,
            "oxlint",
            Location(_COPY),
            rule_id="@sarj/no-redeclared-zod-brand",
        )
    ).diagnostics
    return finding


def test_zod_brand_rule_masks_the_cited_line() -> None:
    assert _brand("apps/web/src/ids.tsx:3").fingerprint == _brand("apps/web/src/ids.tsx:30").fingerprint


def _copied_function(line: int) -> Diagnostic:
    (finding,) = _report(
        Diagnostic(
            "sarj(no-duplicate-module-function)",
            f"`formatPrice` is a copy of the function in apps/web/src/price.ts:{line}, so a fix to one leaves the other "
            "as it was. Keep one, in a module both files can import.",
            Severity.WARNING,
            "oxlint",
            Location(_COPY),
            rule_id="@sarj/no-duplicate-module-function",
        )
    ).diagnostics
    return finding


def test_copied_function_rule_masks_the_cited_line() -> None:
    assert _copied_function(3).fingerprint == _copied_function(30).fingerprint


def _copied_constant(line: int) -> Diagnostic:
    (finding,) = _report(
        Diagnostic(
            "sarj(no-duplicate-module-constant)",
            f"`MAX_ITEMS` repeats the constant in apps/web/src/cart.ts:{line}, so a change to one leaves the other "
            "as it was. Keep one, in a module both files can import.",
            Severity.WARNING,
            "oxlint",
            Location(_COPY),
            rule_id="@sarj/no-duplicate-module-constant",
        )
    ).diagnostics
    return finding


def test_copied_constant_rule_masks_the_cited_line() -> None:
    assert _copied_constant(3).fingerprint == _copied_constant(30).fingerprint


def _copied_zod_constraint(line: int) -> Diagnostic:
    (finding,) = _report(
        Diagnostic(
            "sarj(prefer-shared-zod-constraint)",
            f"Reuse the constrained Zod schema exported in apps/web/src/hashes.ts:{line} instead of repeating it here.",
            Severity.WARNING,
            "oxlint",
            Location(_COPY),
            rule_id="@sarj/prefer-shared-zod-constraint",
        )
    ).diagnostics
    return finding


def test_shared_zod_constraint_rule_masks_the_cited_line() -> None:
    assert _copied_zod_constraint(3).fingerprint == _copied_zod_constraint(30).fingerprint


def test_a_cited_route_group_file_masks_the_line_after_redaction() -> None:
    def cited(line: int) -> str:
        return redact_message(f"apps/web/src/app/(shop)/orders/page.tsx:{line}", Path("/repository"))

    written = "fd968ecf13b2a56fd30603605eeb0e0dc6fc7892b5a1d17f0d9cdab8e14d0ad7"

    assert cited(3) == "apps/web/src/app/(shop)<path>:3"
    assert _brand(cited(3)).fingerprint == _brand(cited(30)).fingerprint
    assert _visible(_brand(cited(30)), {written: 1}) == ()


def test_python_line_reference_fingerprints_are_unchanged() -> None:
    (finding,) = report_from_tools(
        Path(),
        (
            ToolReport(
                "sarj-python-lint",
                Completion.COMPLETE,
                diagnostics=(
                    Diagnostic(
                        "SARJ001",
                        "`parse_tz` repeats `validate_tz` at schedules.py:7; keep one implementation and import it.",
                        Severity.ERROR,
                        "sarj-python-lint",
                        Location("app/windows.py"),
                        rule_id="duplicate-module-helper",
                    ),
                ),
            ),
        ),
    ).diagnostics

    assert finding.fingerprint == "931f22787fe72c5e1df5061a1b8ba777f756c66e9cf6c54459cdb984c2812385"


def _missing_port(evidence: str, name: str = "PaymentClient") -> Diagnostic:
    (finding,) = _report(
        Diagnostic(
            "SARJ071",
            f"`{name}` {evidence} with no recognizable in-file or inherited port.",
            Severity.WARNING,
            "sarj-python-lint",
            Location("app/payments.py"),
            rule_id="require-port-for-service",
        )
    ).diagnostics
    return finding


def test_port_rows_written_with_consumer_counts_keep_matching() -> None:
    written = _row(
        _missing_port("is typed directly by 12 production classes and has 2 test subclasses and 0 test mock specs")
    )
    current = "is typed directly by production classes and replaced in tests by a subclass or mock spec"

    assert _visible(_missing_port(current), written) == ()
    assert _visible(_missing_port(current, name="RefundClient"), written) != ()


def test_baseline_update_rewrites_an_old_row_in_the_masked_form() -> None:
    written = _duplicate().fingerprint
    budget = baseline.Budget({"cf12666912b023976664a108791d574626a45a4b40e3d2d6ba5291811f03a8ba": 1}, None)

    retained = baseline.within_budget(
        (_duplicate(other="apps/web/src/b.ts:13"),), budget, alternates=baseline_alternates
    )

    assert retained == (_duplicate(other="apps/web/src/b.ts:13"),)
    assert f'"fingerprint": "{written}"' in baseline.render(retained)


def test_guarded_flag_pair_variant_advice_keeps_the_published_fingerprint() -> None:
    published = (
        "`Plan` keeps `email` and `local` as two bools and raises on `self.email and self.local`: the three legal "
        "combinations are one state. Replace both with one Literal or StrEnum field (or a union of frozen state "
        "records) and drop the guard."
    )
    advice = " Because `mailer` depends on `email`, use a discriminated union of one frozen model per state."
    first, second = (
        _report(
            Diagnostic(
                "SARJ739",
                message,
                Severity.ERROR,
                "sarj-python-lint",
                Location("app/plan.py", position=Position(9, 9, 0)),
                rule_id="no-guarded-flag-pair",
            )
        ).diagnostics[0]
        for message in (published, published + advice)
    )
    assert first.fingerprint == second.fingerprint


def test_batch_validation_root_model_advice_keeps_the_published_fingerprint() -> None:
    published = (
        "`Point` is built from positional fields of each `row`; read named rows and validate them once with a "
        "module-level TypeAdapter(list[Point]) so the loop stops re-deriving structure"
    )
    advice = "; or use a named RootModel[list[Row]] whose Row is a NamedTuple with these fields"
    first, second = (
        _report(
            Diagnostic(
                "SARJ494",
                message,
                Severity.ERROR,
                "sarj-python-lint",
                Location("app/points.py", position=Position(9, 9, 0)),
                rule_id="prefer-declarative-batch-validation",
            )
        ).diagnostics[0]
        for message in (published, published + advice)
    )
    assert first.fingerprint == second.fingerprint


def _factory(*peers: str, function: str = "_call", path: str = "tests/test_calls.py") -> Diagnostic:
    (finding,) = _report(
        Diagnostic(
            "SARJ755",
            f"`{function}` privately builds `Call`, like {len(peers)} other test modules "
            f"({', '.join(f'`tests.{peer}`' for peer in peers)}); "
            "keep one shared factory with defaults in test support and import it.",
            Severity.ERROR,
            "sarj-python-lint",
            Location(path),
            rule_id="no-duplicate-test-record-factory",
        )
    ).diagnostics
    return finding


@pytest.mark.parametrize(
    "peers",
    [
        pytest.param(("test_a", "test_b"), id="module-left"),
        pytest.param(("test_a", "test_b", "test_c", "test_d"), id="module-joined"),
        pytest.param(("test_a", "test_b", "test_x"), id="module-renamed"),
    ],
)
def test_a_factory_row_survives_changes_in_other_modules(peers: tuple[str, ...]) -> None:
    accepted = _row(_factory("test_a", "test_b", "test_c"))

    assert _visible(_factory(*peers), accepted) == ()

    other_function = _factory(*peers, function="_other")
    other_module = _factory(*peers, path="tests/test_new.py")
    assert _visible(other_function, accepted) == (other_function,)
    assert _visible(other_module, accepted) == (other_module,)


def test_factory_rows_written_with_peer_modules_keep_matching() -> None:
    written = "f33925d17743f027a5a4b7fae33487f9a5e074bda90a8317027b7d005e795456"

    assert _visible(_factory("test_a", "test_b"), {written: 1}) == ()
    assert _visible(_factory("test_a", "test_b", function="_other"), {written: 1}) != ()


def test_the_factory_fingerprint_stays_as_released() -> None:
    assert (
        _factory("test_a", "test_b").fingerprint == "4afc0cbc97b0fd2d5c3450e7f1455e430789fe53cdb4ab52be1889465664a296"
    )


def _family_member(*stems: str, path: str = "app/order_book_rows.py", prefix: str = "order_book") -> Diagnostic:
    main = f" `{prefix}.py` becomes the package's main module." if prefix in stems else ""
    (finding,) = _report(
        Diagnostic(
            "SARJ722",
            f"`{Path(path).name}` is one of {len(stems)} `{prefix}_*` modules here linked by imports "
            f"({', '.join(f'`{stem}.py`' for stem in stems)}). "
            f"Move them into `{prefix}s/` and drop the prefix from each file name.{main}",
            Severity.ERROR,
            "sarj-python-lint",
            Location(path),
            rule_id="prefer-package-for-module-family",
        )
    ).diagnostics
    return finding


def _loading_copy(count: int, *files: str, path: str = "apps/web/src/app/orders/loading.tsx") -> Diagnostic:
    (finding,) = _report(
        Diagnostic(
            "sarj(no-layout-copy-in-loading)",
            redact_message(
                f"{count} elements in this loading component repeat class lists from {', '.join(files)}. "
                "Extract a shared layout that takes its content as children and render it in both places with "
                "Skeleton children while loading.",
                Path("/repository"),
            ),
            Severity.ERROR,
            "oxlint",
            Location(path),
            rule_id="@sarj/no-layout-copy-in-loading",
        )
    ).diagnostics
    return finding


@pytest.mark.parametrize(
    ("accepted", "current", "elsewhere"),
    [
        pytest.param(
            _family_member("order_book_rows", "order_book_seed", "order_book_store"),
            _family_member("order_book", "order_book_rows", "order_book_seed", "order_book_store"),
            _family_member("order_book_cli", "order_book_rows", "order_book_seed", path="app/order_book_cli.py"),
            id="module-family",
        ),
        pytest.param(
            _loading_copy(5, "page.tsx"),
            _loading_copy(7, "orders-table.tsx", "page.tsx"),
            _loading_copy(5, "page.tsx", path="apps/web/src/app/calls/loading.tsx"),
            id="loading-layout",
        ),
        pytest.param(
            _loading_copy(5, "../(orders)/table.tsx"),
            _loading_copy(6, "../(orders)/table.tsx", "page.tsx"),
            _loading_copy(5, "../(orders)/table.tsx", path="apps/web/src/app/calls/loading.tsx"),
            id="loading-layout-in-a-route-group",
        ),
        pytest.param(
            _loading_copy(40, *(f"components/{'long-name-' * 4}{number}.tsx" for number in range(40))),
            _loading_copy(5, "page.tsx"),
            _loading_copy(5, "page.tsx", path="apps/web/src/app/calls/loading.tsx"),
            id="loading-layout-cut-short",
        ),
    ],
)
def test_a_row_survives_changes_in_the_other_files_it_lists(
    accepted: Diagnostic, current: Diagnostic, elsewhere: Diagnostic
) -> None:
    written = diagnostic_fingerprint(accepted, anchor=accepted.message)

    assert _visible(current, _row(accepted)) == ()
    assert _visible(elsewhere, _row(accepted)) == (elsewhere,)
    assert _visible(accepted, {written: 1}) == ()


def test_another_module_family_in_the_same_file_is_new() -> None:
    accepted = _family_member("order_book_rows", "order_book_seed", "order_book_store")
    other = _family_member("order_book_rows_a", "order_book_rows_b", "order_book_rows", prefix="order_book_rows")

    assert _visible(other, _row(accepted)) == (other,)
