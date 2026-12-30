from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_iac_lint._hcl import (
    call_arguments,
    comma_parts,
    literal_string,
    object_members,
    tokens,
    top_level_ternary,
)
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
)
from sarj_iac_lint.rules._literal_policy import (
    balanced_blocks,
    group_body,
    local_collections,
    resolve_local_tokens,
    static_string,
)


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from sarj_iac_lint._hcl import Attribute, TernaryParts

_RESTARTABLE = frozenset({"Deployment", "StatefulSet", "DaemonSet"})
_PATH = ("spec", "template", "metadata", "annotations")
_POD_TEMPLATE_ANNOTATIONS = ".".join(_PATH)
_PROVIDER_DEFAULTS = ("metadata.annotations", "metadata.labels")
_REQUIRED_FIELDS = (*_PROVIDER_DEFAULTS, _POD_TEMPLATE_ANNOTATIONS)
_NULL_PRESERVING_WRAPPERS = frozenset({"tolist", "toset"})
_MAX_EXPRESSIONS = 32


class _Outcomes(NamedTuple):
    items: tuple[tuple[str, ...] | None, ...]
    branched: bool = False


def _manifest(annotations: str, computed: str = "") -> str:
    return (
        'resource "kubernetes_manifest" "app" {\n'
        "  manifest = {\n"
        '    apiVersion = "apps/v1"\n'
        '    kind       = "Deployment"\n'
        '    metadata   = { name = "app", namespace = "app" }\n'
        "    spec = {\n"
        "      template = {\n"
        f'        metadata = {{ labels = {{ app = "app" }}{annotations} }}\n'
        "      }\n"
        "    }\n"
        "  }\n"
        f"{computed}"
        "}\n"
    )


@final
class RequireComputedPodTemplateAnnotations(Rule):
    id = "require-computed-pod-template-annotations"
    code = "SARJ233"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.ERROR,
        summary=(
            "A kubernetes_manifest workload that sets pod-template annotations must list them in computed_fields "
            "while keeping the provider defaults."
        ),
        rationale=(
            "`kubectl rollout restart` adds `kubectl.kubernetes.io/restartedAt` to the pod template. When the "
            "manifest sets pod-template annotations and `computed_fields` does not cover them, every later apply "
            'fails with "Provider produced inconsistent result after apply" until the annotation is removed by hand. '
            "Setting `computed_fields` also replaces the Kubernetes provider's defaults (`metadata.annotations` and "
            "`metadata.labels`), so omitting them causes drift on controller-managed metadata such as "
            "`deployment.kubernetes.io/revision`."
        ),
        remediation=(
            'Add `computed_fields = ["metadata.annotations", "metadata.labels", '
            '"spec.template.metadata.annotations"]`; setting the field replaces the provider defaults, so keep them.'
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only a `manifest` written as an object literal with a literal `kind` of Deployment, StatefulSet or "
                "DaemonSet is checked; a manifest from a local, `yamldecode` or `each.value` is not resolved."
            ),
            (
                "Only static `computed_fields` list literals, same-file locals, `concat`/`tolist`/`toset`/`distinct`/"
                "`compact` calls over them, and conditional branches are checked; other dynamic expressions are "
                "accepted."
            ),
        ),
        examples={
            "annotations-not-computed": RuleExample(
                title="A Deployment manifest sets pod-template annotations without computed_fields",
                outcome=ExampleOutcome.MATCH,
                files={"main.tf": _manifest(', annotations = { "checksum/config" = "abc" }')},
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "annotations-computed": RuleExample(
                title="computed_fields covers the pod-template annotations and provider defaults",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": _manifest(
                        ', annotations = { "checksum/config" = "abc" }',
                        '  computed_fields = ["metadata.annotations", "metadata.labels", '
                        '"spec.template.metadata.annotations"]\n',
                    )
                },
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
            "defaults-dropped": RuleExample(
                title="computed_fields covers pod-template annotations but drops the provider defaults",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": _manifest(
                        ', annotations = { "checksum/config" = "abc" }',
                        '  computed_fields = ["spec.template.metadata.annotations"]\n',
                    )
                },
                scenario="provider-defaults",
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "defaults-covered-by-prefix": RuleExample(
                title="computed_fields covers the provider defaults through the metadata prefix",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": _manifest(
                        ', annotations = { "checksum/config" = "abc" }',
                        '  computed_fields = ["metadata", "spec.template.metadata.annotations"]\n',
                    )
                },
                scenario="provider-defaults",
                focus_path="main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        if path.suffix.lower() != ".tf" or "kubernetes_manifest" not in source:
            return []
        try:
            top = balanced_blocks(source)
        except ValueError:
            return []
        local_values = local_collections(top)
        findings: list[Diagnostic] = []
        for block in top:
            manifest = (
                block.attribute("manifest")
                if (block.type, *block.labels[:1]) == ("resource", "kubernetes_manifest")
                else None
            )
            members = object_members(tokens(manifest.value)) if manifest is not None else None
            kind = literal_string(" ".join(members.get("kind", ()))) if members is not None else None
            annotations = _annotations_value(members) if members is not None else None
            if manifest is None or members is None or kind not in _RESTARTABLE or annotations is None:
                continue
            resolved_annotations = resolve_local_tokens(annotations, local_values)
            if resolved_annotations == ("null",):
                continue
            annotations_always_set = (
                resolved_annotations is not None and object_members(resolved_annotations) is not None
            )
            message = _diagnostic_message(
                kind,
                block.attribute("computed_fields"),
                local_values,
                annotations_always_set=annotations_always_set,
            )
            if message is None:
                continue
            findings.append(Diagnostic(path, manifest.line, manifest.col, self.code, message))
        return findings


