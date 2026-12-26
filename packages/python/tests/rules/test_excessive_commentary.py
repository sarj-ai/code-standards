import ast
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules.excessive_commentary import ExcessiveCommentary


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import RuleExample


_PUBLIC_EXAMPLES = ExcessiveCommentary.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(ExcessiveCommentary().check(Path(example.focus_path), example.focus_source)) == example.expected_count


@pytest.mark.parametrize(
    ("source", "expected_lines"),
    [
        ('"""A module with documentation."""\nvalue = "plain"\n', []),
        ('value = "#"\n', []),
        ('value = "#"  # Reports real comments beside string data.\n', [1]),
    ],
)
def test_only_python_comment_tokens_can_produce_findings(source: str, expected_lines: list[int]) -> None:
    findings = ExcessiveCommentary().check(Path("app.py"), source)
    assert [finding.line for finding in findings] == expected_lines


def test_original_activation_rationale_is_not_mechanically_proven_noise_requires_a_concise_contract() -> None:
    source = """def reasons_not_to_activate():
    # Everything standing between this integration and being usable.
    # Returns all the reasons rather than the first failure.
    # Someone activating a half-built integration wants the complete list.
    # That avoids discovering one problem per round trip.
    reasons = []
    reasons.extend(integration_reasons())
    reasons.extend(endpoint_reasons())
    reasons.extend(action_reasons())
    return reasons
"""
    assert len(ExcessiveCommentary().check(Path("activation.py"), source)) == 1


@pytest.mark.parametrize(
    ("path", "source"),
    [
        ("generated/client.py", "\n".join(f"# Narrative implementation sentence number {i}." for i in range(8))),
        ("app.py", "# noqa: explanation one two three four five six seven eight\nvalue = 1\n"),
        (
            "tests/test_app.py",
            "# First constraint.\n# Keep the fallback mode until the upstream migration completes.\nvalue = 1\n",
        ),
    ],
)
def test_owned_exclusions_do_not_report(path: str, source: str) -> None:
    assert ExcessiveCommentary().check(Path(path), source) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            (
                "# Keep `traceparent` because RFC-812 requires propagation.\n"
                "# The timeout is 10 ms.\n"
                "# The client reads wire_value.\n"
                "# Remove this with API-901.\nvalue = 1\n"
            ),
            1,
        ),
        (
            (
                "# Keep this ordering because cleanup can outlive the command.\n"
                "# Otherwise a background task can retain the temporary directory.\n"
                "# The cleanup must never mask the command outcome.\n"
                "# This invariant also prevents a retry race.\nvalue = 1\n"
            ),
            1,
        ),
    ],
)
def test_constraints_and_references_keep_the_explicit_budget(source: str, expected: int) -> None:
    assert len(ExcessiveCommentary().check(Path("app.py"), source)) == expected


def test_three_extends_are_not_a_comment_or_comprehension_violation() -> None:
    source = """reasons = []
reasons.extend(integration_reasons())
reasons.extend(endpoint_reasons())
reasons.extend(action_reasons())
"""
    assert ExcessiveCommentary().check(Path("activation.py"), source) == []


def test_long_prose_without_corresponding_action_names_is_not_proven_noise_requires_a_concise_contract() -> None:
    source = """def render_response():
    # This paragraph describes several nearby implementation choices in detail.
    # It has enough words and lines to exceed the general prose budget used here.
    # Mature projects sometimes retain such context while a subsystem is evolving.
    # The paragraph describes another ordinary step before building the response.
    response = build_response()
    return response
"""
    assert len(ExcessiveCommentary().check(Path("response.py"), source)) == 1


def test_empty_collection_does_not_prove_ownership_of_the_paragraph_requires_a_concise_contract() -> None:
    source = """def collect_items():
    # This paragraph describes several nearby implementation choices in detail.
    # It has enough words and lines to exceed the general prose budget used here.
    # An empty collection alone does not prove that the prose narrates accumulation.
    # Require repeated adjacent mutation calls to keep the warning high confidence.
    items = []
    return load_items(items)
"""
    assert len(ExcessiveCommentary().check(Path("items.py"), source)) == 1


