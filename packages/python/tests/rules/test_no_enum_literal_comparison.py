from pathlib import Path
from textwrap import dedent

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_enum_literal_comparison import NoEnumLiteralComparison


_MEMBER_VALUE_MESSAGE = "Declare the other operand as 'Action' and compare it with the member, not its `.value`."
_PATH = Path("app.py")
_RULE = NoEnumLiteralComparison.id
_ENUMS = """\
from enum import Enum, IntEnum, StrEnum

class Action(StrEnum):
    IDENTITY = "identity"
    BUILD = "build"

class ExitCode(IntEnum):
    RETRY = -1
    SUCCESS = 0

class Endpoint(Enum):
    AUTHORIZE = "authorize"
"""


def test_documented_examples() -> None:
    verify_native_rule(NoEnumLiteralComparison, analyze)


@pytest.mark.parametrize(
    ("annotation", "comparison", "enum"),
    [
        ("Action", 'action == "identity"', "Action"),
        ("Endpoint", 'action != "authorize"', "Endpoint"),
        ("Action", '"build" == action', "Action"),
        ("Action", 'action not in {"build", "identity"}', "Action"),
        ("Action", 'action in ["build"]', "Action"),
        ("Action", 'action in ("build",)', "Action"),
        ("ExitCode", "action == -1", "ExitCode"),
        ("Action | None", 'action != "build"', "Action"),
        ('"Action | None"', 'action.value == "build"', "Action"),
        ("Action", 'action.value == "build"', "Action"),
        ("ExitCode", "action.value in (-1, +0)", "ExitCode"),
        ("Action", 'action == "missing"', "Action"),
        ("Action", 'action in ("build", "missing")', "Action"),
        ("Action", 'action in ("build", Endpoint.AUTHORIZE)', "Action"),
        ("Action", "action == 0", "Action"),
        ("Endpoint", "action == Action.BUILD.value", "Action"),
        ("str", "action == Action.BUILD.value", "Action"),
        ("int", "ExitCode.RETRY.value != action", "ExitCode"),
    ],
)
def test_raw_comparison(annotation: str, comparison: str, enum: str) -> None:
    source = f"{_ENUMS}\ndef check(action: {annotation}):\n    return {comparison}\n"
    [finding] = NoEnumLiteralComparison().check(_PATH, source)
    assert finding.code == NoEnumLiteralComparison.code
    assert finding.severity is Severity.ERROR
    assert f"'{enum}'" in finding.message


@pytest.mark.parametrize(
    ("annotation", "comparison", "message"),
    [
        ("str", "action == Action.BUILD.value", _MEMBER_VALUE_MESSAGE),
        ("int", "ExitCode.RETRY.value != action", _MEMBER_VALUE_MESSAGE.replace("'Action'", "'ExitCode'")),
        ('"Action | None"', 'action.value == "build"', "Compare 'Action' values using named enum members."),
    ],
)
def test_message_names_the_fix_for_each_shape(annotation: str, comparison: str, message: str) -> None:
    source = f"{_ENUMS}\ndef check(action: {annotation}):\n    return {comparison}\n"
    [finding] = NoEnumLiteralComparison().check(_PATH, source)
    assert finding.message == message


def test_literals_in_match_arms_and_local_annotation() -> None:
    source = _ENUMS + dedent("""\

        def check(raw: int):
            code: ExitCode = ExitCode(raw)
            match code:
                case (-1 | ExitCode.SUCCESS) as selected:
                    return selected
                case 0:
                    return code
                case ExitCode.RETRY:
                    return code
    """)
    findings = NoEnumLiteralComparison().check(Path("tests/test_command.py"), source)
    assert [finding.line for finding in findings] == [
        line for line, text in enumerate(source.splitlines(), start=1) if "case (" in text or "case 0:" in text
    ]
    assert all(finding.severity is Severity.ERROR for finding in findings)


def test_one_finding_per_chained_comparison() -> None:
    source = _ENUMS + '\ndef check(action: Action):\n    return "build" == action == "identity"\n'
    [finding] = NoEnumLiteralComparison().check(_PATH, source)
    assert finding.severity is Severity.ERROR


