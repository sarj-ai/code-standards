from pathlib import Path
from textwrap import indent
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules.prefer_match_assert_never import PreferMatchAssertNever


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


def _check(source: str, path: str = "python/app/app/calls/dispatch.py") -> list[Diagnostic]:
    return PreferMatchAssertNever().check(Path(path), source)


_PUBLIC_EXAMPLES = PreferMatchAssertNever.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(_check(example.focus_source, str(example.focus_path))) == example.expected_count


_ENUM_PREAMBLE = """
from enum import StrEnum

class Status(StrEnum):
    OPEN = "open"
    CLOSED = "closed"
    FAILED = "failed"
"""


def _enum_match(
    fallthrough: str = "pass",
    *,
    signature: str = "status: Status",
    catch_all: str = "_",
    before: str = "",
) -> str:
    prefix = f"{indent(before, '    ')}\n" if before else ""
    return (
        f"{_ENUM_PREAMBLE}\ndef handle({signature}) -> None:\n{prefix}"
        "    match status:\n        case Status.OPEN:\n            open_it()\n"
        f"        case Status.CLOSED:\n            close_it()\n        case {catch_all}:\n"
        f"            {fallthrough}\n"
    )


def _enum_if(
    fallthrough: str = "pass",
    *,
    first: str = "status == Status.OPEN",
    second: str = "status == Status.CLOSED",
) -> str:
    return (
        f"{_ENUM_PREAMBLE}\ndef handle(status: Status) -> None:\n"
        f"    if {first}:\n        open_it()\n"
        f"    elif {second}:\n        close_it()\n"
        f"    else:\n        {fallthrough}\n"
    )


@pytest.mark.parametrize("fallthrough", ["pass", "return", "return None", "...", "'ignored'", "0"])
def test_flags_noop_match_catch_all(fallthrough: str) -> None:
    diagnostics = _check(_enum_match(fallthrough))

    assert len(diagnostics) == 1
    assert diagnostics[0].code == "SARJ032"
    assert diagnostics[0].severity.value == "error"
    assert diagnostics[0].line == 15
    assert "typed `Status` match" in diagnostics[0].message


def test_flags_named_capture_catch_all() -> None:
    assert len(_check(_enum_match(catch_all="unknown"))) == 1


def test_flags_or_pattern_members() -> None:
    source = f"""{_ENUM_PREAMBLE}
def handle(status: Status) -> None:
    match status:
        case Status.OPEN | Status.CLOSED:
            active()
        case Status.FAILED:
            failed()
        case _:
            pass
"""

    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "fallthrough",
    [
        "raise ValueError(status)",
        "assert_never(status)",
        "return reject(status)",
    ],
)
def test_allows_rejecting_match_catch_all(fallthrough: str) -> None:
    source = f"""{_ENUM_PREAMBLE}
from typing import assert_never
from typing_extensions import assert_never as reject

def handle(status: Status):
    match status:
        case Status.OPEN | Status.CLOSED:
            return True
        case _:
            {fallthrough}
"""

    assert _check(source) == []


@pytest.mark.parametrize("fallthrough", ["return False", "handled = False", "assert_never(status)"])
def test_names_single_member_in_a_defaulting_match(fallthrough: str) -> None:
    [finding] = _check(_enum_match(fallthrough))

    assert finding.severity.value == "error"
    assert "`Status.FAILED`" in finding.message
    assert "Add an explicit arm" in finding.message


def test_imported_enum_match_on_attribute(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "dispatch"\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "states.py").write_text(_ENUM_PREAMBLE + '    CANCELLED = "cancelled"\n', encoding="utf-8")
    (tmp_path / "facade.py").write_text("from states import Status as Status\n", encoding="utf-8")
    source = """from facade import Status as State
import states

def label(error):
    match error.reason:
        case State.OPEN | states.Status.CLOSED:
            return "active"
        case default:
            return default.value
"""
    path = tmp_path / "dispatch.py"
    path.write_text(source, encoding="utf-8")

    [finding] = analyze([PreferMatchAssertNever.id], [path], jobs=1)

    assert finding.severity.value == "error"
    assert finding.line == 8
    assert "`Status.CANCELLED`, `Status.FAILED`" in finding.message

    path.write_text(source.replace("def label(error)", "def label(error, State)"), encoding="utf-8")

    assert analyze([PreferMatchAssertNever.id], [path], jobs=1) == []


def test_single_enum_comparison_is_a_predicate() -> None:
    source = f"""{_ENUM_PREAMBLE}
def phase(self):
    if self.status in (Status.OPEN, Status.CLOSED):
        phase = "active"
    else:
        phase = "failed"
    return phase
"""

    assert _check(source) == []


def test_allows_default_for_the_remaining_union_variant() -> None:
    source = f"""{_ENUM_PREAMBLE}
class Success: ...

def handle(value: Success | Status):
    match value:
        case Status.OPEN | Status.CLOSED | Status.FAILED:
            return "failure"
        case success:
            return success
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    "preamble",
    [
        _ENUM_PREAMBLE + "\n    def _missing_(cls, value):\n        return cls.OPEN\n",
        _ENUM_PREAMBLE + "\n    EXTRA = make_member()\n",
        _ENUM_PREAMBLE + '\n    ALIAS = "open"\n',
        _ENUM_PREAMBLE.replace("StrEnum", "Flag")
        .replace('"open"', "1")
        .replace('"closed"', "2")
        .replace('"failed"', "4"),
    ],
    ids=["missing-hook", "dynamic-value", "alias", "flag"],
)
def test_allows_default_when_the_enum_members_are_not_proven(preamble: str) -> None:
    source = f"""{preamble}
