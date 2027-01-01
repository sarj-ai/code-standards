import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import chain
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
from sarj_python_lint.rules._ast_index import import_statements, walk
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._namespace_access import dynamic_namespace_access
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.vendor_boundary_options import MANIFEST_NAME


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.vendor_boundary_options import VendorBoundaryOptions


_MANIFEST: Final = (
    "[python.no-vendor-sdk-import-outside-adapter.vendors]\n"
    'posthog = ["app/adapters/posthog_sink.py"]\n'
    '"google.cloud.storage" = ["app/adapters/storage/"]\n'
)
_MESSAGE_ALLOWED: Final = (
    "Vendor SDK `{vendor}` may only be imported inside its configured adapter boundary ({allowed}). "
    "Depend on the domain port ABC instead."
)
_MESSAGE_FORBIDDEN: Final = (
    "Vendor SDK `{vendor}` has no allowed non-test adapter paths configured; depend on a domain port ABC instead."
)
_NAMESPACE_MODULES: Final = frozenset({"__main__", "builtins", "importlib", "sys"})


@final
class NoVendorSdkImportOutsideAdapter(Rule):
    id = "no-vendor-sdk-import-outside-adapter"
    code = "SARJ758"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Restrict configured vendor SDK imports to declared adapter modules or packages.",
        rationale=(
            "Direct vendor SDK imports in domain services or HTTP routers couple business logic to vendor wire types, "
            "retries, auth, and error models, making providers hard to swap or test without monkeypatching."
        ),
        remediation=(
            "Move the vendor SDK call into an adapter class implementing a domain ABC port inside one of the "
            "configured adapter paths, and inject the port into the caller."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Inactive until `.sarj-standards.toml` configures "
                "`[python.no-vendor-sdk-import-outside-adapter.vendors]` mapping dotted vendor module prefixes to "
                "allowed repository-relative file or directory paths."
            ),
            (
                "Checks static `import` and absolute `from ... import` statements, plus calls to a proven "
                "`importlib.import_module` binding with an absolute literal name as its only argument. Computed names, "
                "`__import__` calls, uncertain loader bindings and test files are excluded. "
                "The loader binding must resolve in a supported runtime scope such as a module or named function."
            ),
        ),
        examples={
            "domain-imports-vendor-sdk": RuleExample(
                title="Domain module imports a configured vendor SDK outside its adapter path",
                outcome=ExampleOutcome.MATCH,
                files={
                    MANIFEST_NAME: _MANIFEST,
                    "app/services/analytics.py": "from posthog import Posthog\n\nclient = Posthog('key')\n",
                },
                focus_path="app/services/analytics.py",
                expected_count=1,
                public=True,
            ),
            "domain-imports-submodule-vendor-sdk": RuleExample(
                title="Domain module imports a configured nested vendor SDK via from-import",
                outcome=ExampleOutcome.MATCH,
                files={
                    MANIFEST_NAME: _MANIFEST,
                    "app/services/files.py": "from google.cloud import storage\n\nclient = storage.Client()\n",
                },
                focus_path="app/services/files.py",
                expected_count=1,
                public=False,
            ),
            "adapter-imports-vendor-sdk": RuleExample(
                title="Configured adapter module imports the vendor SDK behind a port",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    MANIFEST_NAME: _MANIFEST,
                    "app/adapters/posthog_sink.py": "from posthog import Posthog\n\nclass PostHogSink:\n    pass\n",
                },
                focus_path="app/adapters/posthog_sink.py",
                expected_count=0,
                public=True,
            ),
            "adapter-package-imports-vendor-sdk": RuleExample(
                title="Module inside a configured adapter directory imports the vendor SDK",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    MANIFEST_NAME: _MANIFEST,
                    "app/adapters/storage/gcs.py": "from google.cloud import storage\n\nclass GcsStore:\n    pass\n",
                },
                focus_path="app/adapters/storage/gcs.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            (tree := context.tree) is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
            or (resolved := context.session.vendor_boundaries.resolve(context.path)) is None
            or (relative_path := _relative_posix(context.path, resolved.root)) is None
        ):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=finding.node.lineno,
                col=finding.node.col_offset + 1,
                code=self.code,
                message=_format_message(finding.vendor, resolved.options),
                severity=Severity.WARNING,
            )
            for finding in _findings(tree, context, relative_path, resolved.options)
        ]


@dataclass(frozen=True, slots=True)
class _BoundaryViolation:
    node: ast.Import | ast.ImportFrom | ast.Call
    vendor: str


def _relative_posix(path: Path, root: Path) -> str | None:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except OSError, RuntimeError, ValueError:
        return None


def _format_message(vendor: str, options: VendorBoundaryOptions) -> str:
    allowed = options.allowed_paths_for(vendor)
    if not allowed:
        return _MESSAGE_FORBIDDEN.format(vendor=vendor)
    return _MESSAGE_ALLOWED.format(vendor=vendor, allowed=", ".join(allowed))


