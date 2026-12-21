import ast
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


_POSTHOG_METHODS: Final = frozenset(
    {"feature_enabled", "get_feature_flag", "get_feature_flag_payload", "get_feature_flag_result"}
)
_POSTHOG_RESULT_METHODS: Final = frozenset({"get_flag", "get_flag_payload", "is_enabled"})
_OPENFEATURE_METHODS: Final = frozenset(
    f"get_{kind}_{result}{suffix}"
    for kind in ("boolean", "float", "integer", "object", "string")
    for result in ("details", "value")
    for suffix in ("", "_async")
)
_METHOD_KEY_PARAMETERS: Final[Mapping[str, str]] = MappingProxyType(
    dict.fromkeys(_POSTHOG_METHODS | _POSTHOG_RESULT_METHODS, "key") | dict.fromkeys(_OPENFEATURE_METHODS, "flag_key")
)
_OPENFEATURE_CLIENTS: Final = frozenset({"openfeature.api.get_client", "openfeature.client.OpenFeatureClient"})
_POSTHOG_COMPAT_CLIENTS: Final = frozenset({"posthog.Posthog"})
_POSTHOG_CORE_CLIENTS: Final = frozenset({"posthog.Client", "posthog.client.Client"})
_POSTHOG_CLIENTS: Final = _POSTHOG_COMPAT_CLIENTS | _POSTHOG_CORE_CLIENTS
_POSTHOG_CORE_WRITES: Final = _POSTHOG_CORE_CLIENTS | {"posthog.client"}
_POSTHOG_CORE_WRITE_PREFIXES: Final = tuple(f"{name}." for name in sorted(_POSTHOG_CORE_CLIENTS))
_POSTHOG_RESULTS: Final = frozenset(
    {
        "posthog.evaluate_flags",
        "posthog.FeatureFlagEvaluations",
        "posthog.feature_flag_evaluations.FeatureFlagEvaluations",
    }
)
_MESSAGE: Final = (
    "Pass a typed catalog flag definition instead of a raw string key to `{method}(...)`. "
    "Raw string keys bypass the flag catalog, drift across providers, and break type safety."
)


@final
class NoRawFeatureFlagKey(Rule):
    id = "no-raw-feature-flag-key"
    code = "SARJ779"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Pass typed catalog flag definitions instead of raw string-literal keys to feature-flag evaluation calls.",
        rationale=(
            "Passing hardcoded string literals or f-strings directly to OpenFeature or PostHog feature-flag "
            "evaluation methods bypasses the central flag catalog. Typos silently fall back to defaults, "
            "flag ownership and lifecycle checks cannot track the read, and swapping providers becomes error-prone."
        ),
        remediation=(
            "Declare the flag once in a typed catalog and pass the typed flag object or its catalog key attribute "
            "(for example `flag.key`) through a domain flag source instead of a raw string literal."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks calls to imported PostHog flag functions and methods on OpenFeature or PostHog clients "
                "and PostHog evaluation results proven by a direct call, straight-line assignment, or SDK parameter annotation."
            ),
            "Checks single-key calls in non-test source. Batch selectors, variable keys, and receivers such as client attributes with no direct origin are allowed.",
        ),
        examples={
            "openfeature-raw-string-key": RuleExample(
                title="OpenFeature evaluation call receives a raw string-literal key",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/checkout.py": 'from openfeature import api\n\ndef enabled() -> bool:\n    return api.get_client().get_boolean_value("new-checkout", False)\n',
                },
                focus_path="app/checkout.py",
                expected_count=1,
                public=True,
            ),
            "posthog-raw-string-key": RuleExample(
                title="PostHog evaluation call receives a raw string-literal key",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/checkout.py": 'from posthog import feature_enabled\n\ndef enabled(user_id: str) -> bool:\n    return bool(feature_enabled("new-checkout", user_id))\n',
                },
                focus_path="app/checkout.py",
                expected_count=1,
                public=False,
            ),
            "openfeature-typed-flag-key": RuleExample(
                title="OpenFeature evaluation call reads the key from a typed flag definition",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/checkout.py": "from openfeature import api\n\ndef enabled(flag, ctx) -> bool:\n    return api.get_client().get_boolean_details(flag.key, flag.default, ctx).value\n",
                },
                focus_path="app/checkout.py",
                expected_count=0,
                public=True,
            ),
            "posthog-variable-key": RuleExample(
                title="PostHog evaluation call receives a catalog key attribute",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/checkout.py": "from posthog import feature_enabled\n\ndef enabled(flag, user_id: str) -> bool:\n    return bool(feature_enabled(flag.key, user_id))\n",
                },
                focus_path="app/checkout.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            is_test_path(context.path)
            or is_test_support_path(context.path)
            or not any(sdk in context.symbol_source for sdk in ("openfeature", "posthog"))
            or context.tree is None
            or context.has_wildcard_import
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=finding.arg.lineno,
                col=finding.arg.col_offset + 1,
                code=self.code,
                message=_MESSAGE.format(method=finding.method),
                severity=Severity.WARNING,
            )
            for finding in _findings(context)
        ]