def test_protocol_shape_and_rejection_contract_is_not_proven_noise_requires_a_concise_contract() -> None:
    source = """def authentication_methods(payload):
    # Inspect this field only when the selected identity provider uses it.
    # Its value contains the RFC 8176 method names as a list of strings.
    # Another shape indicates an invalid provider response and causes rejection.
    # The validator rejects malformed data instead of interpreting it as absent.
    methods = payload.get("methods")
    return methods
"""
    assert len(ExcessiveCommentary().check(Path("app.py"), source)) == 1


def test_concise_protocol_constraint_is_reported_in_production_but_budgeted_in_tests() -> None:
    source = '# RFC 8176 defines these method identifiers.\n# Keep unknown identifiers opaque at this boundary.\nmethods = payload["methods"]\n'
    assert len(ExcessiveCommentary().check(Path("app.py"), source)) == 1
    assert ExcessiveCommentary().check(Path("tests/support.py"), source) == []


def test_constraint_before_accumulation_is_preserved_requires_a_concise_contract() -> None:
    source = """def reasons():
    # Collect every failure because the caller presents the complete set.
    # Otherwise a retry reveals only the next missing prerequisite each time.
    # The operator needs every failed prerequisite from the same observed state.
    # Keep the returned order stable while the caller repairs those prerequisites.
    failures = []
    failures.extend(connection_failures())
    failures.extend(configuration_failures())
    return failures
"""
    assert len(ExcessiveCommentary().check(Path("app.py"), source)) == 1


_COMMENT_BLOCKS = (
    (
        "narration",
        "Build the complete response from the supplied input values.\nThen collect the selected fields and prepare the response values.\nFinally return the completed response to the original caller.",
        1,
    ),
    (
        "walkthrough",
        "Start by collecting the available values for this operation.\nNext convert the selected values into the expected response shape.\nThe following expression then returns those values to its caller.",
        1,
    ),
    (
        "reason",
        "Keep this copy because the downstream client retains its input.\nThe caller can modify its original values after this operation.\nA shared reference would then alter the pending response contents.",
        1,
    ),
    (
        "reference",
        "The upstream wire contract is defined by RFC-8176.\nThe registered vocabulary distinguishes a verified factor from a password.\nChanging this decision requires coordinating the issuer and its consumers.",
        1,
    ),
    (
        "directive",
        "pragma: no cover\nThis branch represents an integration failure during application startup.\nThe integration harness owns this externally triggered recovery path.",
        1,
    ),
)
_COMMENT_CONTEXTS = (
    ("module", "{block}value = build_response()\n", ""),
    ("function", "def render():\n{block}    value = build_response()\n", "    "),
    ("async", "async def render():\n{block}    value = build_response()\n", "    "),
    ("test", "def test_render():\n{block}    value = build_response()\n", "    "),
    ("method", "class Renderer:\n    def render(self):\n{block}        value = build_response()\n", "        "),
    ("loop", "for item in items:\n{block}    value = build_response()\n", "    "),
    ("branch", "if ready:\n{block}    value = build_response()\n", "    "),
    ("context", "with resource():\n{block}    value = build_response()\n", "    "),
    ("nested", "def outer():\n    def render():\n{block}        value = build_response()\n", "        "),
    ("generated", "# Generated by protoc. Do not edit.\n{block}value = build_response()\n", ""),
)


@pytest.fixture
def commentary_rule() -> ExcessiveCommentary:
    return ExcessiveCommentary()


@pytest.mark.parametrize(("kind", "text", "expected"), _COMMENT_BLOCKS, ids=[case[0] for case in _COMMENT_BLOCKS])
@pytest.mark.parametrize(
    ("context", "template", "indent"), _COMMENT_CONTEXTS, ids=[case[0] for case in _COMMENT_CONTEXTS]
)
def test_prose_budget_applies_across_owners(
    *,
    commentary_rule: ExcessiveCommentary,
    kind: str,
    text: str,
    expected: int,
    context: str,
    template: str,
    indent: str,
) -> None:
    block = "".join(indent + "# " + line + "\n" for line in text.splitlines())
    findings = commentary_rule.check(Path("app/response.py"), template.format(block=block))
    assert len(findings) == (0 if context == "generated" else expected), kind


