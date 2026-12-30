from pathlib import Path

import pytest

from sarj_iac_lint.rule_base import Diagnostic, Rule
from sarj_iac_lint.rules.require_computed_pod_template_annotations import RequireComputedPodTemplateAnnotations


_ANNOTATED = ', annotations = { "checksum/config" = "abc" }'


@pytest.fixture
def computed_pod_template_annotations_rule() -> Rule:
    return RequireComputedPodTemplateAnnotations()


def _manifest(annotations: str = _ANNOTATED, computed: str = "", kind: str = "Deployment", extra: str = "") -> str:
    return (
        'resource "kubernetes_manifest" "app" {\n'
        "  manifest = {\n"
        '    apiVersion = "apps/v1"\n'
        f'    kind       = "{kind}"\n'
        '    metadata   = { name = "app" }\n'
        "    spec = {\n"
        "      replicas = 2\n"
        f'      template = {{ metadata = {{ labels = {{ app = "app" }}{annotations} }} }}\n'
        "    }\n"
        "  }\n"
        f"{computed}"
        "}\n"
        f"{extra}"
    )


def _findings(rule: Rule, source: str, path: str = "main.tf") -> list[Diagnostic]:
    return rule.check(Path(path), source)


def _lines(rule: Rule, source: str, path: str = "main.tf") -> list[int]:
    return [finding.line for finding in _findings(rule, source, path)]


@pytest.mark.parametrize("kind", ["Deployment", "StatefulSet", "DaemonSet"])
def test_reports_restartable_workload_without_computed_fields(
    computed_pod_template_annotations_rule: Rule, kind: str
) -> None:
    (finding,) = _findings(computed_pod_template_annotations_rule, _manifest(kind=kind))
    assert finding.line == 2
    assert finding.code == "SARJ233"
    assert '"metadata.annotations"' in finding.message
    assert '"metadata.labels"' in finding.message
    assert '"spec.template.metadata.annotations"' in finding.message
    assert "provider defaults" in finding.message


def test_reports_null_computed_fields(computed_pod_template_annotations_rule: Rule) -> None:
    (finding,) = _findings(computed_pod_template_annotations_rule, _manifest(computed="  computed_fields = null\n"))
    assert finding.line == 2
    assert "without computed_fields" in finding.message


@pytest.mark.parametrize(
    ("computed", "expected_missing"),
    [
        pytest.param(
            '["metadata.annotations", "spec.template.metadata.labels"]',
            "metadata.labels, spec.template.metadata.annotations",
            id="misses-template-and-labels",
        ),
        pytest.param(
            '["metadata.annotations", "metadata.labels"]',
            "spec.template.metadata.annotations",
            id="misses-template-only",
        ),
        pytest.param(
            "[]",
            "metadata.annotations, metadata.labels, spec.template.metadata.annotations",
            id="empty-list",
        ),
        pytest.param(
            '["", "metadata.", "metadata.annotations_extra", "spec.template.metadata.annotations_extra"]',
            "metadata.annotations, metadata.labels, spec.template.metadata.annotations",
            id="non-matching-prefixes",
        ),
    ],
)
def test_reports_computed_fields_that_miss_the_template(
    computed_pod_template_annotations_rule: Rule, computed: str, expected_missing: str
) -> None:
    (finding,) = _findings(
        computed_pod_template_annotations_rule, _manifest(computed=f"  computed_fields = {computed}\n")
    )
    assert finding.line == 2
    assert f"omits {expected_missing}" in finding.message
    assert "provider defaults" in finding.message


@pytest.mark.parametrize(
    ("computed", "expected_phrase"),
    [
        pytest.param(
            '["spec.template.metadata.annotations"]',
            "without provider defaults metadata.annotations, metadata.labels",
            id="drops-both-defaults",
        ),
        pytest.param(
            '["metadata.annotations", "spec.template.metadata.annotations"]',
            "without provider default metadata.labels",
            id="drops-metadata-labels",
        ),
        pytest.param(
            '["metadata.labels", "spec.template.metadata.annotations"]',
            "without provider default metadata.annotations",
            id="drops-metadata-annotations",
        ),
        pytest.param(
            '["spec.template.metadata"]',
            "without provider defaults metadata.annotations, metadata.labels",
            id="template-prefix-drops-defaults",
        ),
    ],
)
def test_reports_computed_fields_that_drop_provider_defaults(
    computed_pod_template_annotations_rule: Rule, computed: str, expected_phrase: str
) -> None:
    (finding,) = _findings(
        computed_pod_template_annotations_rule, _manifest(computed=f"  computed_fields = {computed}\n")
    )
    assert finding.line == 2
    assert expected_phrase in finding.message
    assert "replaces the provider defaults" in finding.message