@dataclass(frozen=True, slots=True)
class _RawFlagKeyCall:
    arg: ast.expr
    method: str


def _findings(context: PythonFileContext) -> Iterator[_RawFlagKeyCall]:
    origins = AnnotationOrigins(context)
    if origins.provenance.dynamic_namespace:
        return
    posthog_clients = _POSTHOG_COMPAT_CLIENTS if _writes_posthog_core(origins) else _POSTHOG_CLIENTS
    for call in context.nodes(ast.Call):
        if (
            (parameter := _key_parameter(call.func)) is not None
            and (key_arg := _flag_key_arg(call, parameter)) is not None
            and _is_raw_string_key(key_arg)
            and (method := _sdk_method(origins, call.func, posthog_clients)) is not None
        ):
            yield _RawFlagKeyCall(arg=key_arg, method=method)


def _key_parameter(callee: ast.expr) -> str | None:
    match callee:
        case ast.Name():
            return "key"
        case ast.Attribute(attr=method):
            return _METHOD_KEY_PARAMETERS.get(method)
        case _:
            return None


def _sdk_method(origins: AnnotationOrigins, callee: ast.expr, posthog_clients: frozenset[str]) -> str | None:
    if isinstance(callee, ast.Name) or (isinstance(callee, ast.Attribute) and callee.attr in _POSTHOG_METHODS):
        qualified = origins.context.resource_provenance.runtime_import_name(callee) or ""
        module, _, imported = qualified.rpartition(".")
        if module == "posthog" and imported in _POSTHOG_METHODS:
            return imported
    if (
        isinstance(callee, ast.Attribute)
        and callee.attr in _METHOD_KEY_PARAMETERS
        and _allows_method(origins, callee, posthog_clients)
    ):
        return callee.attr
    return None


def _allows_method(origins: AnnotationOrigins, callee: ast.Attribute, posthog_clients: frozenset[str]) -> bool:
    match _receiver_producer(origins, callee.value):
        case str() as origin if origin in _OPENFEATURE_CLIENTS:
            return callee.attr in _OPENFEATURE_METHODS
        case str() as origin if origin in posthog_clients:
            return callee.attr in _POSTHOG_METHODS
        case str() as origin if origin in _POSTHOG_RESULTS:
            return callee.attr in _POSTHOG_RESULT_METHODS
        case ast.Attribute(value=client, attr="evaluate_flags"):
            return callee.attr in _POSTHOG_RESULT_METHODS and _receiver_producer(origins, client) in posthog_clients
        case _:
            return False


def _writes_posthog_core(origins: AnnotationOrigins) -> bool:
    provenance = origins.context.resource_provenance
    if not provenance.mutated or all(
        provenance.mutated.isdisjoint(index.bindings) for index in origins.imports.values()
    ):
        return False
    for target in origins.context.nodes(ast.Attribute):
        if not (
            isinstance(target.ctx, ast.Store | ast.Del)
            and (root := root_name(target)) is not None
            and isinstance(binding := provenance.runtime_binding(root, target), ast.alias)
        ):
            continue
        qualified = import_name_for_binding(target, binding, origins.context.parents.get(binding))
        if qualified is not None and (
            qualified in _POSTHOG_CORE_WRITES or qualified.startswith(_POSTHOG_CORE_WRITE_PREFIXES)
        ):
            return True
    return False


def _receiver_producer(origins: AnnotationOrigins, receiver: ast.expr) -> str | ast.expr | None:
    provenance = origins.context.resource_provenance
    candidate: ast.expr | None = receiver
    if isinstance(receiver, ast.Name):
        if receiver.id in provenance.mutated | provenance.external_bindings:
            return None
        match provenance.runtime_binding(receiver.id, receiver):
            case ast.arg(annotation=ast.expr() as annotation):
                return _annotation_producer(origins, annotation)
            case ast.Name() as binding:
                candidate = provenance.assignment_value(binding, receiver)
            case _:
                pass
    if not isinstance(candidate, ast.Call):
        return None
    return provenance.runtime_import_name(candidate.func) or candidate.func


def _annotation_producer(origins: AnnotationOrigins, annotation: ast.expr) -> str | None:
    resolved = origins.resolve_annotation(annotation)
    if (
        resolved is None
        or (root := root_name(resolved.expression)) is None
        or root in origins.provenance.mutated | origins.provenance.external_bindings
        or not isinstance(binding := origins.binding(root, resolved.at), ast.alias)
    ):
        return None
    return import_name_for_binding(resolved.expression, binding, origins.context.parents.get(binding))


def _flag_key_arg(call: ast.Call, keyword_name: str) -> ast.expr | None:
    for keyword in call.keywords:
        if keyword.arg == keyword_name:
            return keyword.value
    return call.args[0] if call.args else None


def _is_raw_string_key(node: ast.expr) -> bool:
    pending = [node]
    while pending:
        candidate = pending.pop()
        if isinstance(candidate, ast.JoinedStr) or (
            isinstance(candidate, ast.Constant) and isinstance(candidate.value, str)
        ):
            return True
        if isinstance(candidate, ast.BinOp) and isinstance(candidate.op, ast.Add):
            pending.extend((candidate.left, candidate.right))
    return False
