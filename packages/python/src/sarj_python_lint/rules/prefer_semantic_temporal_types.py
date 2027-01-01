from __future__ import annotations

import ast
from math import inf
from typing import TYPE_CHECKING, Literal, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    DiagnosticSeverity,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, bit_or_members
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._deadline_durations import deadlines_held_as_durations
from sarj_python_lint.rules._declared_contracts import DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._duration_boundaries import functions_returning_seconds, parameters_made_timedelta
from sarj_python_lint.rules._imports import TYPING_SOURCES, ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._scalar_aliases import scalar_members
from sarj_python_lint.rules._test_composition import call_arguments
from sarj_python_lint.rules._typer_cli import registered_typer_commands
from sarj_python_lint.rules._unnamed_time_units import (
    name_has_time_unit,
    unnamed_second_attributes,
    unnamed_time_units,
)
from sarj_python_lint.rules._value_models import value_model


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext

type _TemporalKind = Literal["instant", "duration"]

_UNITS = frozenset({"ms", "milliseconds", "us", "microseconds", "s", "seconds", "minutes", "hours"})
_INSTANTS = frozenset({"created", "updated", "expires", "expired", "deleted", "received", "sent", "timestamp"})
_DURATIONS = frozenset({"ttl", "duration", "timeout", "elapsed", "delay", "interval", "latency"})
_AMOUNT_NAMES = frozenset(f"{role}_{unit}" for role in ("received", "sent") for unit in ("seconds", "minutes", "hours"))
_OFFSET_NAMES = frozenset({"timestamp_ms", "timestamp_milliseconds"})
_NUMERIC_TYPES = frozenset({"int", "float"})
_PYDANTIC_NUMBERS = frozenset(
    f"{bound}{number}"
    for bound in ("Finite", "Negative", "NonNegative", "NonPositive", "Positive", "Strict")
    for number in ("Float", "Int")
)
_PYDANTIC_SOURCES = frozenset({"pydantic", "pydantic.types"})
_TIMEDELTA_SOURCES = frozenset({"datetime"})
_CLI_PROVIDERS = ("typer.", "click.")
_CLICK_DECORATORS = frozenset({"click.argument", "click.command", "click.group", "click.option"})
_CLI_REGISTRATIONS = frozenset({"callback", "command"})
_STRING_TYPE = frozenset({"str"})
_STRING_INSTANT_SUFFIXES = ("_at", "_timestamp")
_HEADER = "from pydantic import BaseModel\nclass CacheEntry(BaseModel):\n"
_SUMMARY = "Use semantic types for temporal values, name the unit of a numeric time constant, attribute or result, and call a timedelta a timeout, not a deadline."


