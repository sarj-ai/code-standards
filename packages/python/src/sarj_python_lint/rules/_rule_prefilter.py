from dataclasses import dataclass
from itertools import starmap
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from sarj_python_lint._source import symbol_prefilter_source
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_rule_contracts import RuleId


type PathScope = Literal["test", "prod"] | None
type TokenClause = tuple[bool, tuple[str, ...]]

_STATEMENT_TOKENS = ("execute", 't"', "t'", 'tr"', "tr'", "template")


@dataclass(frozen=True, slots=True)
class RulePrefilter:
    scope: PathScope = None
    clauses: tuple[TokenClause, ...] = ()


@dataclass(frozen=True, slots=True)
class _TargetProfile:
    is_test: bool
    symbol_source: str
    casefolded: str


def filter_applicable_rule_ids(
    rule_ids: Sequence[RuleId],
    loaded: Mapping[Path, str],
) -> list[RuleId]:
    if not loaded:
        return list(rule_ids)
    profiles = tuple(starmap(_profile, loaded.items()))
    return [rid for rid in rule_ids if _rule_applies(rid, profiles)]


def _profile(path: Path, source: str) -> _TargetProfile:
    sym = source if source.isascii() else symbol_prefilter_source(source)
    return _TargetProfile(is_test_path(path), sym, sym.casefold())


def _rule_applies(rule_id: RuleId, profiles: tuple[_TargetProfile, ...]) -> bool:
    if (gate := RULE_PREFILTERS.get(rule_id)) is None:
        return True
    for profile in profiles:
        if gate.scope == "test" and not profile.is_test:
            continue
        if gate.scope == "prod" and profile.is_test:
            continue
        if _clauses_match(gate.clauses, profile):
            return True
    return False


def _clauses_match(clauses: tuple[TokenClause, ...], profile: _TargetProfile) -> bool:
    for casefold, any_tokens in clauses:
        haystack = profile.casefolded if casefold else profile.symbol_source
        if not any(token in haystack for token in any_tokens):
            return False
    return True