def _annotations_value(members: dict[str, tuple[str, ...]]) -> tuple[str, ...] | None:
    current: dict[str, tuple[str, ...]] | None = members
    for key in _PATH:
        if current is None or key not in current:
            return None
        if key == _PATH[-1]:
            return current[key]
        current = object_members(current[key])
    return None


def _diagnostic_message(
    kind: str,
    computed: Attribute | None,
    local_values: Mapping[str, str],
    *,
    annotations_always_set: bool,
) -> str | None:
    if computed is None:
        return _missing_attribute_message(kind)
    outcomes = _computed_field_outcomes(tokens(computed.value), local_values)
    if not annotations_always_set and outcomes.branched and _covers_conditionally(outcomes.items):
        return None
    for outcome in outcomes.items:
        if outcome is None:
            return _missing_attribute_message(kind)
        missing = tuple(field for field in _REQUIRED_FIELDS if not _covers(outcome, field))
        if missing:
            return _missing_fields_message(kind, missing)
    return None


def _covers_conditionally(items: tuple[tuple[str, ...] | None, ...]) -> bool:
    has_full = any(
        outcome is not None and all(_covers(outcome, field) for field in _REQUIRED_FIELDS) for outcome in items
    )
    return has_full and all(
        outcome is None or all(_covers(outcome, field) for field in _PROVIDER_DEFAULTS) for outcome in items
    )


def _missing_fields_message(kind: str, missing: tuple[str, ...]) -> str:
    missing_list = ", ".join(missing)
    if _POD_TEMPLATE_ANNOTATIONS not in missing:
        noun = "provider default" if len(missing) == 1 else "provider defaults"
        return (
            f"{kind} sets computed_fields without {noun} {missing_list}; setting computed_fields replaces the "
            'provider defaults, so keep "metadata.annotations", "metadata.labels", and '
            '"spec.template.metadata.annotations"'
        )
    return (
        f"{kind} sets pod-template annotations but computed_fields omits {missing_list}, so a kubectl rollout "
        'restart fails every apply; keep "metadata.annotations", "metadata.labels", and '
        '"spec.template.metadata.annotations" because setting computed_fields replaces the provider defaults'
    )


def _missing_attribute_message(kind: str) -> str:
    return (
        f"{kind} sets pod-template annotations without computed_fields, so a kubectl rollout restart fails every "
        'apply; set computed_fields = ["metadata.annotations", "metadata.labels", '
        '"spec.template.metadata.annotations"] because setting computed_fields replaces the provider defaults'
    )


def _computed_field_outcomes(
    parts: tuple[str, ...], local_values: Mapping[str, str], depth: int = 0, *, allow_null: bool = False
) -> _Outcomes:
    if depth >= _MAX_EXPRESSIONS or (resolved := resolve_local_tokens(parts, local_values)) is None:
        return _Outcomes(())
    if resolved == ("null",):
        return _Outcomes((None,))
    if (ternary := top_level_ternary(resolved)) is not None:
        return _ternary_outcomes(ternary, local_values, depth, allow_null=allow_null)
    if (body := group_body(resolved, "[", "]")) is not None:
        listed = _static_list(body, local_values, allow_null=allow_null)
        return _Outcomes((listed,)) if listed is not None else _Outcomes(())
    return _call_outcomes(resolved, local_values, depth, allow_null=allow_null)