def test_computed_member_declaration_reports_error() -> None:
    source = dedent("""\
        from enum import StrEnum, auto

        class Action(StrEnum):
            BUILD = "build"
            TEST = auto()

        def check(action: Action):
            return action == "build"
    """)
    [finding] = NoEnumLiteralComparison().check(_PATH, source)
    assert finding.severity is Severity.ERROR


def test_optional_alias_value_projection_reports_error() -> None:
    source = _ENUMS + dedent("""\

        from typing import Optional

        type MaybeAction = Optional[Action]

        def check(action: MaybeAction):
            return action.value == "build"
    """)
    [finding] = NoEnumLiteralComparison().check(_PATH, source)
    assert finding.severity is Severity.ERROR


def test_project_proves_imported_fields_and_member_values(tmp_path: Path) -> None:
    package = tmp_path / "domain"
    package.mkdir()
    (package / "__init__.py").write_text("from .models import TranscriptRole as TranscriptRole\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "domain"\nversion = "0.0.0"\n')
    (package / "models.py").write_text(
        _ENUMS
        + dedent("""\

            class SortColumn(StrEnum):
                CREATED_AT = "created_at"
                PRIORITY = "priority"

            class ListCrawlQueueRequest:
                sort_by: SortColumn

            class OutputStrategy(StrEnum):
                IN_PLACE = "in_place"

            class TransformResult:
                output_strategy: OutputStrategy

            class TranscriptRole(StrEnum):
                USER = "user"
        """)
    )
    path = package / "consumer.py"
    source = dedent("""\
        from . import models
        from .models import ListCrawlQueueRequest as ListRequest
        from domain import TranscriptRole

        def sort(request: ListRequest):
            return request.sort_by in {"created_at", "priority"}

        class Runner:
            def __init__(self, result: models.TransformResult):
                self._result: models.TransformResult = result

            def finished(self):
                return self._result.output_strategy.value == "in_place"

        def has_caller(turns):
            return any(turn.role == TranscriptRole.USER.value for turn in turns)
    """)
    path.write_text(source)
    findings = analyze([_RULE], [path])
    assert [finding.line for finding in findings] == [
        line for line, text in enumerate(source.splitlines(), start=1) if "return " in text
    ]
    assert tuple(finding.severity for finding in findings) == (Severity.ERROR, Severity.ERROR, Severity.ERROR)


def test_absolute_import_when_the_distribution_is_also_the_package(tmp_path: Path) -> None:
    package = tmp_path / "domain"
    package.mkdir()
    (tmp_path / ".git").mkdir()
    (package / "__init__.py").touch()
    (package / "pyproject.toml").write_text('[project]\nname = "domain"\nversion = "0.0.0"\n')
    (package / "models.py").write_text(_ENUMS)
    path = package / "consumer.py"
    path.write_text('from domain.models import Action\ndef check(action: Action): return action == "build"\n')

    [finding] = analyze([_RULE], [path])
    assert finding.line == 2


@pytest.mark.parametrize(
    "body",
    [
        "def check(action: Action): return action is Action.BUILD",
        "def check(action: Action): return action == Action.BUILD",
        'from typing import Literal\ndef check(action: Literal["build"]): return action == "build"',
        'def check(action: Action | str): return action == "build"',
        'def check(*action: Action): return action == "build"',
        "def check(code: ExitCode): return code == True",
        'def check(action: Action): return action >= "build"',
        'def check(ts, i): return ts[i].value == "و"',
        'def check(x): return Task.result["mode"].astext == Action.BUILD.value',
        "def check(x): return sql.func.lower(x) == Action.BUILD.value",
        "def check(x): return x == Endpoint.AUTHORIZE.value",
        "def check(x): return x == Action.UNKNOWN.value",
        'def check(): return Action.BUILD.value == "build"',
        'def check(action: Action):\n    action = object()\n    return action == "build"',
        'def check(action: Action):\n    return any(action == "build" for action in values)',
        'class Custom(StrEnum):\n    BUILD = "build"\n    def __eq__(self, other): ...\ndef check(a: Custom): return a == "build"',
        'from dependency import External\ndef check(action: External): return action == "build"',
        'from other import StrEnum as FakeStrEnum\nclass Fake(FakeStrEnum): ...\ndef check(a: Fake): return a == "build"',
    ],
)
def test_proven_boundary(body: str) -> None:
    assert NoEnumLiteralComparison().check(_PATH, f"{_ENUMS}\n{body}\n") == []


def test_suppression_generated_and_malformed_input(tmp_path: Path) -> None:
    source = _ENUMS + '\ndef check(action: Action):\n    return action == "build"\n'
    path = tmp_path / "test_enum.py"
    path.write_text(source.rstrip() + f"  # sarj-noqa: {NoEnumLiteralComparison.code} -- wire contract assertion.\n")
    assert analyze([_RULE], [path]) == []
    assert NoEnumLiteralComparison().check(_PATH, "# Code generated. DO NOT EDIT.\n" + source) == []
    assert NoEnumLiteralComparison().check(_PATH, "def (") == []


_MIXIN_ENUMS = """\
from enum import Enum

class StringMixin(str, Enum):
    ALPHA = "alpha"
    BETA = "beta"

class IntMixin(int, Enum):
    LOW = -1
    HIGH = 2
"""


@pytest.mark.parametrize(
    ("header", "annotation", "before_expr", "after_expr"),
    [
        (_ENUMS, "Action", 'action == "identity"', "action == Action.IDENTITY"),
        (_ENUMS, "Action", '"build" == action', "Action.BUILD == action"),
        (_ENUMS, "Action", 'action != "build"', "action != Action.BUILD"),
        (_ENUMS, "Action", 'action not in {"build", "identity"}', "action not in {Action.BUILD, Action.IDENTITY}"),
        (_ENUMS, "Action", 'action in ["build"]', "action in [Action.BUILD]"),
        (_ENUMS, "Action", 'action in ("build",)', "action in (Action.BUILD,)"),
        (_ENUMS, "Action", 'action in ("build", Action.IDENTITY)', "action in (Action.BUILD, Action.IDENTITY)"),
        (_ENUMS, "Action | None", 'action != "build"', "action != Action.BUILD"),
        (_ENUMS, "ExitCode", "action == -1", "action == ExitCode.RETRY"),
        (_ENUMS, "ExitCode", "action == +0", "action == ExitCode.SUCCESS"),
        (_ENUMS, "ExitCode", "action in (-1, 0)", "action in (ExitCode.RETRY, ExitCode.SUCCESS)"),
        (_MIXIN_ENUMS, "StringMixin", 'action == "alpha"', "action == StringMixin.ALPHA"),
        (_MIXIN_ENUMS, "IntMixin", "action == -1", "action == IntMixin.LOW"),
        (_MIXIN_ENUMS, "IntMixin", "action in (-1, 2)", "action in (IntMixin.LOW, IntMixin.HIGH)"),
    ],
)
def test_autofix_rewrites_safe_comparisons(header: str, annotation: str, before_expr: str, after_expr: str) -> None:
    source = f"{header}\ndef check(action: {annotation}) -> bool:\n    return {before_expr}\n"
    expected = f"{header}\ndef check(action: {annotation}) -> bool:\n    return {after_expr}\n"
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert NoEnumLiteralComparison().check(_PATH, fixed) == []
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed
    assert fix_source(_PATH, source, rule_ids=[]) == source


def test_autofix_rewrites_match_patterns() -> None:
    source = _ENUMS + dedent("""\

        def check(code: ExitCode, action: Action) -> object:
            match code:
                case (-1 | ExitCode.SUCCESS) as selected:
                    return selected
                case 0:
                    return code
            match action:
                case "build" | "identity":
                    return action
            return None
    """)
    expected = _ENUMS + dedent("""\

        def check(code: ExitCode, action: Action) -> object:
            match code:
                case (ExitCode.RETRY | ExitCode.SUCCESS) as selected:
                    return selected
                case ExitCode.SUCCESS:
                    return code
            match action:
                case Action.BUILD | Action.IDENTITY:
                    return action
            return None
    """)
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert NoEnumLiteralComparison().check(_PATH, fixed) == []
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed


def test_autofix_preserves_multiline_crlf_utf8_and_trailing_comments() -> None:
    source = (
        "from enum import StrEnum\r\n"
        "\r\n"
        "class Action(StrEnum):\r\n"
        '    """Supported actions."""\r\n'
        '    BUILD = "build"\r\n'
        '    IDENTITY = "identity"\r\n'
        "\r\n"
        "    def is_build(self) -> bool:\r\n"
        "        return self is Action.BUILD\r\n"
        "\r\n"
        "def check(action: Action) -> bool:\r\n"
        '    note = "café"\r\n'
        '    flag = note == "café" and action == "build"  # keep trailing\r\n'
        "    return flag or action in (\r\n"
        '        "build",  # keep item comment\r\n'
        '        "identity",\r\n'
        "    )\r\n"
    )
    expected = (
        source.replace('action == "build"', "action == Action.BUILD")
        .replace('        "build",', "        Action.BUILD,")
        .replace('        "identity",', "        Action.IDENTITY,")
    )
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert NoEnumLiteralComparison().check(_PATH, fixed) == []
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed


def test_autofix_handles_mixed_fixable_and_bailout_findings() -> None:
    source = _ENUMS + dedent("""\

        def check(action: Action, endpoint: Endpoint) -> bool:
            return action == "build" and endpoint == "authorize"
    """)
    expected = _ENUMS + dedent("""\

        def check(action: Action, endpoint: Endpoint) -> bool:
            return action == Action.BUILD and endpoint == "authorize"
    """)
    fixed = fix_source(_PATH, source, rule_ids=[_RULE])
    assert fixed == expected
    assert len(NoEnumLiteralComparison().check(_PATH, fixed)) == 1
    assert fix_source(_PATH, fixed, rule_ids=[_RULE]) == fixed


@pytest.mark.parametrize(
    ("import_line", "annotation", "replacement"),
    [
        ("from domain.models import Action", "Action", "Action.BUILD"),
        ("from domain.models import Action as Act", "Act", "Act.BUILD"),
        ("from domain import models", "models.Action", "models.Action.BUILD"),
        ("import domain.models", "domain.models.Action", "domain.models.Action.BUILD"),
        ("import domain.models as mod", "mod.Action", "mod.Action.BUILD"),
    ],
)
def test_autofix_uses_bound_runtime_import_expression(
    tmp_path: Path, import_line: str, annotation: str, replacement: str
) -> None:
    package = tmp_path / "domain"
    package.mkdir()
    (tmp_path / ".git").mkdir()
    (package / "__init__.py").touch()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "domain"\nversion = "0.0.0"\n')
    (package / "models.py").write_text(_ENUMS)
    path = package / "consumer.py"
    source = f'{import_line}\ndef check(action: {annotation}) -> bool:\n    return action == "build"\n'
    expected = f"{import_line}\ndef check(action: {annotation}) -> bool:\n    return action == {replacement}\n"
    path.write_text(source)
    fixed = fix_source(path, source, rule_ids=[_RULE])
    assert fixed == expected
    assert fix_source(path, fixed, rule_ids=[_RULE]) == fixed


def test_autofix_bails_out_on_type_checking_only_import(tmp_path: Path) -> None:
    package = tmp_path / "domain"
    package.mkdir()
    (tmp_path / ".git").mkdir()
    (package / "__init__.py").touch()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "domain"\nversion = "0.0.0"\n')
    (package / "models.py").write_text(_ENUMS)
    path = package / "consumer.py"
    source = dedent("""\
        from __future__ import annotations
        from typing import TYPE_CHECKING

        if TYPE_CHECKING:
            from domain.models import Action

        def check(action: Action) -> bool:
            return action == "build"
    """)
    path.write_text(source)
    assert len(analyze([_RULE], [path])) == 1
    assert fix_source(path, source, rule_ids=[_RULE]) == source


def test_autofix_bails_out_when_imported_field_enum_is_unbound(tmp_path: Path) -> None:
    package = tmp_path / "domain"
    package.mkdir()
    (tmp_path / ".git").mkdir()
    (package / "__init__.py").touch()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "domain"\nversion = "0.0.0"\n')
    (package / "models.py").write_text(_ENUMS + "\nclass Capture:\n    action: Action\n")
    path = package / "consumer.py"
    source = 'from domain.models import Capture\ndef check(capture: Capture) -> bool:\n    return capture.action == "build"\n'
    path.write_text(source)
    assert len(analyze([_RULE], [path])) == 1
    assert fix_source(path, source, rule_ids=[_RULE]) == source


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _ENUMS + '\ndef check(endpoint: Endpoint) -> bool:\n    return endpoint == "authorize"\n',
            id="plain-enum",
        ),
        pytest.param(
            _ENUMS + "\ndef check(raw: str) -> bool:\n    return raw == Action.BUILD.value\n",
            id="member-value-rhs",
        ),
        pytest.param(
            _ENUMS + "\ndef check(raw: int) -> bool:\n    return ExitCode.RETRY.value != raw\n",
            id="member-value-lhs",
        ),
        pytest.param(
            _ENUMS + '\ndef check(action: Action) -> bool:\n    return action.value == "build"\n',
            id="operand-value-eq",
        ),
        pytest.param(
            _ENUMS + "\ndef check(code: ExitCode) -> bool:\n    return code.value in (-1, 0)\n",
            id="operand-value-in",
        ),
        pytest.param(
            _ENUMS
            + '\ndef check(action: Action) -> bool:\n    match action.value:\n        case "build":\n            return True\n    return False\n',
            id="operand-value-match",
        ),
        pytest.param(
            dedent("""\
                from enum import StrEnum, auto

                class Action(StrEnum):
                    BUILD = "build"
                    TEST = auto()

                def check(action: Action) -> bool:
                    return action == "build"
            """),
            id="enum-uses-auto",
        ),
        pytest.param(
            dedent("""\
                from enum import StrEnum

                class Action(StrEnum):
                    BUILD = "bu" + "ild"

                def check(action: Action) -> bool:
                    return action == "build"
            """),
            id="enum-computed-value",
        ),
        pytest.param(
            dedent("""\
                from enum import StrEnum

                class Action(StrEnum):
                    BUILD = "build"
                    BUILD_ALIAS = "build"

                def check(action: Action) -> bool:
                    return action == "build"
            """),
            id="enum-duplicate-alias",
        ),
        pytest.param(
            _ENUMS + '\ndef check(action: Action) -> bool:\n    return action == "missing"\n',
            id="unmatched-literal",
        ),
        pytest.param(
            _ENUMS + "\ndef check(action: Action) -> bool:\n    return action == 0\n",
            id="mismatched-literal-type",
        ),
        pytest.param(
            dedent("""\
                from __future__ import annotations
                from enum import StrEnum

                def check(action: Action) -> bool:
                    return action == "build"

                class Action(StrEnum):
                    BUILD = "build"
            """),
            id="enum-defined-after-use",
        ),
        pytest.param(
            _ENUMS
            + dedent("""\

                class Capture:
                    action: Action

                def check(capture: Capture, Action: int = 1) -> bool:
                    return capture.action == "build"
            """),
            id="shadowed-by-parameter",
        ),
        pytest.param(
            _ENUMS
            + dedent("""\

                class Capture:
                    action: Action

                def check(capture: Capture) -> bool:
                    if capture.action == "build":
                        return True
                    Action = "shadow"
                    return bool(Action)
            """),
            id="shadowed-by-later-local",
        ),
        pytest.param(
            _ENUMS
            + dedent("""\

                class Capture:
                    action: Action

                def check(capture: Capture) -> bool:
                    match capture.action:
                        case "build" as Action:
                            return bool(Action)
                    return False
            """),
            id="shadowed-by-match-as",
        ),
        pytest.param(
            _ENUMS
            + dedent("""\

                def check[Action](action: Action) -> bool:
                    return False

                def outer(x: Action) -> bool:
                    def inner[Action]() -> bool:
                        return x == "build"
                    return inner()
            """),
            id="shadowed-by-type-param",
        ),
        pytest.param(
            _ENUMS + '\ndef check(action: Action) -> bool:\n    return "build" == action == "identity"\n',
            id="chained-comparison",
        ),
        pytest.param(
            _ENUMS + '\ndef check(action: Action) -> bool:\n    return action in ("build", "missing")\n',
            id="partially-resolvable-collection",
        ),
        pytest.param(
            _ENUMS
            + dedent("""\

                def check(action: Action) -> bool:
                    match action:
                        case "build" | "missing":
                            return True
                    return False
            """),
            id="partially-resolvable-match-or",
        ),
        pytest.param(
            _ENUMS
            + dedent("""\

                def check(action: Action) -> bool:
                    return action == (
                        "bu"  # split comment
                        "ild"
                    )
            """),
            id="comment-inside-string-literal",
        ),
        pytest.param(
            _ENUMS
            + dedent("""\

                def check(code: ExitCode) -> bool:
                    return code == (
                        -  # sign comment
                        1
                    )
            """),
            id="comment-inside-unary-literal",
        ),
        pytest.param(
            _ENUMS + '\ndef check(action: Action) -> bool:\n    return"build" == action\n',
            id="adjacent-leading-identifier",
        ),
        pytest.param(
            _ENUMS + '\ndef check(action: Action) -> bool:\n    return action == "build"and True\n',
            id="adjacent-trailing-identifier",
        ),
        pytest.param(
            dedent("""\
                from enum import StrEnum

                class Action(StrEnum):
                    BUILD = "build"

                    def __hash__(self) -> int:
                        return 0

                def check(action: Action) -> bool:
                    return action == "build"
            """),
            id="custom-enum-dunder",
        ),
        pytest.param(
            _ENUMS + '\ndef check(action: Action) -> bool:\n    _ = globals()\n    return action == "build"\n',
            id="dynamic-namespace",
        ),
    ],
)
def test_autofix_bailout_preserves_source_and_diagnostic(source: str) -> None:
    findings = NoEnumLiteralComparison().check(_PATH, source)
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