def handle(status: Status):
    match status:
        case Status.OPEN:
            return 1
        case _:
            return 0
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    ("test", "default", "expected"),
    [
        ("Status.OPEN == self.status", "phase = 'finished'", 1),
        ("self.status in (Status.OPEN,)", "phase = 'finished'", 1),
        ("self.status is Status.OPEN", "raise ValueError(self.status)", 0),
        ("self.status is Status.OPEN", "return assert_never(self.status)", 0),
        ("self.status is Status.OPEN and ready", "phase = 'finished'", 0),
        ("other.status is Status.OPEN", "phase = 'finished'", 0),
    ],
)
def test_enum_comparison_chain_on_attribute(test: str, default: str, expected: int) -> None:
    source = f"""{_ENUM_PREAMBLE}
from typing import assert_never

def phase(self, other):
    if {test}:
        phase = "queued"
    elif self.status is Status.CLOSED:
        phase = "executing"
    else:
        {default}
    return phase
"""

    findings = _check(source)

    assert [finding.message for finding in findings] == [
        "Enum dispatch routes `Status.FAILED` through the catch-all. Add an explicit arm for it."
    ] * expected


@pytest.mark.parametrize(
    "arms",
    [
        "case None:\n            return 'none'\n        case Status.OPEN | Status.CLOSED:\n            return 'known'",
        "case Status.OPEN | None:\n            return 'waiting'\n        case Status.CLOSED:\n            return 'closed'",
        "case Status.OPEN as known:\n            return known.value\n        case Status.CLOSED:\n            return 'closed'",
        "case (Status.OPEN | Status.CLOSED) as known:\n            return known.value",
    ],
    ids=["none-arm", "none-alternative", "bound-member", "bound-group"],
)
def test_none_and_bound_arms_keep_the_enum_domain(arms: str) -> None:
    source = f"""{_ENUM_PREAMBLE}
def label(call):
    match call.record.status:
        {arms}
        case _:
            return "other"
"""

    assert [finding.message for finding in _check(source)] == [
        "Enum dispatch routes `Status.FAILED` through the catch-all. Add an explicit arm for it."
    ]


@pytest.mark.parametrize("arm", ["None", "True", "'open'", "str()", "Status.OPEN as known if ready"])
def test_allows_match_with_an_arm_outside_the_enum(arm: str) -> None:
    second = "'closed'" if arm == "None" else "Status.CLOSED"
    source = f"""{_ENUM_PREAMBLE}
def label(status, ready):
    match status:
        case {arm}:
            return "first"
        case {second}:
            return "second"
        case _:
            return "third"
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    ("none_test", "second", "expected"),
    [
        ("status is None", "status is Status.CLOSED", 1),
        ("status == None", "status in (Status.CLOSED,)", 1),
        ("None is status", "status is Status.CLOSED", 1),
        ("status is Status.CLOSED", "status is Status.CLOSED", 1),
        ("other is None", "status is Status.CLOSED", 0),
        ("status is not None", "status is Status.CLOSED", 0),
        ("status is None", "ready", 0),
    ],
)
def test_none_branch_in_enum_comparison_chain(none_test: str, second: str, expected: int) -> None:
    source = f"""{_ENUM_PREAMBLE}
def label(status, other, ready):
    if {none_test}:
        return "none"
    elif status is Status.OPEN:
        return "open"
    elif {second}:
        return "closed"
    else:
        return "other"
"""

    assert [finding.message for finding in _check(source)] == [
        "Enum dispatch routes `Status.FAILED` through the catch-all. Add an explicit arm for it."
    ] * expected


def test_none_branch_after_grouped_members_on_nested_attribute() -> None:
    source = f"""{_ENUM_PREAMBLE}
def label(call):
    if call.record.status in (Status.OPEN, Status.CLOSED):
        return "known"
    elif call.record.status is None:
        return "none"
    else:
        return "other"
"""

    assert [finding.message for finding in _check(source)] == [
        "Enum dispatch routes `Status.FAILED` through the catch-all. Add an explicit arm for it."
    ]


def test_none_branch_and_one_enum_comparison_stay_a_predicate() -> None:
    source = f"""{_ENUM_PREAMBLE}
def label(status):
    if status is None:
        return "none"
    elif status is Status.OPEN:
        return "open"
    else:
        return "other"
"""

    assert _check(source) == []


def test_allows_guarded_member_arm() -> None:
    source = f"""{_ENUM_PREAMBLE}
def handle(status: Status) -> None:
    match status:
        case Status.OPEN if ready:
            open_it()
        case Status.CLOSED:
            close_it()
        case _:
            return False
"""

    assert _check(source) == []


@pytest.mark.parametrize(
    ("other", "initial", "expected"),
    [
        pytest.param("Status.FAILED", "", 0, id="proper-subset"),
        pytest.param("None", "", 0, id="proper-subset-or-none"),
        pytest.param("Status.CANCELLED", "", 1, id="all-members"),
        pytest.param("Status.FAILED", "    status = Status.CANCELLED\n", 1, id="earlier-binding"),
    ],
)
def test_defaulting_branch_respects_the_adjacent_producer(other: str, initial: str, expected: int) -> None:
    source = f"""{_ENUM_PREAMBLE}
    CANCELLED = "cancelled"

def label(kind: int, active: bool) -> str:
{initial}    match kind:
        case 0:
            status = Status.OPEN
        case 1:
            status = Status.CLOSED if active else Status.FAILED
        case 2:
            status = {other}
    if status is Status.OPEN:
        return "open"
    elif status is Status.CLOSED:
        return "closed"
    else:
        return "done"
"""
    assert len(_check(source)) == expected


def test_allows_default_then_refine_match() -> None:
    source = f"""{_ENUM_PREAMBLE}
def label(status: Status) -> str:
    result = "other"
    match status:
        case Status.OPEN:
            result = "open"
        case Status.CLOSED:
            result = "closed"
        case _:
            pass
    return result