def _findings(
    tree: ast.Module,
    context: PythonFileContext,
    relative_path: str,
    options: VendorBoundaryOptions,
) -> Iterator[_BoundaryViolation]:
    vendors = tuple(vendor for vendor in options.vendors if not options.path_allowed(vendor, relative_path))
    if not vendors:
        return
    static_targets = ((node, _static_import_targets(node)) for node in import_statements(tree))
    literal_targets = (
        (call, (name,)) for call, name in _literal_import_targets(context, tuple(options.vendors)).items()
    )
    for node, targets in chain(static_targets, literal_targets):
        for vendor in vendors:
            if any(_target_matches_vendor(target, vendor) for target in targets):
                yield _BoundaryViolation(node=node, vendor=vendor)


def _static_import_targets(node: ast.Import | ast.ImportFrom) -> tuple[str, ...]:
    match node:
        case ast.Import():
            return tuple(alias.name for alias in node.names)
        case ast.ImportFrom(module=str(module), level=0):
            return (module, *(f"{module}.{alias.name}" for alias in node.names if alias.name != "*"))
        case _:
            return ()


def _literal_import_targets(context: PythonFileContext, vendors: tuple[str, ...]) -> dict[ast.Call, str]:
    if "import_module" not in context.symbol_source:
        return {}
    provenance = context.resource_provenance
    all_calls = context.nodes(ast.Call)
    calls = [call for call in all_calls if provenance.runtime_import_name(call.func) == "importlib.import_module"]
    targets = {call: name for call in calls if (name := _absolute_literal_name(call)) is not None}
    if not targets or not _loader_namespace_untouched(context, calls):
        return {}
    ignored = _loader_references(context, all_calls, calls)
    ignored.update(_vendor_namespace_reads(context, targets, vendors))
    if dynamic_namespace_access(
        (node for node in context.nodes(ast.AST) if node not in ignored),
        context.imports,
        context.parents,
    ):
        return {}
    return targets


def _loader_references(
    context: PythonFileContext, all_calls: Sequence[ast.Call], calls: Sequence[ast.Call]
) -> set[ast.AST]:
    provenance = context.resource_provenance
    loader_names = {root_name(call.func) for call in calls}
    injected = (
        call
        for call in all_calls
        if (name := root_name(call.func)) is not None
        and name in loader_names
        and isinstance(provenance.runtime_binding(name, call.func), ast.arg)
    )
    return {reference for call in chain(calls, injected) for reference in walk(call.func)}


def _vendor_namespace_reads(
    context: PythonFileContext, targets: Mapping[ast.Call, str], vendors: tuple[str, ...]
) -> Iterator[ast.Name]:
    if not context.imports.builtin_is_unshadowed("vars"):
        return
    for call, name in targets.items():
        if name.partition(".")[0] in _NAMESPACE_MODULES or not any(
            _target_matches_vendor(name, vendor) for vendor in vendors
        ):
            continue
        match context.parents.get(call):
            case ast.Call(func=ast.Name(id="vars") as function, args=[_], keywords=[]):
                yield function
            case _:
                pass


def _loader_namespace_untouched(context: PythonFileContext, calls: Sequence[ast.Call]) -> bool:
    if context.resource_provenance.mock_namespace_patching or not _importlib_module_untouched(context):
        return False
    return not any(
        isinstance(argument, ast.Constant)
        and isinstance(argument.value, str)
        and argument.value.partition(".")[0] in _NAMESPACE_MODULES
        for call in calls
        if not isinstance(context.parents.get(call), ast.Expr)
        for argument in chain(call.args, (keyword.value for keyword in call.keywords))
    )


def _importlib_module_untouched(context: PythonFileContext) -> bool:
    module_aliases = {
        alias
        for statement in context.nodes(ast.Import)
        for alias in statement.names
        if alias.name == "importlib" or (alias.asname is None and alias.name.startswith("importlib."))
    }
    module_names = {alias.asname or "importlib" for alias in module_aliases}
    provenance = context.resource_provenance
    return provenance.mutated.isdisjoint(module_names) and not any(
        node.id in module_names
        and isinstance(node.ctx, ast.Load)
        and provenance.runtime_binding(node.id, node) in module_aliases
        and provenance.runtime_import_name(node) != "importlib"
        for node in context.nodes(ast.Name)
    )


def _absolute_literal_name(call: ast.Call) -> str | None:
    match call:
        case (
            ast.Call(args=[ast.Constant(value=str() as name)], keywords=[])
            | ast.Call(args=[], keywords=[ast.keyword(arg="name", value=ast.Constant(value=str() as name))])
        ) if all(name.split(".")):
            return name
        case _:
            return None


def _target_matches_vendor(target: str, vendor: str) -> bool:
    return target == vendor or target.startswith(f"{vendor}.")