@pytest.mark.parametrize(("parameters", "expected"), [("", 1), ("list", 0)])
def test_accumulation_proof_depends_on_the_actual_collection_binding(
    commentary_rule: ExcessiveCommentary, parameters: str, expected: int
) -> None:
    source = (
        f"def collect({parameters}):\n"
        "    # Collect current account profile activation reasons\n"
        "    # Collect current endpoint profile activation reasons\n"
        "    result = list()\n"
        "    result.extend(collect_current_account_profile_activation_reasons())\n"
        "    result.extend(collect_current_endpoint_profile_activation_reasons())\n"
        "    return result\n"
    )
    assert len(commentary_rule.check(Path("tests/support.py"), source)) == expected


def test_two_line_generic_walkthrough_is_reported_without_a_fix() -> None:
    source = (
        "def prepare():\n"
        "    # The sequence selects the allowed values from the supplied input.\n"
        "    # Then it builds the response and returns the available result.\n"
        "    values = selected_values()\n"
        "    return build_response(values)\n"
    )
    assert len(ExcessiveCommentary().check(Path("service.py"), source)) == 1
    assert fix_source(Path("service.py"), source, rule_ids=["excessive-commentary"]) == source


def test_two_line_hidden_constraint_is_reported_in_production_and_budgeted_in_tests() -> None:
    source = (
        "# Preserve this ordering because the receiver retains the first reference.\n"
        "# Otherwise a subsequent mutation changes the pending request after validation.\n"
        "send_request()\n"
    )
    assert len(ExcessiveCommentary().check(Path("service.py"), source)) == 1
    assert ExcessiveCommentary().check(Path("tests/support.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("# None means the miss was already enqueued.\nvalue = 1\n", id="concise-standalone"),
        pytest.param("# TODO(API-812): remove the adapter.\nvalue = 1\n", id="tracked-todo"),
        pytest.param("value = 1  # Seconds.\n", id="concise-inline"),
        pytest.param("value = 1  # see noqa: E501\n", id="prose-before-directive"),
        pytest.param("value = 1  # ty: ignore this branch\n", id="ty-prose"),
        pytest.param("value = 1  # ty: checked by hand\n", id="ty-label"),
        pytest.param("value = 1  # ty: ignore[]\n", id="ty-without-rule"),
        pytest.param("value = 1  # ty: ignore[all of these]\n", id="ty-prose-in-brackets"),
        pytest.param("value = 1  # TY: ignore[call-arg]\n", id="ty-wrong-case"),
        pytest.param("value = 1  # gitleaks: allow\n", id="gitleaks-with-space"),
        pytest.param("value = 1  # gitleaks:allowed\n", id="gitleaks-longer-word"),
        pytest.param("value = 1  # gitleaks reports this\n", id="gitleaks-prose"),
    ],
)
def test_every_ordinary_production_comment_is_reported(source: str) -> None:
    assert len(ExcessiveCommentary().check(Path("app/service.py"), source)) == 1


@pytest.mark.parametrize(
    "comment",
    [
        "ty: ignore[unresolved-attribute]",
        "ty:ignore[unresolved-attribute, invalid-argument-type]",
        "ty: ignore[unresolved-attribute] -- vendor 2.1 stubs omit value",
        "gitleaks:allow",
        "gitleaks:allow -- documentation key",
    ],
)
def test_ty_and_gitleaks_directives_are_not_comments(comment: str) -> None:
    source = f"value = vendor.value  # {comment}\n# {comment}\nother = 1\n"
    assert ExcessiveCommentary().check(Path("app/service.py"), source) == []