"""

    assert _check(source) == []


def test_allows_untyped_local_enum_subject() -> None:
    assert _check(_enum_match(signature="status")) == []


def test_allows_rebound_typed_subject() -> None:
    assert _check(_enum_match(signature="status: Status, raw: str", before="status = raw")) == []


def test_subject_store_in_nested_function_does_not_hide_outer_dispatch() -> None:
    assert len(_check(_enum_match(before="def nested() -> None:\n    status = Status.FAILED"))) == 1


def test_subject_store_after_dispatch_does_not_hide_finding() -> None:
    assert len(_check(_enum_match() + "    status = Status.FAILED\n")) == 1


def test_flags_quoted_enum_annotation() -> None:
    assert len(_check(_enum_match(signature='status: "Status"'))) == 1


def test_allows_unknown_enum_member_spelling() -> None:
    assert _check(_enum_match().replace("Status.CLOSED", "Status.MISSPELLED")) == []


def test_annotation_only_enum_attribute_is_not_a_member() -> None:
    source = """
from enum import StrEnum

class Status(StrEnum):
    label: str
    OPEN = "open"

def handle(status: Status) -> None:
    match status:
        case Status.OPEN:
            open_it()
        case Status.label:
            label_it()
        case _:
            pass
"""

    assert _check(source) == []


def test_allows_imported_member_owner() -> None:
    source = """
from plugin_api import Hook

def handle(hook: str) -> None:
    match hook:
        case Hook.BEFORE:
            before()
        case Hook.AFTER:
            after()
        case _:
            pass
"""

    assert _check(source) == []


def test_allows_ordinary_local_class_owner() -> None:
    source = """
class Kind:
    A = 1
    B = 2

def handle(kind: Kind) -> None:
    match kind:
        case Kind.A:
            a()
        case Kind.B:
            b()
        case _:
            pass
"""

    assert _check(source) == []


def test_allows_open_class_pattern_domain() -> None:
    source = """
class Created: ...
class Deleted: ...

def handle(event: object) -> None:
    match event:
        case Created():
            created()
        case Deleted():
            deleted()
        case _:
            pass
"""

    assert _check(source) == []


def test_allows_generated_source() -> None:
    assert _check("# Generated by schema compiler. Do not edit.\n" + _enum_match()) == []


@pytest.mark.parametrize("base", ["Enum", "IntEnum", "StrEnum", "ReprEnum", "enum.Enum"])
def test_flags_proven_enum_base_forms(base: str) -> None:
    source = f"""
import enum
from enum import Enum, IntEnum, StrEnum, ReprEnum

class Kind({base}):
    A = 1
    B = 2

def handle(kind: Kind) -> None:
    if kind == Kind.A:
        a()
    elif kind == Kind.B:
        b()
    else:
        pass
"""

    assert len(_check(source)) == 1


def test_flags_aliased_enum_base() -> None:
    source = """
from enum import Enum as PyEnum

class Kind(PyEnum):
    A = 1
    B = 2

def handle(kind: Kind) -> None:
    if kind == Kind.A:
        a()
    elif kind == Kind.B:
        b()
    else:
        pass
"""

    assert len(_check(source)) == 1


@pytest.mark.parametrize("base", ["Flag", "IntFlag"])
def test_allows_flag_domains_with_combinations(base: str) -> None:
    source = f"""
from enum import {base}

class Permission({base}):
    READ = 1
    WRITE = 2

def handle(permission: Permission) -> None:
    if permission == Permission.READ:
        read()
    elif permission == Permission.WRITE:
        write()
    else:
        pass
"""

    assert _check(source) == []


def test_allows_shadowed_enum_base_name() -> None:
    source = """
class Enum: ...

class Status(Enum):
    OPEN = "open"
    CLOSED = "closed"

def handle(status: Status) -> None:
    if status == Status.OPEN:
        open_it()
    elif status == Status.CLOSED:
        close_it()
    else:
        pass
"""

    assert _check(source) == []


def test_allows_rebound_enum_owner_at_module_scope() -> None:
    source = _enum_match().replace("def handle(", "Status = load_constants()\n\ndef handle(")
    assert _check(source) == []


def test_allows_enum_owner_shadowed_by_function_parameter() -> None:
    assert _check(_enum_match(signature="status: Status, Status: object")) == []


@pytest.mark.parametrize("fallthrough", ["pass", "return", "return None", "...", "'ignored'", "0"])
def test_flags_noop_if_else(fallthrough: str) -> None:
    diagnostics = _check(_enum_if(fallthrough))

    assert len(diagnostics) == 1
    assert "typed `Status` if/elif" in diagnostics[0].message


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("status == Status.OPEN", "status == Status.CLOSED"),
        ("Status.OPEN == status", "Status.CLOSED == status"),
        ("status is Status.OPEN", "Status.CLOSED is status"),
        ("status in (Status.OPEN, Status.CLOSED)", "status == Status.FAILED"),
    ],
)
def test_flags_supported_enum_comparisons(first: str, second: str) -> None:
    assert len(_check(_enum_if(first=first, second=second))) == 1


def test_allows_if_chain_without_else() -> None:
    source = f"""{_ENUM_PREAMBLE}
def handle(status: Status) -> None:
    if status == Status.OPEN:
        open_it()
    elif status == Status.CLOSED:
        close_it()
"""

    assert _check(source) == []


def test_allows_if_chain_over_mixed_subjects() -> None:
    source = f"""{_ENUM_PREAMBLE}
def handle(first: Status, second: Status) -> None:
    if first == Status.OPEN:
        open_it()
    elif second == Status.CLOSED:
        close_it()
    else:
        pass
"""

    assert _check(source) == []


def test_allows_incomplete_handler_map_because_lookup_fails_loudly() -> None:
    source = f"""{_ENUM_PREAMBLE}
HANDLERS = {{Status.OPEN: on_open, Status.CLOSED: on_closed}}

def dispatch(status: Status) -> None:
    HANDLERS[status]()