@final
class PreferSemanticTemporalTypes(ProjectRule):
    id = "prefer-semantic-temporal-types"
    code = "SARJ573"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary=_SUMMARY,
        rationale="Primitive numbers erase the distinction between instants and durations and allow accidental mixing of units. A constant such as REQUEST_TIMEOUT = 5 hides its unit: the reader must find the call that uses it. Strings leave Pydantic instant fields unparsed.",
        remediation="Represent instants with datetime, or Pydantic AwareDatetime when timezone awareness is required. Represent durations and TTLs with timedelta. Give a constant a timedelta, or put the unit in its name when the API it feeds takes a plain number: REQUEST_TIMEOUT_SECONDS. Convert explicit units at boundaries and preserve the serialized contract.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Name-based numeric annotation checks require both a temporal role token and an explicit unit suffix; nanosecond units are excluded because timedelta and datetime hold only microseconds. Named aliases over int or float (type statements, TypeAlias, plain Annotated assignments, local or imported) are resolved, so a DurationSeconds alias is still a number. A timedelta field in a Pydantic model serializes as an ISO 8601 duration by default, which changes a published JSON schema: keep the wire format with a PlainSerializer or a separate wire model when consumers expect seconds. The rule checks parameters, return annotations using the function name, and annotated fields of import-proven dataclasses, Pydantic models and settings, and NamedTuples. TypedDict fields are skipped: nothing converts a typed dictionary on its way to JSON, SQL or logs, so its numbers are already the serialized form.",
            "The rule also warns once at a bare int or float parameter named interval or ending in _interval when it has a positive literal default, its name has no unit token, and its original value goes directly to time.sleep or awaited asyncio.sleep. The call must resolve to the standard library import. Computed defaults, argument conversions, Click and Typer commands, test support files and rebound names are outside this check. A function decorated with any .command or .callback attribute counts as a command, but one registered by a plain call such as app.command()(main) does not. The check stays silent when the file also uses sleep, or asyncio.CancelledError for the asyncio form, as a value, because the function called can then no longer be proven. For an internal parameter, use timedelta and call total_seconds at the sleep boundary.",
            "An attribute that a method sets on its own instance to total_seconds() is a warning when its name has no unit token, because the name then reads like the timedelta it came from. The result may pass through int, float, round, abs, min, max or a conditional expression. Arithmetic is skipped because it can change the unit or build a clock reading. A public attribute of a class with a base is skipped because the base may fix its name; a private name that a base fixes is still reported. Each attribute is reported once per class. Local variables, tuple assignments, functions nested in a method, static and class methods, and test support files are outside this check.",
            "A function that returns total_seconds() is a warning when neither its name nor its return annotation has a unit token. The same conversions as for an attribute are followed, and arithmetic is skipped. A numeric parameter is a warning when its name ends in a span word such as timeout, duration or delay and it goes unchanged into a keyword of datetime.timedelta. A function that returns the total_seconds() of its own parameter, or that returns a timedelta, is the conversion boundary and is skipped. So is a count from a name with epoch or from 1970. Both checks also skip functions with a decorator that may register them with a framework, and public methods that a base outside the file may declare. A plain function whose signature a caller fixes, such as a callback, is still reported.",
            "A timedelta under a name that ends in deadline is a warning, because readers take a deadline for a point in time: a callee that starts a fresh timeout from it lets nested calls run longer than the limit. The check covers assignments and parameters that are import-proven datetime.timedelta. Return types are not checked, because a function may return a deadline as an offset into a recording. Names that measure from or to a deadline (before, after, past, until) and the Pub/Sub acknowledgement deadline are skipped, as are attributes of other objects, fields and public attributes of a class with a base, fields under a decorator other than the standard dataclass, and methods that a base outside the file may declare. Those names may be a wire format or belong to a library. A value computed from other durations is reported only when it is annotated.",
            "A function that takes a timedelta and returns a number in its named unit is the conversion this rule asks for, so its return type is skipped. Names such as sent_seconds count an amount of time that was sent or received rather than an instant. Pydantic numbers such as NonNegativeInt and PositiveFloat are reported as warnings.",
            "String fields ending in _at or _timestamp receive ISO datetime advice only on import-proven Pydantic models and settings. Names identify candidates for review. The rule supports transparent Optional and Annotated forms and excludes class metadata, generated files, tests, and signed numeric defaults.",
            "Parameters declared as Typer or Click options or arguments are skipped because those parsers read numbers, not timedelta. Numeric durations are errors; numeric instants and ISO string instants are warnings, because their names are weaker evidence. A numeric timestamp in milliseconds is not reported: in practice it counts from the start of a call or recording, not from an epoch. Convert numeric or ISO datetime values at external boundaries or use an explained local exception where the primitive is required. The rule has no autofix because a change can affect accepted values, timezone semantics, or JSON representation.",
            "An UPPER_CASE module or class constant is a warning when its name ends in cooldown, deadline, delay, duration, grace, timeout, ttl or poll_interval, names no unit, and its value is a bare positive number. A product such as 24 * 60 * 60 is silent because its factors show the unit. So is a constant whose unit stands in a comment on its line, in the comment above it or above its group, or in a string directly below it. Names with a counting word (steps, retries, share) are skipped. A weight, a probability or a network hop count under such a name can still be reported.",
            "Names that a framework may fix are skipped: modules called conf or celeryconfig or ending in settings, and classes ending in Config or Settings, enum members, Pydantic models and annotated class fields. An integer is taken for a code, not a span, when it is hexadecimal, differs by one from the constant beside it, or stands in an ascending run of three integers with one prefix (EXIT_USAGE, EXIT_TIMEOUT) or is a bare word such as TIMEOUT in one. Any other code (CURL_EXIT_TIMEOUT = 28), an IP time to live in hops, a note length in beats and a unit stated only in the module docstring are still reported.",
            "The same warning applies to constants ending in RETRY_DELAYS, BACKOFF_DELAYS or RETRY_BACKOFF with a tuple of bare nonnegative numbers and at least one positive delay. The rule skips lists, computed values, hexadecimal codes and tuple annotations with custom or qualified element types. Comments can identify multipliers or give a unit, including in a type name such as RetrySeconds. The rule cannot infer the unit from callers.",
            "When selected together, this temporal advice supersedes the generic SARJ530 numeric-domain warning at the same field. Exact-code suppressions retain the generic warning when temporal advice is suppressed.",
        ),
        examples={
            "numeric-duration-alias": RuleExample(
                scenario="duration-alias",
                title="A duration hides a float behind an alias",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/message.py": "from typing import Annotated\nfrom pydantic import BaseModel, Field\n"
                    "type DurationSeconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]\n"
                    "class PollPolicy(BaseModel):\n    poll_interval_s: DurationSeconds = 5.0\n    poll_timeout_s: DurationSeconds = 60.0\n"
                },
                focus_path="app/message.py",
                expected_count=2,
                public=True,
            ),
            "timedelta-duration": RuleExample(
                scenario="duration-alias",
                title="The durations are timedeltas",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/message.py": "from datetime import timedelta\nfrom pydantic import BaseModel\n"
                    "class PollPolicy(BaseModel):\n    poll_interval: timedelta = timedelta(seconds=5)\n    poll_timeout: timedelta = timedelta(seconds=60)\n"
                },
                focus_path="app/message.py",
                expected_count=0,
                public=True,
            ),
            "constant-hides-its-unit": RuleExample(
                scenario="constant-unit",
                title="A constant does not say its unit",
                outcome=ExampleOutcome.MATCH,
                files={"app/client.py": "REQUEST_TIMEOUT = 5.0\n"},
                focus_path="app/client.py",
                expected_count=1,
                public=True,
            ),
            "constant-names-its-unit": RuleExample(
                scenario="constant-unit",
                title="A timedelta, or a name with the unit, tells the reader",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/client.py": "from datetime import timedelta\n\nCACHE_TTL = timedelta(minutes=5)\nREQUEST_TIMEOUT_SECONDS = 5.0\n"
                },
                focus_path="app/client.py",
                expected_count=0,
                public=True,
            ),
            "sleep-parameter-hides-unit": RuleExample(
                scenario="sleep-interval",
                title="A sleep call reads an interval whose unit is implicit",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/poll.py": "import time\n\ndef poll(interval: float = 5.0) -> None:\n    time.sleep(interval)\n"
                },
                focus_path="app/poll.py",
                expected_count=1,
                public=True,
            ),
            "sleep-parameter-is-timedelta": RuleExample(
                scenario="sleep-interval",
                title="A sleep call converts an explicit duration to seconds",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/poll.py": "from datetime import timedelta\nimport time\n\n"
                    "def poll(interval: timedelta = timedelta(seconds=5)) -> None:\n"
                    "    time.sleep(interval.total_seconds())\n"
                },
                focus_path="app/poll.py",
                expected_count=0,
                public=True,
            ),
            "attribute-drops-the-unit": RuleExample(
                scenario="seconds-attribute",
                title="An attribute keeps the name but loses the unit",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/cache.py": "from datetime import timedelta\n\nclass KeyCache:\n"
                    "    def __init__(self, max_age: timedelta) -> None:\n        self._max_age = max_age.total_seconds()\n"
                },
                focus_path="app/cache.py",
                expected_count=1,
                public=True,
            ),
            "attribute-keeps-the-duration": RuleExample(
                scenario="seconds-attribute",
                title="The attribute stays a timedelta",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/cache.py": "from datetime import timedelta\n\nclass KeyCache:\n"
                    "    def __init__(self, max_age: timedelta) -> None:\n        self._max_age = max_age\n\n"
                    "    def expired(self, age: timedelta) -> bool:\n        return age > self._max_age\n"
                },
                focus_path="app/cache.py",
                expected_count=0,
                public=True,
            ),
            "result-hides-its-unit": RuleExample(
                scenario="seconds-result",
                title="A function converts a duration and does not say so",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/limits.py": "from datetime import timedelta\n\nSHORT = timedelta(seconds=4)\n\n"
                    "def attempt_timeout() -> float:\n    return SHORT.total_seconds()\n"
                },
                focus_path="app/limits.py",
                expected_count=1,
                public=True,
            ),
            "result-is-timedelta": RuleExample(
                scenario="seconds-result",
                title="The function returns the duration",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/limits.py": "from datetime import timedelta\n\nSHORT = timedelta(seconds=4)\n\n"
                    "def attempt_timeout() -> timedelta:\n    return SHORT\n"
                },
                focus_path="app/limits.py",
                expected_count=0,
                public=True,
            ),
            "parameter-becomes-timedelta": RuleExample(
                scenario="timedelta-parameter",
                title="A function builds the timedelta its caller could have passed",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/cache.py": "from datetime import timedelta\n\n"
                    "def expired(age: timedelta, ttl: int) -> bool:\n    return age > timedelta(seconds=ttl)\n"
                },
                focus_path="app/cache.py",
                expected_count=1,
                public=True,
            ),
            "parameter-is-timedelta": RuleExample(
                scenario="timedelta-parameter",
                title="The caller passes the duration",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/cache.py": "from datetime import timedelta\n\n"
                    "def expired(age: timedelta, ttl: timedelta) -> bool:\n    return age > ttl\n"
                },
                focus_path="app/cache.py",
                expected_count=0,
                public=True,
            ),
            "deadline-is-a-duration": RuleExample(
                scenario="deadline-duration",
                title="A duration is called a deadline",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/export.py": "import asyncio\nfrom datetime import timedelta\n\n"
                    "async def export(deadline: timedelta) -> None:\n"
                    "    async with asyncio.timeout(deadline.total_seconds()):\n        await upload()\n"
                },
                focus_path="app/export.py",
                expected_count=1,
                public=True,
            ),
            "timeout-is-a-duration": RuleExample(
                scenario="deadline-duration",
                title="The duration is a limit, and the deadline is a point in time",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/export.py": "import asyncio\nfrom datetime import timedelta\n\n"
                    "async def export(time_limit: timedelta) -> None:\n"
                    "    deadline = asyncio.get_running_loop().time() + time_limit.total_seconds()\n"
                    "    async with asyncio.timeout_at(deadline):\n        await upload()\n"
                },
                focus_path="app/export.py",
                expected_count=0,
                public=True,
            ),
            "primitive-temporal-boundaries": RuleExample(
                scenario="temporal-boundaries",
                title="A model instant and a function timeout use primitives",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/models.py": _HEADER
                    + "    queued_at: str\n\ndef flush(timeout_seconds: float | None) -> None:\n    pass\n"
                },
                focus_path="app/models.py",
                expected_count=2,
                public=False,
            ),
            "typed-temporal-boundaries": RuleExample(
                scenario="temporal-boundaries",
                title="A model instant and a function timeout retain their types",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from datetime import timedelta\nfrom pydantic import AwareDatetime, BaseModel\nclass CacheEntry(BaseModel):\n    queued_at: AwareDatetime\n\ndef flush(timeout: timedelta | None) -> None:\n    pass\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=False,
            ),
            "epoch-instant": RuleExample(
                title="An epoch instant erases its temporal type",
                outcome=ExampleOutcome.MATCH,
                files={"app/models.py": _HEADER + "    created_ms: int\n    ttl_seconds: float = 60\n"},
                focus_path="app/models.py",
                expected_count=2,
                public=False,
            ),
            "typed-temporal-values": RuleExample(
                title="Instants and durations retain distinct types",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/models.py": "from datetime import timedelta\nfrom pydantic import BaseModel, AwareDatetime\nclass CacheEntry(BaseModel):\n    created_at: AwareDatetime\n    ttl: timedelta\n"
                },
                focus_path="app/models.py",
                expected_count=0,
                public=False,
            ),
            "numeric-settings-instant": RuleExample(
                scenario="settings-provider",
                title="A native settings model retains an epoch integer",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/settings.py": "import pydantic_settings as ps\nclass Settings(ps.BaseSettings):\n    created_ms: int\n"
                },
                focus_path="app/settings.py",
                expected_count=1,
                public=True,
            ),
            "typed-settings-instant": RuleExample(
                scenario="settings-provider",
                title="The native settings model declares an aware instant",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/settings.py": "import pydantic_settings as ps\nfrom pydantic import AwareDatetime\nclass Settings(ps.BaseSettings):\n    created_at: AwareDatetime\n"
                },
                focus_path="app/settings.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        return [
            *self._constant_findings(context),
            *self._annotation_findings(context),
            *_sleep_interval_findings(context, self.code),
            *_second_attribute_findings(context, self.code),
            *_second_result_findings(context, self.code),
            *_timedelta_parameter_findings(context, self.code),
            *_deadline_findings(context, self.code),
        ]

    def _constant_findings(self, context: PythonFileContext) -> list[Diagnostic]:
        return [
            Diagnostic(
                context.path,
                constant.target.lineno,
                constant.target.col_offset + 1,
                self.code,
                (
                    f"`{constant.target.id}` does not say the delays' unit. Name the unit or use a tuple of timedelta values."
                    if constant.schedule
                    else f"`{constant.target.id}` does not say its unit. Use a timedelta, or name its unit, for example `{constant.target.id}_SECONDS`."
                ),
                severity=Severity.WARNING,
            )
            for constant in unnamed_time_units(context)
            if not context.suppressions.is_suppressed(constant.target.lineno, self.code)
        ]

    def _annotation_findings(self, context: PythonFileContext) -> list[Diagnostic]:
        functions = _function_temporal_annotations(context)
        has_field_candidates = any(
            isinstance(field.target, ast.Name)
            and (_temporal_kind(field.target.id) is not None or _string_instant_name(field.target.id))
            for field in context.nodes(ast.AnnAssign)
        )
        if not functions and not has_field_candidates:
            return []
        facts = AnnotationOrigins(context)
        contracts = DeclaredContracts(context)
        findings = [
            _temporal_diagnostic(annotation, kind, context, self.code, severity=severity)
            for annotation, kind in functions.items()
            if not context.suppressions.is_suppressed(annotation.lineno, self.code)
            and (severity := _temporal_severity(annotation, kind, facts, contracts)) is not None
        ]
        if has_field_candidates:
            findings.extend(_field_findings(context, facts, contracts, self.code))
        return findings