_CASES = (
    pytest.param(
        """
        # A quoted numeric value can still contain a private account identifier.
        # Diagnostic publication is broader than access to the original settings.
        printable_tags = frozenset({"boolean", "number", "null"})
        """,
        id="source-quoting-and-log-publication",
    ),
    pytest.param(
        """
        def conflicts(environments):
            # Later conflicts in one environment share the first conflict's cause.
            # One diagnostic gives the operator the same repair without duplicate reports.
            seen = set()
            return collect_conflicts(environments, seen)
        """,
        id="one-cause-one-diagnostic",
    ),
    pytest.param(
        """
        def suppressions(codes):
            # The advisory route check owns the overlapping annotation diagnosis.
            # Emitting its blocking twin would defeat the staged severity policy.
            return route_suppressions(codes) if "route-policy" in codes else set()
        """,
        id="cross-rule-severity-ownership",
    ),
    pytest.param(
        """
        def supplied_replacement(arguments):
            # The second positional argument supplies the replacement in this signature.
            # A starred argument leaves its position unknown to local syntax analysis.
            return len(arguments) > 1 and not contains_starred(arguments)
        """,
        id="external-positional-parameter-contract",
    ),
    pytest.param(
        """
        # The preview directive takes a rule name while the older directive takes a code.
        # These spellings select the same local restriction through two parser interfaces.
        selectors = frozenset({"R102", "BANNED-API"})
        """,
        id="upstream-selector-syntaxes",
    ),
    pytest.param(
        """
        def frozen(values):
            # Conflicting configuration channels have framework-defined effective precedence.
            # A local literal proof accepts agreement and leaves conflicts to that framework.
            return values == {True}
        """,
        id="framework-configuration-precedence",
    ),
    pytest.param(
        """
        def owned_field(nested):
            # A base class can supply model fields absent from this source file.
            # A base-less helper is the only deterministic local ownership mistake here.
            return None if nested.bases else direct_field(nested)
        """,
        id="unavailable-inherited-fields",
    ),
    pytest.param(
        """
        def test_key(container, asynchronous, signature, decorators):
            # Identical bodies can execute under different fixtures and decorator policies.
            # These identity components keep those tests in separate duplicate groups.
            return container, asynchronous, signature, decorators
        """,
        id="test-identity-versus-body-equivalence",
    ),
    pytest.param(
        """
        # A composition test exercises adapter wiring with its external adapters stubbed.
        # Counting those stubs as ordinary isolation mocks misidentifies the test's purpose.
        composition_names = frozenset({"bootstrap", "lifespan", "wiring"})
        """,
        id="composition-root-test-exception",
    ),
    pytest.param(
        """
        def replace_addition(parts):
            # Reflected addition on expression objects can construct an expression tree.
            # A string literal beside such an object does not establish formatting equivalence.
            return all(is_known_string(part) for part in parts)
        """,
        id="reflected-operator-semantics",
    ),
    pytest.param(
        """
        def update_role(previous, current):
            # Equivalent redeclarations retain the earlier diagnostic's authored source anchor.
            # Replacing that anchor would also change which local suppression owns the finding.
            return previous if equivalent(previous, current) else current
        """,
        id="diagnostic-anchor-and-exact-suppression",
    ),
    pytest.param(
        """
        # Single-character comparisons on scanner variables consume an open character stream.
        # Their vocabulary is not a closed application state suitable for enumeration.
        scanner_names = frozenset({"character", "glyph", "token"})
        """,
        id="tokenizer-versus-enum-domain",
    ),
    pytest.param(
        """
        def child_scope(node):
            # Comprehension targets shadow matching names in the surrounding function scope.
            # Merging their comparisons would combine variables that have distinct bindings.
            return {target: [] for target in bound_targets(node)}
        """,
        id="comprehension-binding-scope",
    ),
    pytest.param(
        """
        def class_effects(statement, inherited):
            # A class body executes immediately while its own names remain class-local.
            # Writes through an imported provider still affect decorators evaluated afterward.
            return decorators_after(statement.body, inherited).modified
        """,
        id="class-execution-and-imported-provider-effects",
    ),
    pytest.param(
        """
        def class_loads(node):
            # Class namespaces and closures used by their methods have different name lookup.
            # Flattening those bodies into the surrounding function merges unrelated bindings.
            return loads_in(node.bases, node.decorator_list)
        """,
        id="class-namespace-versus-method-closure",
    ),
    pytest.param(
        """
        def analyze(operations, jobs):
            # Multiple outer operations share one pool and use serial inner analyzers.
            # A single outer operation can spend the complete budget inside its analyzer.
            with pool(jobs) as workers:
                return list(workers.map(run_serial, operations))
        """,
        id="nested-worker-budget-boundary",
    ),
    pytest.param(
        """
        def nested_configs(selected, plan):
            # At this phase the strict config exists or is already a planned sync target.
            # Nested config checks apply only to an analyzer selected for this adoption.
            return report_nested(plan) if "analyzer" in selected else []
        """,
        id="scaffold-phase-precondition",
    ),
    pytest.param(
        """
        def insert(source, offset, value):
            # A source splice retains comments already attached to the authored array.
            # Unrelated policy tables and their exact capped exceptions retain their text too.
            return source[:offset] + value + source[offset:]
        """,
        id="lossless-configuration-edit",
    ),
    pytest.param(
        """
        def build_substitutions(source):
            # A doubled dollar escapes build substitution before shell parsing begins.
            # Shell quote characters cannot protect a single dollar from that earlier stage.
            return find_substitutions(source.replace("$$", ""))
        """,
        id="build-time-versus-shell-expansion",
    ),
    pytest.param(
        """
        def generated_separator(original_line, projected_suffix):
            # An empty optional argument can leave a generated trailing command separator.
            # Authored whitespace retains its native formatting diagnosis rather than this exemption.
            return bool(projected_suffix) and not original_line.endswith((" ", "\\t"))
        """,
        id="authored-versus-projected-whitespace",
    ),
    pytest.param(
        """
        def eligible_anchor(node):
            # The upstream analyzer establishes unusedness; this filter establishes local ownership.
            # Methods, decorators and framework callbacks retain their external invocation contracts.
            return is_module_helper(node) and not node.decorators
        """,
        id="upstream-diagnostic-proof-ownership",
    ),
    pytest.param(
        """
        def accepted(report):
            # The pinned compact protocol can include warnings even with warnings disabled.
            # Filtering follows complete report validation so discarded entries still get checked.
            validate_report(report)
            return [entry for entry in report.entries if entry.level != "warning"]
        """,
        id="pinned-protocol-and-validation-order",
    ),
    pytest.param(
        """
        def primary_location(raw_locations):
            # Every upstream location is validated even though one diagnostic is emitted.
            # Selecting the first raw location early would leave later locations unchecked.
            locations = tuple(validate_location(item) for item in raw_locations)
            return locations[0]
        """,
        id="validate-all-before-primary-selection",
    ),
    pytest.param(
        """
        def initial_publication(previous, runner):
            # An initial release has no earlier manifest in an otherwise valid tree.
            # A transport failure or invalid revision is not evidence of that absence.
            return not runner.list_tree(previous).strip()
        """,
        id="valid-absence-versus-history-failure",
    ),
    pytest.param(
        """
        def verify(prepare, checks):
            # Preparation can format files that independent verification commands later read.
            # Starting those readers first would give them an inconsistent candidate tree.
            prepare()
            return parallel_checks(checks)
        """,
        id="preparation-before-concurrent-readers",
    ),
    pytest.param(
        """
        # Sandbox observations showed the transfer pending at one second and ready at five.
        # These delays cover that transition with a bounded total polling window.
        poll_delays = (2.0, 1.0, 1.0, 2.0)
        """,
        id="observed-remote-polling-timing",
    ),
    pytest.param(
        """
        # The remote sandbox committed an operation after its advertised acceptance window.
        # The local margin prevents sending a late request that the backend still accepts.
        acceptance_margin = 5
        """,
        id="late-accept-side-effect-safety",
    ),
    pytest.param(
        """
        # The first code denotes an asset the customer does not currently hold.
        # The second denotes an asset record the provider can no longer locate.
        missing_asset_codes = frozenset({Error.REFUSED, Error.NOT_FOUND})
        """,
        id="external-error-code-meanings",
    ),
    pytest.param(
        """
        def offered(item):
            # An expired remote offer can retain the same waiting status as a live offer.
            # Its remaining window supplies the additional evidence needed for acceptance.
            return item.status == "waiting" and item.seconds_left > 0
        """,
        id="nominal-status-versus-effective-expiry",
    ),
    pytest.param(
        """
        async def reconcile(client, request):
            # A lost response can follow a successful remote write of the requested record.
            # The listing settles that uncertainty without issuing another side effect.
            return await client.find_created(request.key)
        """,
        id="uncertain-remote-write-reconciliation",
    ),
    pytest.param(
        """
        def refusal(listing, outcome):
            # A duplicate submission can encounter refusal after its first write succeeded.
            # An unread listing therefore proves neither absence nor a safe final refusal.
            return UNKNOWN if listing is None else outcome
        """,
        id="idempotent-refusal-and-unread-list",
    ),
    pytest.param(
        """
        def highest_maximum(rates, amount):
            # The caller has excluded amounts below every minimum and every eligible rate failed.
            # Each remaining rate consequently has a finite maximum below this amount.
            return max(rate.maximum for rate in rates if rate.minimum <= amount)
        """,
        id="nonlocal-proof-of-finite-maxima",
    ),
)