def _ternary_outcomes(
    ternary: TernaryParts, local_values: Mapping[str, str], depth: int, *, allow_null: bool
) -> _Outcomes:
    condition = resolve_local_tokens(ternary.condition, local_values)
    if condition == ("true",):
        return _computed_field_outcomes(ternary.then_branch, local_values, depth + 1, allow_null=allow_null)
    if condition == ("false",):
        return _computed_field_outcomes(ternary.else_branch, local_values, depth + 1, allow_null=allow_null)
    then_outcomes = _computed_field_outcomes(ternary.then_branch, local_values, depth + 1, allow_null=allow_null)
    else_outcomes = _computed_field_outcomes(ternary.else_branch, local_values, depth + 1, allow_null=allow_null)
    return _Outcomes(
        tuple(dict.fromkeys((*then_outcomes.items, *else_outcomes.items)))[:_MAX_EXPRESSIONS], branched=True
    )


def _call_outcomes(
    resolved: tuple[str, ...], local_values: Mapping[str, str], depth: int, *, allow_null: bool
) -> _Outcomes:
    if not resolved:
        return _Outcomes(())
    name, *_ = resolved
    arguments = call_arguments(resolved)
    if not arguments or any(not arg for arg in arguments):
        return _Outcomes(())
    if name == "concat":
        return _concat_outcomes(arguments, local_values, depth + 1, allow_null=allow_null)
    if len(arguments) != 1:
        return _Outcomes(())
    return _single_arg_call_outcomes(name, arguments[0], local_values, depth + 1, allow_null=allow_null)


def _single_arg_call_outcomes(
    name: str, argument: tuple[str, ...], local_values: Mapping[str, str], depth: int, *, allow_null: bool
) -> _Outcomes:
    if name in _NULL_PRESERVING_WRAPPERS:
        return _computed_field_outcomes(argument, local_values, depth, allow_null=allow_null)
    if name == "distinct":
        inner = _computed_field_outcomes(argument, local_values, depth, allow_null=allow_null)
        return _Outcomes(tuple(item for item in inner.items if item is not None), branched=inner.branched)
    if name == "compact":
        inner = _computed_field_outcomes(argument, local_values, depth, allow_null=True)
        return _Outcomes(_compact_items(inner.items), branched=inner.branched)
    return _Outcomes(())


def _compact_items(items: tuple[tuple[str, ...] | None, ...]) -> tuple[tuple[str, ...], ...]:
    return tuple(dict.fromkeys(tuple(filter(None, item)) for item in items if item is not None))


def _concat_outcomes(
    arguments: tuple[tuple[str, ...], ...], local_values: Mapping[str, str], depth: int, *, allow_null: bool
) -> _Outcomes:
    resolved_args = [
        _computed_field_outcomes(argument, local_values, depth, allow_null=allow_null) for argument in arguments
    ]
    if sum(result.branched for result in resolved_args) > 1:
        return _Outcomes((), branched=True)
    branched = any(arg.branched for arg in resolved_args)
    combined: tuple[tuple[str, ...], ...] = ((),)
    for result in resolved_args:
        lists = tuple(item for item in result.items if item is not None)
        if not lists or (next_combined := _extend_combinations(combined, lists)) is None:
            return _Outcomes((), branched=branched)
        combined = next_combined
    return _Outcomes(combined, branched=branched)


def _extend_combinations(
    prefixes: tuple[tuple[str, ...], ...], suffixes: tuple[tuple[str, ...], ...]
) -> tuple[tuple[str, ...], ...] | None:
    expanded: list[tuple[str, ...]] = []
    for prefix in prefixes:
        for suffix in suffixes:
            expanded.append((*prefix, *suffix))
            if len(expanded) > _MAX_EXPRESSIONS:
                return None
    return tuple(dict.fromkeys(expanded))


def _static_list(body: tuple[str, ...], local_values: Mapping[str, str], *, allow_null: bool) -> tuple[str, ...] | None:
    items: list[str] = []
    for element in comma_parts(body):
        if not element:
            return None
        if allow_null and resolve_local_tokens(element, local_values) == ("null",):
            continue
        if (text := static_string(element, local_values)) is None:
            return None
        items.append(text)
    return tuple(items)


def _covers(listed: tuple[str, ...], target: str) -> bool:
    return any(target == item or target.startswith(f"{item}.") for item in listed)