def _function_temporal_annotations(context: PythonFileContext) -> dict[ast.expr, str]:
    annotations: dict[ast.expr, str] = {}
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        for parameter, default in _parameter_defaults(function.args).items():
            if (
                parameter.annotation is not None
                and (kind := _temporal_kind(parameter.arg)) is not None
                and not _negative_default(default)
                and not _cli_option(parameter.annotation, default, context)
            ):
                annotations[parameter.annotation] = kind
        if (
            function.returns is not None
            and (kind := _temporal_kind(function.name)) is not None
            and not _converts_timedelta(function.args, context)
        ):
            annotations[function.returns] = kind
    return annotations


def _converts_timedelta(arguments: ast.arguments, context: PythonFileContext) -> bool:
    return any(
        isinstance(node, ast.Name | ast.Attribute)
        and context.module_imports.resolves(node, sources=_TIMEDELTA_SOURCES, symbol="timedelta")
        for parameter in _parameter_defaults(arguments)
        if parameter.annotation is not None
        for node in walk_ast(parameter.annotation)
    )


def _cli_option(annotation: ast.expr, default: ast.expr | None, context: PythonFileContext) -> bool:
    calls = [node for node in (*walk_ast(annotation), default) if isinstance(node, ast.Call)]
    return any(
        (qualified := context.module_imports.resolved_qualified_name(call.func)) is not None
        and qualified.startswith(_CLI_PROVIDERS)
        for call in calls
    )