@pytest.mark.parametrize("source", _CASES)
def test_technical_facts_are_reported_without_a_fix(source: str) -> None:
    source = dedent(source)
    ast.parse(source)
    path = Path("app/service.py")
    assert len(ExcessiveCommentary().check(path, source)) == 1
    assert fix_source(path, source, rule_ids=["excessive-commentary"]) == source


def test_long_operational_rationale_is_not_duplicate_narration_requires_a_concise_contract() -> None:
    source = (
        "# Keep this lease alive until the server has acknowledged the replacement. A timeout means\n"
        "# the client cannot distinguish a rejected write from an accepted write whose response was\n"
        "# lost. Releasing the lease would let another worker issue the same operation twice.\n"
        "# Retain the original request identity until the server returns a definitive result;\n"
        "# cancellation must follow that same recovery path to preserve exactly-once ownership.\n"
        "result = replace_lease()\n"
    )
    assert len(ExcessiveCommentary().check(Path("app/lease.py"), source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "# One constraint.\n# Another constraint.\n# A third constraint.\nrun()\n",
        "# One constraint.\n\n# Another constraint.\n\n# A third constraint.\nrun()\n",
        "# " + "word " * 41 + "\nrun()\n",
        "value = 1 # " + "word " * 41 + "\n",
        "# ruff: noqa: E501\n# First constraint.\n# Second constraint.\n# Third constraint.\nrun()\n",
    ],
)
def test_explicit_comment_budget_rejects_long_prose_without_deleting_it(source: str) -> None:
    findings = ExcessiveCommentary().check(Path("app.py"), source)
    assert len(findings) == 1
    assert fix_source(Path("app.py"), source, rule_ids=["excessive-commentary"]) == source