"""

    assert _check(source) == []


def test_reports_match_and_if_diagnostics_in_source_order() -> None:
    source = _enum_match().replace("def handle(", "def by_match(") + _enum_if().removeprefix(_ENUM_PREAMBLE).replace(
        "def handle(", "def by_if("
    )
    diagnostics = _check(source)

    assert len(diagnostics) == 2
    assert [(item.line, item.col) for item in diagnostics] == sorted((item.line, item.col) for item in diagnostics)


@pytest.mark.parametrize("source", ["", "   ", "# comment\n", "def f(:\n    pass"])
def test_trivial_or_invalid_source_is_ignored(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "comment",
    [
        "type: ignore",
        "type: ignore[reportArgumentType]",
        "type: ignore[arg-type]",
        "pyright: ignore",
        "pyright: ignore[reportArgumentType, reportUnknownArgumentType]",
    ],
)
def test_warns_when_exhaustiveness_argument_check_is_suppressed(comment: str) -> None:
    source = f"from typing import assert_never\nassert_never(value)  # {comment}\n"

    findings = _check(source)

    assert len(findings) == 1
    assert findings[0].severity.value == "warning"
    assert findings[0].line == 2


@pytest.mark.parametrize(
    "directive",
    [
        "# type: ignore[arg-type]",
        "# pyright: ignore[reportArgumentType]",
        "# type: ignore[arg-type]  # Retain for the deployed type checker.",
    ],
)
def test_exhaustive_dispatch_reports_and_preserves_argument_ignore(directive: str) -> None:
    documentation = PreferMatchAssertNever.documentation
    assert documentation is not None
    example = documentation.examples["exhaustiveness-suppression"]
    source = example.focus_source.replace("# type: ignore[arg-type]", directive)
    path = Path(example.focus_path)
    [finding] = _check(source, str(path))
    assert (finding.code, finding.severity.value) == ("SARJ032", "warning")
    rule_ids = [PreferMatchAssertNever.id]
    fixed = fix_source(path, source, rule_ids=rule_ids)
    assert fixed == source
    assert fix_source(path, fixed, rule_ids=rule_ids) == fixed


@pytest.mark.parametrize(
    ("imports", "call"),
    [
        ("import typing as t", "t.assert_never"),
        ("from typing_extensions import assert_never as unreachable", "unreachable"),
        ("import typing_extensions", "typing_extensions.assert_never"),
    ],
)
def test_resolves_exhaustiveness_aliases_and_multiline_arguments(imports: str, call: str) -> None:
    source = f"{imports}\n{call}(\n    value,  # pyright: ignore[reportArgumentType]\n)\n"

    assert len(_check(source)) == 1


def test_preserves_unrelated_ignores_and_unproven_exhaustiveness_calls(subtests: pytest.Subtests) -> None:
    for source in [
        "from typing import assert_never\nassert_never(value)\n",
        "from typing import assert_never\nassert_never(value)  # pyright: ignore[reportUnknownArgumentType]\n",
        "from typing import assert_never\nassert_never(value)  # type: ignore[assignment]\n",
        "from typing import assert_never\n# type: ignore[reportArgumentType]\nassert_never(value)\n",
        "from typing import assert_never\nassert_never('type: ignore[reportArgumentType]')\n",
        "from custom import assert_never\nassert_never(value)  # type: ignore\n",
        "def assert_never(value): ...\nassert_never(value)  # type: ignore\n",
        "from typing import assert_never\ndef f(assert_never):\n    assert_never(value)  # type: ignore\n",
        "from typing import assert_never\nassert_never(value)  # type: ignore[reportArgumentType] # sarj-noqa: SARJ032 — explicit runtime rejection\n",
    ]:
        with subtests.test(source=source):
            assert _check(source) == []


def test_warning_extension_does_not_weaken_existing_errors() -> None:
    source = (
        _enum_match().replace("def handle(", "from typing import assert_never\n\ndef handle(")
        + "assert_never(value)  # type: ignore[reportArgumentType]\n"
    )
    findings = _check(source)

    assert [finding.severity.value for finding in findings] == ["error", "warning"]


_UNION_PREAMBLE = """
from typing import Annotated, assert_never

from pydantic import BaseModel, Field

class Created(BaseModel):
    kind: str = "created"

class Deleted(BaseModel):
    kind: str = "deleted"

class Renamed(BaseModel):
    kind: str = "renamed"

class Event(BaseModel): ...

type Change = Created | Deleted | Renamed
"""

_UNION_DISPATCH = """
    match {subject}:
        case Created(kind=kind):
            return kind
        case Deleted() as deleted:
            return deleted.kind
        case _:
            {fallthrough}
"""


def _union_source(signature: str, subject: str = "change", fallthrough: str = "return 'other'") -> str:
    dispatch = _UNION_DISPATCH.format(subject=subject, fallthrough=fallthrough)
    return f"{_UNION_PREAMBLE}\n{signature}{indent(dispatch, '    ' if '    def ' in signature else '')}"


@pytest.mark.parametrize(
    ("signature", "subject"),
    [
        ("def label(change: Change):", "change"),
        ("def label(change: Created | Deleted | Renamed | None):", "change"),
        ("def label(change: Annotated[Change, Field(discriminator='kind')]):", "change"),
        ("class Record(BaseModel):\n    change: Change\n\ndef label(record: Record):", "record.change"),
        ("class Record(BaseModel):\n    change: Change\n\n    def label(self):", "self.change"),
    ],
    ids=["parameter", "optional", "annotated", "parameter-field", "self-field"],
)
def test_flags_defaulting_class_union_match(signature: str, subject: str) -> None:
    [finding] = _check(_union_source(signature, subject))

    assert finding.severity.value == "error"
    assert finding.message == "Union dispatch routes `Renamed` through the catch-all. Add an explicit arm for it."
    assert "case _:" in _union_source(signature, subject).splitlines()[finding.line - 1]


def test_lists_four_missing_union_members() -> None:
    members = "".join(f"class Extra{index}(BaseModel): ...\n" for index in range(5))
    source = _union_source(f"{members}\ndef label(change: Change | Extra0 | Extra1 | Extra2 | Extra3 | Extra4):")

    [finding] = _check(source)

    assert "`Extra0`, `Extra1`, `Extra2`, `Extra3` and 2 more through the catch-all. Group them" in finding.message


@pytest.mark.parametrize(
    ("earlier", "excluded"),
    [
        ("case Renamed() | Moved(): return 'handled'", ("Renamed", "Moved")),
        ("case Renamed(): raise ValueError", ("Renamed", "Moved")),
        ("case Renamed() | Moved() if ready(): return 'handled'", ()),
        (
            "case Renamed() if ready(): return 'guarded'\n        case Renamed(): return 'handled'",
            ("Renamed", "Moved"),
        ),
        ("case Renamed(kind='name'): return 'handled'", ()),
        ("case Renamed():\n            if ready(): return 'handled'", ()),
        ("case Renamed(): pass\n        case Moved(): return 'handled'", ()),
    ],
    ids=["or", "raise-and-subclass", "guarded-or", "guard-then-exit", "constrained", "conditional", "overlap"],
)
def test_prior_class_match_exit_preserves_only_reachable_missing_variants(
    earlier: str, excluded: tuple[str, ...]
) -> None:
    source = f"""{_UNION_PREAMBLE}
