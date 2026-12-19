import ast
from dataclasses import dataclass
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
            "Checks static `import` and absolute `from ... import` statements; dynamic `__import__` calls and test files are excluded.",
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
            for finding in _findings(tree, relative_path, resolved.options)
        ]


@dataclass(frozen=True, slots=True)
class _BoundaryViolation:
    node: ast.Import | ast.ImportFrom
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
    relative_path: str,
    options: VendorBoundaryOptions,
) -> Iterator[_BoundaryViolation]:
    vendors = tuple(options.vendors)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Import | ast.ImportFrom):
            continue
        for vendor in _matched_vendors(node, vendors):
            if not options.path_allowed(vendor, relative_path):
                yield _BoundaryViolation(node=node, vendor=vendor)


def _matched_vendors(node: ast.Import | ast.ImportFrom, vendors: tuple[str, ...]) -> tuple[str, ...]:
    match node:
        case ast.Import():
            targets = tuple(alias.name for alias in node.names)
        case ast.ImportFrom(module=str(module), level=0):
            targets = (module, *(f"{module}.{alias.name}" for alias in node.names if alias.name != "*"))
        case _:
            return ()
    return tuple(vendor for vendor in vendors if any(_target_matches_vendor(target, vendor) for target in targets))


def _target_matches_vendor(target: str, vendor: str) -> bool:
    return target == vendor or target.startswith(f"{vendor}.")