@pytest.mark.parametrize(
    "source",
    [
        "#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\nvalue = 1\n",
        "value = vendor.value  # type: ignore[attr-defined] -- vendor 2.1 stubs omit value\n",
        "value = vendor.value  # basedpyright: ignore[reportAttributeAccessIssue] -- vendor 2.1 stubs omit value\n",
        "value = 1  # sarj-noqa: SARJ434 -- generated wire constant\n",
        "# fmt: off\nmatrix = [1, 0,\n          0, 1]\n# fmt: on\n",
        "if ready:  # pragma: no cover\n    run()\n",
        'context.add("exten")  # codespell:ignore exten\n',
        "#\nvalue = 1\n",
        "# /// script\n# requires-python = '>=3.14'\n# dependencies = []\n# [tool.config]\n# enabled = true\n# ///\nvalue = 1\n",
        'text = "# first\\n# second\\n# third"\n',
        "# SPDX-License-Identifier: MIT\n# Copyright Example\n# Licensed under the MIT license.\nvalue = 1\n",
    ],
)
def test_machine_metadata_licenses_and_string_data_are_not_commentary(source: str) -> None:
    assert ExcessiveCommentary().check(Path("app.py"), source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "# ! First explanation.\n# ! Second explanation.\n# ! Third explanation.\nrun()\n", id="fake-shebangs"
        ),
        pytest.param(
            "# Inspect license metadata.\n# Keep another setting.\n# Read a third setting.\nrun()\n",
            id="license-word-is-not-a-notice",
        ),
    ],
)
def test_words_alone_do_not_establish_machine_or_legal_exemptions(source: str) -> None:
    assert len(ExcessiveCommentary().check(Path("app.py"), source)) == 1


def test_findings_span_to_the_statement_the_comment_annotates() -> None:
    source = dedent(
        """\
        # module note
        class Settings:
            # field note
            timeout = 5

            def load(self):
                # method note
                value = read()

                def inner():
                    # inner note
                    return value

                return inner
        """
    )

    spans = {(item.line, item.end_line) for item in ExcessiveCommentary().check(Path("app.py"), source)}

    assert spans == {(1, None), (3, None), (7, 8), (11, 12)}