def test_autofix_respects_suppression() -> None:
    source = (
        _ENUMS
        + f'\ndef check(action: Action) -> bool:\n    return action == "build"  # sarj-noqa: {NoEnumLiteralComparison.code} -- keep literal\n'
    )
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == source


def test_frozenset_and_set_membership_detection_and_autofix() -> None:
    source = _ENUMS + dedent("""\

        def check(action: Action) -> bool:
            return action in frozenset({"build", "identity"}) or action not in set(["build"])
    """)
    expected = _ENUMS + dedent("""\

        def check(action: Action) -> bool:
            return action in frozenset({Action.BUILD, Action.IDENTITY}) or action not in set([Action.BUILD])
    """)
    assert len(NoEnumLiteralComparison().check(_PATH, source)) == 2
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == expected


def test_shadowed_frozenset_membership_is_ignored() -> None:
    source = _ENUMS + dedent("""\

        def frozenset(items: object) -> object:
            return items

        def check(action: Action) -> bool:
            return action in frozenset({"build"})
    """)
    assert NoEnumLiteralComparison().check(_PATH, source) == []


def test_decorated_instance_methods_resolve_self_and_autofix() -> None:
    source = _ENUMS + dedent("""\
        from functools import cached_property
        from typing import final, override

        class Job:
            action: Action

            @property
            def is_build(self) -> bool:
                return self.action == "build"

            @cached_property
            def is_identity(self) -> bool:
                return self.action == "identity"

            @override
            @final
            def matches(self) -> bool:
                return self.action in frozenset(("build", "identity"))
    """)
    expected = _ENUMS + dedent("""\
        from functools import cached_property
        from typing import final, override

        class Job:
            action: Action

            @property
            def is_build(self) -> bool:
                return self.action == Action.BUILD

            @cached_property
            def is_identity(self) -> bool:
                return self.action == Action.IDENTITY

            @override
            @final
            def matches(self) -> bool:
                return self.action in frozenset((Action.BUILD, Action.IDENTITY))
    """)
    assert len(NoEnumLiteralComparison().check(_PATH, source)) == 3
    assert fix_source(_PATH, source, rule_ids=[_RULE]) == expected