class Moved(Renamed): ...
class UnknownChange(BaseModel): ...

def label(change: Change | Moved | UnknownChange):
    match change:
        {earlier}
"""
    source += _UNION_DISPATCH.format(subject="change", fallthrough="return 'other'")

    findings = _check(source)

    missing = sorted({"Renamed", "Moved", "UnknownChange"}.difference(excluded))
    members = ", ".join(f"`{name}`" for name in missing)
    remedy = "Add an explicit arm for it." if len(missing) == 1 else "Group them in an explicit arm."
    assert [finding.message for finding in findings] == [
        f"Union dispatch routes {members} through the catch-all. {remedy}"
    ]


def test_prior_class_match_exit_does_not_dominate_another_branch() -> None:
    source = _union_source("""def label(change: Change):
    if ready():
        match change:
            case Renamed():
                return 'handled'""")

    [finding] = _check(source)

    assert "`Renamed`" in finding.message


def test_prior_class_match_exit_covers_imported_variant(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "dispatch"\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "changes.py").write_text(_UNION_PREAMBLE, encoding="utf-8")
    source = """from changes import Change, Created, Deleted, Renamed as Earlier

def label(change: Change):
    match change:
        case Earlier():
            return 'handled'
"""
    source += _UNION_DISPATCH.format(subject="change", fallthrough="return 'other'")
    path = tmp_path / "dispatch.py"
    path.write_text(source, encoding="utf-8")

    assert analyze([PreferMatchAssertNever.id], [path], jobs=1) == []


@pytest.mark.parametrize("alias", ["type Change = Annotated[{union}, Field(discriminator='kind')]", "Change = {union}"])
def test_class_union_alias_imported_from_another_module(tmp_path: Path, alias: str) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "dispatch"\nversion = "1.0.0"\n', encoding="utf-8")
    changes = _UNION_PREAMBLE.replace("type Change = Created | Deleted | Renamed", "")
    (tmp_path / "changes.py").write_text(changes, encoding="utf-8")
    declaration = alias.format(union="Created | Deleted | Renamed")
    (tmp_path / "aliases.py").write_text(
        f"from typing import Annotated\nfrom pydantic import Field\nfrom changes import Created, Deleted, Renamed\n{declaration}\n",
        encoding="utf-8",
    )
    source = "from aliases import Change\nfrom changes import Created, Deleted\n\ndef label(change: Change):"
    source += _UNION_DISPATCH.format(subject="change", fallthrough="return 'other'")
    path = tmp_path / "dispatch.py"
    path.write_text(source, encoding="utf-8")

    [finding] = analyze([PreferMatchAssertNever.id], [path], jobs=1)

    assert finding.line == 10
    assert "`Renamed`" in finding.message

    (tmp_path / "aliases.py").write_text(
        "from changes import Created\nChange = Created\nChange = str\n", encoding="utf-8"
    )

    assert analyze([PreferMatchAssertNever.id], [path], jobs=1) == []


def test_allows_unproven_or_rejecting_class_union_match(subtests: pytest.Subtests) -> None:
    for case, signature, fallthrough in [
        ("raises", "def label(change: Change):", "raise ValueError(change)"),
        ("assert-never", "def label(change: Change):", "assert_never(change)"),
        ("exhaustive", "def label(change: Created | Deleted):", "return 'other'"),
        ("builtin-member", "def label(change: Change | str):", "return 'other'"),
        ("unresolved-member", "def label(change: Change | Unknown):", "return 'other'"),
        ("parameterised-member", "def label(change: Change | list[Event]):", "return 'other'"),
        ("pattern-outside-union", "def label(change: Deleted | Renamed | Event):", "return 'other'"),
        ("rebound", "def label(change: Change):\n    change = refine(change)", "return 'other'"),
        ("narrowed", "def label(change: Change):\n    if isinstance(change, Renamed): return ''", "return 'other'"),
        ("unannotated", "def label(change):", "return 'other'"),
        ("undeclared-field", "class Record(BaseModel):\n    def label(self):", "return 'other'"),
    ]:
        with subtests.test(case):
            subject = "self.change" if "self" in signature else "change"

            assert _check(_union_source(signature, subject, fallthrough)) == []


@pytest.mark.parametrize(
    "arms",
    [
        "case Created():\n            return 'created'",
        "case Created() | Deleted() if ready():\n            return 'known'",
        "case Created() | Deleted() | 'text':\n            return 'known'",
    ],
    ids=["single-class", "guarded", "value-pattern"],
)
def test_allows_class_union_match_outside_the_proven_shape(arms: str) -> None:
    source = f"""{_UNION_PREAMBLE}
def label(change: Change):
    match change:
        {arms}
        case _:
            return 'other'
"""

    assert _check(source) == []


def test_base_class_arm_covers_derived_union_members() -> None:
    source = f"""{_UNION_PREAMBLE}
class Moved(Renamed): ...

def label(change: Change | Moved):
    match change:
        case Created() | Deleted():
            return 'known'
        case Renamed():
            return 'renamed'
        case _:
            return 'other'
"""

    assert _check(source) == []


def test_flags_dataclass_class_union_and_attribute_extracted_local() -> None:
    source = """
from dataclasses import dataclass

@dataclass(frozen=True)
class BudgetTimeout:
    seconds: int