def _parameter_defaults(arguments: ast.arguments) -> dict[ast.arg, ast.expr | None]:
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(arguments.defaults))
    defaults.extend(arguments.defaults)
    defaults_by_parameter = dict(zip(positional, defaults, strict=True))
    if arguments.vararg is not None:
        defaults_by_parameter[arguments.vararg] = None
    defaults_by_parameter.update(zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True))
    if arguments.kwarg is not None:
        defaults_by_parameter[arguments.kwarg] = None
    return defaults_by_parameter


def _sleep_interval_findings(context: PythonFileContext, code: str) -> Iterator[Diagnostic]:
    if "sleep" not in context.source or "interval" not in context.source or is_test_support_path(context.path):
        return
    parameters = _sleep_interval_parameters(context, code)
    if not parameters:
        return
    facts = AnnotationOrigins(context)
    provenance = facts.provenance
    if "mock" in context.source and provenance.mock_namespace_patching:
        return
    names = frozenset(parameter.arg for parameter in parameters)
    for call in context.nodes(ast.Call):
        if (delay := _sleep_delay(call, names, context)) is None:
            continue
        binding = provenance.runtime_binding(delay.id, delay)
        if not isinstance(binding, ast.arg) or (function := parameters.pop(binding, None)) is None:
            continue
        annotation = binding.annotation
        if (
            not isinstance(annotation, ast.Name)
            or not facts.builtin(annotation, annotation.id, annotation)
            or _is_cli_command(function, facts)
        ):
            continue
        yield Diagnostic(
            context.path,
            binding.lineno,
            binding.col_offset + 1,
            code,
            f"`{binding.arg}` is passed to sleep in seconds. Use timedelta and convert with total_seconds() at the sleep call.",
            severity=Severity.WARNING,
        )