@pytest.mark.parametrize(
    ("computed", "extra"),
    [
        pytest.param(
            "local.fields",
            'locals {\n  fields = ["spec.template.metadata.annotations"]\n}\n',
            id="local-list",
        ),
        pytest.param(
            "[local.pod_annotations]",
            'locals {\n  pod_annotations = "spec.template.metadata.annotations"\n}\n',
            id="local-element",
        ),
        pytest.param(
            'concat(local.base, ["spec.template.metadata.annotations"])',
            'locals {\n  base = ["metadata.annotations"]\n}\n',
            id="concat-local-missing-labels",
        ),
    ],
)
def test_reports_same_file_local_computed_fields_dropping_defaults(
    computed_pod_template_annotations_rule: Rule, computed: str, extra: str
) -> None:
    source = _manifest(computed=f"  computed_fields = {computed}\n", extra=extra)
    assert _lines(computed_pod_template_annotations_rule, source) == [2]


@pytest.mark.parametrize(
    "computed",
    [
        pytest.param('tolist(["spec.template.metadata.annotations"])', id="tolist"),
        pytest.param('toset(["spec.template.metadata.annotations"])', id="toset"),
        pytest.param('distinct(["spec.template.metadata.annotations"])', id="distinct"),
        pytest.param(
            'compact(["metadata.annotations", "spec.template.metadata.annotations", ""])',
            id="compact",
        ),
        pytest.param(
            'compact(["metadata.annotations", "spec.template.metadata.annotations", null])',
            id="compact-null",
        ),
        pytest.param("tolist(null)", id="tolist-null"),
        pytest.param("toset(null)", id="toset-null"),
        pytest.param(
            (
                'var.hpa ? ["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"] '
                ": tolist(null)"
            ),
            id="ternary-else-tolist-null",
        ),
        pytest.param(
            'concat(["metadata.annotations"], var.hpa ? ["spec.template.metadata.annotations", "spec.replicas"] : ["spec.template.metadata.annotations"])',
            id="concat-single-branching",
        ),
        pytest.param(
            'var.hpa ? ["spec.template.metadata.annotations", "spec.replicas"] : ["spec.template.metadata.annotations"]',
            id="ternary-both-bad",
        ),
        pytest.param(
            (
                'var.hpa ? ["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"] '
                ': ["spec.template.metadata.annotations"]'
            ),
            id="ternary-else-bad",
        ),
        pytest.param(
            'var.hpa ? ["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"] : null',
            id="ternary-else-null",
        ),
        pytest.param(
            'var.hpa ? var.custom_fields : ["spec.template.metadata.annotations"]',
            id="ternary-dynamic-and-bad",
        ),
    ],
)
def test_reports_wrapped_and_conditional_computed_fields(
    computed_pod_template_annotations_rule: Rule, computed: str
) -> None:
    assert _lines(computed_pod_template_annotations_rule, _manifest(computed=f"  computed_fields = {computed}\n")) == [
        2
    ]


@pytest.mark.parametrize(
    "computed",
    [
        pytest.param(
            '["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"]',
            id="exact",
        ),
        pytest.param(
            '[\n    "metadata.annotations",\n    "metadata.labels",\n    "spec.template.metadata.annotations",\n  ]',
            id="multiline-trailing-comma",
        ),
        pytest.param('["metadata", "spec.template.metadata.annotations"]', id="metadata-prefix"),
        pytest.param('["metadata", "spec.template.metadata"]', id="both-prefixes"),
        pytest.param('["metadata", "spec.template"]', id="spec-template-prefix"),
        pytest.param('["metadata", "spec"]', id="spec-prefix"),
        pytest.param(
            '["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations", "spec.replicas"]',
            id="extra-entries",
        ),
        pytest.param(
            'tolist(["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"])',
            id="tolist-valid",
        ),
        pytest.param(
            'toset(["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"])',
            id="toset-valid",
        ),
        pytest.param(
            'distinct(["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"])',
            id="distinct-valid",
        ),
        pytest.param(
            'compact(["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations", ""])',
            id="compact-valid",
        ),
        pytest.param(
            'compact(["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations", null])',
            id="compact-null-valid",
        ),
        pytest.param(
            (
                'concat(var.use_prefix ? ["metadata", "spec.template.metadata"] : '
                '["metadata.annotations", "metadata.labels"], '
                'var.use_prefix ? [] : ["spec.template.metadata.annotations"])'
            ),
            id="concat-correlated-ternaries",
        ),
        pytest.param(
            (
                'var.hpa ? ["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations", '
                '"spec.replicas"] : ["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"]'
            ),
            id="ternary-both-good",
        ),
        pytest.param(
            'true ? ["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"] : []',
            id="ternary-literal-true",
        ),
        pytest.param(
            'false ? [] : ["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"]',
            id="ternary-literal-false",
        ),
        pytest.param(
            'var.hpa ? var.custom_fields : ["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"]',
            id="ternary-dynamic-and-good",
        ),
        pytest.param("local.computed_fields", id="unresolved-local"),
        pytest.param("var.computed_fields", id="variable"),
        pytest.param('concat(var.defaults, ["spec.template.metadata.annotations"])', id="non-list-call"),
        pytest.param('[var.extra, "spec.template.metadata.annotations"]', id="dynamic-list-element"),
    ],
)
def test_accepts_covered_or_unresolved_computed_fields(
    computed_pod_template_annotations_rule: Rule, computed: str
) -> None:
    assert _lines(computed_pod_template_annotations_rule, _manifest(computed=f"  computed_fields = {computed}\n")) == []