@dataclass(frozen=True)
class ExecutionTimeout:
    seconds: int

@dataclass(frozen=True)
class QueueTimeout:
    seconds: int

type Timeout = BudgetTimeout | ExecutionTimeout | QueueTimeout

@dataclass(frozen=True)
class Job:
    timeout: Timeout

def describe(job: Job | None) -> str:
    timeout = job.timeout if job is not None else None
    match timeout:
        case BudgetTimeout():
            return "budget"
        case ExecutionTimeout():
            return "execution"
        case _:
            return "other"
"""
    [finding] = _check(source)

    assert finding.severity.value == "error"
    assert "`QueueTimeout`" in finding.message


def test_flags_union_attribute_chain_extracted_into_local() -> None:
    source = f"""{_UNION_PREAMBLE}
class WrapA(BaseModel):
    change: Created | Deleted

class WrapB(BaseModel):
    change: Renamed

type Wrapper = WrapA | WrapB

class Holder(BaseModel):
    wrapper: Wrapper

    def describe(self) -> str:
        detail = self.wrapper.change
        match detail:
            case Created():
                return "created"
            case Deleted():
                return "deleted"
            case _:
                return "other"
"""
    [finding] = _check(source)

    assert finding.severity.value == "error"
    assert "`Renamed`" in finding.message


def test_flags_imported_enum_silent_catch_all(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "dispatch"\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "states.py").write_text(_ENUM_PREAMBLE, encoding="utf-8")
    path = tmp_path / "dispatch.py"
    path.write_text(
        """from states import Status

def handle(status: Status) -> None:
    match status:
        case Status.OPEN:
            open_it()
        case Status.CLOSED:
            close_it()
        case Status.FAILED:
            fail_it()
        case _:
            pass
""",
        encoding="utf-8",
    )

    [finding] = analyze([PreferMatchAssertNever.id], [path], jobs=1)

    assert finding.severity.value == "error"
    assert "typed `Status` match" in finding.message


def test_allows_imported_enum_silent_catch_all_when_subject_is_union(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "dispatch"\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "states.py").write_text(_ENUM_PREAMBLE, encoding="utf-8")
    path = tmp_path / "dispatch.py"
    path.write_text(
        """from states import Status

class Saved: ...

def handle(status: Status | Saved) -> None:
    match status:
        case Status.OPEN:
            open_it()
        case Status.CLOSED:
            close_it()
        case Status.FAILED:
            fail_it()
        case _:
            pass
""",
        encoding="utf-8",
    )

    assert analyze([PreferMatchAssertNever.id], [path], jobs=1) == []


def test_warns_on_single_arm_if_else_over_three_member_typed_enum() -> None:
    source = f"""{_ENUM_PREAMBLE}
def label(status: Status) -> str:
    if status is Status.OPEN:
        return "open"
    else:
        return "other"
"""
    [finding] = _check(source)

    assert finding.severity.value == "warning"
    assert "`Status.CLOSED`, `Status.FAILED`" in finding.message


@pytest.mark.parametrize(
    "body",
    [
        "def is_open(status: Status) -> bool:\n    if status is Status.OPEN:\n        return True\n    else:\n        return False\n",
        "def maybe_open(status: Status) -> None:\n    if status is Status.OPEN:\n        open_it()\n",
        "def optional_label(status: Status | None) -> str:\n    if status is Status.OPEN:\n        return 'open'\n    else:\n        return 'other'\n",
        "def binary_label(status: Binary) -> str:\n    if status is Binary.A:\n        return 'a'\n    else:\n        return 'b'\n",
    ],
    ids=["bool-predicate", "no-else", "optional-subject", "two-member-enum"],
)
def test_allows_exempt_single_arm_enum_if(body: str) -> None:
    source = f"""{_ENUM_PREAMBLE}
class Binary(StrEnum):
    A = "a"
    B = "b"

{body}
"""
    assert _check(source) == []


@pytest.mark.parametrize("fallback", ["9", "default"])
def test_return_guards_name_the_missing_member_at_the_terminal_return(fallback: str) -> None:
    source = f"""{_ENUM_PREAMBLE}
def delay(status: Status, default: int) -> int:
    if status is Status.OPEN:
        return 1
    if status is Status.CLOSED:
        return 3
    return {fallback}
"""
    [finding] = _check(source)

    assert finding.severity.value == "error"
    assert finding.line == len(source.splitlines())
    assert finding.message == "Enum dispatch routes `Status.FAILED` through the catch-all. Add an explicit arm for it."


def test_return_guards_accept_docstrings_and_resolve_imported_enums(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "dispatch"\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "states.py").write_text(_ENUM_PREAMBLE + '    CANCELLED = "cancelled"\n', encoding="utf-8")
    path = tmp_path / "dispatch.py"
    path.write_text(
        '''from states import Status

async def delay(*, status: Status) -> int | None:
    """How long to wait."""
    if Status.OPEN == status:
        return 1
    if status == Status.CLOSED:
        return 3
    return None
''',
        encoding="utf-8",
    )

    [finding] = analyze([PreferMatchAssertNever.id], [path], jobs=1)

    assert "`Status.CANCELLED`, `Status.FAILED`" in finding.message
    assert "Group them" in finding.message


_RETURN_GUARDS = "if status is Status.OPEN: return 1\nif status is Status.CLOSED: return 3\n"


def test_allows_unproven_or_exhaustive_return_guards(subtests: pytest.Subtests) -> None:
    for signature, body in [
        ("status: Status", "if status is Status.OPEN: return 1\nreturn 3"),
        ("status: Status", _RETURN_GUARDS + "if status is Status.FAILED: return 9\nreturn 0"),
        ("status: Status", _RETURN_GUARDS + "if status is Status.OPEN: return 9\nreturn 0"),
        ("status: Status", _RETURN_GUARDS + "return status"),
        ("status: Status", _RETURN_GUARDS + "return status.value"),
        ("status: Status", _RETURN_GUARDS + "return delays[status]"),
        ("status: Status", _RETURN_GUARDS + "return failed_delay(status)"),
        ("status: Status", _RETURN_GUARDS + "return reject(status)"),
        ("status: Status", _RETURN_GUARDS + "raise ValueError(status)"),
        ("status: Status", _RETURN_GUARDS + "return"),
        ("status: Status", "log(status)\n" + _RETURN_GUARDS + "return 9"),
        ("status: Status", "if status is Status.OPEN: log(status)\nif status is Status.CLOSED: return 3\nreturn 9"),
        (
            "status: Status",
            "if status is Status.OPEN: return True\nif status is Status.CLOSED: return True\nreturn False",
        ),
        ("status: Status", "if status is Status.OPEN: return 1\nif status is Other.CLOSED: return 3\nreturn 9"),
        ("status: Status, s: Status", "if status is Status.OPEN: return 1\nif s is Status.CLOSED: return 3\nreturn 9"),
        ("status: Other", _RETURN_GUARDS + "return 9"),
        ("status: Optional[Status]", _RETURN_GUARDS + "return 9"),
        ("status: MaybeStatus", _RETURN_GUARDS + "return 9"),
        ("status: Status | None", _RETURN_GUARDS + "return 9"),
        ("status", _RETURN_GUARDS + "return 9"),
        ("*status: Status", _RETURN_GUARDS + "return 9"),
    ]:
        source = f"""{_ENUM_PREAMBLE}