def _second_attribute_findings(context: PythonFileContext, code: str) -> Iterator[Diagnostic]:
    if is_test_support_path(context.path):
        return
    for target in unnamed_second_attributes(context):
        if not context.suppressions.is_suppressed(target.lineno, code):
            yield Diagnostic(
                context.path,
                target.lineno,
                target.col_offset + 1,
                code,
                f"`{target.attr}` holds a plain number of seconds. Store the timedelta and call total_seconds() where the number is needed, or name it `{target.attr}_seconds`.",
                severity=Severity.WARNING,
            )


def _second_result_findings(context: PythonFileContext, code: str) -> Iterator[Diagnostic]:
    if is_test_support_path(context.path):
        return
    for function in functions_returning_seconds(context):
        rename = "" if _temporal_kind(f"{function.name}_seconds") else ", or put seconds in the name"
        if not context.suppressions.is_suppressed(function.lineno, code):
            yield Diagnostic(
                context.path,
                function.lineno,
                function.col_offset + 1,
                code,
                f"`{function.name}` returns a plain number of seconds, which its name does not say. Return the timedelta and call total_seconds() where the number is needed{rename}.",
                severity=Severity.WARNING,
            )


def _timedelta_parameter_findings(context: PythonFileContext, code: str) -> Iterator[Diagnostic]:
    if is_test_support_path(context.path):
        return
    facts: AnnotationOrigins | None = None
    for found in parameters_made_timedelta(context):
        parameter = found.parameter
        if parameter.annotation is None or context.suppressions.is_suppressed(parameter.lineno, code):
            continue
        facts = facts or AnnotationOrigins(context)
        default = _parameter_defaults(found.function.args).get(parameter)
        if (
            _negative_default(default)
            or _temporal_severity(parameter.annotation, "duration", facts, DeclaredContracts(context)) is None
            or _cli_option(parameter.annotation, default, context)
            or _is_cli_command(found.function, facts)
        ):
            continue
        yield Diagnostic(
            context.path,
            parameter.lineno,
            parameter.col_offset + 1,
            code,
            f"`{parameter.arg}` is a number whose unit only the timedelta() call below shows. Take the timedelta as the parameter.",
            severity=Severity.WARNING,
        )


