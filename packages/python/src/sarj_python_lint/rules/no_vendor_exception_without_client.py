import ast
from dataclasses import dataclass
from enum import StrEnum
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
from sarj_python_lint.rules._ast_index import children as child_nodes, import_statements, walk as walk_ast
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


class _VendorFamily(StrEnum):
    GOOGLE = "google"
    GOOGLE_GENAI = "google.genai"
    BOTO = "boto"
    SLACK_SDK = "slack_sdk"
    STRIPE = "stripe"
    TWILIO = "twilio"
    RESEND = "resend"
    OPENAI = "openai"


_GOOGLE_EXCEPTION_PREFIXES: Final = ("google.api_core.exceptions", "google.auth.exceptions", "google.genai.errors")
_GOOGLE_CLIENT_PREFIXES: Final = ("google.cloud", "google.genai", "google.oauth2", "google.auth", "vertexai")
_BOTO_CLIENT_PREFIXES: Final = (
    "boto3",
    "aiobotocore",
    "aioboto3",
    "botocore.session",
    "botocore.client",
    "botocore.config",
)
_EXACT_MODULE_FAMILIES: Final[Mapping[str, _VendorFamily]] = MappingProxyType(
    {
        "google.api_core.exceptions": _VendorFamily.GOOGLE,
        "google.auth.exceptions": _VendorFamily.GOOGLE,
        "google.genai.errors": _VendorFamily.GOOGLE_GENAI,
        "botocore.exceptions": _VendorFamily.BOTO,
        "slack_sdk.errors": _VendorFamily.SLACK_SDK,
        "stripe.error": _VendorFamily.STRIPE,
        "stripe._error": _VendorFamily.STRIPE,
        "twilio.base.exceptions": _VendorFamily.TWILIO,
        "resend.exceptions": _VendorFamily.RESEND,
        "openai._exceptions": _VendorFamily.OPENAI,
    }
)

_EXCEPTION_MODULE_PARENTS: Final = frozenset(name.rpartition(".")[0] for name in _EXACT_MODULE_FAMILIES)


@dataclass(frozen=True, slots=True)
class _SubmoduleClientRule:
    root: str
    excluded: tuple[str, ...]


_SUBMODULE_CLIENT_RULES: Final[Mapping[_VendorFamily, _SubmoduleClientRule | None]] = MappingProxyType(
    {
        _VendorFamily.GOOGLE: None,
        _VendorFamily.GOOGLE_GENAI: None,
        _VendorFamily.BOTO: None,
        _VendorFamily.OPENAI: None,
        _VendorFamily.SLACK_SDK: _SubmoduleClientRule("slack_sdk", ("slack_sdk.errors",)),
        _VendorFamily.STRIPE: _SubmoduleClientRule("stripe", ("stripe.error", "stripe._error")),
        _VendorFamily.TWILIO: _SubmoduleClientRule("twilio", ("twilio.base.exceptions",)),
        _VendorFamily.RESEND: _SubmoduleClientRule("resend", ("resend.exceptions",)),
    }
)
_OPENAI_ERROR_NAMES: Final = frozenset(
    {
        "APIConnectionError",
        "APIError",
        "APIResponseValidationError",
        "APIStatusError",
        "APITimeoutError",
        "AuthenticationError",
        "BadRequestError",
        "ConflictError",
        "InternalServerError",
        "NotFoundError",
        "OpenAIError",
        "PermissionDeniedError",
        "RateLimitError",
        "UnprocessableEntityError",
    }
)
_EXCEPTION_HANDLER_METHODS: Final = frozenset({"exception_handler", "add_exception_handler"})
_MESSAGE: Final = (
    "Module imports vendor SDK exception `{source}` without importing that vendor's client. "
    "Translate vendor exceptions to a domain exception inside the adapter implementing the port."
)