RULE_PREFILTERS: Mapping[str, RulePrefilter] = MappingProxyType(
    {
        "acquire-before-try": RulePrefilter("prod"),
        "async-cleanup-registered-synchronously": RulePrefilter(None, ((False, ("callback",)),)),
        "async-executor-shutdown": RulePrefilter(None, ((False, ("shutdown",)),)),
        "async-mock-call-without-await-assertion": RulePrefilter(None, ((False, ("AsyncMock",)),)),
        "async-subprocess-cancellation-cleanup": RulePrefilter(
            None, ((False, ("create_subprocess_exec", "create_subprocess_shell")),)
        ),
        "async-undo-skips-cancellation": RulePrefilter("prod", ((False, ("await",)), (False, ("Exception",)))),
        "cancel-owned-task-without-join": RulePrefilter(None, ((False, ("cancel",)),)),
        "complex-postgres-query-requires-architecture-review": RulePrefilter(
            "prod",
            ((False, ("asyncpg", "psycopg", "psycopg2", "psycopg_pool", "postgresql")),),
        ),
        "defect-xfail-requires-explicit-strict": RulePrefilter("test"),
        "delete-route-returns-no-content": RulePrefilter(
            None, ((False, ("FastAPI", "APIRouter")), (False, ("delete", "api_route")), (False, ("@",)))
        ),
        "duplicate-adjacent-exception-handler": RulePrefilter(None, ((False, ("except",)), (False, ("try",)))),
        "duplicate-branch-prefix": RulePrefilter(None, ((False, ("if",)), (False, ("else",)))),
        "duplicate-branch-tail": RulePrefilter(None, ((False, ("if",)), (False, ("else",)))),
        "duplicate-closed-pure-helper": RulePrefilter(None, ((False, (".group",)),)),
        "duplicate-module-helper": RulePrefilter("prod"),
        "duplicate-pytest-fixture-params": RulePrefilter("test", ((False, ("params",)),)),
        "escape-like-pattern-input": RulePrefilter("prod", ((False, ("%", "\\")),)),
        "excessive-commentary": RulePrefilter(None, ((False, ("#",)),)),
        "exit-stack-requires-lifecycle-owner": RulePrefilter(None, ((False, ("ExitStack", "AsyncExitStack")),)),
        "failed-close-skips-next": RulePrefilter(
            "prod",
            (
                (False, ("await",)),
                (False, ("close", "cleanup", "disconnect", "shutdown", "stop", "teardown", "terminate")),
            ),
        ),
        "failed-probe-zero-threshold": RulePrefilter("prod", ((False, ("returncode",)), (False, ("count",)))),
        "fakes-in-shared-location": RulePrefilter("test"),
        "fastapi-class-router-contract": RulePrefilter("prod", ((False, ("FastAPI", "APIRouter", "fastapi")),)),
        "fastapi-explicit-openapi-contract": RulePrefilter("prod", ((False, ("FastAPI", "APIRouter", "fastapi")),)),
        "fastapi-route-declares-security": RulePrefilter("prod", ((False, ("FastAPI", "APIRouter", "fastapi")),)),
        "http-exception-detail-is-code": RulePrefilter(None, ((False, ("HTTPException",)),)),
        "iac-source-coupled-test": RulePrefilter("test"),
        "inline-single-use-fixture": RulePrefilter(None, ((False, ("fixture",)),)),
        "inline-single-use-local": RulePrefilter("prod", ((False, ("def", "async")),)),
        "invalid-pydantic-field-default": RulePrefilter("prod", ((False, ("class",)),)),
        "mock-without-spec": RulePrefilter("test"),
        "named-record-at-boundaries": RulePrefilter("prod"),
        "nan-hidden-by-builtin-min": RulePrefilter("prod", ((False, ("isfinite",)),)),
        "negative-only-http-status-assertion": RulePrefilter("test"),
        "no-all-string-record": RulePrefilter("prod", ((False, ("str",)),)),
        "no-analytical-aggregation-in-postgres-store": RulePrefilter(
            "prod",
            ((False, ("psycopg", "asyncpg", "sqlalchemy", "sqlmodel", "execute", "executemany", "fetch", "query")),),
        ),
        "no-assert-all-of-possibly-empty": RulePrefilter("test", ((False, ("assert",)), (False, ("all",)))),
        "no-async-client-in-constructor": RulePrefilter(
            None, ((False, ("__init__", "__post_init__", "model_post_init")), (False, ("AsyncClient",)))
        ),
        "no-async-function-cache": RulePrefilter(None, ((False, ("async",)),)),
        "no-asyncio-mark-in-auto-mode": RulePrefilter("test", ((False, ("asyncio",)),)),
        "no-bare-mock-call-assertion": RulePrefilter(
            "test", ((False, ("called", "assert_awaited", "call_count", "await_count")),)
        ),
        "no-bare-test-phase-comments": RulePrefilter("test"),
        "no-before-validator-input-mutation": RulePrefilter(None, ((False, ("field_validator", "model_validator")),)),
        "no-blanket-suppression": RulePrefilter(
            None, ((False, ("#",)), (True, ("sarj-noqa", "pyright", "ruff", "flake8")))
        ),
        "no-bool-coupled-nullable-slot": RulePrefilter("prod", ((False, ("class",)),)),
        "no-boolean-state-soup": RulePrefilter("prod", ((False, ("class",)),)),
        "no-broad-keyword-capture": RulePrefilter(None, ((False, ("*",)), (False, ("def", "async")))),
        "no-call-recording-double": RulePrefilter("test", ((False, ("class",)),)),
        "no-call-time-credential-check": RulePrefilter("prod", ((True, ("settings",)),)),
        "no-carrier-slot-compared-to-nominal": RulePrefilter("prod"),
        "no-chained-logger-bind": RulePrefilter("prod", ((False, ("bind",)),)),
        "no-check-then-subscript": RulePrefilter("prod"),
        "no-collaborator-factory-parameter": RulePrefilter("prod", ((False, ("class",)),)),
        "no-conflicting-pydantic-alias-validation": RulePrefilter(None, ((False, ("model_config",)),)),
        "no-contradictory-type-guard": RulePrefilter(None, ((False, ("TypeGuard", "TypeIs")),)),
        "no-copied-enum-members": RulePrefilter("prod"),
        "no-correlated-conditional-arguments": RulePrefilter("prod"),
        "no-cors-wildcard-with-credentials": RulePrefilter(None, ((False, ("CORSMiddleware",)),)),
        "no-create-verb-in-post-path": RulePrefilter(
            None, ((False, ("FastAPI", "APIRouter")), (False, ("post", "api_route")), (False, ("@",)))
        ),
        "no-credential-delete-on-any-error-status": RulePrefilter("prod"),
        "no-database-programmability": RulePrefilter(None, ((True, ("function", "trigger")),)),
        "no-default-only-field": RulePrefilter(None, ((False, ("Field",)), (False, ("class",)))),
        "no-default-server-poll-in-test": RulePrefilter(None, ((False, ("serve_forever",)),)),
        "no-delete-statement": RulePrefilter(None, ((False, ("del",)),)),
        "no-dict-literal-from-dict": RulePrefilter("prod", ((False, ("from_dict", "model_validate")),)),
        "no-double-encoded-json-log-field": RulePrefilter(
            "prod",
            (
                (False, ("dumps", "model_dump_json")),
                (False, ("loguru", "logging", "severity")),
            ),
        ),
        "no-dual-shape-model-field-reader": RulePrefilter(None, ((False, ("getattr",)),)),
        "no-dunder-all": RulePrefilter(None, ((False, ("__all__",)),)),
        "no-duplicate-dunder-all-entry": RulePrefilter(None, ((False, ("__all__",)),)),
        "no-duplicate-field-validator-body": RulePrefilter(None, ((False, ("field_validator",)), (False, ("class",)))),
        "no-duplicate-record-class": RulePrefilter("prod", ((False, ("class",)),)),
        "no-duplicate-type-alias": RulePrefilter("prod", ((False, ("Annotated",)),)),
        "no-dynamic-builtins": RulePrefilter(
            None,
            (
                (
                    False,
                    (
                        "locals",
                        "globals",
                        "compile",
                        "__import__",
                        "delattr",
                        "getattr",
                        "hasattr",
                        "setattr",
                        "exec",
                        "eval",
                        "breakpoint",
                    ),
                ),
            ),
        ),
        "no-eager-asyncio-task-fanout": RulePrefilter("prod", ((False, ("async",)),)),
        "no-empty-before-validator-return": RulePrefilter("prod", ((False, ("model_validator",)),)),
        "no-empty-nominal-id": RulePrefilter("prod"),
        "no-empty-string-default": RulePrefilter("prod"),
        "no-copied-column-list": RulePrefilter("prod", ((False, ("psycopg", "psycopg2", "psycopg_pool", "asyncpg")),)),
        "no-copied-time-condition": RulePrefilter(
            "prod", ((False, ("psycopg", "psycopg2", "psycopg_pool", "asyncpg")),)
        ),
        "no-numbered-row-columns": RulePrefilter(
            "prod", ((False, ("fetchone", "fetchall", "fetchmany", "first_row", "result_rows")),)
        ),
        "no-nearly-copied-model": RulePrefilter("prod", ((False, ("pydantic", "pydantic_settings")),)),
        "no-empty-update-model": RulePrefilter("prod", ((False, ("MISSING", "model_fields_set", "exclude_unset")),)),
        "no-erased-enum-argument": RulePrefilter("prod"),
        "no-erased-literal-argument": RulePrefilter("prod"),
        "no-erased-nominal-argument": RulePrefilter("prod"),
        "no-erased-nominal-return": RulePrefilter("prod"),
        "no-erased-numeric-bound": RulePrefilter("prod"),
        "no-escaped-json-for-model": RulePrefilter("prod"),
        "no-exception-text-in-500-detail": RulePrefilter("prod", ((False, ("HTTPException",)),)),
        "no-excessive-cognitive-complexity": RulePrefilter(None, ((False, ("def", "async", "lambda")),)),
        "no-fail-open-settings": RulePrefilter("prod", ((False, ("except", "*")),)),
        "no-failure-conflated-with-absence": RulePrefilter("prod", ((False, ("except",)),)),
        "no-false-default-in-patch-model": RulePrefilter("prod", ((False, ("False",)),)),
        "no-fastapi-default-parameter-marker": RulePrefilter(
            "prod",
            (
                (False, ("fastapi",)),
                (False, ("Body", "Cookie", "Depends", "File", "Form", "Header", "Path", "Query", "Security")),
            ),
        ),
        "no-fastapi-http-exception-handler": RulePrefilter(
            None,
            (
                (False, ("HTTPException",)),
                (False, ("fastapi",)),
                (False, ("exception_handler", "except", "isinstance", "issubclass", "suppress", "match")),
            ),
        ),
        "no-fastapi-on-event": RulePrefilter(None, ((False, ("on_event",)),)),
        "no-field-by-field-model-copy": RulePrefilter("prod"),
        "no-field-write-after-construction": RulePrefilter("prod"),
        "no-file-level-escape-hatch-suppression": RulePrefilter(None, ((False, ("#",)), (True, ("ruff",)))),
        "no-fixed-message-property-on-model": RulePrefilter("prod", ((False, ("class",)),)),
        "no-fixed-sleep-before-assert": RulePrefilter(None, ((False, ("sleep",)), (False, ("assert",)))),
        "no-fixed-sleep-in-loop": RulePrefilter("prod", ((False, ("sleep",)),)),
        "no-folded-bad-request-not-found": RulePrefilter("prod"),
        "no-formatted-error-return": RulePrefilter("prod"),
        "no-forwarding-service": RulePrefilter("prod", ((False, ("class",)), (False, ("self",)))),
        "no-frozen-after-validator-field-write": RulePrefilter("prod", ((False, ("model_validator",)),)),
        "no-future-annotations-py314": RulePrefilter(None, ((False, ("__future__",)), (False, ("annotations",)))),
        "no-gather-first-exception-reraise": RulePrefilter("prod", ((False, ("return_exceptions",)),)),
        "no-gathered-cancellation-as-success": RulePrefilter("prod", ((False, ("return_exceptions",)),)),
        "no-guarded-flag-pair": RulePrefilter("prod", ((False, ("raise",)),)),
        "no-guessed-event-loop-turns": RulePrefilter(None, ((False, ("sleep", "checkpoint")),)),
        "no-hand-run-coroutine-test": RulePrefilter(
            "test", ((False, ("asyncio",)), (False, ("async",)), (False, ("run",)))
        ),
        "no-hidden-blocking-call-in-async": RulePrefilter("prod", ((False, ("async def",)),)),
        "no-hidden-constructor-fallback": RulePrefilter("prod"),
        "no-http-exception-in-services": RulePrefilter("prod", ((False, ("HTTPException",)), (False, ("raise",)))),
        "no-http-exception-not-found": RulePrefilter(None, ((False, ("HTTPException",)),)),
        "no-imperative-enum-subset-rejection": RulePrefilter("prod", ((False, ("def", "async")),)),
        "no-import-retention-constant": RulePrefilter(None, ((False, ("import",)),)),
        "no-impossible-pydantic-field-bounds": RulePrefilter(None, ((False, ("Field", "pydantic")),)),
        "no-impossible-retry-end": RulePrefilter(
            "prod", ((False, ("for",)), (False, ("AssertionError", "assert False", "Retrying", "range", "None")))
        ),
        "no-impure-value-model-or-property": RulePrefilter("prod"),
        "no-injected-dependency-close": RulePrefilter(
            "prod", ((False, ("__init__",)), (False, ("close", "exit", "shutdown")))
        ),
        "no-injected-module-loader": RulePrefilter("prod", ((False, ("def", "async", "lambda")),)),
        "no-invalid-argument-name-suppression": RulePrefilter(
            None,
            ((False, ("#",)), (True, ("n803", "invalid-argument-name", "non-lowercase-parameter-name"))),
        ),
        "no-invalid-pydantic-bypass": RulePrefilter("prod"),
        "no-invalid-pydantic-validator-return": RulePrefilter(None, ((False, ("field_validator",)),)),
        "no-json-schema-example-values": RulePrefilter("prod", ((False, ("json_schema_extra",)),)),
        "no-keyed-accessor-helper": RulePrefilter("prod", ((False, ("str",)), (False, ("def", "async")))),
        "no-legacy-http-status-name": RulePrefilter(
            None,
            (
                (
                    False,
                    (
                        "REQUEST_ENTITY_TOO_LARGE",
                        "REQUEST_URI_TOO_LONG",
                        "REQUESTED_RANGE_NOT_SATISFIABLE",
                        "UNPROCESSABLE_ENTITY",
                    ),
                ),
            ),
        ),
        "no-length-assert-before-unpacking": RulePrefilter("test", ((False, ("assert",)), (False, ("len",)))),
        "no-literal-flag-argument": RulePrefilter("prod", ((False, ("bool",)),)),
        "no-logical-or-fallback": RulePrefilter("prod"),
        "no-loguru-diagnose-default": RulePrefilter("prod", ((False, ("loguru",)),)),
        "no-loguru-exc-info": RulePrefilter(None, ((False, ("exc_info",)),)),
        "no-loguru-printf-format": RulePrefilter(None, ((False, ("loguru",)),)),
        "no-loguru-rendered-template": RulePrefilter("prod", ((False, ("loguru",)),)),
        "no-magic-arithmetic": RulePrefilter("prod"),
        "no-match-for-early-return": RulePrefilter(None, ((False, ("match",)), (False, ("return",)))),
        "no-method-contradicting-route": RulePrefilter(
            None, ((False, ("@",)), (False, ("FastAPI", "APIRouter", "fastapi")))
        ),
        "no-mirror-model": RulePrefilter("prod"),
        "no-missing-money-as-zero": RulePrefilter("prod"),
        "no-mocked-pydantic-value-object": RulePrefilter("test"),
        "no-json-log-envelope-overwrite": RulePrefilter("prod", ((False, ("json",)), (False, ("severity",)))),
        "no-non-finite-json-log-line": RulePrefilter(
            "prod", ((False, ("json", "serialize")), (False, ("loguru", "logging", "severity")))
        ),
        "no-model-dump-json-default": RulePrefilter(None, ((False, ("model_dump",)),)),
        "no-model-dump-revalidate": RulePrefilter("prod", ((False, ("model_dump",)),)),
        "no-model-fields-set-merge": RulePrefilter(None, ((False, ("model_fields_set",)), (False, ("def", "async")))),
        "no-mutable-field-on-frozen-model": RulePrefilter(
            None, ((False, ("class",)), (False, ("frozen", "NamedTuple")))
        ),
        "no-mutable-module-state": RulePrefilter("prod"),
        "no-mutating-container-transform": RulePrefilter(None, ((False, ("def", "async")),)),
        "no-naive-cursor-datetime": RulePrefilter("prod", ((False, ("fromisoformat",)),)),
        "no-nested-pool-acquisition": RulePrefilter("prod", ((False, ("with", "async")),)),
        "no-nested-pydantic-field-validator": RulePrefilter("prod"),
        "no-none-passthrough-parameter": RulePrefilter("prod", ((False, ("None",)), (False, ("def", "async")))),
        "no-nonempty-only-assertion": RulePrefilter("test", ((False, ("assert",)),)),
        "no-nonlocal-statement": RulePrefilter(None, ((False, ("def",)),)),
        "no-nullable-collaborator": RulePrefilter("prod"),
        "no-nullable-dependency-fallback": RulePrefilter("prod", ((False, ("def", "async")),)),
        "no-nullable-tenant-scope": RulePrefilter("prod"),
        "no-offset-pagination": RulePrefilter(None, ((True, ("offset", "page")),)),
        "no-optional-status-enum-field": RulePrefilter("prod"),
        "no-partial-json-guard": RulePrefilter(
            "prod",
            (
                (False, ("try",)),
                (False, ("JSONDecodeError", "ValidationError")),
                (False, ("json",)),
            ),
        ),
        "no-partial-type-is": RulePrefilter(None, ((False, ("TypeIs",)),)),
        "no-partial-zoneinfo-guard": RulePrefilter(None, ((False, ("ZoneInfo",)), (False, ("try",)))),
        "no-per-call-client": RulePrefilter("prod"),
        "no-per-call-http-client": RulePrefilter("prod", ((False, ("httpx", "aiohttp")),)),
        "no-per-call-type-adapter": RulePrefilter("prod"),
        "no-permissive-pydantic-input-config": RulePrefilter("prod", ((False, ("pydantic", "fastapi")),)),
        "no-placeholder-field-default": RulePrefilter("prod"),
        "no-positional-psycopg-row-escape": RulePrefilter(
            "prod", ((False, ("cursor",)), (False, ("fetchone", "fetchall", "fetchmany")))
        ),
        "no-presence-mirror-flag": RulePrefilter("prod", ((False, ("bool",)),)),
        "no-provably-dead-mock-configuration": RulePrefilter("test"),
        "no-psycopg-execution-in-loop": RulePrefilter(
            None, ((False, ("psycopg",)), (True, _STATEMENT_TOKENS), (False, ("for", "while")))
        ),
        "no-psycopg-execution-outside-injected-owner": RulePrefilter(
            None, ((True, (*_STATEMENT_TOKENS, "stream", "copy")),)
        ),
        "no-pydantic-populate-by-name": RulePrefilter(None, ((False, ("populate_by_name",)),)),
        "no-pydantic-validation-opt-out": RulePrefilter("prod"),
        "no-pydantic-validator-decorator": RulePrefilter(None, ((False, ("pydantic",)),)),
        "no-raise-in-result-function": RulePrefilter("prod", ((False, ("raise",)),)),
        "no-raising-protocol-method": RulePrefilter(
            None, ((False, ("class",)), (False, ("Protocol",)), (False, ("raise",)))
        ),
        "no-random-uuid-in-sql": RulePrefilter(None, ((True, ("gen_random_uuid", "uuid_generate_v4")),)),
        "no-raw-feature-flag-key": RulePrefilter("prod", ((False, ("openfeature", "posthog")),)),
        "no-raw-redirect-target-check": RulePrefilter("prod"),
        "no-raw-source-text-test-oracle": RulePrefilter("test"),
        "no-recording-store": RulePrefilter("test", ((False, ("class",)),)),
        "no-redeclared-shared-constant": RulePrefilter("prod"),
        "no-redundant-attribute-unpacking": RulePrefilter(None, ((False, ("def", "async")),)),
        "no-redundant-hypothesis-fixture-suppression": RulePrefilter(None, ((False, ("suppress_health_check",)),)),
        "no-redundant-hypothesis-max-examples": RulePrefilter("test", ((False, ("max_examples",)),)),
        "no-redundant-module-alias-exports": RulePrefilter(None, ((False, ("=",)),)),
        "no-redundant-sql-alias": RulePrefilter(None, ((False, ("import",)),)),
        "no-repeated-isinstance-unwrap": RulePrefilter(None, ((False, ("Unset",)), (False, ("isinstance",)))),
        "no-repeated-livekit-model-retry": RulePrefilter("prod", ((False, ("livekit.plugins",)), (False, ("client",)))),
        "no-repeated-route-dependency-annotation": RulePrefilter(
            "prod", ((False, ("fastapi",)), (False, ("Annotated", "dependencies")), (False, ("Depends", "Security")))
        ),
        "no-repeated-test-body": RulePrefilter("test"),
        "no-repeated-unseeded-stdlib-random-in-test": RulePrefilter("test"),
        "no-restated-closed-domain-description": RulePrefilter("prod"),
        "no-retained-feature-flag": RulePrefilter("prod"),
        "no-select-star": RulePrefilter("prod", ((True, ("select",)), (False, ("*",)))),
        "no-service-behavior-in-settings": RulePrefilter("prod"),
        "no-session-advisory-lock-on-pooled-connection": RulePrefilter("prod", ((True, ("advisory_lock",)),)),
        "no-shallow-container-type-guard": RulePrefilter(None, ((False, ("TypeGuard", "TypeIs")),)),
        "no-shared-mutable-default": RulePrefilter(None, ((False, ("def", "async", "lambda")),)),
        "no-single-arm-class-match": RulePrefilter(None, ((False, ("match",)),)),
        "no-single-class-wildcard-match": RulePrefilter(None, ((False, ("match",)),)),
        "no-singleton-store-call-in-loop": RulePrefilter("prod"),
        "no-skip-for-missing-repository-file": RulePrefilter(
            None, ((False, ("skip",)), (False, ("__file__",)), (False, ("exists", "is_file", "is_dir")))
        ),
        "no-slash-collection-root-under-prefix": RulePrefilter(
            None, ((False, ("FastAPI", "APIRouter")), (False, ("@",)), (False, ("/",)))
        ),
        "no-sql-absence-sentinel": RulePrefilter("prod", ((True, ("coalesce",)),)),
        "no-splitlines-for-json-lines": RulePrefilter(
            "prod", ((False, ("splitlines", "iter_lines")), (True, ("json",)))
        ),
        "no-sql-day-without-time-zone": RulePrefilter("prod", ((False, ("SELECT",)),)),
        "no-state-dependent-nullable": RulePrefilter("prod"),
        "no-string-concat-in-loop": RulePrefilter(None, ((False, ("+", "{", "*", "|")), (False, ("for", "while")))),
        "no-stringified-nominal-id": RulePrefilter("prod"),
        "no-stringified-optional": RulePrefilter("prod"),
        "no-super-linear-regex": RulePrefilter("prod", ((False, ("re",)),)),
        "no-swallowed-asyncio-cancellation": RulePrefilter("prod", ((False, ("CancelledError",)),)),
        "no-swallowed-exception": RulePrefilter("prod", ((False, ("except",)), (False, ("try",)))),
        "no-sys-path-mutation": RulePrefilter(None, ((False, ("sys",)),)),
        "no-task-spawn-in-constructor": RulePrefilter("prod"),
        "no-test-method-grafting": RulePrefilter("test"),
        "no-timedelta-seconds": RulePrefilter(None, ((False, (".seconds",)),)),
        "no-trailing-bare-return": RulePrefilter(None, ((False, ("return",)),)),
        "no-transport-error-text-in-log": RulePrefilter("prod"),
        "no-type-checking-only-model-annotation": RulePrefilter("prod", ((False, ("TYPE_CHECKING",)),)),
        "no-reused-iterable-parameter": RulePrefilter("prod", ((False, ("Iterable",)),)),
        "no-unbounded-asyncio-gather-fanout": RulePrefilter("prod", ((False, ("gather",)),)),
        "no-unclosed-forwarded-async-generator": RulePrefilter("prod", ((False, ("async for",)),)),
        "no-ungrouped-currency": RulePrefilter("prod"),
        "no-unguarded-min-max": RulePrefilter("prod"),
        "no-unguarded-next": RulePrefilter("prod"),
        "no-unguarded-split-index": RulePrefilter("prod"),
        "no-unimplemented-test-double": RulePrefilter("test", ((False, ("class",)),)),
        "no-uninspected-speech-handle-await": RulePrefilter("prod"),
        "require-crash-safe-validation-response": RulePrefilter(
            "prod", ((False, ("fastapi",)), (False, ("FastAPI", "RequestValidationError")))
        ),
        "sip-create-sent-once": RulePrefilter("prod", ((False, ("create_", "sip_participant")), (False, ("livekit",)))),
        "no-unique-violation-message-match": RulePrefilter("prod"),
        "no-unknown-pydantic-validator-field": RulePrefilter(None, ((False, ("field_validator", "field_serializer")),)),
        "no-unobserved-task-exception": RulePrefilter(
            None, ((False, ("create_task", "ensure_future", "run_in_executor", "run_coroutine_threadsafe", "shield")),)
        ),
        "no-unread-failure-reason": RulePrefilter("test", ((False, ("isinstance",)),)),
        "no-unscoped-async-client-factory": RulePrefilter("prod", ((False, ("httpx",)), (False, ("Client", "client")))),
        "no-unused-private-default": RulePrefilter(None, ((False, ("def", "class _")), (False, ("=",)))),
        "no-unused-underscored-keyword-parameter": RulePrefilter(None, ((False, ("_",)),)),
        "no-unused-value-marker": RulePrefilter(None, ((False, ("_",)), (False, ("=",)))),
        "no-upsert-conflict-key-assignment": RulePrefilter("prod", ((True, ("conflict",)),)),
        "no-utc-date-as-today": RulePrefilter("prod", ((False, ("now",)),)),
        "no-uvicorn-default-log-config": RulePrefilter("prod", ((False, ("uvicorn",)),)),
        "no-vague-suppression-description": RulePrefilter(
            None, ((False, ("#",)), (True, ("noqa", "pyright", "ruff", "type:")))
        ),
        "no-validation-error-text-in-log": RulePrefilter(
            "prod", ((False, ("ValidationError", "ValueError")), (False, ("except",)))
        ),
        "no-value-error-forwarder": RulePrefilter(None, ((False, ("ValueError",)),)),
        "no-wall-clock-in-event-identity": RulePrefilter("prod", ((False, ("now", "utcnow", "today", "time")),)),
        "no-wide-interface": RulePrefilter("prod"),
        "no-work-verb-get-route": RulePrefilter(
            None, ((False, ("FastAPI", "APIRouter")), (False, ("get", "api_route")), (False, ("@",)))
        ),
        "opaque-parametrize-case-needs-id": RulePrefilter("test"),
        "over-mocked-test": RulePrefilter("test"),
        "prefer-application-model-joins": RulePrefilter("prod", ((True, ("join",)),)),
        "prefer-autospec-for-callable-mock": RulePrefilter("test", ((False, ("Mock",)),)),
        "prefer-aware-datetime-input": RulePrefilter("prod"),
        "prefer-callback-protocol": RulePrefilter(
            "prod", ((False, ("Callable",)), (False, ("Awaitable", "Coroutine")))
        ),
        "prefer-class-row": RulePrefilter("prod", ((False, ("psycopg",)),)),
        "prefer-configured-cloud-scope": RulePrefilter("prod"),
        "prefer-connection-execute": RulePrefilter(None, ((False, ("psycopg",)), (False, ("cursor",)))),
        "prefer-constant-time-secret-compare": RulePrefilter("prod", ((False, ("==", "!=")),)),
        "prefer-contextlib-closing": RulePrefilter(None, ((False, ("finally",)), (False, ("close",)))),
        "prefer-contextvar-token-with": RulePrefilter(None, ((False, ("ContextVar",)),)),
        "prefer-coordinated-state-owner": RulePrefilter("prod", ((False, ("dict",)),)),
        "prefer-dataclass-slots": RulePrefilter("prod", ((False, ("dataclass",)),)),
        "prefer-decimal-money": RulePrefilter("prod", ((False, ("float", "Float")),)),
        "prefer-declarative-batch-validation": RulePrefilter("prod", ((False, ("model_validate",)),)),
        "prefer-defaultdict": RulePrefilter(None, ((False, ("setdefault", "get")),)),
        "prefer-digest-field-type": RulePrefilter("prod", ((True, ("sha", "sha256", "sha1", "md5")),)),
        "prefer-direct-import-module": RulePrefilter(None, ((False, ("import_module",)),)),
        "prefer-direct-iteration": RulePrefilter(None, ((False, ("range",)), (False, ("for",)))),
        "prefer-discriminated-model-union": RulePrefilter("prod", ((False, ("class",)),)),
        "prefer-email-field-type": RulePrefilter("prod", ((True, ("email",)),)),
        "prefer-exception-propagation": RulePrefilter(None, ((False, ("except",)), (False, ("try",)))),
        "prefer-explicit-class-contract": RulePrefilter("prod"),
        "prefer-explicit-state-union": RulePrefilter("prod", ((False, ("class",)),)),
        "prefer-explicit-value-model-construction": RulePrefilter(
            None, ((False, ("__post_init__", "model_post_init", "__post_init_post_parse__")),)
        ),
        "prefer-frozen-dataclass": RulePrefilter("prod", ((False, ("dataclass",)),)),
        "prefer-fstring-over-concat": RulePrefilter(None, ((False, ("+",)),)),
        "prefer-grouped-settings": RulePrefilter("prod"),
        "prefer-immutable-module-constant": RulePrefilter("prod"),
        "prefer-injected-dependency-over-monkeypatch": RulePrefilter("test"),
        "prefer-injected-service": RulePrefilter("prod"),
        "prefer-hashlib-file-digest": RulePrefilter(None, ((False, ("hashlib",)), (False, ("update",)))),
        "prefer-isdecimal-before-int": RulePrefilter(None, ((False, ("isdigit", "isnumeric")),)),
        "prefer-itertools-batched": RulePrefilter(None, ((False, ("range",)),)),
        "prefer-literal-argument-domain": RulePrefilter("prod"),
        "prefer-literal-mapping-value": RulePrefilter("prod"),
        "prefer-literal-over-choice-pattern": RulePrefilter(None, ((False, ("pattern", "regex")),)),
        "prefer-literal-record-field": RulePrefilter("prod"),
        "prefer-match-exception-dispatch": RulePrefilter(None, ((False, ("isinstance",)), (False, ("if",)))),
        "prefer-match-none-check": RulePrefilter(None, ((False, ("None",)),)),
        "prefer-match-type-dispatch": RulePrefilter(None, ((False, ("isinstance", "match")),)),
        "prefer-model-validate-json": RulePrefilter(None, ((False, ("loads", "dumps", "Request")),)),
        "prefer-monkeypatch-for-process-state-in-test": RulePrefilter("test"),
        "prefer-monotonic-for-elapsed-time": RulePrefilter(None, ((False, ("time",)),)),
        "prefer-named-literal-alias": RulePrefilter(None, ((False, ("Literal",)),)),
        "prefer-named-field-constraint-alias": RulePrefilter("prod", ((False, ("Field", "StringConstraints")),)),
        "prefer-named-sql-parameters": RulePrefilter(
            None, ((False, ("psycopg",)), (False, ("execute", "executemany")))
        ),
        "prefer-named-union-alias": RulePrefilter("prod", ((False, ("|", "Union")),)),
        "prefer-named-state-transition": RulePrefilter("prod"),
        "prefer-native-string-check": RulePrefilter(None, ((False, ("validate_python",)),)),
        "prefer-next-over-search-loop": RulePrefilter(None, ((False, ("for",)),)),
        "prefer-no-key-update-lock": RulePrefilter("prod", ((False, ("psycopg", "asyncpg")), (True, ("update",)))),
        "prefer-nominal-index-key": RulePrefilter(None, ((False, ("dict", "Dict", "Mapping")),)),
        "prefer-nominal-mapping-keys": RulePrefilter("prod"),
        "prefer-nominal-route-parameter": RulePrefilter("prod"),
        "prefer-non-nullable-collection": RulePrefilter("prod"),
        "prefer-nonempty-collection-contract": RulePrefilter("prod", ((False, ("def", "async")),)),
        "prefer-openai-sdk-client": RulePrefilter("prod"),
        "prefer-optional-composite": RulePrefilter("prod", ((False, ("class",)),)),
        "prefer-optional-field-group": RulePrefilter("prod", ((False, ("None",)), (False, ("class",)))),
        "prefer-optional-slot-composite": RulePrefilter("prod", ((False, ("None",)),)),
        "prefer-or-pattern": RulePrefilter(None, ((False, ("match",)), (False, ("case",)))),
        "prefer-outcome-variants": RulePrefilter("prod"),
        "prefer-precise-object-contract": RulePrefilter(None, ((False, ("object",)),)),
        "prefer-pydantic-json-value": RulePrefilter(None, ((False, ("TypeAlias", "type")),)),
        "prefer-pydantic-model-assertion": RulePrefilter("test"),
        "prefer-pytest-dependency-fixtures": RulePrefilter("test"),
        "prefer-pytest-fixture-contract": RulePrefilter("test"),
        "prefer-query-parameter-model": RulePrefilter("prod", ((False, ("fastapi",)), (False, ("Query", "Form")))),
        "prefer-read-only-container-attribute": RulePrefilter("prod"),
        "prefer-read-only-container-parameter": RulePrefilter("prod"),
        "prefer-read-only-mapping-constant": RulePrefilter("prod"),
        "prefer-regex-fullmatch": RulePrefilter("prod", ((False, ("match",)),)),
        "prefer-required-constructor-parameters": RulePrefilter("prod"),
        "prefer-result-over-caught-builtin-error": RulePrefilter("prod", ((False, ("raise",)),)),
        "prefer-result-over-nullable-exception": RulePrefilter(
            "prod", ((False, ("None", "Optional")), (False, ("def", "async")))
        ),
        "prefer-runtime-validation": RulePrefilter(None, ((False, ("TypeGuard",)), (False, ("def", "async")))),
        "prefer-secret-field-type": RulePrefilter("prod"),
        "prefer-self-type-annotation": RulePrefilter(None, ((False, ("class",)),)),
        "prefer-semantic-temporal-types": RulePrefilter("prod"),
        "prefer-set-isdisjoint": RulePrefilter(None, ((False, ("&", "intersection")),)),
        "prefer-shared-nonempty-str": RulePrefilter(None, ((False, ("min_length",)),)),
        "prefer-single-parametrize-contract": RulePrefilter("test", ((False, ("parametrize",)),)),
        "prefer-single-psycopg-cursor": RulePrefilter(
            None, ((False, ("psycopg",)), (False, ("cursor",)), (False, ("async",)))
        ),
        "prefer-struct-over-namedtuple": RulePrefilter("prod"),
        "prefer-typed-cli": RulePrefilter(
            None, ((False, ("argv", "argparse", "optparse", "getopt", "click", "typer")),)
        ),
        "prefer-typed-range-object": RulePrefilter("prod"),
        "prefer-unique-collection-type": RulePrefilter(None, ((False, ("len",)),)),
        "prefer-url-field-type": RulePrefilter(None, ((False, ("url", "uri")),)),
        "prefer-validated-uuid-comparison": RulePrefilter(None, ((False, ("UUID",)), (False, ("==", "!=")))),
        "prefer-walrus-awaited-none-guard": RulePrefilter(
            None, ((False, ("None",)), (False, ("if",)), (False, ("=",)))
        ),
        "prefer-walrus-comprehension-filter": RulePrefilter(
            "prod", ((False, ("for",)), (False, ("if",)), (False, ("(",)))
        ),
        "prefer-walrus-regex-match": RulePrefilter("prod"),
        "prefer-walrus-stream-loop": RulePrefilter(
            "prod", ((False, ("while",)), (False, ("True",)), (False, ("break",)))
        ),
        "prefer-whole-model-comparison": RulePrefilter("test", ((False, ("assert",)),)),
        "prefer-whole-outcome-assertion": RulePrefilter("test", ((False, ("isinstance",)),)),
        "prefer-zoneinfo-type": RulePrefilter(None, ((False, ("ZoneInfoNotFoundError",)), (False, ("try",)))),
        "preserve-json-merge-patch-nulls": RulePrefilter("prod", ((False, ("def", "async")),)),
        "production-derived-test-cases": RulePrefilter("test"),
        "psycopg-sql-format-field-mismatch": RulePrefilter(None, ((False, ("format",)), (False, ("SQL",)))),
        "pytest-fixture-returns-bare-tuple": RulePrefilter("test"),
        "pytest-fixture-returns-closed-resource": RulePrefilter("test", ((False, ("with",)),)),
        "pytest-test-size-budget": RulePrefilter("test"),
        "redundant-class-docstring": RulePrefilter(None, ((False, ("class",)),)),
        "redundant-test-constructor-forwarder": RulePrefilter("test"),
        "repeated-kwarg-heavy-call-in-test": RulePrefilter("test"),
        "repeated-static-call-cases": RulePrefilter("test"),
        "repeated-test-composition": RulePrefilter("test"),
        "replay-contract-insert-requires-duplicate-policy": RulePrefilter(None, ((True, ("insert",)),)),
        "require-bounded-while-loop": RulePrefilter("prod", ((False, ("while",)),)),
        "require-clickhouse-final-prewhere": RulePrefilter("prod", ((True, ("final",)), (True, ("where",)))),
        "require-constrained-api-integer": RulePrefilter("prod", ((False, ("def", "async")),)),
        "require-exp-on-jwt-decode": RulePrefilter("prod", ((False, ("jwt",)),)),
        "require-explicit-frozen-settings-model": RulePrefilter("prod"),
        "require-explicit-psycopg-transaction": RulePrefilter("prod", ((False, ("execute",)),)),
        "require-explicit-pydantic-model-config": RulePrefilter("prod", ((False, ("pydantic",)),)),
        "require-explicit-service-contract": RulePrefilter("prod"),
        "require-explicit-session-recording": RulePrefilter("prod", ((False, ("livekit",)), (False, ("start",)))),
        "require-finite-timedelta-input": RulePrefilter(None, ((False, ("timedelta",)),)),
        "require-injectable-retry-sleep": RulePrefilter("prod", ((False, ("tenacity",)),)),
        "require-keyword-only-swap-prone-params": RulePrefilter("prod"),
        "require-masked-mcp-errors": RulePrefilter("prod", ((False, ("FastMCP",)),)),
        "require-nodecode-for-splitting-settings-field": RulePrefilter("prod", ((False, ("class",)),)),
        "require-none-default-in-override-settings": RulePrefilter("prod"),
        "require-oauth-callback-error-params": RulePrefilter(
            "prod", ((False, ("code",)), (False, ("state",)), (False, ("def", "async")))
        ),
        "require-port-for-service": RulePrefilter(None, ((False, ("class",)),)),
        "require-precise-factory-signature": RulePrefilter("prod"),
        "require-public-dependency-contract": RulePrefilter("prod"),
        "require-pydantic-for-external-json": RulePrefilter(None, ((False, ("loads", "json")),)),
        "require-pydantic-for-structured-payload": RulePrefilter("prod", ((False, ("def", "async")),)),
        "require-pydantic-ordinal-lower-bound": RulePrefilter("prod"),
        "require-request-model-length-bounds": RulePrefilter("prod", ((False, ("BaseModel",)),)),
        "require-server-shutdown-timeout": RulePrefilter("prod", ((False, ("uvicorn",)),)),
        "require-tenacity-reraise": RulePrefilter("prod", ((False, ("tenacity",)), (False, ("stop",)))),
        "require-total-enum-mapping": RulePrefilter("prod"),
        "require-websocket-heartbeat": RulePrefilter("prod", ((False, ("ws_connect",)),)),
        "restated-test-docstring": RulePrefilter("test"),
        "server-proxied-file-upload": RulePrefilter("prod"),
        "service-singleton-delegates-to-bulk": RulePrefilter("prod"),
        "shared-mutable-pydantic-factory": RulePrefilter(None, ((False, ("default_factory",)),)),
        "stable-retry-idempotency-key": RulePrefilter("prod"),
        "stale-docstring-parameter": RulePrefilter(None, ((False, (":param", ":arg", ":kw", ":keyword")),)),
        "stepdown": RulePrefilter("prod"),
        "store-field-update-reuses-upsert": RulePrefilter(
            None, ((False, ("upsert", "def set_", "def update_")), (False, ("class",)))
        ),
        "store-get-delegates-to-bulk-read": RulePrefilter(None, ((False, ("class",)), (False, ("def",)))),
        "store-insert-requires-explicit-conflict-policy": RulePrefilter(None, ((True, ("insert",)),)),
        "store-method-repeats-entity": RulePrefilter("prod"),
        "subprocess-kill-without-reap": RulePrefilter(None, ((False, ("kill",)), (False, ("except",)))),
        "test-without-explicit-oracle": RulePrefilter("test"),
        "timestamp-order-requires-tiebreaker": RulePrefilter(None, ((True, ("order",)), (True, ("by",)))),
        "unused-test-factory-option": RulePrefilter("test"),
        "validator-returns-witness": RulePrefilter("prod"),
    }
)