def _deadline_findings(context: PythonFileContext, code: str) -> Iterator[Diagnostic]:
    if is_test_support_path(context.path):
        return
    for found in deadlines_held_as_durations(context):
        if not context.suppressions.is_suppressed(found.node.lineno, code):
            yield Diagnostic(
                context.path,
                found.node.lineno,
                found.node.col_offset + 1,
                code,
                f"`{found.name}` is a timedelta, but a deadline is a point in time. Name the duration `{found.suggestion}`, or pass the time at which the work must end.",
                severity=Severity.WARNING,
            )


def _sleep_interval_parameters(
    context: PythonFileContext, code: str
) -> dict[ast.arg, ast.FunctionDef | ast.AsyncFunctionDef]:
    return {
        parameter: function
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        for parameter, default in _parameter_defaults(function.args).items()
        if _is_unitless_interval(parameter, default) and not context.suppressions.is_suppressed(parameter.lineno, code)
    }


def _is_unitless_interval(parameter: ast.arg, default: ast.expr | None) -> bool:
    name, annotation = parameter.arg, parameter.annotation
    if (
        name.rsplit("_", 1)[-1] != "interval"
        or name_has_time_unit(name)
        or not isinstance(annotation, ast.Name)
        or annotation.id not in _NUMERIC_TYPES
    ):
        return False
    match default:
        case ast.Constant(value=int() | float() as seconds):
            return not isinstance(seconds, bool) and 0 < seconds < inf
        case _:
            return False


