import ast
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import takewhile
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._closed_helpers import closed_references, returns_construction
from sarj_python_lint.rules._closed_methods import closed_method_calls, is_method, takes_receiver
from sarj_python_lint.rules._closed_records import record_constructor, record_references
from sarj_python_lint.rules._helper_calls import HelperCall, helper_call
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._private_default_edits import (
    Function,
    UnusedDefault,
    build_fix,
    names_reached,
    names_used_in_repository,
)
from sarj_python_lint.rules._public_defaults import (
    CallerSearch,
    calls_in_own_module,
    public_functions,
    repository_callers,
    stable_functions,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_RESERVED_OPTION: Final = re.compile(
    r"owner|tenant|org|user|customer|account|role|scope|permission|auth|token|secret|identity|group|phone|email|(?:^|_)ids?$"
    r"|clock|sleep|limit|timeout|deadline|delay|interval",
    re.IGNORECASE,
)
_PATH: Final = "app/reminders.py"
_TEST_PATH: Final = "tests/test_reminders.py"
_TEST_HELPER: Final = """\
def _reminder(name: str{option}) -> Reminder:
    return Reminder(name=name, language={language})


def test_title() -> None:
    assert _reminder("Weekly").title == "Weekly (en)"
"""
_CALLERS: Final = """\
def _reminder(name: str, language: str{default}) -> str:
    return f"{{name}} ({{language}})"


def first_reminder(name: str, language: str) -> str:
    return _reminder(name, language)


def last_reminder(name: str) -> str:
    return _reminder(name{argument})
"""
_UNUSED: Final = _CALLERS.format(default=' = "en"', argument=', language="ar"')
_REQUIRED: Final = _CALLERS.format(default="", argument=', language="ar"')
_USED: Final = _CALLERS.format(default=' = "en"', argument="")
_NEVER_PASSED: Final = _USED.replace("(name, language)", "(name)")
_METHOD: Final = """\
class Reminders:
    def first(self, name: str, language: str) -> str:
        return self._reminder(name, language)

    def _reminder(self, name: str, language: str{default}) -> str:
        return f"{{name}} ({{language}})"
"""
_RECORD: Final = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class _Reminder:
    name: str
    language: str{default}


def first_reminder(name: str, language: str) -> _Reminder:
    return _Reminder(name, language)
"""
_FIXED_LANGUAGE: Final = """\
def _reminder(name: str) -> str:
    return f"{name} (en)"


def first_reminder(name: str) -> str:
    return _reminder(name)


def last_reminder(name: str) -> str:
    return _reminder(name)
"""


@dataclass(frozen=True, slots=True, kw_only=True)
class _UnusedDefaults:
    always_passed: tuple[UnusedDefault, ...]
    never_passed: tuple[UnusedDefault, ...]
    is_forwarded: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class _Options:
    positional: Sequence[UnusedDefault]
    keyword_only: Sequence[UnusedDefault]

    @property
    def every(self) -> tuple[UnusedDefault, ...]:
        return (*self.positional, *self.keyword_only)


@final
class NoUnusedPrivateDefault(ProjectRule):
    id = "no-unused-private-default"
    code = "SARJ807"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Give a private function's parameter or record's field a default only when some calls rely on it.",
        rationale=(
            "A default says that some callers leave the argument out, so a reader looks for the call that does and for "
            "what happens then. When there is none, the default only hides mistakes: a new call that forgets the "
            "argument passes the type check and runs with a value nobody chose. When no call passes a value, the "
            "parameter is an option nobody uses: a reader looks for the call that sets it, and the body handles "
            "values that never arrive."
        ),
        remediation=(
            "When every call passes a value, delete the default and keep the annotation. The type checker then reports "
            "any call that leaves the argument out. When no call does, delete the parameter, use the value in the "
            "body, and delete the branches that no longer run."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Checks undecorated module-level functions and methods, static and class methods included, whose name "
                "starts with one underscore and that take no `*args` or `**kwargs`. Every use of the name in the file "
                "must be a call without unpacking, made directly or through a `functools.partial` or "
                "`asyncio.to_thread` that the module imports."
            ),
            (
                "Silent when a Python file of the project imports the name, reads it as an attribute or names it in a "
                "string, and when the file uses `getattr`, `globals` or another dynamic lookup."
            ),
            (
                "The project index leaves out folders such as `build` and `vendor`, files over 500 KB and the rest of a "
                "very large repository. A call there is not seen, so run the type checker after an edit."
            ),
            (
                "Silent for a positional parameter that follows one whose default is still used, because Python "
                "requires that default, and for a constant that another default in use shares, such as `NOT_GIVEN`. "
                "Nested functions and generic functions are not checked."
            ),
            (
                "A method is reported only when every use of its name in the file is a call on `self` in its own class. "
                "The edit is a suggestion, and only a check of the whole project reports it. A library that calls the "
                "method, a base class in another file that declares it, and names built at run time are not seen."
            ),
            (
                "A private module-level `dataclass` or `NamedTuple` is checked in the same way, for fields that every "
                "construction passes: outside its annotations, type aliases, patterns and `isinstance` checks, the file "
                "may only call it. It must have no other base class, no `__init__` or `__new__` of its own and no use of "
                "`cls`. The rule stays silent when a model, a decorated function or a call such as `TypeAdapter(...)` "
                "names the record, because a library may then build it from data. A library that builds it through another "
                "class or in another file is not seen. The edit is a suggestion, and only a "
                "check of the whole project reports it. A field that no construction passes is often state, so it is "
                "not reported."
            ),
            (
                "A parameter that no call passes is reported outside tests, when its default is a plain value: a "
                "literal, a constant named in capitals, or a tuple, `timedelta` or `Decimal` of those. A function "
                "such as `asyncio.sleep` is a dependency that a test may replace, a list, dictionary or set may hold "
                "state between calls, and SARJ485 asks for a parameter that sets how long a loop sleeps, so none of "
                "these is reported. A `partial` may get the argument later, so one use of it keeps this report silent. "
                "There is no automatic edit."
            ),
            (
                "A public module-level function is reported when every call in the Git checkout passes the argument, tests "
                "included, and at least one call is in another module outside the tests that imports the function by name. "
                "Callers outside the checkout are not seen: keep the default when there are any. The edit is a suggestion."
            ),
            (
                "For a public function the rule stays silent when a use is not a plain call, when another module may hold "
                "its module as an object (a test module that only reads named members of it may), when a string or a file in another language names it, when its name is in more "
                "than 20 files, and in a package that is published or whose `pyproject.toml` has publishing metadata. "
                "A call through a name that is built at run time is not seen."
            ),
            (
                "In tests, the rule reports a parameter that no call passes only on a private module helper that "
                "forwards a string or boolean default once to a keyword of the same name. It skips conftest files, "
                "identity, timing and limit options, and the shared synchronous factories checked by SARJ443. "
                "Review the warning by hand. The rule does not change the signature."
            ),
            (
                "`--fix` searches every file that Git tracks or would add for the name, and applies the edit when no other "
                "file reaches the function and the defaults are literals of annotated parameters. It leaves the edit "
                "to you when a use goes through `partial` or `to_thread`, a comment or docstring of the function "
                "explains the parameter, a default names something, `None` is missing from the annotation, or the file has accepted type errors or a file-wide `noqa`."
            ),
            (
                "`--fix` also leaves the edit to you outside a Git repository, in nested repositories, next to submodules, "
                "and when another file that has the name differs from its staged version. Ignored files, "
                "untracked repositories inside this one and names built at run time are not seen."
            ),
            (
                "No edit is offered for a default in parentheses, on a later line than the `=`, with a comment on its "
                "lines when it has several, or with a call other than `frozenset()` or `tuple()`."
            ),
        ),
        examples={
            "every-call-passes-it": RuleExample(
                title="Both calls pass the language",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _UNUSED},
                fixed_files={_PATH: _REQUIRED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "no-default": RuleExample(
                title="The parameter is required",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _REQUIRED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "no-call-passes-it": RuleExample(
                title="No call passes the language",
                scenario="never-passed",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _NEVER_PASSED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "value-in-the-body": RuleExample(
                title="The body uses the value",
                scenario="never-passed",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _FIXED_LANGUAGE},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "fixed-test-option": RuleExample(
                title="A test helper forwards a language no test sets",
                scenario="test-helper",
                outcome=ExampleOutcome.MATCH,
                files={_TEST_PATH: _TEST_HELPER.format(option=', language: str = "en"', language="language")},
                focus_path=_TEST_PATH,
                expected_count=1,
                public=True,
            ),
            "fixed-test-keyword": RuleExample(
                title="The constructor names the fixed language",
                scenario="test-helper",
                outcome=ExampleOutcome.NO_MATCH,
                files={_TEST_PATH: _TEST_HELPER.format(option="", language='"en"')},
                focus_path=_TEST_PATH,
                expected_count=0,
                public=True,
            ),
            "every-call-of-the-method-passes-it": RuleExample(
                title="Every call of the method passes the language",
                scenario="method",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _METHOD.format(default=' = "en"')},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "method-without-a-default": RuleExample(
                title="The method requires the language",
                scenario="method",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _METHOD.format(default="")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "every-construction-passes-it": RuleExample(
                title="Every construction of the record passes the language",
                scenario="record",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _RECORD.format(default=' = "en"')},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "record-without-a-default": RuleExample(
                title="The record requires the language",
                scenario="record",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _RECORD.format(default="")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "one-call-relies-on-it": RuleExample(
                title="One call relies on the default",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _USED},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.path.suffix == ".pyi" or context.generated or context.tree is None:
            return []
        public = list(self._public_diagnostics(context))
        found = [*self._functions(context), *self._records(context)]
        if not found:
            return public
        shared = self._names_with_other_uses(context, tuple(function.name for function, _ in found))
        return [
            *public,
            *(
                diagnostic
                for function, unused in found
                if function.name not in shared
                for diagnostic in self._diagnostics(function, unused, context)
            ),
        ]

    def _public_diagnostics(self, context: PythonFileContext) -> Iterator[Diagnostic]:
        if self.project_indexes is None:
            return
        functions = [
            function
            for function in public_functions(context)
            if function.args.defaults or any(function.args.kw_defaults)
        ]
        own = calls_in_own_module(functions, context)
        candidates = [
            function
            for function in functions
            if (calls := own.get(function.name)) is not None and (not calls or _passed_in_public(function, calls))
        ]
        if not candidates:
            return
        found = repository_callers(context.session).calls(context.path, candidates, own, search=CallerSearch.EVERY_CALL)
        unused = {
            function: always_passed
            for function in candidates
            if (calls := found.get(function.name)) and (always_passed := _passed_in_public(function, calls))
        }
        for function in stable_functions(list(unused), context):
            options = unused[function]
            yield Diagnostic(
                path=context.path,
                line=options[0].parameter.lineno,
                col=options[0].parameter.col_offset + 1,
                code=self.code,
                message=(
                    f"Visible repository callers of `{function.name}` always pass {_listed(options)}. "
                    "Require explicit arguments if the function has no external callers."
                ),
                severity=Severity.WARNING,
                fixes=build_fix(function, options, context, proven=False),
            )

    def _functions(self, context: PythonFileContext) -> Iterator[tuple[Function, _UnusedDefaults]]:
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if self.project_indexes is None and is_method(function, context):
                continue
            if unused := _unused_defaults(function, context):
                yield function, unused

    def _records(self, context: PythonFileContext) -> Iterator[tuple[Function, _UnusedDefaults]]:
        if self.project_indexes is None:
            return
        for record in context.nodes(ast.ClassDef):
            if (constructor := record_constructor(record, context)) is None:
                continue
            if unused := _unused_record_defaults(record, constructor, context):
                yield constructor, unused

    def _diagnostics(
        self, function: Function, unused: _UnusedDefaults, context: PythonFileContext
    ) -> Iterator[Diagnostic]:
        if options := unused.always_passed:
            yield Diagnostic(
                path=context.path,
                line=options[0].parameter.lineno,
                col=options[0].parameter.col_offset + 1,
                code=self.code,
                message=(
                    f"Every call of `{function.name}` passes {_listed(options)}; delete the "
                    f"default{'s' if len(options) > 1 else ''}, so that the type checker reports a call that forgets it"
                ),
                severity=Severity.WARNING,
                fixes=build_fix(
                    function, options, context, proven=self.project_indexes is None and not unused.is_forwarded
                ),
            )
        if options := unused.never_passed:
            yield Diagnostic(
                path=context.path,
                line=options[0].parameter.lineno,
                col=options[0].parameter.col_offset + 1,
                code=self.code,
                message=(
                    f"No call of `{function.name}` passes {_listed(options)}; delete the "
                    f"parameter{'s' if len(options) > 1 else ''} and use the default in the body"
                ),
                severity=Severity.WARNING,
            )

    def _names_with_other_uses(self, context: PythonFileContext, names: tuple[str, ...]) -> frozenset[str]:
        project = self.project_indexes
        if project is None:
            return names_used_in_repository(context, names)
        wanted = frozenset(names)
        reached = set(names_reached(context.tree, wanted, attributes_are_known=True))
        whole_word = _whole_word(names)
        whole_word_bytes = re.compile(whole_word.pattern.encode())
        for unit in project.source_units:
            if reached == wanted:
                break
            if (
                unit.path != context.path
                and project.unit_may_contain_any(unit, names)
                and project.unit_may_match_regex(unit, whole_word_bytes, whole_word)
            ):
                reached |= names_reached(unit.tree, wanted)
        return frozenset(reached)


def _whole_word(names: Sequence[str]) -> re.Pattern[str]:
    any_name = "|".join(map(re.escape, names))
    after_an_escape = r"\\\w{1,9}"
    return re.compile(rf"(?:(?<!\w)|{after_an_escape})(?:{any_name})(?!\w)", re.ASCII)


def _unused_defaults(function: Function, context: PythonFileContext) -> _UnusedDefaults | None:
    method = is_method(function, context)
    options = _options(function)
    if not function.name.startswith("_") or not options.every:
        return None
    helper_calls = closed_method_calls(function, context) if method else _calls(function, context)
    if not helper_calls:
        return None
    parameters = [*function.args.posonlyargs, *function.args.args]
    calls = _names_passed(
        [call.arguments for call in helper_calls], parameters[takes_receiver(function) :] if method else parameters
    )
    unused = _UnusedDefaults(
        always_passed=_passed_by_every_call(options, calls),
        never_passed=(
            _never_passed(function, options.every, calls, context)
            if all(call.is_complete for call in helper_calls)
            else ()
        ),
        is_forwarded=not all(call.is_direct for call in helper_calls),
    )
    return (
        unused
        if (unused.always_passed or unused.never_passed)
        and (method or closed_references(context, function, context.resource_provenance))
        else None
    )


def _passed_in_public(function: Function, calls: Sequence[ast.Call]) -> tuple[UnusedDefault, ...]:
    parameters = [*function.args.posonlyargs, *function.args.args]
    return _passed_by_every_call(_options(function), _names_passed(calls, parameters))


def _unused_record_defaults(
    record: ast.ClassDef, constructor: ast.FunctionDef, context: PythonFileContext
) -> _UnusedDefaults | None:
    options = _options(constructor)
    names = frozenset(option.parameter.arg for option in options.every)
    if not names or not (references := record_references(record, names, context)):
        return None
    helper_calls = [helper_call(reference, constructor, context) for reference in references]
    known_calls = [call for call in helper_calls if call is not None]
    if len(known_calls) < len(helper_calls):
        return None
    always_passed = _passed_by_every_call(
        options, _names_passed([call.arguments for call in known_calls], constructor.args.args)
    )
    return _UnusedDefaults(always_passed=always_passed, never_passed=(), is_forwarded=True) if always_passed else None


def _options(function: Function) -> _Options:
    positional = [*function.args.posonlyargs, *function.args.args]
    required = len(positional) - len(function.args.defaults)
    return _Options(
        positional=list(map(UnusedDefault, positional[required:], function.args.defaults, strict=True)),
        keyword_only=[
            UnusedDefault(parameter, default)
            for parameter, default in zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True)
            if default is not None
        ],
    )


def _passed_by_every_call(options: _Options, calls: Sequence[frozenset[str]]) -> tuple[UnusedDefault, ...]:
    by_every_call = calls[0].intersection(*calls)
    settled = by_every_call - _sharing_a_constant_in_use(options.every, by_every_call)
    return (
        *takewhile(lambda option: option.parameter.arg in settled, options.positional),
        *(option for option in options.keyword_only if option.parameter.arg in settled),
    )


def _never_passed(
    function: Function,
    options: Sequence[UnusedDefault],
    calls: Sequence[frozenset[str]],
    context: PythonFileContext,
) -> tuple[UnusedDefault, ...]:
    by_some_call = frozenset[str]().union(*calls)
    never_passed = tuple(
        option
        for option in options
        if option.parameter.arg not in by_some_call
        and _is_plain_value(option.default)
        and not _sets_a_sleep(function, option.parameter.arg)
    )
    if not never_passed or not is_test_path(context.path):
        return never_passed
    shared_factory = len(calls) > 1 and isinstance(function, ast.FunctionDef) and returns_construction(function.body)
    if shared_factory or context.path.name == "conftest.py" or context.parents.get(function) is not context.tree:
        return ()
    return tuple(option for option in never_passed if _forwarded_test_option(option, context))


def _forwarded_test_option(option: UnusedDefault, context: PythonFileContext) -> bool:
    default = option.default
    if not isinstance(default, ast.Constant) or not isinstance(default.value, str | bool):
        return False
    name = option.parameter.arg
    if _RESERVED_OPTION.search(name) or name in context.resource_provenance.external_bindings:
        return False
    reads = context.resource_provenance.binding_reads(name, option.parameter)
    if len(reads) != 1:
        return False
    keyword = context.parents.get(reads[0])
    return (
        isinstance(keyword, ast.keyword) and keyword.arg == name and isinstance(context.parents.get(keyword), ast.Call)
    )


def _sharing_a_constant_in_use(options: Sequence[UnusedDefault], by_every_call: frozenset[str]) -> frozenset[str]:
    in_use = {
        ast.dump(option.default)
        for option in options
        if option.parameter.arg not in by_every_call and isinstance(option.default, ast.Name | ast.Attribute)
    }
    return frozenset(option.parameter.arg for option in options if ast.dump(option.default) in in_use)


def _calls(function: Function, context: PythonFileContext) -> list[HelperCall]:
    calls: list[HelperCall] = []
    for reference in context.nodes(ast.Name):
        if reference.id != function.name:
            continue
        if (call := helper_call(reference, function, context)) is None:
            return []
        calls.append(call)
    return calls


def _names_passed(calls: Sequence[ast.Call], positional: Sequence[ast.arg]) -> list[frozenset[str]]:
    return [
        frozenset(
            (
                *(parameter.arg for parameter in positional[: len(call.args)]),
                *(keyword.arg for keyword in call.keywords if keyword.arg is not None),
            )
        )
        for call in calls
    ]


def _sets_a_sleep(function: Function, name: str) -> bool:
    return any(
        isinstance(node, ast.Name) and node.id == name
        for call in walk_ast(function)
        if isinstance(call, ast.Call)
        and (
            (isinstance(call.func, ast.Name) and call.func.id == "sleep")
            or (isinstance(call.func, ast.Attribute) and call.func.attr == "sleep")
        )
        for argument in (*call.args, *(keyword.value for keyword in call.keywords))
        for node in walk_ast(argument)
    )


def _is_plain_value(default: ast.expr) -> bool:
    match default:
        case ast.Constant():
            return True
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name.isupper()
        case ast.UnaryOp(operand=operand):
            return _is_plain_value(operand)
        case ast.BinOp(left=left, right=right):
            return _is_plain_value(left) and _is_plain_value(right)
        case ast.Tuple(elts=elements):
            return all(map(_is_plain_value, elements))
        case ast.Call(func=ast.Name(id="frozenset" | "tuple" | "timedelta" | "Decimal"), args=args, keywords=keywords):
            return all(map(_is_plain_value, (*args, *(keyword.value for keyword in keywords))))
        case _:
            return False


def _listed(options: Sequence[UnusedDefault]) -> str:
    return ", ".join(f"`{option.parameter.arg}`" for option in options)