_BAD_GENAI = (
    "from google.genai import errors as genai_errors\n\n"
    "class GeneratorService:\n"
    "    def __init__(self, provider):\n"
    "        self._provider = provider\n\n"
    "    async def run(self, prompt: str) -> str:\n"
    "        try:\n"
    "            return await self._provider.generate(prompt)\n"
    "        except genai_errors.APIError:\n"
    "            return ''\n"
)
_BAD_GCS = (
    "from google.api_core.exceptions import NotFound\n\n"
    "class AudioService:\n"
    "    def __init__(self, store):\n"
    "        self._store = store\n\n"
    "    async def load(self, path: str) -> bytes | None:\n"
    "        try:\n"
    "            return await self._store.download_bytes(path=path)\n"
    "        except NotFound:\n"
    "            return None\n"
)
_GOOD_DOMAIN = (
    "class ProviderError(Exception):\n"
    "    pass\n\n"
    "class GeneratorService:\n"
    "    def __init__(self, provider):\n"
    "        self._provider = provider\n\n"
    "    async def run(self, prompt: str) -> str:\n"
    "        try:\n"
    "            return await self._provider.generate(prompt)\n"
    "        except ProviderError:\n"
    "            return ''\n"
)
_GOOD_ADAPTER = (
    "from google.api_core.exceptions import NotFound\n"
    "from google.cloud import storage\n\n"
    "class GCSObjectStore:\n"
    "    def __init__(self, client: storage.Client):\n"
    "        self._client = client\n\n"
    "    def delete(self, bucket: str, path: str) -> bool:\n"
    "        try:\n"
    "            self._client.bucket(bucket).blob(path).delete()\n"
    "            return True\n"
    "        except NotFound:\n"
    "            return False\n"
)
_GOOD_HANDLER = (
    "from fastapi import FastAPI, Request\n"
    "from google.auth.exceptions import GoogleAuthError\n\n"
    "def install(app: FastAPI) -> None:\n"
    "    @app.exception_handler(GoogleAuthError)\n"
    "    def on_auth_error(_request: Request, _exc: GoogleAuthError) -> dict[str, str]:\n"
    "        return {'detail': 'unavailable'}\n"
)