def _is_cli_command(function: ast.FunctionDef | ast.AsyncFunctionDef, facts: AnnotationOrigins) -> bool:
    for decorator in function.decorator_list:
        callee = decorator.func if isinstance(decorator, ast.Call) else decorator
        registers = isinstance(callee, ast.Attribute) and callee.attr in _CLI_REGISTRATIONS
        if registers or facts.qualified(callee, callee) in _CLICK_DECORATORS:
            return True
    return "typer" in facts.context.source and function in registered_typer_commands(facts)


def _sleep_delay(call: ast.Call, names: frozenset[str], context: PythonFileContext) -> ast.Name | None:
    delay = (
        call.args[0]
        if call.args
        else next((keyword.value for keyword in call.keywords if keyword.arg == "delay"), None)
    )
    if not isinstance(delay, ast.Name) or delay.id not in names:
        return None
    name = context.static_resource_provenance.runtime_import_name(call.func)
    if name == "time.sleep":
        return delay if len(call.args) == 1 and not call.keywords else None
    if name != "asyncio.sleep" or not isinstance(context.parents.get(call), ast.Await):
        return None
    arguments = call_arguments(call, ("delay", "result"))
    return delay if arguments is not None and arguments.keys() <= {"delay", "result"} else None


def _field_findings(
    context: PythonFileContext, facts: AnnotationOrigins, contracts: DeclaredContracts, code: str
) -> Iterator[Diagnostic]:
    for model in _temporal_models(context, contracts):
        for field in contracts.model_fields(model).values():
            kind = _field_temporal_kind(field)
            if kind is None or context.suppressions.is_suppressed(field.lineno, code):
                continue
            severity = _temporal_severity(field.annotation, kind, facts, contracts)
            if severity is None or (
                kind == "string-instant"
                and not value_model(model, contracts, include_settings=True, include_dataclasses=False)
            ):
                continue
            yield _temporal_diagnostic(field, kind, context, code, severity=severity)


def _temporal_models(context: PythonFileContext, contracts: DeclaredContracts) -> Iterator[DeclaredClass]:
    if contracts.unit is None:
        return
    for declaration in context.nodes(ast.ClassDef):
        model = DeclaredClass(contracts.unit, declaration)
        if value_model(model, contracts, include_settings=True, include_named_tuples=True):
            yield model