@pytest.mark.parametrize(
    ("computed", "extra"),
    [
        pytest.param(
            "local.fields",
            'locals {\n  fields = ["metadata.annotations", "metadata.labels", "spec.template.metadata.annotations"]\n}\n',
            id="local-list",
        ),
        pytest.param(
            "[local.meta, local.pod]",
            'locals {\n  meta = "metadata"\n  pod  = "spec.template.metadata.annotations"\n}\n',
            id="local-elements",
        ),
        pytest.param(
            'concat(local.base, ["spec.template.metadata.annotations"])',
            'locals {\n  base = ["metadata.annotations", "metadata.labels"]\n}\n',
            id="concat-local-valid",
        ),
    ],
)
def test_accepts_same_file_local_computed_fields_covering_all_paths(
    computed_pod_template_annotations_rule: Rule, computed: str, extra: str
) -> None:
    source = _manifest(computed=f"  computed_fields = {computed}\n", extra=extra)
    assert _lines(computed_pod_template_annotations_rule, source) == []


@pytest.mark.parametrize(
    ("annotations", "kind"),
    [
        pytest.param("", "Deployment", id="no-annotations"),
        pytest.param(", annotations = null", "Deployment", id="null-annotations"),
        pytest.param(_ANNOTATED, "Job", id="not-restartable"),
        pytest.param(_ANNOTATED, "${var.kind}", id="unresolved-kind"),
    ],
)
def test_accepts_manifests_without_restartable_annotations(
    computed_pod_template_annotations_rule: Rule, annotations: str, kind: str
) -> None:
    assert _lines(computed_pod_template_annotations_rule, _manifest(annotations, kind=kind)) == []


@pytest.mark.parametrize(
    "computed",
    [
        pytest.param(
            (
                'var.pod_annotations != null ? ["metadata.annotations", "metadata.labels", '
                '"spec.template.metadata.annotations"] : null'
            ),
            id="nullable-annotations-ternary-null",
        ),
        pytest.param(
            (
                'var.pod_annotations != null ? ["metadata.annotations", "metadata.labels", '
                '"spec.template.metadata.annotations"] : ["metadata.annotations", "metadata.labels"]'
            ),
            id="nullable-annotations-ternary-defaults",
        ),
    ],
)
def test_accepts_conditional_computed_fields_for_nullable_annotations(
    computed_pod_template_annotations_rule: Rule, computed: str
) -> None:
    source = _manifest(annotations=", annotations = var.pod_annotations", computed=f"  computed_fields = {computed}\n")
    assert _lines(computed_pod_template_annotations_rule, source) == []


@pytest.mark.parametrize(
    "computed",
    [
        pytest.param(
            'var.pod_annotations != null ? ["spec.template.metadata.annotations"] : null',
            id="nullable-annotations-drops-defaults",
        ),
        pytest.param(
            (
                'var.pod_annotations != null ? ["metadata.annotations", "metadata.labels", '
                '"spec.template.metadata.annotations"] : []'
            ),
            id="nullable-annotations-empty-else",
        ),
    ],
)
def test_reports_nullable_annotations_when_branch_drops_defaults(
    computed_pod_template_annotations_rule: Rule, computed: str
) -> None:
    source = _manifest(annotations=", annotations = var.pod_annotations", computed=f"  computed_fields = {computed}\n")
    assert _lines(computed_pod_template_annotations_rule, source) == [2]


def test_ignores_unresolved_manifests_and_other_files(computed_pod_template_annotations_rule: Rule) -> None:
    assert (
        _lines(
            computed_pod_template_annotations_rule,
            'resource "kubernetes_manifest" "app" {\n  manifest = yamldecode(file("app.yaml"))\n}\n',
        )
        == []
    )
    assert _lines(computed_pod_template_annotations_rule, _manifest(), "main.tfvars") == []
    assert _lines(computed_pod_template_annotations_rule, _manifest()[:-3]) == []