@final
class NoVendorExceptionWithoutClient(Rule):
    id = "no-vendor-exception-without-client"
    code = "SARJ757"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not import vendor SDK exceptions in modules that do not own the vendor client.",
        rationale=(
            "When a domain service imports only a vendor SDK's exception module without importing its client, "
            "vendor transport and SDK errors are leaking across a port boundary. Swapping or faking the adapter "
            "then breaks error handling or forces domain tests to import vendor exception types."
        ),
        remediation=(
            "Translate vendor SDK exceptions into domain exception types inside the adapter module that wraps "
            "the vendor client, and catch only the domain exception in callers."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks known third-party cloud, AI, messaging, and payment SDK exception imports when the same "
                "module imports no runtime client or request types from that SDK."
            ),
            (
                "Top-level framework exception-handler registrations (`app.exception_handler(...)` and "
                "`app.add_exception_handler(...)`) and test files are excluded."
            ),
        ),
        examples={
            "genai-error-in-service": RuleExample(
                title="Domain service catches a Gemini SDK error behind a provider port",
                outcome=ExampleOutcome.MATCH,
                files={"app/service.py": _BAD_GENAI},
                focus_path="app/service.py",
                expected_count=1,
                public=True,
            ),
            "gcs-not-found-in-service": RuleExample(
                title="Domain service catches a Google API error behind an object store port",
                outcome=ExampleOutcome.MATCH,
                files={"app/audio.py": _BAD_GCS},
                focus_path="app/audio.py",
                expected_count=1,
                public=False,
            ),
            "domain-exception": RuleExample(
                title="Domain service catches a domain exception from its port",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/service.py": _GOOD_DOMAIN},
                focus_path="app/service.py",
                expected_count=0,
                public=True,
            ),
            "adapter-owns-client": RuleExample(
                title="Adapter module imports both the vendor client and its exceptions",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/object_store.py": _GOOD_ADAPTER},
                focus_path="app/object_store.py",
                expected_count=0,
                public=False,
            ),
            "framework-exception-handler": RuleExample(
                title="Application bootstrap registers a top-level exception handler",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/bootstrap.py": _GOOD_HANDLER},
                focus_path="app/bootstrap.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or is_test_path(context.path) or is_test_support_path(context.path):
            return []
        return [
            Diagnostic(
                path=context.path,
                line=finding.node.lineno,
                col=finding.node.col_offset + 1,
                code=self.code,
                message=_MESSAGE.format(source=finding.source),
                severity=Severity.WARNING,
            )
            for finding in _findings(tree)
        ]


@dataclass(frozen=True, slots=True)
class _ExceptionImport:
    node: ast.Import | ast.ImportFrom
    family: _VendorFamily
    source: str
    local_names: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ModuleImports:
    symbols: frozenset[str]
    exception_imports: tuple[_ExceptionImport, ...]


def _findings(tree: ast.Module) -> Iterator[_ExceptionImport]:
    collected = _collect_imports(tree)
    if not collected.exception_imports:
        return
    runtime_name_refs = _runtime_name_references(tree)
    handler_arg_ids = _exception_handler_argument_ids(tree)
    for item in collected.exception_imports:
        if _has_matching_client(item.family, collected.symbols) or _only_exception_handler_registration(
            item.local_names, runtime_name_refs, handler_arg_ids
        ):
            continue
        yield item


def _collect_imports(tree: ast.Module) -> _ModuleImports:
    symbols: set[str] = set()
    candidates: list[_ExceptionImport] = []
    for node in import_statements(tree):
        match node:
            case ast.Import():
                for alias in node.names:
                    symbols.add(alias.name)
                    if (family := _module_exception_family(alias.name)) is not None:
                        bound = alias.asname or alias.name.split(".", 1)[0]
                        candidates.append(_ExceptionImport(node, family, alias.name, frozenset({bound})))
            case ast.ImportFrom(module=str(module), level=0):
                symbols.update(f"{module}.{alias.name}" for alias in node.names)
                if (candidate := _from_import_candidate(node, module)) is not None:
                    candidates.append(candidate)
            case _:
                pass
    return _ModuleImports(frozenset(symbols), tuple(candidates))


def _from_import_candidate(node: ast.ImportFrom, module: str) -> _ExceptionImport | None:
    if (family := _module_exception_family(module)) is not None:
        names = frozenset(alias.asname or alias.name for alias in node.names if alias.name != "*")
        return _ExceptionImport(node, family, module, names)
    if module in _EXCEPTION_MODULE_PARENTS and (candidate := _exception_child_candidate(node, module)) is not None:
        return candidate
    if module == "openai":
        return _openai_errors_candidate(node)
    return None


def _exception_child_candidate(node: ast.ImportFrom, module: str) -> _ExceptionImport | None:
    source = ""
    family: _VendorFamily | None = None
    names: set[str] = set()
    for alias in node.names:
        target = f"{module}.{alias.name}"
        if (child_family := _EXACT_MODULE_FAMILIES.get(target)) is None:
            continue
        if family is None:
            source = target
            family = child_family
        names.add(alias.asname or alias.name)
    if family is None:
        return None
    if family is _VendorFamily.OPENAI:
        names.update(alias.asname or alias.name for alias in node.names if alias.name in _OPENAI_ERROR_NAMES)
    return _ExceptionImport(node, family, source, frozenset(names))


def _openai_errors_candidate(node: ast.ImportFrom) -> _ExceptionImport | None:
    if not node.names or not all(alias.name in _OPENAI_ERROR_NAMES for alias in node.names):
        return None
    names = frozenset(alias.asname or alias.name for alias in node.names)
    return _ExceptionImport(node, _VendorFamily.OPENAI, "openai", names)


def _module_exception_family(module: str) -> _VendorFamily | None:
    for prefix, family in _EXACT_MODULE_FAMILIES.items():
        if module == prefix or module.startswith(f"{prefix}."):
            return family
    return None


def _has_matching_client(
    family: _VendorFamily,
    symbols: AbstractSet[str],
) -> bool:
    if (rule := _SUBMODULE_CLIENT_RULES[family]) is not None:
        return _has_submodule_client(symbols, rule.root, rule.excluded)
    match family:
        case _VendorFamily.GOOGLE:
            return any(_is_google_client(sym) for sym in symbols)
        case _VendorFamily.GOOGLE_GENAI:
            return any(_is_genai_client(sym) for sym in symbols)
        case _VendorFamily.BOTO:
            return any(_is_boto_client(sym) for sym in symbols)
        case _VendorFamily.OPENAI:
            return any(_is_openai_client(sym) for sym in symbols)
        case _VendorFamily.SLACK_SDK | _VendorFamily.STRIPE | _VendorFamily.TWILIO | _VendorFamily.RESEND:
            return False


def _has_submodule_client(symbols: AbstractSet[str], root: str, excluded: tuple[str, ...]) -> bool:
    return any(not _matches_any_prefix(symbol, excluded) and _matches_any_prefix(symbol, (root,)) for symbol in symbols)


def _is_google_client(sym: str) -> bool:
    return not _matches_any_prefix(sym, _GOOGLE_EXCEPTION_PREFIXES) and _matches_any_prefix(
        sym, _GOOGLE_CLIENT_PREFIXES
    )


def _is_boto_client(sym: str) -> bool:
    return _matches_any_prefix(sym, _BOTO_CLIENT_PREFIXES)


def _matches_any_prefix(name: str, prefixes: tuple[str, ...]) -> bool:
    return any(name == prefix or name.startswith(f"{prefix}.") for prefix in prefixes)


def _is_genai_client(sym: str) -> bool:
    return not _matches_any_prefix(sym, ("google.genai.errors",)) and _matches_any_prefix(sym, ("google.genai",))


def _is_openai_client(sym: str) -> bool:
    return (
        _matches_any_prefix(sym, ("openai",))
        and not _matches_any_prefix(sym, ("openai._exceptions",))
        and (sym == "openai" or sym.removeprefix("openai.") not in _OPENAI_ERROR_NAMES)
    )


def _runtime_name_references(tree: ast.Module) -> dict[str, list[int]]:
    annotation_ids = _annotation_node_ids(tree)
    refs: dict[str, list[int]] = {}
    for node in walk_ast(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and id(node) not in annotation_ids:
            refs.setdefault(node.id, []).append(id(node))
    return refs


def _annotation_node_ids(tree: ast.Module) -> frozenset[int]:
    roots = _annotation_roots(tree)
    ids: set[int] = set()
    stack = list(roots)
    while stack:
        current = stack.pop()
        if id(current) in ids:
            continue
        ids.add(id(current))
        stack.extend(child_nodes(current))
    return frozenset(ids)


def _annotation_roots(tree: ast.Module) -> list[ast.AST]:
    roots: list[ast.AST] = []
    for node in walk_ast(tree):
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                roots.extend(_function_annotation_roots(node))
            case ast.AnnAssign():
                roots.append(node.annotation)
            case _:
                pass
    return roots


def _function_annotation_roots(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    all_args = (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs, node.args.vararg, node.args.kwarg)
    roots: list[ast.AST] = [arg.annotation for arg in all_args if arg is not None and arg.annotation is not None]
    if node.returns is not None:
        roots.append(node.returns)
    return roots


def _exception_handler_argument_ids(tree: ast.Module) -> frozenset[int]:
    ids: set[int] = set()
    for node in walk_ast(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _EXCEPTION_HANDLER_METHODS
        ):
            all_args = (*node.args, *(kw.value for kw in node.keywords))
            ids.update(root_id for arg in all_args if (root_id := _root_name_id(arg)) is not None)
    return frozenset(ids)


def _root_name_id(expr: ast.expr) -> int | None:
    current = expr
    while isinstance(current, ast.Attribute):
        current = current.value
    return id(current) if isinstance(current, ast.Name) else None


def _only_exception_handler_registration(
    local_names: AbstractSet[str],
    runtime_refs: Mapping[str, Sequence[int]],
    handler_arg_ids: AbstractSet[int],
) -> bool:
    if not local_names:
        return False
    all_ref_ids = [ref_id for name in local_names for ref_id in runtime_refs.get(name, ())]
    return bool(all_ref_ids) and all(ref_id in handler_arg_ids for ref_id in all_ref_ids)