from typing import Literal, Never, Optional

type MaybeStatus = Optional[Status]

def failed_delay(status: Literal[Status.FAILED]) -> int:
    return 10

def reject(status: Status) -> Never:
    raise ValueError(status)

class Other(StrEnum):
    CLOSED = "closed"

def delay({signature}):
{indent(body, "    ")}
"""
        with subtests.test(signature=signature, body=body):
            assert _check(source) == []


@pytest.mark.parametrize(
    "declaration",
    [
        "class Router:\n    type State = Maybe\n    def route(status: State):",
        "def build():\n    type State = Maybe\n    def route(status: State):",
        "def route[State: Maybe](status: State):",
    ],
)
def test_return_guards_skip_shadowed_enum_aliases(declaration: str) -> None:
    source = f"""{_ENUM_PREAMBLE}
from typing import Literal

type State = Status
type Maybe = Literal[Status.OPEN, Status.CLOSED] | None

{declaration}
{indent(_RETURN_GUARDS + "return 9", "        ")}
"""
    assert _check(source) == []


_REFUSAL_PREAMBLE = """
from dataclasses import dataclass
from enum import StrEnum

class Refusal(StrEnum):
    TAKEN = "taken"
    CHANGED = "changed"
    MISSING = "missing"

@dataclass(frozen=True)
class Saved:
    value: str

@dataclass(frozen=True)
class Failure:
    error: Refusal
    attempt: int = 0
"""


def _answer(arms: str, *, preamble: str = _REFUSAL_PREAMBLE) -> str:
    return f"""{preamble}
def answer(outcome: Saved | Failure) -> str | bool:
    match outcome:
        case Saved(value=value):
            return value
{indent(arms, "        ")}
"""


def test_warns_when_a_bare_class_arm_answers_for_unnamed_enum_members(subtests: pytest.Subtests) -> None:
    for arms, members in [
        (
            'case Failure(error=Refusal.TAKEN):\n    return "taken"\ncase Failure():\n    return "missing"',
            "`Refusal.CHANGED`, `Refusal.MISSING`",
        ),
        (
            'case Failure(error=Refusal.TAKEN | Refusal.CHANGED):\n    return "retry"\ncase Failure():\n    return "missing"',
            "`Refusal.MISSING`",
        ),
        (
            """case Failure(error=Refusal.TAKEN):
    return "taken"
case Failure(error=Refusal.CHANGED):
    return "changed"
case Failure() as failure:
    return "missing"