def _field_temporal_kind(field: ast.AnnAssign) -> str | None:
    if not isinstance(field.target, ast.Name):
        return None
    name = field.target.id
    if (kind := _temporal_kind(name)) is not None:
        return None if _negative_default(field.value) else kind
    return "string-instant" if _string_instant_name(name) else None


def _temporal_severity(
    annotation: ast.expr, kind: str, facts: AnnotationOrigins, contracts: DeclaredContracts
) -> DiagnosticSeverity | None:
    if kind == "string-instant":
        return Severity.WARNING if _annotation_uses_builtin(annotation, _STRING_TYPE, facts, contracts) else None
    if _annotation_uses_builtin(annotation, _NUMERIC_TYPES, facts, contracts):
        return Severity.ERROR if kind == "duration" else Severity.WARNING
    if contracts.unit is None or contracts.unit.tree is None:
        return None
    imports = ImportIndex.from_tree(contracts.unit.tree, module_scope_only=True)
    pydantic_number = any(
        imports.resolved_symbol(member, sources=_PYDANTIC_SOURCES) in _PYDANTIC_NUMBERS
        for member in _direct_members(annotation, imports)
    )
    return Severity.WARNING if pydantic_number else None


def _direct_members(annotation: ast.expr, imports: ImportIndex) -> Iterator[ast.expr]:
    match AnnotationSemantics.parse(annotation):
        case ast.BinOp(op=ast.BitOr()) as union:
            for member in bit_or_members(union):
                yield from _direct_members(member, imports)
        case ast.Subscript(value=wrapper, slice=arguments):
            match imports.resolved_symbol(wrapper, sources=TYPING_SOURCES), arguments:
                case "Annotated", ast.Tuple(elts=[member, *_]):
                    yield from _direct_members(member, imports)
                case "Optional", member:
                    yield from _direct_members(member, imports)
                case _:
                    pass
        case ast.Name() | ast.Attribute() as member:
            yield member
        case _:
            pass


def _string_instant_name(name: str) -> bool:
    return name.lower().endswith(_STRING_INSTANT_SUFFIXES)


def _annotation_uses_builtin(
    annotation: ast.expr, names: frozenset[str], facts: AnnotationOrigins, contracts: DeclaredContracts
) -> bool:
    return any(
        member is not None
        and member.primitive in names
        and (not member.local or facts.builtin(member.node, member.primitive, annotation))
        for member in scalar_members(annotation, contracts.unit, contracts.project)
    )


def _temporal_diagnostic(
    node: ast.AnnAssign | ast.expr, kind: str, context: PythonFileContext, code: str, *, severity: DiagnosticSeverity
) -> Diagnostic:
    if kind == "string-instant":
        message = "Use datetime or Pydantic AwareDatetime for this ISO datetime field. Preserve the accepted string format at the serialization boundary."
    else:
        preferred = (
            "datetime or Pydantic AwareDatetime for this instant"
            if kind == "instant"
            else "timedelta for this duration"
        )
        message = f"Use {preferred}; convert explicit epoch or duration units at the boundary and preserve serialized contracts."
    return Diagnostic(
        context.path,
        node.lineno,
        node.col_offset + 1,
        code,
        message,
        severity=severity,
    )


def _temporal_kind(name: str) -> _TemporalKind | None:
    tokens = name.lower().split("_")
    if not tokens or tokens[-1] not in _UNITS:
        return None
    instant = not _INSTANTS.isdisjoint(tokens[:-1])
    duration = not _DURATIONS.isdisjoint(tokens[:-1])
    if instant == duration or "_".join(tokens[-2:]) in _AMOUNT_NAMES | _OFFSET_NAMES:
        return None
    return "instant" if instant else "duration"


def _negative_default(value: ast.expr | None) -> bool:
    if isinstance(value, ast.Call):
        defaults = [keyword.value for keyword in value.keywords if keyword.arg == "default"]
        value = defaults[0] if defaults else (value.args[0] if value.args else None)
    return (
        isinstance(value, ast.UnaryOp)
        and isinstance(value.op, ast.USub)
        and isinstance(value.operand, ast.Constant)
        and type(value.operand.value) in {int, float}
    )