""",
            "`Refusal.MISSING`",
        ),
        (
            'case Failure(error=Refusal.TAKEN):\n    return True\ncase Failure():\n    return "missing"',
            "`Refusal.CHANGED`, `Refusal.MISSING`",
        ),
    ]:
        with subtests.test(members=members, arms=arms):
            [finding] = _check(_answer(arms))

            assert finding.severity.value == "warning"
            assert finding.message == (
                f"`Failure()` arm also covers {members}, which no arm names. Bind `error` and match its members."
            )


def test_class_arm_default_lists_four_members_of_an_imported_enum(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "answers"\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "refusals.py").write_text(
        _REFUSAL_PREAMBLE.replace(
            '"missing"\n', '"missing"\n    CLOSED = "closed"\n    EXPIRED = "expired"\n    LOCKED = "locked"\n'
        ),
        encoding="utf-8",
    )
    path = tmp_path / "answers.py"
    path.write_text(
        _answer(
            'case Failure(error=Refusal.TAKEN):\n    return "taken"\ncase Failure():\n    return "missing"',
            preamble="from refusals import Failure, Refusal, Saved\n",
        ),
        encoding="utf-8",
    )

    [finding] = analyze([PreferMatchAssertNever.id], [path], jobs=1)

    assert finding.line == 9
    assert finding.message == (
        "`Failure()` arm also covers `Refusal.CHANGED`, `Refusal.CLOSED`, `Refusal.EXPIRED`, `Refusal.LOCKED` and 1 more, "
        "which no arm names. Bind `error` and match its members."
    )


_TAKEN_ARM = 'case Failure(error=Refusal.TAKEN):\n    return "taken"\n'


def test_allows_class_arms_that_keep_the_enum_members_apart(subtests: pytest.Subtests) -> None:
    for arms in [
        _TAKEN_ARM
        + 'case Failure(error=Refusal.CHANGED | Refusal.MISSING):\n    return "gone"\ncase Failure():\n    return "?"',
        _TAKEN_ARM + "case Failure(error=error):\n    return describe(error)",
        _TAKEN_ARM + "case Failure() as failure:\n    return describe(failure.error)",
        _TAKEN_ARM + "case Failure():\n    return describe(outcome)",
        _TAKEN_ARM + "case Failure():\n    raise ValueError",
        _TAKEN_ARM + 'case Failure() if retrying():\n    return "retry"',
        _TAKEN_ARM + 'case Failure(attempt=1):\n    return "first"',
        "case Failure(error=Refusal.TAKEN):\n    return True\ncase Failure():\n    return False",
        'case Failure(error=Refusal.TAKEN) if retrying():\n    return "retry"\ncase Failure():\n    return "missing"',
        'case Failure(error=Refusal.TAKEN, attempt=1):\n    return "first"\ncase Failure():\n    return "missing"',
        'case Failure(error=Unknown.TAKEN):\n    return "taken"\ncase Failure():\n    return "missing"',
        'case Failure(Refusal.TAKEN):\n    return "taken"\ncase Failure():\n    return "missing"',
        'case Failure():\n    return "missing"',
    ]:
        with subtests.test(arms=arms):
            assert _check(_answer(arms)) == []


_MISSING_ARM = 'case Failure():\n    return "missing"'


@pytest.mark.parametrize(
    "arms",
    [
        ('case Failure(error=Refusal.CHANGED) if retrying():\n    return "retry"\n', _TAKEN_ARM),
        ('case Failure(error=Refusal.CHANGED, attempt=1):\n    return "first"\n', _TAKEN_ARM),
        (_TAKEN_ARM, 'case Failure(error=Refusal.CHANGED as error) if retrying(error):\n    return "retry"\n'),
        (
            'case Failure(error=error) if retrying(error):\n    return "retry"\n',
            _TAKEN_ARM,
            'case Failure(error=Refusal.CHANGED):\n    return "changed"\n',
        ),
    ],
    ids=["guard", "second-attribute", "guard-after", "guarded-capture"],
)
def test_class_arm_default_lists_only_members_that_no_arm_names(arms: tuple[str, ...]) -> None:
    [finding] = _check(_answer("".join((*arms, _MISSING_ARM))))

    assert finding.message == (
        "`Failure()` arm also covers `Refusal.MISSING`, which no arm names. Bind `error` and match its members."
    )


@pytest.mark.parametrize(
    "arms",
    [
        (_TAKEN_ARM, "case Failure(error=error):\n    return describe(error)\n"),
        (_TAKEN_ARM, "case Failure(error=_):\n    return describe(outcome)\n"),
        (_TAKEN_ARM, "case Failure() as failure:\n    return describe(failure.error)\n"),
        (
            'case Failure(error=Refusal.CHANGED | Refusal.MISSING) if retrying():\n    return "retry"\n',
            _TAKEN_ARM,
        ),
    ],
    ids=["capture", "wildcard", "whole-instance", "guard-names-the-rest"],
)
def test_class_arm_default_skips_an_arm_that_hides_no_unnamed_member(arms: tuple[str, ...]) -> None:
    assert _check(_answer("".join((*arms, _MISSING_ARM)))) == []


def _typed_field(annotation: str, *, before: str = "") -> str:
    return (
        _REFUSAL_PREAMBLE.replace(
            "from enum import StrEnum", "from enum import StrEnum\nfrom typing import Annotated, Literal"
        )
        .replace("@dataclass(frozen=True)\nclass Saved", f"{before}\n\n@dataclass(frozen=True)\nclass Saved")
        .replace("error: Refusal", f"error: {annotation}")
    )


def test_class_arm_default_reads_the_members_a_field_can_hold(subtests: pytest.Subtests) -> None:
    pair = "Literal[Refusal.TAKEN, Refusal.CHANGED]"
    arms = _TAKEN_ARM + 'case Failure():\n    return "missing"'
    for annotation, before in [
        (pair, ""),
        (f"{pair} | None", ""),
        (f'Annotated[{pair}, "why"]', ""),
        ("Literal[Refusal.TAKEN] | Literal[Refusal.CHANGED]", ""),
        ("Known", f"type Known = {pair}"),
        ("Known", f"Known = {pair}"),
    ]:
        with subtests.test(annotation=annotation, before=before):
            [finding] = _check(_answer(arms, preamble=_typed_field(annotation, before=before)))

            assert "also covers `Refusal.CHANGED`, which no arm names" in finding.message


def test_class_arm_default_skips_a_field_whose_members_are_all_named(subtests: pytest.Subtests) -> None:
    arms = (
        _TAKEN_ARM + 'case Failure(error=Refusal.CHANGED):\n    return "changed"\ncase Failure():\n    return "missing"'
    )
    for annotation, count in [
        ("Literal[Refusal.TAKEN, Refusal.CHANGED]", 0),
        ("Refusal", 1),
        ('Literal[Refusal.TAKEN, Refusal.CHANGED, "other"]', 1),
        ("Literal[Refusal.TAKEN, Refusal.CHANGED] | Refusal", 1),
        ("Literal[Refusal.TAKEN, Refusal.CHANGED, Refusal.MISSING]", 1),
    ]:
        with subtests.test(annotation=annotation):
            assert len(_check(_answer(arms, preamble=_typed_field(annotation)))) == count


def test_class_arm_default_reads_an_imported_field_type(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "answers"\nversion = "1.0.0"\n', encoding="utf-8")
    (tmp_path / "refusals.py").write_text(_typed_field("Literal[Refusal.TAKEN, Refusal.CHANGED]"), encoding="utf-8")
    path = tmp_path / "answers.py"
    path.write_text(
        _answer(
            _TAKEN_ARM + 'case Failure():\n    return "missing"',
            preamble="from refusals import Failure, Refusal, Saved\n",
        ),
        encoding="utf-8",
    )

    [finding] = analyze([PreferMatchAssertNever.id], [path], jobs=1)

    assert "also covers `Refusal.CHANGED`, which no arm names" in finding.message


def test_class_arm_default_skips_an_open_enum() -> None:
    preamble = _REFUSAL_PREAMBLE.replace('"missing"', "missing_code()")

    assert _check(_answer(_TAKEN_ARM + 'case Failure():\n    return "missing"', preamble=preamble)) == []
