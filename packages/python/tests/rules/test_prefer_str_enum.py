import ast
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze, main
from sarj_python_lint.rule_base import RuleExample, Severity
from sarj_python_lint.rules.prefer_str_enum import PreferStrEnum


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic


@dataclass(slots=True)
class _CallbackState:
    calls: int = 0


def _check(source: str, path: str = "<t>.py") -> list[Diagnostic]:
    return PreferStrEnum().check(Path(path), source)


_PUBLIC_EXAMPLES = PreferStrEnum.public_examples()


@pytest.mark.parametrize("example", tuple(_PUBLIC_EXAMPLES.values()), ids=tuple(_PUBLIC_EXAMPLES))
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert len(PreferStrEnum().check(Path(example.focus_path), example.focus_source)) == example.expected_count


def test_closed_guard_after_rejection_and_inside_disjunction() -> None:
    source = """
SUPPORTED = frozenset(("draft", "live"))

def materialize(mode: str, stop: bool) -> None:
    if stop:
        message = "Retired"
        raise ValueError(message)
    if stop or mode not in SUPPORTED:
        message = f"No renderer for {mode}"
        raise ValueError(message)
    render(mode)
"""
    (finding,) = _check(source)
    assert finding.line == 8
    assert finding.severity is Severity.ERROR
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "prefix",
    [
        "TOKEN = load_token()",
        "TOKEN = 'draft'\nTOKEN = 'live'",
        "TOKEN = 'draft'\nValueError = RemoteRejection",
        "TOKEN = 'draft'\nstr = ExternalType",
    ],
    ids=["dynamic-token", "rebound-token", "shadowed-exception", "shadowed-str"],
)
def test_single_guard_requires_builtin_contract_and_stable_literal(prefix: str) -> None:
    source = (
        prefix
        + """

def materialize(mode: str) -> None:
    if mode != TOKEN:
        message = f"No renderer for {mode}"
        raise ValueError(message)
    render(mode)
"""
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    ("source", "count", "position"),
    [
        (
            (
                "def _kind(row: DueCall) -> str:\n"
                "    if row.batch_call_id is not None:\n"
                '        return "batch"\n'
                "    match row.retry_kind:\n"
                "        case None:\n"
                '            return "appointment"\n'
                "        case RetryKind.CONTACT:\n"
                '            return "contact"\n'
                "        case RetryKind.FAILURE:\n"
                '            return "failure"\n'
            ),
            4,
            (1, 28),
        ),
        (
            (
                "class Admission:\n"
                "    def _refusal_reason(self) -> str | None:\n"
                "        def other_reason():\n"
                "            return self.detail\n"
                "        if self.draining:\n"
                '            return "draining"\n'
                "        if self.full:\n"
                '            return "capacity"\n'
                "        return None\n"
            ),
            2,
            (2, 34),
        ),
    ],
    ids=["scheduler-kind", "optional-admission-reason"],
)
def test_literal_returns_report_on_annotation(source: str, count: int, position: tuple[int, int]) -> None:
    [diagnostic] = _check(source)
    assert (diagnostic.line, diagnostic.col) == position
    assert diagnostic.severity is Severity.ERROR
    assert f"Returns only {count} fixed tokens" in diagnostic.message


@pytest.mark.parametrize(
    "source",
    [
        (
            'def rendered_message(ok: bool) -> str:\n    if ok:\n        return "The call connected."\n'
            '    return "The call failed."\n'
        ),
        'def choose(flag: bool, fallback: str) -> str:\n    if flag:\n        return "local"\n    return fallback\n',
        'def states(flag: bool) -> str:\n    yield "waiting"\n    if flag:\n        return "ready"\n    return "done"\n',
        (
            'type State = Literal["ready", "done"]\n'
            'def state(flag: bool) -> State:\n    if flag:\n        return "ready"\n    return "done"\n'
        ),
        'def scheme(secure: bool) -> str:\n    if secure:\n        return "https"\n    return "http"\n',
        'def state[str](flag: bool) -> str:\n    if flag:\n        return "ready"\n    return "done"\n',
    ],
    ids=["prose", "computed", "generator", "literal-alias", "external-domain", "type-parameter"],
)
def test_literal_returns_leave_open_and_typed_domains_alone(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    ("source", "count"),
    [
        ('def bucket(first: bool) -> str:\n    return "first" if first else "later"\n', 2),
        (
            (
                "def status(waiting: bool, valid: bool) -> str:\n"
                '    if waiting:\n        return "pending"\n'
                '    return "ready" if valid else "failed"\n'
            ),
            3,
        ),
        (
            (
                "def status(waiting: bool, valid: bool) -> str | None:\n"
                '    return None if waiting else ("ready" if valid else "failed")\n'
            ),
            2,
        ),
    ],
    ids=["conditional", "early-return", "nested-optional"],
)
def test_warns_for_returns_with_only_conditional_literal_tokens(source: str, count: int) -> None:
    [diagnostic] = _check(source)
    assert diagnostic.severity is Severity.WARNING
    assert diagnostic.fixes == ()
    assert f"Returns only {count} fixed tokens" in diagnostic.message


@pytest.mark.parametrize(
    ("annotation", "body"),
    [
        ("str", '    return "AllowAll" if enabled else "AllowSome"\n'),
        ("str", '    if enabled:\n        return "AllowAll"\n    return "AllowSome"\n'),
        (
            "str | None",
            (
                "    if disabled:\n        return None\n"
                '    if enabled:\n        return "AllowAll"\n'
                '    return "AllowAll" if unrestricted else "AllowSome"\n'
            ),
        ),
    ],
    ids=["conditional", "direct", "optional-duplicates"],
)
def test_warns_for_closed_pascal_case_returns(annotation: str, body: str) -> None:
    header = f"def policy(enabled: bool, disabled: bool, unrestricted: bool) -> {annotation}"
    [diagnostic] = _check(f"{header}:\n{body}")
    assert (diagnostic.line, diagnostic.col) == (1, header.rindex(annotation) + 1)
    assert diagnostic.severity is Severity.WARNING
    assert diagnostic.fixes == ()
    assert "Returns only 2 fixed tokens" in diagnostic.message


@pytest.mark.parametrize(
    ("prefix", "annotation", "body"),
    [
        ("", "str", '    return "AllowAll" if enabled else "allow_some"\n'),
        ("", "str", '    return "AllowAll" if enabled else "Some"\n'),
        ("", "str", '    return "AllowAll" if enabled else "ALLOW_SOME"\n'),
        ("", "str", '    return "AllowAll" if enabled else "Allow Some"\n'),
        ("", "str", '    return "AllowAll" if enabled else "[AllowSome]"\n'),
        ("", "str", '    return "AllowAll" if enabled else "AllowSomeReadersOutsideTheCompany"\n'),
        ("", "str | None", '    return "AllowAll" if enabled else None\n'),
        ("", "str", '    return "AllowAll" if enabled else get_mode()\n'),
        ("", "str", '    return "AllowAll" if enabled else mode\n'),
        ("from vendor import Mode as str\n", "str", '    return "AllowAll" if enabled else "AllowSome"\n'),
        ("", "str", '    yield "AllowMost"\n    return "AllowAll" if enabled else "AllowSome"\n'),
        (
            'from typing import Literal\ntype Mode = Literal["AllowAll", "AllowSome"]\n',
            "Mode",
            '    return "AllowAll" if enabled else "AllowSome"\n',
        ),
    ],
    ids=[
        "mixed",
        "title-word",
        "uppercase",
        "prose",
        "placeholder",
        "over-length",
        "one-optional-token",
        "computed",
        "unknown",
        "shadowed-str",
        "generator",
        "named-literal",
    ],
)
def test_pascal_case_returns_require_a_uniform_closed_domain(prefix: str, annotation: str, body: str) -> None:
    assert _check(f"{prefix}def policy(enabled: bool) -> {annotation}:\n{body}") == []


def test_pascal_case_return_warning_honors_local_suppression() -> None:
    source = (
        'def policy(enabled: bool) -> str:  # sarj-noqa: SARJ006\n    return "AllowAll" if enabled else "AllowSome"\n'
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        'def status(ok: bool, fallback: str) -> str:\n    return "ready" if ok else fallback\n',
        (
            "def status(waiting: bool, valid: bool) -> str:\n"
            '    if waiting:\n        return "pending"\n'
            '    return "ready" if valid else load_status()\n'
        ),
        'def status(ok: bool) -> str:\n    return "ready" if ok else "The call failed."\n',
        'def status(ok: bool) -> str:\n    yield "waiting"\n    return "ready" if ok else "failed"\n',
        'def status(ok: bool) -> str | None:\n    return "ready" if ok else None\n',
        "def status(ok: bool) -> str | None:\n    return None if ok else None\n",
        (
            "def status(waiting: bool, valid: bool) -> str:\n"
            '    if waiting:\n        return "pending"\n'
            '    return "ready" if valid else None\n'
        ),
        'def scheme(secure: bool) -> str:\n    return "https" if secure else "http"\n',
    ],
    ids=["variable", "call", "prose", "generator", "one-optional-token", "only-none", "plain-str-none", "external"],
)
def test_ignores_returns_with_unproven_conditional_tokens(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    ("source", "line", "parameter"),
    [
        (
            (
                "def transcription_response(result: Result, response_format: str) -> Response:\n"
                "    return _BUILDERS[response_format](result)\n"
                '_BUILDERS: Final[dict[str, Builder]] = {"json": build_json, "srt": build_srt, "vtt": build_vtt}\n'
                "RESPONSE_FORMATS = frozenset(_BUILDERS)\n"
            ),
            1,
            "response_format",
        ),
        (
            (
                "from types import MappingProxyType as freeze\n"
                'PLATFORM = freeze({"dev": "project-dev", "preview": "project-preview", "prod": "project-prod"})\n'
                "def integration_uri(environment: str, /):\n"
                "    if environment in PLATFORM:\n"
                "        log(environment)\n"
                "    return project_uri(PLATFORM[environment])\n"
            ),
            3,
            "environment",
        ),
        (
            (
                'BASE = {"asterisk": 1, "kamailio": 2}\n'
                "def adopt(role: str):\n"
                "    return any(BASE[role] == expected for expected in values)\n"
            ),
            2,
            "role",
        ),
    ],
    ids=["transcription-builders", "platform-environment", "generator-expression"],
)
def test_fixed_lookup_reports_on_parameter(source: str, line: int, parameter: str) -> None:
    [diagnostic] = _check(source)
    assert diagnostic.line == line
    assert diagnostic.severity is Severity.ERROR
    assert f"`{parameter}` indexes a fixed string-keyed mapping" in diagnostic.message


@pytest.mark.parametrize(
    "lookup",
    [
        "return FAQ_TOPICS.get(topic)",
        "if topic in FAQ_TOPICS and enabled:\n        return FAQ_TOPICS[topic]\n    return None",
        "if topic not in FAQ_TOPICS:\n        return None\n    return FAQ_TOPICS[topic]",
        "return FAQ_TOPICS[topic] if topic in FAQ_TOPICS else None",
        "return topic in FAQ_TOPICS and FAQ_TOPICS[topic]",
        "while topic in FAQ_TOPICS:\n        return FAQ_TOPICS[topic]",
        "return [FAQ_TOPICS[topic] for item in items if topic in FAQ_TOPICS]",
        "try:\n        return FAQ_TOPICS[topic]\n    except KeyError:\n        return None",
        "FAQ_TOPICS = other\n    return FAQ_TOPICS[topic]",
        "topic = normalize(topic)\n    return FAQ_TOPICS[topic]",
    ],
    ids=[
        "get",
        "branch",
        "early-exit",
        "conditional-expression",
        "short-circuit",
        "while-guard",
        "comprehension-guard",
        "caught-key-error",
        "shadowed-table",
        "rebound-key",
    ],
)
def test_lookup_without_fixed_parameter_domain_is_ignored(lookup: str) -> None:
    source = f'FAQ_TOPICS = {{"setup": 1, "billing": 2}}\ndef choose(topic: str):\n    {lookup}\n'
    assert _check(source) == []


@pytest.mark.parametrize(
    "change",
    [
        "CATALOG = replacement",
        'CATALOG["third"] = 3',
        "CATALOG.update(additional_topics)",
        "alias = CATALOG\nalias.clear()",
        "def replace():\n    global CATALOG\n    CATALOG = replacement",
    ],
    ids=["rebind", "subscript-write", "mutating-method", "escaped-alias", "global-rebind"],
)
def test_lookup_ignores_mutated_or_rebound_module_tables(change: str) -> None:
    source = f'CATALOG = {{"setup": 1, "billing": 2}}\ndef choose(topic: str):\n    return CATALOG[topic]\n{change}\n'
    assert _check(source) == []


def test_lookup_excludes_open_key_name_even_inside_builtin_membership_guard() -> None:
    source = (
        '_BUILTINS = {"list": list, "dict": dict}\n'
        "def find(name: str):\n"
        "    if name in _BUILTINS:\n"
        "        return _BUILTINS[name]\n"
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    ("path", "prefix", "suppression"),
    [
        ("tests/test_service.py", "", ""),
        ("app/service.py", "# @generated\n", ""),
        ("app/service.py", "", " # sarj-noqa: SARJ006"),
    ],
    ids=["test", "generated", "suppressed"],
)
def test_new_advice_respects_exclusions(path: str, prefix: str, suppression: str) -> None:
    source = (
        f'{prefix}CATALOG = {{"ready": 1, "done": 2}}\n'
        f"def lookup(status: str):{suppression}\n"
        "    return CATALOG[status]\n"
        f"def state(flag: bool) -> str:{suppression}\n"
        "    if flag:\n"
        '        return "ready"\n'
        '    return "done"\n'
    )
    assert _check(source, path) == []


def test_flags_choice_attr_with_str_field():
    src = """
from pydantic import BaseModel

class Order(BaseModel):
    statuses = ("pending", "shipped", "delivered")
    status: str = "pending"
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("attr", ["choices", "values", "allowed"])
def test_all_choices_attr_names_corroborate_free_name(attr: str):
    src = f"""
from pydantic import BaseModel

class Rec(BaseModel):
    {attr} = ("a", "b")
    label: str = "a"
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(("attr", "field"), [("states", "state"), ("statuses", "status")])
def test_role_named_choice_collections_only_corroborate_the_matching_field(attr: str, field: str):
    src = f"""
class Rec:
    {attr} = ("a", "b")
    label: str = "a"
    {field}: str = "a"
"""
    [diag] = _check(src)
    assert f"`{field}: str`" in diag.message


@pytest.mark.parametrize("coll", ['["a", "b"]', '("a", "b")', '{"a", "b"}'])
def test_choices_collection_list_tuple_set(coll: str):
    src = f"""
from pydantic import BaseModel

class Rec(BaseModel):
    choices = {coll}
    label: str = "a"
"""
    assert len(_check(src)) == 1


def test_django_choice_pairs_ignore_the_none_blank_sentinel():
    src = """
class Record:
    status: str
    status_choices = ((None, "---"), ("active", "Active"), ("disabled", "Disabled"))
"""
    assert len(_check(src)) == 1


def test_django_choice_mapping_ignores_the_none_blank_sentinel():
    src = """
class Record:
    status: str
    status_choices = {None: "---", "active": "Active", "disabled": "Disabled"}
"""
    assert len(_check(src)) == 1


def test_choice_field_accepts_a_local_structural_string_alias():
    src = """
Text = str
class Record:
    status: Text
    status_choices = ("active", "disabled")
"""
    assert len(_check(src)) == 1


def test_choice_field_and_comparison_cluster_report_once():
    src = """
class Record:
    status: str
    status_choices = ("active", "disabled")
    def enabled(self) -> bool:
        return self.status == "active" or self.status == "disabled"
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("annotation", ["Literal['active', 'disabled']", "object", "int"])
def test_final_class_annotation_replaces_an_earlier_string_choice(annotation: str) -> None:
    source = (
        "from typing import Literal\nclass Record:\n"
        "    status_choices = ['active', 'disabled']\n    status: str\n"
        f"    status: {annotation}\n"
    )
    assert _check(source) == []


def test_repeated_equivalent_string_fields_have_one_stable_diagnostic() -> None:
    source = "class Record:\n    status_choices = ['active', 'disabled']\n    status: str\n    status: str\n"
    [finding] = _check(source)
    assert finding.line == 3
    suppressed = source.replace("status: str\n", "status: str  # sarj-noqa: SARJ006 -- external contract\n", 1)
    assert _check(suppressed) == []


def test_final_string_field_replaces_a_previously_closed_type() -> None:
    source = (
        "from typing import Literal\nclass Record:\n"
        "    status_choices = ['active', 'disabled']\n    status: Literal['active', 'disabled']\n"
        "    status: str\n"
    )
    [finding] = _check(source)
    assert finding.line == 5


def test_latest_default_controls_a_generic_choice_collection() -> None:
    source = (
        "class Record:\n    choices = ['active', 'disabled']\n"
        "    status: str = 'active'\n    status: str = 'free-form'\n"
    )
    assert _check(source) == []


def test_choices_attr_name_is_case_insensitive():
    src = """
from pydantic import BaseModel

class Rec(BaseModel):
    CHOICES = ["a", "b"]
    label: str = "a"
"""
    assert len(_check(src)) == 1


def test_choices_attr_annassign_form_corroborates():
    src = """
from pydantic import BaseModel

class Rec(BaseModel):
    choices: list = ["a", "b"]
    label: str = "a"
"""
    assert len(_check(src)) == 1


def test_empty_choices_collection_is_not_evidence():
    src = """
from pydantic import BaseModel

class Rec(BaseModel):
    choices = []
    label: str
"""
    assert _check(src) == []


def test_choices_does_not_fan_out_to_unrelated_fields():
    src = """
from pydantic import BaseModel

class Rec(BaseModel):
    choices = ["a", "b"]
    label: str
    caption: str
"""
    assert _check(src) == []


def test_non_string_collection_does_not_corroborate():
    src = """
from pydantic import BaseModel

class Rec(BaseModel):
    choices = [1, 2, 3]
    label: str
"""
    assert _check(src) == []


def test_scalar_string_choices_does_not_corroborate():
    src = """
from pydantic import BaseModel

class Rec(BaseModel):
    choices = "active"
    label: str
"""
    assert _check(src) == []


def test_unrecognised_collection_attr_does_not_corroborate():
    src = """
from pydantic import BaseModel

class Rec(BaseModel):
    options = ["a", "b"]
    label: str
"""
    assert _check(src) == []


def test_choices_attr_without_str_field_is_silent():
    src = """
from pydantic import BaseModel

class Rec(BaseModel):
    choices = ["a", "b"]
    count: int
"""
    assert _check(src) == []


def test_field_col_offset_is_reported():
    src = """
from pydantic import BaseModel

class Rec(BaseModel):
    choices = ["a", "b"]
    status: str = "a"
"""
    diags = _check(src)
    assert len(diags) == 1
    assert diags[0].line == 6
    assert diags[0].col == 5


@pytest.mark.parametrize("ann", ["list[str]", "dict[str, str]", "tuple[str, ...]"])
def test_non_bare_str_annotation_not_flagged(ann: str):
    src = f"""
from pydantic import BaseModel
from typing import Optional

class Rec(BaseModel):
    choices = ["a", "b"]
    status: {ann}
"""
    assert _check(src) == []


@pytest.mark.parametrize("ann", ["str | None", "Optional[str]", "Annotated[str, Meta()]"])
def test_optional_or_annotated_choice_field_still_flags(ann: str):
    src = f"""
from typing import Annotated, Optional

class Rec:
    choices = ["a", "b"]
    status: {ann} = "a"
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("annotation", ['"str"', r'"\x73tr"', '"s" "tr"'])
def test_stringized_str_annotation_choice_field_should_flag(annotation: str) -> None:
    src = f"""
from pydantic import BaseModel

class Rec(BaseModel):
    choices = ["a", "b"]
    status: {annotation} = "a"
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize("annotation", [r'"\x73tr"', '"s" "tr"'])
def test_encoded_string_choice_findings_do_not_depend_on_hint_comments(annotation: str) -> None:
    source = f'class Record:\n    choices = ("a", "b")\n    status: {annotation} = "a"\n'
    commented = source.replace("class Record:", "class Record: # str")
    assert ast.dump(ast.parse(source)) == ast.dump(ast.parse(commented))

    findings = _check(source)

    assert len(findings) == 1
    assert _check(commented) == findings


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            r"""class Record:
    choices = (1, 2)
    status: "\x73tr" = "a"
""",
            id="non-string-choices",
        ),
        pytest.param(
            r"""from application import str
class Record:
    choices = ("a", "b")
    status: "\x73tr" = "a"
""",
            id="foreign-string-provider",
        ),
        pytest.param(
            r"""str = int
class Record:
    choices = ("a", "b")
    status: "\x73tr" = "a"
""",
            id="rebound-builtin",
        ),
        pytest.param(
            """from application import Unknown
class Record:
    choices = ("a", "b")
    status: "Unknown" = "a"
""",
            id="unproven-annotation",
        ),
        pytest.param(
            r"""class Record:
    choices = ["a", "b"]
    status: "\x73tr" = "a"
Record.choices.extend(runtime_choices)
""",
            id="mutated-class-collection",
        ),
    ],
)
def test_encoded_choice_hint_retains_semantic_exclusions(source: str) -> None:
    assert _check(source) == []
    assert _check(source.replace("class Record:", "class Record: # str")) == []


def test_bare_assignment_without_annotation_not_flagged():
    src = """
from pydantic import BaseModel

class Rec(BaseModel):
    choices = ["a", "b"]
    status = "pending"
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "field",
    ["status", "state", "kind", "role", "priority", "severity", "direction", "tier", "stage", "type", "mode"],
)
def test_bare_choice_like_name_alone_not_flagged(field: str):
    src = f"""
from pydantic import BaseModel

class Config(BaseModel):
    {field}: str
"""
    assert _check(src) == []


def test_bare_status_suffix_name_not_flagged():
    src = """
from pydantic import BaseModel

class Call(BaseModel):
    payment_status: str
    call_direction: str
"""
    assert _check(src) == []


@pytest.mark.parametrize("field", ["name", "email", "provider_name", "description", "url"])
def test_free_text_names_not_flagged(field: str):
    src = f"""
from pydantic import BaseModel

class User(BaseModel):
    {field}: str
"""
    assert _check(src) == []


def test_allows_literal_type():
    src = """
from pydantic import BaseModel
from typing import Literal

class Order(BaseModel):
    status: Literal["pending", "shipped", "delivered"]
"""
    assert _check(src) == []


def test_does_not_flag_enum_class():
    src = """
from enum import StrEnum

class Status(StrEnum):
    pending = "pending"
"""
    assert _check(src) == []


@pytest.mark.parametrize("base", ["Enum", "StrEnum", "IntEnum", "enum.StrEnum", "enum.Enum"])
def test_enum_bases_are_all_skipped(base: str):
    src = f"""
class Status({base}):
    choices = ["a", "b"]
    state: str
    active = "active"
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "declaration",
    [
        "from enum import Enum as E\nclass Status(str, E):",
        "from enum import Flag as E\nclass Status(str, E):",
        "from enum import IntFlag as E\nclass Status(str, E):",
        "from enum import ReprEnum as E\nclass Status(str, E):",
        "import enum as e\nclass Status(str, e.Enum):",
        "from enum import Enum\nE = Enum\nclass Status(str, E):",
        "from enum import Enum\nE = Enum\nE2 = E\nclass Status(str, E2):",
        "from enum import Enum\nclass Base(str, Enum):\n    pass\nclass Status(Base):",
        "from company import StringEnum\nclass Status(StringEnum):",
        "from company import StringEnum as ChoicesBase\nclass Status(ChoicesBase):",
        "import company as shared\nclass Status(shared.BaseEnum):",
    ],
)
def test_imported_aliased_and_inherited_enum_bases_are_skipped(declaration: str):
    src = f"""{declaration}
    choices = ["a", "b"]
    state: str = "a"
"""
    assert _check(src) == []


def test_nested_stdlib_enum_alias_is_skipped():
    src = """
def build():
    from enum import Enum as E

    class Status(str, E):
        choices = ["a", "b"]
        state: str = "a"
"""
    assert _check(src) == []


def test_explicit_stub_file_is_skipped():
    src = """
class Record:
    choices = ["a", "b"]
    state: str = "a"
"""
    assert _check(src, "models.pyi") == []


def test_allows_single_comparison():
    src = """
def handle(status: str) -> bool:
    return status == "active"
"""
    assert _check(src) == []


def test_allows_repeated_same_literal():
    src = """
def handle(status: str) -> bool:
    if status == "active":
        pass
    return status == "active"
"""
    assert _check(src) == []


def test_allows_uppercase_literal_cluster():
    src = """
def handle(code: str) -> int:
    if code == "ACTIVE":
        return 1
    if code == "INACTIVE":
        return 2
    return 0
"""
    assert _check(src) == []


def test_allows_long_literal_cluster():
    src = """
def handle(msg: str) -> int:
    if msg == "this-is-a-very-long-free-text-message-not-a-token":
        return 1
    if msg == "another-extremely-long-free-text-message-here-too":
        return 2
    return 0
"""
    assert _check(src) == []


def test_one_bad_literal_disqualifies_the_cluster():
    src = """
def handle(status: str) -> int:
    if status == "active":
        return 1
    if status == "Not A Token!":
        return 2
    if status == "inactive":
        return 3
    return 0
"""
    assert _check(src) == []


def test_ignores_fstring_and_attribute_comparands():
    src = """
def handle(status: str, expected: str) -> int:
    if status == f"{expected}-suffix":
        return 1
    if status == Status.ACTIVE:
        return 2
    return 0
"""
    assert _check(src) == []


def test_ignores_subscripted_left_hand_side():
    src = """
def handle(payload: dict) -> int:
    if payload["status"] == "active":
        return 1
    if payload["status"] == "inactive":
        return 2
    return 0
"""
    assert _check(src) == []


def test_distinct_variables_do_not_form_a_cluster():
    src = """
def handle(a: str, b: str) -> int:
    if a == "active":
        return 1
    if b == "inactive":
        return 2
    return 0
"""
    assert _check(src) == []


def test_clusters_do_not_span_functions():
    src = """
def first(status: str) -> bool:
    return status == "active"

def second(status: str) -> bool:
    return status == "inactive"
"""
    assert _check(src) == []


def test_module_level_comparisons_not_flagged():
    src = """
import sys

if sys.platform == "linux":
    X = 1
elif sys.platform == "darwin":
    X = 2
"""
    assert _check(src) == []


@pytest.mark.parametrize("path", ["test_handlers.py", "pkg/tests/handlers.py"])
def test_comparison_cluster_skipped_in_test_files(path: str):
    src = """
def handle(status: str) -> int:
    if status == "active":
        return 1
    if status == "inactive":
        return 2
    return 0
"""
    assert _check(src, path=path) == []


def test_sibling_choices_still_applies_in_test_files():
    src = """
from pydantic import BaseModel

class Order(BaseModel):
    choices = ["a", "b"]
    payment_status: str = "a"
"""
    assert len(_check(src, path="test_models.py")) == 1


def test_mid_uppercase_literal_disqualifies_cluster():
    src = """
def handle(status: str) -> int:
    if status == "activeState":
        return 1
    if status == "inactive":
        return 2
    return 0
"""
    assert _check(src) == []


def test_thirtytwo_char_token_disqualifies_cluster():
    long = "a" + "b" * 31
    assert len(long) == 32
    src = f"""
def handle(s: str) -> int:
    if s == "active":
        return 1
    if s == "{long}":
        return 2
    return 0
"""
    assert _check(src) == []


def test_external_attribute_membership_not_flagged():
    src = """
def build(url) -> None:
    if url.scheme not in ("http", "https", "socks5", "socks5h"):
        raise ValueError()
"""
    assert _check(src) == []


def test_external_attribute_equality_cluster_not_flagged():
    src = """
def read(field) -> int:
    if field.mode == "validation":
        return 1
    if field.mode == "serialization":
        return 2
    return 0
"""
    assert _check(src) == []


def test_deep_attribute_chain_not_flagged():
    src = """
def handle(ctx) -> int:
    if ctx.call.direction == "inbound":
        return 1
    if ctx.call.direction == "outbound":
        return 2
    return 0
"""
    assert _check(src) == []


def test_reflection_key_membership_not_flagged():
    src = """
def show(cert) -> None:
    for name in cert:
        if name in ("subject", "issuer"):
            print(name)
"""
    assert _check(src) == []


def test_reflection_dunder_dict_membership_not_flagged():
    src = """
def copy(self) -> None:
    for name in self.__dict__:
        if name not in ["extensions", "stream"]:
            continue
"""
    assert _check(src) == []


def test_file_mode_membership_not_flagged():
    src = """
def opener(mode: str) -> None:
    if mode not in {"r", "rt", "rb"}:
        raise ValueError()
"""
    assert _check(src) == []


def test_lone_membership_in_tuple_not_flagged():
    src = """
def handle(status: str) -> bool:
    return status in ("active", "pending")
"""
    assert _check(src) == []


@pytest.mark.parametrize("coll", ['["active", "pending"]', '{"active", "pending"}', '("active", "pending")'])
def test_lone_membership_all_containers_not_flagged(coll: str):
    src = f"""
def handle(status: str) -> bool:
    return status in {coll}
"""
    assert _check(src) == []


def test_lone_not_in_membership_not_flagged():
    src = """
def handle(status: str) -> bool:
    return status not in {"active", "pending"}
"""
    assert _check(src) == []


def test_upstream_role_membership_not_flagged():
    src = """
def route(role: str) -> int:
    if role in ("user", "assistant", "system"):
        return 1
    return 0
"""
    assert _check(src) == []


def test_metric_field_name_membership_not_flagged():
    src = """
def prune(k: str) -> bool:
    return k not in ["diff_ms", "total_ms"]
"""
    assert _check(src) == []


def test_in_single_literal_below_boundary():
    src = """
def handle(status: str) -> bool:
    return status in ("active",)
"""
    assert _check(src) == []


def test_empty_membership_container_not_flagged():
    src = """
def handle(status: str) -> bool:
    return status in ()
"""
    assert _check(src) == []


def test_membership_against_a_variable_collection_not_flagged():
    src = """
def handle(status: str, allowed) -> bool:
    return status in allowed
"""
    assert _check(src) == []


def test_membership_against_non_literal_elements_not_flagged():
    src = """
def handle(status: str, a, b) -> bool:
    return status in (a, b)
"""
    assert _check(src) == []


def test_duplicate_literals_inside_in_tuple_do_not_reach_threshold():
    src = """
def handle(status: str) -> bool:
    return status in ("active", "active")
"""
    assert _check(src) == []


def test_single_char_scanner_cluster_not_flagged():
    src = """
def stem(last_char: str) -> int:
    if last_char == "g":
        return 1
    if last_char == "y":
        return 2
    return 0
"""
    assert _check(src) == []


def test_language_keyword_tokenizer_not_flagged():
    src = """
def parse(token: str) -> int:
    if token == "is":
        return 1
    if token == "not":
        return 2
    if token == "in":
        return 3
    return 0
"""
    assert _check(src) == []


def test_module_alias_literal_param_not_flagged():
    src = """
from typing import Literal

Mode = Literal["left", "center", "right"]

def render(align: Mode) -> int:
    if align == "left":
        return 1
    if align == "center":
        return 2
    if align == "right":
        return 3
    return 0
"""
    assert _check(src) == []


def test_module_alias_literal_valueset_not_flagged():
    src = """
from typing import Literal

AlignMethod = Literal["left", "center", "right"]

class Align:
    def render(self):
        align = self.align
        def emit():
            if align == "left":
                return 1
            elif align == "center":
                return 2
            elif align == "right":
                return 3
            return 0
        return emit
"""
    assert _check(src) == []


def test_inline_literal_param_cluster_not_flagged():
    src = """
from typing import Literal

def handle(status: Literal["active", "inactive"]) -> int:
    if status == "active":
        return 1
    if status == "inactive":
        return 2
    return 0
"""
    assert _check(src) == []


def test_typealias_statement_literal_not_flagged():
    src = """
from typing import Literal

type Mode = Literal["on", "off"]

def toggle(mode: Mode) -> int:
    if mode == "on":
        return 1
    if mode == "off":
        return 2
    return 0
"""
    assert _check(src) == []


@pytest.mark.parametrize("name", ["language", "lang", "country", "currency", "timezone", "locale", "region", "code"])
def test_open_domain_code_cluster_not_flagged(name: str):
    src = f"""
def regions({name}: str) -> int:
    if {name} == "en":
        return 1
    if {name} == "zh":
        return 2
    if {name} == "es":
        return 3
    return 0
"""
    assert _check(src) == []


def test_open_domain_field_not_flagged_via_cluster():
    src = """
from pydantic import BaseModel

class Prefs(BaseModel):
    language: str

def pick(language: str) -> int:
    if language == "en":
        return 1
    if language == "ar":
        return 2
    return 0
"""
    assert _check(src) == []


def test_truthy_fallback_that_consumes_subject_keeps_domain_open() -> None:
    src = """
def section(chip: str | None = None) -> str:
    if chip == "national":
        return "National"
    elif chip == "no-year":
        return "No year"
    elif chip:
        return render(chip)
    return ""
"""
    assert _check(src) == []


def test_inherited_self_attribute_is_not_treated_as_locally_owned() -> None:
    src = """
class View(ModelViewSet):
    def select(self):
        if self.action == "list":
            return ListSerializer
        if self.action == "retrieve":
            return DetailSerializer
        return DefaultSerializer
"""
    assert _check(src) == []


def test_call_comparand_excluded():
    src = """
def handle(status: str) -> int:
    if status == default():
        return 1
    if status == fallback():
        return 2
    return 0
"""
    assert _check(src) == []


def test_non_string_constant_comparand_excluded():
    src = """
def handle(code: str) -> int:
    if code == 1:
        return 1
    if code == 2:
        return 2
    return 0
"""
    assert _check(src) == []


def test_chained_comparison_excluded():
    src = """
def handle(status: str) -> bool:
    return "active" == status == "inactive"
"""
    assert _check(src) == []


def test_subscript_on_right_hand_side_excluded():
    src = """
def handle(status: str, data: dict) -> int:
    if status == data["x"]:
        return 1
    if status == data["y"]:
        return 2
    return 0
"""
    assert _check(src) == []


def test_empty_string_literal_disqualifies_cluster():
    src = """
def handle(status: str) -> int:
    if status == "":
        return 1
    if status == "active":
        return 2
    return 0
"""
    assert _check(src) == []


def test_walrus_target_in_comparison_is_not_clustered():
    src = """
def handle(get) -> int:
    if (s := get()) == "active":
        return 1
    if s == "inactive":
        return 2
    return 0
"""
    assert _check(src) == []


def test_nested_function_isolates_outer_cluster():
    src = """
def outer(status: str) -> int:
    if status == "active":
        return 1
    def inner(status: str) -> int:
        if status == "inactive":
            return 2
        return 0
    return inner(status)
"""
    assert _check(src) == []


def test_lambda_comparisons_are_not_attributed():
    src = """
def build():
    return lambda s: 1 if s == "active" else (2 if s == "inactive" else 0)
"""
    assert _check(src) == []


def test_class_nested_in_function_resets_the_cluster_scope():
    src = """
def outer(status):
    class C:
        y = status == "active"
    if status == "inactive":
        return 2
"""
    assert _check(src) == []


def test_wildcard_capture_still_keeps_the_match_domain_open():
    src = """
def handle(status: str) -> str:
    match status:
        case "active" as selected:
            return selected
        case unknown:
            return unknown
"""
    assert _check(src) == []


def test_match_as_class_pattern_is_not_a_string_domain():
    src = """
def handle(status: str) -> str:
    match status:
        case Status() as selected:
            return str(selected)
        case OtherStatus() as selected:
            return str(selected)
"""
    assert _check(src) == []


def test_match_with_ordinary_wildcard_fallback_keeps_domain_open() -> None:
    src = """
def render(content_type: str, payload: dict[str, str]) -> str:
    match content_type:
        case "text":
            return payload["text"]
        case "image" | "video":
            return f"[{content_type}]"
        case _:
            return payload.get("content", "")
"""
    assert _check(src) == []


def test_match_with_capture_fallback_keeps_domain_open() -> None:
    src = """
def render(kind: str) -> str:
    match kind:
        case "text":
            return "Text"
        case "image":
            return "Image"
        case unknown:
            return unknown.title()
"""
    assert _check(src) == []


def test_match_with_raising_wildcard_remains_a_closed_domain() -> None:
    src = """
def render(kind: str) -> str:
    match kind:
        case "text":
            return "Text"
        case "image":
            return "Image"
        case _:
            raise ValueError(kind)
"""
    assert len(_check(src)) == 1


def test_match_with_assert_never_wildcard_remains_a_closed_domain() -> None:
    src = """
from typing import assert_never

def render(kind: str) -> str:
    match kind:
        case "text":
            return "Text"
        case "image":
            return "Image"
        case _:
            assert_never(kind)
"""
    assert len(_check(src)) == 1


def test_match_case_single_string_pattern_does_not_cluster():
    src = """
def handle(status: str) -> int:
    match status:
        case "active":
            return 1
        case _:
            return 0
"""
    assert _check(src) == []


def test_match_case_class_patterns_do_not_cluster():
    src = """
def handle(event: object) -> int:
    match event:
        case Foo():
            return 1
        case Bar():
            return 2
    return 0
"""
    assert _check(src) == []


def test_match_on_attribute_subject_not_flagged():
    src = """
def handle(obj) -> int:
    match obj.kind:
        case "active":
            return 1
        case "inactive":
            return 2
    return 0
"""
    assert _check(src) == []


def test_empty_source_returns_empty():
    assert _check("") == []


def test_syntax_error_returns_empty():
    assert _check("def broken(:\n    pass\n") == []


@pytest.mark.parametrize("path", ["app/generated/client.py", "app/vendor/client.py"])
def test_generated_or_vendored_files_are_exempt(path: str):
    src = 'def route(kind: str):\n    return 1 if kind == "a" else 2 if kind == "b" else 0\n'
    assert _check(src, path=path) == []


def test_generated_banner_is_exempt():
    src = '# This file is auto-generated. Do not edit.\ndef route(kind: str):\n    return kind == "a" or kind == "b"\n'
    assert _check(src) == []


def test_destructured_wire_values_remain_open_vocabulary():
    src = """
def route(payload: dict[str, object]) -> int:
    kind, value = payload["pair"]
    if kind == "a":
        return 1
    if kind == "b":
        return 2
    return 0
"""
    assert _check(src) == []


def test_chained_wire_assignment_remains_open_vocabulary():
    src = """
def route(payload: dict[str, object]) -> int:
    kind = alias = payload.get("kind")
    if kind == "a":
        return 1
    if kind == "b":
        return 2
    return 0
"""
    assert _check(src) == []


def test_transformed_wire_value_remains_open_vocabulary():
    src = """
def route(payload: dict[str, object]) -> int:
    kind = payload.get("kind").strip().lower()
    if kind == "a":
        return 1
    if kind == "b":
        return 2
    return 0
"""
    assert _check(src) == []


def test_string_coerced_wire_value_remains_open_vocabulary():
    src = """
def route(item: dict[str, object]) -> int:
    kind = str(item.get("kind"))
    if kind == "a":
        return 1
    if kind == "b":
        return 2
    return 0
"""
    assert _check(src) == []


def test_cast_wire_value_remains_open_vocabulary():
    src = """
from typing import cast

def route(item: dict[str, object]) -> int:
    kind = cast(str, item.get("kind"))
    if kind == "a":
        return 1
    if kind == "b":
        return 2
    return 0
"""
    assert _check(src) == []


def test_transformed_foreign_call_remains_open_vocabulary():
    src = """
import platform

def route() -> int:
    os_type = platform.system().lower()
    if os_type == "windows":
        return 1
    if os_type == "darwin":
        return 2
    return 0
"""
    assert _check(src) == []


def test_annotated_nominal_enum_parameter_is_not_retreated_as_a_string():
    src = """
from typing import Annotated

def route(status: Annotated[Status, Meta()]) -> int:
    if status == "a":
        return 1
    if status == "b":
        return 2
    return 0
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "annotation",
    ["Literal['a', 'b'] | None", "Annotated[Literal['a', 'b'], Meta()]", "Union[Literal['a'], Literal['b']]"],
)
def test_wrapped_literal_annotation_is_already_closed(annotation: str):
    src = f"""
def route(status: {annotation}) -> int:
    if status == "a":
        return 1
    if status == "b":
        return 2
    return 0
"""
    assert _check(src) == []


def test_wire_provenance_survives_fallback_expression():
    src = """
def route(payload) -> int:
    kind = payload.kind or "unknown"
    if kind == "a":
        return 1
    if kind == "b":
        return 2
    return 0
"""
    assert _check(src) == []


def test_comprehension_target_does_not_merge_with_enclosing_name():
    src = """
def route(kind: str, values: list[str]) -> bool:
    outer = kind == "outer"
    inner = [kind == "inner" for kind in values]
    return outer or any(inner)
"""
    assert _check(src) == []


def test_generic_choices_do_not_fan_out_by_shared_default_value():
    src = """
class Widget:
    choices = ["small", "large"]
    label: str = "small"
    status: str = "small"
"""
    assert _check(src) == []


def test_named_status_choices_associate_with_status_only():
    src = """
class Widget:
    STATUS_CHOICES = ["small", "large"]
    label: str = "small"
    status: str = "small"
"""
    [diag] = _check(src)
    assert diag.line == 5


def test_named_status_choices_associate_without_a_literal_default():
    src = """
class Widget:
    STATUS_CHOICES = ["small", "large"]
    status: str
"""
    assert len(_check(src)) == 1


@pytest.mark.parametrize(
    "choices",
    ["[('draft', 'Draft'), ('live', 'Live')]", "{'draft': 'Draft', 'live': 'Live'}"],
)
def test_named_django_choice_shapes_associate_with_the_field(choices: str):
    src = f"""
class Widget:
    STATUS_CHOICES = {choices}
    status: str
"""
    assert len(_check(src)) == 1


def test_captured_literal_annotation_stays_closed_in_nested_function():
    src = """
def outer(status: Literal["a", "b"]):
    def inner() -> int:
        if status == "a":
            return 1
        if status == "b":
            return 2
        return 0
    return inner()
"""
    assert _check(src) == []


@pytest.mark.parametrize("element", ["Status", "Literal['a', 'b']"])
def test_comprehension_target_inherits_closed_iterable_element_type(element: str):
    src = f"""
def route(values: list[{element}]) -> list[bool]:
    return [status == "a" or status == "b" for status in values]
"""
    assert _check(src) == []


def test_flattened_pep604_literal_union_is_already_closed():
    src = """
def route(status: Literal["a"] | Literal["b"] | None) -> int:
    if status == "a":
        return 1
    if status == "b":
        return 2
    return 0
"""
    assert _check(src) == []


def test_subscript_bound_variable_is_exempt():
    # Minimized from pydantic's _schema_gather.py: `schema['type']` is another
    # system's wire format — a StrEnum cannot be imposed on it.
    src = """
def traverse(schema):
    schema_type = schema['type']
    if schema_type == 'definition-ref':
        return 1
    elif schema_type == 'definitions':
        return 2
"""
    assert _check(src) == []


def test_get_bound_variable_is_exempt():
    # Minimized from pydantic's json_schema.py `extra_fields_behavior` read.
    src = """
def handle(schema):
    extra = schema.get('config', {}).get('extra_fields_behavior')
    if extra == 'forbid':
        return False
    elif extra == 'allow':
        return True
"""
    assert _check(src) == []


def test_wire_compatibility_helper_bound_variable_is_exempt():
    src = """
def handle(message):
    item_type = get_mapping_or_attr(message, "type")
    if item_type == "program":
        return 1
    elif item_type == "program_output":
        return 2
"""
    assert _check(src) == []


def test_walrus_subscript_bound_variable_is_exempt():
    src = """
def walk(inner_schema):
    if (inner_schema_type := inner_schema['type']) == 'list':
        return 1
    if inner_schema_type == 'json-or-python':
        return 2
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "annotation",
    ["JustifyMethod", '"JustifyMethod"', "AlignMethod | None", "Optional[AlignMethod]", "rich.AlignMethod"],
)
def test_separately_typed_parameter_is_exempt(annotation: str):
    # Minimized from rich/rich/containers.py:129 — `JustifyMethod` is a Literal alias declared in rich/console.py and
    # imported here, so the closed set already exists at a definition site this module does not own.
    src = f"""
def justify(text, justify: {annotation}) -> int:
    if justify == "left":
        return 1
    elif justify == "center":
        return 2
    return 0
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "annotation",
    [
        'Literal["auto", "required", "none"] | str',
        'Literal["auto", "required", "none"] | str | None',
        'Union[Literal["auto", "required", "none"], str, None]',
    ],
)
def test_literal_plus_arbitrary_str_annotation_is_an_explicitly_open_domain(annotation: str):
    src = f"""
def convert(tool_choice: {annotation}) -> str:
    if tool_choice == "auto":
        return "automatic"
    if tool_choice == "required":
        return "forced"
    if tool_choice == "none":
        return "disabled"
    return tool_choice
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "name",
    ["name", "attr", "attribute", "action_name", "event_name", "extension", "key", "tool_name", "user_input"],
)
def test_generic_open_domain_names_are_not_inferred_as_enums(name: str):
    src = f"""
def inspect({name}: str) -> str:
    if {name} == "source_agent":
        return "source"
    if {name} == "target_agent":
        return "target"
    return {name}
"""
    assert _check(src) == []


def test_value_derived_from_a_typed_name_is_exempt():
    # Minimized from rich/rich/text.py:874.
    src = """
def truncate(self, overflow: OverflowMethod | None = None) -> int:
    _overflow = overflow or self.overflow or DEFAULT_OVERFLOW
    if _overflow != "ignore":
        return 1
    if _overflow == "ellipsis":
        return 2
    return 0
"""
    assert _check(src) == []


def test_value_from_a_literal_returning_local_function_is_exempt():
    # Minimized from pydantic/pydantic/_internal/_generate_schema.py:2833.
    src = """
def _inlining_behavior(ref) -> Literal['inline', 'keep', 'preserve_metadata']:
    return 'keep'


def finalize(ref) -> int:
    behavior = _inlining_behavior(ref)
    if behavior == 'inline':
        return 1
    if behavior == 'preserve_metadata':
        return 2
    return 0
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    ("binding", "var"),
    [
        ("node_type = token.type", "node_type"),
        ("node_type = leaf.value", "node_type"),
        ("node_type = cls.__config__.node_type", "node_type"),
        ('node_type = os.getenv("NODE_TYPE")', "node_type"),
        ('node_type = next(tokens, "")', "node_type"),
        ("node_type = tokens.pop(0)", "node_type"),
    ],
)
def test_locals_bound_from_a_foreign_read_are_exempt(binding: str, var: str):
    # The direct form (`token.type == "text"`) never fired; aliasing it to a
    # local must not change the answer.
    src = f"""
def render(token, tokens, cls) -> int:
    {binding}
    if {var} == "text":
        return 1
    elif {var} == "hardbreak":
        return 2
    return 0
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "loop",
    [
        "for k, _v in obj.items():",
        "for k in obj.keys():",
        "for _i, (k, _v) in enumerate(obj.items()):",
        "for _arg, k in zip(obj.args, obj.arg_names):",
        "for k in sorted(obj._fields):",
        "for k in obj.field_names:",
    ],
)
def test_loop_targets_over_foreign_iterables_are_exempt(loop: str):
    # Minimized from pydantic/pydantic/_internal/_core_utils.py:117,
    # pydantic/pydantic/mypy.py:1096 and black/src/black/parsing.py:218.
    src = f"""
def walk(obj) -> int:
    {loop}
        if k == "metadata":
            return 1
        elif k == "targets":
            return 2
    return 0
"""
    assert _check(src) == []


@pytest.mark.parametrize("name", ["mode", "_mode", "file_mode", "open_mode"])
def test_open_mode_vocabulary_is_exempt(name: str):
    # Minimized from flask/src/flask/app.py:437 and rich/rich/progress.py:1345.
    src = f"""
def open_resource({name}: str = "rb"):
    if {name} not in {{"r", "rt", "rb"}}:
        raise ValueError({name})
    if {name} == "rb":
        return 1
    return 2
"""
    assert _check(src) == []


def test_self_and_cls_comparison_is_reflection():
    # Minimized from pydantic/pydantic/v1/class_validators.py:268.
    src = """
def make_validator(args) -> int:
    first_arg = args[0]
    if first_arg == 'self':
        raise ConfigError('no self')
    elif first_arg == 'cls':
        return 1
    return 0
"""
    assert _check(src) == []


def test_equality_and_inequality_on_different_literals_do_not_enumerate():
    # Minimized from fastapi/docs_src/dependencies/tutorial008c_py310.py:19 —
    # two independent guards, not a dispatch over a domain.
    src = """
def get_item(item_id: str) -> int:
    if item_id == "portal-gun":
        raise InternalError(item_id)
    if item_id != "plumbus":
        raise HTTPException(status_code=404)
    return 1
"""
    assert _check(src) == []


@pytest.mark.parametrize(
    "name",
    [
        "ext",
        "media_ext",
        "encoding",
        "fs_encoding",
        "protocol",
        "username",
        "date_str",
        "default_search",
        "format_key",
    ],
)
def test_standard_open_vocabulary_names_are_not_inferred_as_enums(name: str):
    src = f"""
def inspect({name}: str) -> str:
    if {name} == "first":
        return "one"
    if {name} == "second":
        return "two"
    return {name}
"""
    assert _check(src) == []


def test_runtime_membership_proves_the_domain_is_dynamic():
    src = """
def select(client: str, allowed_clients: set[str]) -> str:
    if client == "default":
        return "web"
    if client == "all":
        return "every"
    if client not in allowed_clients:
        return "unsupported"
    return client
"""
    assert _check(src) == []


def test_traverse_obj_result_remains_a_wire_domain():
    src = """
def parse(payload) -> str:
    item_type = traverse_obj(payload, "type")
    if item_type == "video":
        return "movie"
    if item_type == "youtube":
        return "embed"
    return "other"
"""
    [diagnostic] = _check(src)
    assert diagnostic.severity is Severity.ERROR
    assert "Returns only 3 fixed tokens" in diagnostic.message


def test_traverse_obj_loop_targets_remain_wire_domains():
    src = """
def parse(payload) -> str:
    for item_type, item in traverse_obj(payload, ("items", {dict.items}, ...)):
        if item_type == "video":
            return item
        if item_type == "youtube":
            return item
    return ""
"""
    assert _check(src) == []


def test_regex_extractor_result_remains_a_wire_domain():
    src = r"""
def parse(html: str) -> str:
    provider = r1(r"type=(\w+)", html)
    if provider == "youku":
        return "one"
    if provider == "tudou":
        return "two"
    return provider
"""
    assert _check(src) == []


def test_literal_typed_class_attribute_is_already_closed():
    src = """
from typing import Literal

class McpConfig:
    transport: Literal["streamable-http", "stdio"] = "streamable-http"

    def validate(self) -> None:
        if self.transport == "stdio":
            return
        if self.transport == "streamable-http":
            return
"""
    assert _check(src) == []


def test_if_chain_with_rejecting_else_reports_error() -> None:
    src = """
def render(kind: str) -> str:
    if kind == "text":
        return "Text"
    elif kind == "image":
        return "Image"
    else:
        log_error(kind)
        raise ValueError(kind)
"""
    [diagnostic] = _check(src)
    assert diagnostic.severity is Severity.ERROR
    assert "named `Literal` alias or `StrEnum`" in diagnostic.message


def test_if_chain_with_open_fallback_is_excluded() -> None:
    src = """
def render(kind: str) -> str:
    if kind == "text":
        return "Text"
    elif kind == "image":
        return "Image"
    return render_plugin(kind)
"""
    assert _check(src) == []


def test_truthy_fallback_is_open_even_when_body_ignores_subject() -> None:
    src = """
def render(kind: str) -> str:
    if kind == "text":
        return "Text"
    elif kind == "image":
        return "Image"
    elif kind:
        return "Plugin"
    return "Default"
"""
    assert _check(src) == []


def test_pure_inequality_does_not_prove_an_accepted_domain() -> None:
    src = """
def valid(kind: str) -> bool:
    if kind != "text":
        return False
    if kind != "image":
        return False
    raise ValueError(kind)
"""
    assert _check(src) == []


def test_match_without_wildcard_is_not_proven_closed() -> None:
    src = """
def render(kind: str) -> str:
    match kind:
        case "text":
            return "Text"
        case "image":
            return "Image"
    return render_plugin(kind)
"""
    assert _check(src) == []


def test_match_with_rejecting_wildcard_reports() -> None:
    src = """
def render(kind: str) -> str:
    match kind:
        case "text":
            return "Text"
        case "image":
            return "Image"
        case _:
            logger.error("unsupported")
            raise ValueError(kind)
"""
    assert len(_check(src)) == 1


def test_shadowed_assert_never_does_not_prove_rejection() -> None:
    src = """
def assert_never(value):
    return value

def render(kind: str) -> str:
    match kind:
        case "text":
            return "Text"
        case "image":
            return "Image"
        case _:
            assert_never(kind)
"""
    assert _check(src) == []


def test_rejecting_not_in_guard_reports() -> None:
    src = """
def render(kind: str) -> str:
    if kind not in {"text", "image"}:
        raise ValueError(kind)
    return kind
"""
    assert len(_check(src)) == 1


def test_rejecting_if_chain_nested_under_optional_guard_is_open() -> None:
    src = """
def render(kind: str, strict: bool) -> str:
    if strict:
        if kind == "text":
            return "Text"
        elif kind == "image":
            return "Image"
        else:
            raise ValueError(kind)
    return render_plugin(kind)
"""
    assert _check(src) == []


def test_rejecting_match_nested_under_optional_guard_is_open() -> None:
    src = """
def render(kind: str, strict: bool) -> str:
    if strict:
        match kind:
            case "text":
                return "Text"
            case "image":
                return "Image"
            case _:
                raise ValueError(kind)
    return render_plugin(kind)
"""
    assert _check(src) == []


def test_caught_rejecting_if_chain_is_open() -> None:
    src = """
def render(kind: str) -> str:
    try:
        if kind == "text":
            return "Text"
        elif kind == "image":
            return "Image"
        else:
            raise ValueError(kind)
    except ValueError:
        return render_plugin(kind)
"""
    assert _check(src) == []


def test_caught_rejecting_membership_guard_is_open() -> None:
    src = """
def render(kind: str) -> str:
    try:
        if kind not in {"text", "image"}:
            raise ValueError(kind)
    except ValueError:
        return render_plugin(kind)
    return kind
"""
    assert _check(src) == []


def test_rejecting_membership_guard_after_open_return_is_open() -> None:
    src = """
def render(kind: str) -> str:
    if plugin(kind):
        return forward(kind)
    if kind not in {"text", "image"}:
        raise ValueError(kind)
    return kind
"""
    assert _check(src) == []


def test_rejecting_if_chain_after_open_return_is_open() -> None:
    src = """
def render(kind: str) -> str:
    if plugin(kind):
        return forward(kind)
    if kind == "text":
        return "Text"
    elif kind == "image":
        return "Image"
    else:
        raise ValueError(kind)
"""
    assert _check(src) == []


def test_rejecting_match_after_open_return_is_open() -> None:
    src = """
def render(kind: str) -> str:
    if plugin(kind):
        return forward(kind)
    match kind:
        case "text":
            return "Text"
        case "image":
            return "Image"
        case _:
            raise ValueError(kind)
"""
    assert _check(src) == []


def test_closed_domain_dominance_scans_a_long_prefix_linearly(monkeypatch: pytest.MonkeyPatch) -> None:
    callback_state = _CallbackState(calls=0)

    def counted_fallthrough(_statement: ast.stmt) -> bool:
        callback_state.calls += 1
        return True

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- interception measures the global control-flow helper calls.
        "sarj_python_lint.rules.prefer_str_enum._statement_always_falls_through",
        counted_fallthrough,
    )
    prefix = "\n".join(f"    value_{index} = {index}" for index in range(250))
    src = f"""
def render(kind: str) -> str:
{prefix}
    if kind == "text":
        return "Text"
    elif kind == "image":
        return "Image"
    else:
        raise ValueError(kind)
    """

    assert len(_check(src)) == 1
    assert callback_state.calls == 251


def test_shadowed_str_annotation_is_excluded() -> None:
    src = """
str = int

class Order:
    statuses = ("pending", "shipped")
    status: str = 1
"""
    assert _check(src) == []


def test_proven_string_alias_choice_field_reports() -> None:
    src = """
Text = str

class Order:
    statuses = ("pending", "shipped")
    status: Text = "pending"
"""
    assert len(_check(src)) == 1


def test_rebound_string_alias_choice_field_is_excluded() -> None:
    src = """
Text = str
Text = int

class Order:
    statuses = ("pending", "shipped")
    status: Text = "pending"
"""
    assert _check(src) == []


def test_exact_suppression_is_honored() -> None:
    src = """
class Order:
    statuses = ("pending", "shipped")
    status: str = "pending"  # sarj-noqa: SARJ006
"""
    assert _check(src) == []


def test_cli_reports_blocking_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    target = tmp_path / "order.py"
    target.write_text(
        'class Order:\n    statuses = ("pending", "shipped")\n    status: str = "pending"\n',
        encoding="utf-8",
    )

    assert main(["check", "--rule", "prefer-str-enum", str(target)]) == 1
    assert "SARJ006 " in capsys.readouterr().out


def test_fastapi_path_action_guarded_by_constant_set_requires_closed_type() -> None:
    source = """
from fastapi import APIRouter

CARD_ACTIONS = {"agree-to-terms", "request-prepaid-card"}
router = APIRouter()

@router.post("/cards/{action}")
def run_card_action(action: str) -> None:
    if action not in CARD_ACTIONS:
        raise ValueError(action)
    if action == "agree-to-terms":
        return
    if action == "request-prepaid-card":
        return
"""
    [diagnostic] = _check(source)

    assert diagnostic.severity is Severity.ERROR
    assert "action" in diagnostic.message


@pytest.mark.parametrize(("match_gap", "case_gap"), [(" ", "\t"), ("\t", " "), ("\t", "\t")])
def test_rejecting_match_accepts_native_keyword_whitespace(match_gap: str, case_gap: str) -> None:
    example = _PUBLIC_EXAMPLES["rejecting-string-dispatch"]
    source = example.focus_source.replace("match kind", f"match{match_gap}kind").replace("case ", f"case{case_gap}")
    assert ast.dump(ast.parse(source)) == ast.dump(ast.parse(example.focus_source))
    [diagnostic] = _check(source, "app/render.py")
    assert (diagnostic.code, diagnostic.line, diagnostic.col) == ("SARJ006", 2, 5)


@pytest.mark.parametrize(
    "collection",
    [
        '({"text", "image"})',
        '{u"text", u"image"}',
        '{r"text", r"image"}',
        '{"te\\x78t", "im\\x61ge"}',
        '{\n        "text", "image"\n    }',
    ],
)
def test_rejecting_membership_admits_native_string_forms(collection: str) -> None:
    source = f"def render(kind: str) -> str:\n    if kind not in {collection}:\n        raise ValueError('unsupported kind')\n    return kind\n"
    [diagnostic] = _check(source, "app/render.py")
    assert diagnostic.code == "SARJ006"
    namespace: dict[str, object] = {}
    exec(  # ruff: ignore[exec] -- execute only these fixed public native grammar fixtures.
        compile(  # sarj-noqa: SARJ557 -- Compile reviewed fixtures to validate compiler behavior and transformation equivalence.
            source, "native_enum_guard.py", "exec"
        ),
        namespace,
    )
    function = namespace["render"]
    assert callable(function)
    assert function("text") == "text"
    assert function("image") == "image"
    with pytest.raises(ValueError, match="unsupported kind"):
        function("other")


def test_rejecting_membership_accepts_explicit_line_joining() -> None:
    source = "def render(kind: str) -> str:\n    if kind not in\\\n        {'text', 'image'}:\n        raise ValueError('unsupported kind')\n    return kind\n"
    assert len(_check(source, "app/render.py")) == 1


@pytest.mark.parametrize(
    "source",
    [
        'def render(kind: str) -> str:\n    match\tkind:\n        case\t"text":\n            return "Text"\n        case\t_:\n            return kind\n',
        'def render(kind: str) -> str:\n    return kind in ({r"text", r"image"})\n',
        'def render(kind: str) -> str:\n    if kind not in allowed:\n        raise ValueError("unsupported kind")\n    return kind\n',
        'def render(payload: object) -> str:\n    if payload.kind not in {"text", "image"}:\n        raise ValueError("unsupported kind")\n    return payload.kind\n',
        'def render(kind: str) -> str:\n    marker = "match case in source data"\n    raise ValueError(marker)\n',
    ],
)
def test_widened_string_enum_hint_preserves_policy_boundaries(source: str) -> None:
    assert _check(source, "app/render.py") == []


@pytest.mark.parametrize(
    "fallback",
    [
        "case _ if permissive:\n            return kind",
        "case captured if permissive:\n            return captured",
        "case str():\n            return kind",
        'case "text" | str():\n            return kind',
    ],
)
def test_match_accepting_arbitrary_strings_does_not_prove_a_closed_domain(fallback: str) -> None:
    source = f"""def render(kind: str, permissive: bool = True) -> str:
    match kind:
        case "text" | "image":
            return kind
        {fallback}
        case _:
            raise ValueError(kind)
"""
    assert _check(source, "app/render.py") == []

    namespace: dict[str, object] = {}
    exec(  # ruff: ignore[exec] -- execute fixed native match fixtures to prove that arbitrary strings are accepted.
        compile(  # sarj-noqa: SARJ557 -- Compile reviewed fixtures to validate compiler behavior and transformation equivalence.
            source, "open_match_fixture.py", "exec"
        ),
        namespace,
    )
    render = namespace["render"]
    assert callable(render)
    assert render("plugin") == "plugin"


def test_unrelated_literal_alias_does_not_close_an_unannotated_domain() -> None:
    source = """from typing import Literal
Other = Literal["text", "image", "video"]
def render(kind: str) -> str:
    if kind not in {"text", "image"}:
        raise ValueError(kind)
    return kind
"""
    [diagnostic] = _check(source, "app/render.py")
    assert (diagnostic.line, diagnostic.col) == (4, 8)
    assert "`kind`" in diagnostic.message


@pytest.mark.parametrize(
    "declaration",
    [
        "",
        "ALLOWED = runtime_choices\n",
        'ALLOWED = {"text", "image"}\nALLOWED = runtime_choices\n',
        'ALLOWED = {"text", "image"}\nALLOWED.add("plugin")\n',
        'ALLOWED = {"text", "image"}\nregister_choices(ALLOWED)\n',
    ],
)
def test_uppercase_runtime_collections_do_not_prove_a_closed_domain(declaration: str) -> None:
    source = (
        declaration
        + """def render(kind: str) -> str:
    if kind not in ALLOWED:
        raise ValueError(kind)
    if kind == "text":
        return "Text"
    if kind == "image":
        return "Image"
    return kind
"""
    )
    assert _check(source, "app/render.py") == []


def test_uppercase_collection_parameter_is_an_open_runtime_domain() -> None:
    source = """ALLOWED = {"text", "image"}
def render(kind: str, ALLOWED: set[str]) -> str:
    if kind not in ALLOWED:
        raise ValueError(kind)
    if kind == "text":
        return "Text"
    if kind == "image":
        return "Image"
    return kind
"""
    assert _check(source, "app/render.py") == []


@pytest.mark.parametrize("collection", ['{"text", "image"}', '("text", "image")', '["text", "image"]'])
def test_literal_module_collection_guard_reports_without_later_dispatch(collection: str) -> None:
    source = f"""ALLOWED = {collection}
def render(kind: str) -> str:
    if kind not in ALLOWED:
        raise ValueError(kind)
    return kind
"""
    [diagnostic] = _check(source, "app/render.py")
    assert (diagnostic.line, diagnostic.col) == (3, 8)


@pytest.mark.parametrize(
    "rebinding",
    [
        "status_choices = runtime_choices",
        "status_choices: object = runtime_choices",
        "status_choices += runtime_choices",
        "if configured:\n        status_choices = runtime_choices",
        "del status_choices",
        'status_choices.append("plugin")',
    ],
)
def test_rebound_class_choices_do_not_leave_stale_closed_domain_evidence(rebinding: str) -> None:
    source = f"""class Record:
    status_choices = ["text", "image"]
    {rebinding}
    status: str
"""
    assert _check(source) == []


def test_choice_field_deduplication_is_scoped_to_the_owning_class() -> None:
    source = """class Record:
    statuses = ("text", "image")
    status: str
class Other:
    status: str
    def render(self) -> str:
        if self.status not in {"text", "image"}:
            raise ValueError(self.status)
        return self.status
"""
    diagnostics = _check(source, "app/render.py")
    assert [(diagnostic.line, diagnostic.col) for diagnostic in diagnostics] == [(3, 5), (7, 12)]


@pytest.mark.parametrize("annotation", ["str", '"str"', "str | None"])
def test_service_version_default_does_not_establish_a_finite_domain(annotation: str) -> None:
    source = f"""class Settings:
    service_version: {annotation} = "dev"
def health(service_version: {annotation} = "dev") -> str:
    return service_version
"""
    assert _check(source) == []


@pytest.mark.parametrize("unrelated", ['kind == "image"', 'kind in {"image", "video"}'])
def test_unrelated_comparisons_do_not_expand_a_singleton_rejecting_guard(unrelated: str) -> None:
    source = f"""def render(kind: str) -> str:
    if {unrelated}:
        record(kind)
    if kind not in {{"text"}}:
        raise ValueError(kind)
    return kind
"""
    assert _check(source, "app/render.py") == []


def test_unrelated_free_text_comparison_does_not_hide_a_closed_domain() -> None:
    source = """def render(kind: str) -> str:
    if kind == "an unrelated human readable message":
        record(kind)
    if kind not in {"text", "image"}:
        raise ValueError(kind)
    return kind
"""
    [diagnostic] = _check(source, "app/render.py")
    assert (diagnostic.line, diagnostic.col) == (4, 8)


@pytest.mark.parametrize(
    "mutation",
    [
        'self.status_choices.append("plugin")',
        'cls.status_choices.append("plugin")',
        'Record.status_choices.append("plugin")',
        "self.status_choices += extra_choices",
        "self.status_choices = runtime_choices",
        'setattr(self, "status_choices", runtime_choices)',
        'delattr(Record, "status_choices")',
    ],
)
def test_method_mutation_invalidates_class_choice_evidence(mutation: str) -> None:
    source = f"""class Record:
    status_choices = ["text", "image"]
    status: str
    def configure(self):
        {mutation}
"""
    assert _check(source) == []


@pytest.mark.parametrize(
    "mutation",
    [
        'Record.status_choices.append("plugin")',
        "Record.status_choices = runtime_choices",
        'setattr(Record, "status_choices", runtime_choices)',
    ],
)
def test_external_class_mutation_invalidates_choice_evidence(mutation: str) -> None:
    source = f"""class Record:
    status_choices = ["text", "image"]
    status: str
{mutation}
"""
    assert _check(source) == []


def test_membership_only_class_choice_reads_preserve_the_closed_domain() -> None:
    source = """class Record:
    status_choices = ["text", "image"]
    status: str
    def valid(self):
        return self.status in self.status_choices
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "declaration",
    [
        "import builtins",
        "import builtins as native",
    ],
)
def test_qualified_builtin_str_choice_field_reports(declaration: str) -> None:
    qualifier = "native" if " as " in declaration else "builtins"
    source = f"""{declaration}
class Record:
    statuses = ("text", "image")
    status: {qualifier}.str
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize("binding", ["allowed", "Allowed", "ALLOWED"])
def test_proven_collection_closure_depends_on_values_and_bindings(binding: str) -> None:
    source = f"""{binding} = {{"text", "image"}}
def render(kind: str) -> str:
    if kind not in {binding}:
        raise ValueError(kind)
    return kind
"""
    assert len(_check(source, "app/render.py")) == 1


@pytest.mark.parametrize("member", ["str", "None"])
def test_deep_forward_string_unions_do_not_crash_the_rule(member: str) -> None:
    annotation = " | ".join(["str", *([member] * 3000)])
    source = f"""class Record:
    statuses = ("text", "image")
    status: {annotation!r}
"""
    diagnostics = _check(source)
    assert len(diagnostics) == int(member == "None")


def test_reusing_rule_instance_does_not_leak_closed_collections_between_sources() -> None:
    rule = PreferStrEnum()
    path = Path("app/render.py")
    body = """def render(kind: str) -> str:
    if kind not in ALLOWED:
        raise ValueError(kind)
    return kind
"""
    closed = 'ALLOWED = {"text", "image"}\n' + body
    assert len(rule.check(path, closed)) == 1
    assert rule.check(path, body) == []
    assert len(rule.check(path, closed)) == 1


def test_choice_field_location_uses_utf8_bytes_after_non_ascii_source() -> None:
    prefix = '    résumé = "é"; '
    source = f'class Record:\n    statuses = ("text", "image")\n{prefix}status: str\n'
    [diagnostic] = _check(source)
    assert (diagnostic.line, diagnostic.col) == (3, len(prefix.encode("utf-8")) + 1)


@pytest.mark.parametrize("suppression", ["SARJ006", "SARJ106"])
def test_closed_guard_suppression_is_local_and_exact(suppression: str) -> None:
    source = f"""def render(kind: str) -> str:
    if kind not in {{"text", "image"}}:  # sarj-noqa: {suppression}
        raise ValueError(kind)
    return kind
"""
    assert len(_check(source, "app/render.py")) == int(suppression != "SARJ006")


@pytest.mark.parametrize(
    ("subject", "values", "expected"),
    [
        ("mode", ("r", "w"), 0),
        ("char", ("a", "b"), 0),
        ("method", ("get", "post"), 0),
        ("country", ("us", "gb"), 0),
        ("protocol", ("http", "https"), 0),
        ("kind", ("TEXT", "IMAGE"), 0),
        ("kind", ("text", "image"), 1),
        ("service_version", ("dev", "prod"), 1),
    ],
)
def test_closed_dispatch_preserves_external_vocabulary_boundaries(
    subject: str, values: tuple[str, str], expected: int
) -> None:
    source = f"""def render({subject}: str) -> str:
    if {subject} not in {values!r}:
        raise ValueError({subject})
    return {subject}
"""
    assert len(_check(source, "app/render.py")) == expected


@pytest.mark.parametrize("annotation", ['L["text", "image"]', "Domain[str]"])
def test_separately_typed_generic_annotation_is_not_retreated_as_raw_string(annotation: str) -> None:
    source = f"""from typing import Literal as L
from application.types import Domain
def render(kind: {annotation}) -> str:
    if kind not in {{"text", "image"}}:
        raise ValueError(kind)
    return kind
"""
    assert _check(source, "app/render.py") == []


@pytest.mark.parametrize(
    "shadow",
    [
        "try:\n        record(kind)\n    except Exception as ALLOWED:\n        pass",
        "match payload:\n        case ALLOWED:\n            pass",
        "match payload:\n        case [*ALLOWED]:\n            pass",
        'match payload:\n        case {"values": _, **ALLOWED}:\n            pass',
    ],
)
def test_exception_and_pattern_bindings_shadow_module_collection_evidence(shadow: str) -> None:
    source = f"""ALLOWED = {{"text", "image"}}
def render(kind: str, payload: object) -> str:
    {shadow}
    if kind not in ALLOWED:
        raise ValueError(kind)
    return kind
"""
    assert _check(source, "app/render.py") == []


def test_wildcard_import_can_replace_literal_module_collection() -> None:
    source = """ALLOWED = {"text", "image"}
from application.choices import *
def render(kind: str) -> str:
    if kind not in ALLOWED:
        raise ValueError(kind)
    return kind
"""
    assert _check(source, "app/render.py") == []


@pytest.mark.parametrize(
    ("declaration", "annotation"),
    [
        ("from typing import Annotated as A", "A[str, 'meta']"),
        ("from typing import Optional as Maybe", "Maybe[str]"),
        ("from typing_extensions import Annotated as A", "A[str, 'meta']"),
        ("from typing_extensions import Optional as Maybe", "Maybe[str]"),
        ("from typing import Annotated as A, Optional as Maybe", "A[Maybe[str], 'meta']"),
        ("from typing import Union", "Union[str, None]"),
        ("from typing import Union as U", "U[str, None]"),
        ("from typing_extensions import Union as U", "U[None, str]"),
        ("import typing as t", "t.Union[str, str, None]"),
        ("from typing import Union as U\ntype Raw = str", "U[str, Raw, None]"),
        ("from typing import Annotated as A", '"A[str, Meta()]"'),
    ],
)
def test_import_proven_transparent_typing_aliases_preserve_raw_string_domains(
    declaration: str, annotation: str
) -> None:
    source = f"""{declaration}
def render(kind: {annotation}) -> str:
    if kind not in {{"text", "image"}}:
        raise ValueError(kind)
    return kind
"""
    assert len(_check(source, "app/render.py")) == 1


def test_import_proven_annotated_alias_on_owned_field_preserves_raw_domain() -> None:
    source = """from typing import Annotated as A
class Record:
    kind: A[str, "meta"]
    def render(self) -> str:
        if self.kind not in {"text", "image"}:
            raise ValueError(self.kind)
        return self.kind
"""
    assert len(_check(source, "app/render.py")) == 1


@pytest.mark.parametrize(
    "declaration",
    [
        "from application import Annotated as A",
        "from typing import Annotated as A\nA = Domain",
    ],
)
def test_unproven_typing_aliases_remain_opaque(declaration: str) -> None:
    source = f"""{declaration}
def render(kind: A[str, 'meta']) -> str:
    if kind not in {{"text", "image"}}:
        raise ValueError(kind)
    return kind
"""
    assert _check(source, "app/render.py") == []


@pytest.mark.parametrize(
    ("declaration", "annotation"),
    [
        ("from typing import Union as U", "U[str, int]"),
        ("from typing import Union as U", "U[None, None]"),
        ("from application import Union as U", "U[str, None]"),
        ("from typing import Union as U\nU = Domain", "U[str, None]"),
        ("from typing import Union as U, Literal", "U[str, Literal['text', 'image']]"),
    ],
)
def test_nullable_union_proof_keeps_unknown_and_non_string_domains_opaque(declaration: str, annotation: str) -> None:
    source = f"""{declaration}
def render(kind: {annotation}) -> str:
    if kind not in {{'text', 'image'}}:
        raise ValueError(kind)
    return kind
"""
    assert _check(source, "app/render.py") == []


@pytest.mark.parametrize("declaration", ["status_choices = alias", "alias = status_choices"])
def test_chained_class_choice_binding_does_not_hide_mutation_through_an_alias(declaration: str) -> None:
    source = f"""runtime_choices = get_runtime_choices()
class Record:
    {declaration} = ["text", "image"]
    alias.extend(runtime_choices)
    status: str
"""
    assert _check(source) == []


def test_single_class_choice_binding_without_alias_retains_closed_evidence() -> None:
    source = """class Record:
    status_choices = ["text", "image"]
    status: str
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "alias_chain",
    [
        "Alias = Record",
        "First = Record\nAlias = First",
        "Alias: type[Record] = Record",
        "First: type[Record] = Record\nAlias = First",
        "First = Record\nAlias: type[Record] = First",
    ],
)
def test_class_choice_mutation_through_explicit_class_alias_is_open(alias_chain: str) -> None:
    source = f"""class Record:
    status_choices = ['text', 'image']
    status: str
{alias_chain}
Alias.status_choices.extend(get_runtime_choices())
"""
    assert _check(source) == []


@pytest.mark.parametrize("alias", ["Alias = Record", "Alias: type[Record] = Record"])
def test_class_alias_without_collection_mutation_preserves_choice_finding(alias: str) -> None:
    source = f"""class Record:
    status_choices = ['text', 'image']
    status: str
{alias}
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize("alias", ["Alias = Other", "Alias: type[Other] = Other"])
def test_unrelated_class_alias_mutation_does_not_hide_choice_finding(alias: str) -> None:
    source = f"""class Record:
    status_choices = ['text', 'image']
    status: str
class Other:
    status_choices = []
{alias}
Alias.status_choices.extend(get_runtime_choices())
"""
    assert len(_check(source)) == 1


@pytest.mark.parametrize(
    "mutation",
    [
        "typing.assert_never = replacement",
        "del typing.assert_never",
        "setattr(typing, 'assert_never', replacement)",
        "vars(typing)['assert_never'] = replacement",
        "namespace = typing\nnamespace.assert_never = replacement",
        "namespace: object = typing\nsetattr(namespace, 'assert_never', replacement)",
        "check = typing.assert_never\ncheck.__code__ = replacement.__code__",
        "typing.__dict__['assert_never'] = replacement",
        "namespace = typing.__dict__\nnamespace['assert_never'] = replacement",
        "typing.__dict__.update(assert_never=replacement)",
        "typing.__getattribute__('__dict__')['assert_never'] = replacement",
        "lookup = typing.__getattribute__\nlookup('__dict__')['assert_never'] = replacement",
        "typing.__setattr__('assert_never', replacement)",
        "typing.__delattr__('assert_never')",
        "from typing import __dict__ as namespace\nnamespace['assert_never'] = replacement",
        "from typing import __getattribute__ as lookup\nlookup('__dict__')['assert_never'] = replacement",
        "from typing import __setattr__ as setter\nsetter('assert_never', replacement)",
        "def change():\n    from typing import __dict__ as namespace\n    namespace['assert_never'] = replacement\nchange()",
        "def change():\n    import typing as namespace\n    namespace.assert_never = replacement\nchange()",
    ],
)
@pytest.mark.parametrize("dispatch", ["if", "match"])
def test_mutated_assert_never_cannot_close_a_string_domain(mutation: str, dispatch: str) -> None:
    branches = (
        "    if kind == 'text':\n        return 'Text'\n"
        "    elif kind == 'image':\n        return 'Image'\n    else:\n        typing.assert_never(kind)\n"
        if dispatch == "if"
        else "    match kind:\n        case 'text':\n            return 'Text'\n"
        "        case 'image':\n            return 'Image'\n        case _:\n            typing.assert_never(kind)\n"
    )
    source = (
        "import typing\ndef replacement(value):\n    return value\n"
        f"{mutation}\ndef render(kind: str) -> str:\n{branches}    return kind\n"
    )
    ast.parse(source)
    assert _check(source, "app/render.py") == []


@pytest.mark.parametrize(
    "mutation",
    [
        "application.assert_never = replacement",
        "application.__dict__['assert_never'] = replacement",
        "application.__getattribute__('__dict__')['assert_never'] = replacement",
        "from application import __dict__ as namespace\nnamespace['assert_never'] = replacement",
    ],
)
def test_unrelated_namespace_mutation_does_not_hide_assert_never_rejection(mutation: str) -> None:
    source = (
        f"import typing\nimport application\n{mutation}\ndef render(kind: str) -> str:\n"
        "    if kind == 'text':\n        return 'Text'\n"
        "    elif kind == 'image':\n        return 'Image'\n    else:\n        typing.assert_never(kind)\n"
    )
    assert len(_check(source, "app/render.py")) == 1


def test_readonly_typing_member_does_not_hide_assert_never_rejection() -> None:
    source = (
        "import typing\nmodule_name = typing.__name__\n"
        "def render(kind: str) -> str:\n"
        "    if kind == 'text':\n        return 'Text'\n"
        "    elif kind == 'image':\n        return 'Image'\n    else:\n        typing.assert_never(kind)\n"
    )
    assert len(_check(source, "app/render.py")) == 1


def test_mutated_typing_namespace_does_not_hide_literal_raise_evidence() -> None:
    source = (
        "import typing\ntyping.assert_never = replacement\n"
        "def render(kind: str) -> str:\n"
        "    if kind not in {'text', 'image'}:\n        raise ValueError(kind)\n    return kind\n"
    )
    assert len(_check(source, "app/render.py")) == 1


@pytest.mark.parametrize("receiver", ["self", "cls"])
def test_nested_fresh_receiver_has_its_own_closed_domain(receiver: str) -> None:
    source = f"""class Record:
    status_choices = ['text', 'image']
    status: str
    def outer(self):
        def inner({receiver}):
            if {receiver}.status not in {{'ready', 'done'}}:
                raise ValueError({receiver}.status)
            return {receiver}.status
        return inner
"""
    assert [finding.line for finding in _check(source, "app/render.py")] == [3, 6]


def test_nested_captured_receiver_keeps_the_class_field_diagnostic() -> None:
    source = """class Record:
    status_choices = ['text', 'image']
    status: str
    def outer(self):
        def inner():
            if self.status not in {'text', 'image'}:
                raise ValueError(self.status)
            return self.status
        return inner
"""
    assert [finding.line for finding in _check(source, "app/render.py")] == [3]


def test_nested_rebound_receiver_has_its_own_closed_domain() -> None:
    source = """class Record:
    status_choices = ['text', 'image']
    status: str
    def outer(self):
        def inner(value):
            self = value
            if self.status not in {'ready', 'done'}:
                raise ValueError(self.status)
            return self.status
        return inner
"""
    assert [finding.line for finding in _check(source, "app/render.py")] == [3, 7]


@pytest.mark.parametrize(
    "source",
    [
        "class Order[str]:\n    statuses = ('pending', 'shipped')\n    status: str\n",
        "class Order[*str]:\n    statuses = ('pending', 'shipped')\n    status: str\n",
        "class Order[**str]:\n    statuses = ('pending', 'shipped')\n    status: str\n",
        "def build[str]():\n    class Order:\n        statuses = ('pending', 'shipped')\n        status: str\n",
        "from typing import Optional\nclass Order[Optional]:\n    statuses = ('pending', 'shipped')\n    status: Optional[str]\n",
        "Raw = str\nclass Order[Raw]:\n    statuses = ('pending', 'shipped')\n    status: Raw\n",
    ],
)
def test_generic_annotation_bindings_do_not_borrow_outer_string_identity(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        "class Order[T]:\n    statuses = ('pending', 'shipped')\n    status: str\n",
        "import builtins\nclass Order[str]:\n    statuses = ('pending', 'shipped')\n    status: builtins.str\n",
        "class Generic[str]: pass\nclass Order:\n    statuses = ('pending', 'shipped')\n    status: str\n",
    ],
)
def test_generic_scope_does_not_hide_proven_builtin_string_fields(source: str) -> None:
    [finding] = _check(source)
    assert finding.code == "SARJ006"
    assert finding.severity is Severity.ERROR


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("def render[str](kind: str):\n    if kind not in {'text', 'image'}:\n        raise ValueError(kind)\n", 0),
        ("def render[T](kind: T):\n    if kind not in {'text', 'image'}:\n        raise ValueError(kind)\n", 0),
        ("def render[T](kind: str):\n    if kind not in {'text', 'image'}:\n        raise ValueError(kind)\n", 1),
        (
            "import builtins\ndef render[str](kind: builtins.str):\n    if kind not in {'text', 'image'}:\n        raise ValueError(kind)\n",
            1,
        ),
        (
            "def outer[str]():\n    def render(kind: str):\n        if kind not in {'text', 'image'}:\n            raise ValueError(kind)\n",
            0,
        ),
        (
            "class Renderer[str]:\n    def render(self, kind: str):\n        if kind not in {'text', 'image'}:\n            raise ValueError(kind)\n",
            0,
        ),
        (
            "from typing import Annotated\ndef render[Annotated](kind: Annotated[str, 'metadata']):\n    if kind not in {'text', 'image'}:\n        raise ValueError(kind)\n",
            0,
        ),
        (
            "Raw = str\ndef render[Raw](kind: Raw):\n    if kind not in {'text', 'image'}:\n        raise ValueError(kind)\n",
            0,
        ),
        (
            "def outer[T]():\n    def render(kind: str):\n        if kind not in {'text', 'image'}:\n            raise ValueError(kind)\n",
            1,
        ),
        (
            "from typing import Annotated\ndef render[T](kind: Annotated[str, T]):\n    if kind not in {'text', 'image'}: raise ValueError(kind)\n",
            1,
        ),
        ("def render[T](kind: str | T):\n    if kind not in {'text', 'image'}: raise ValueError(kind)\n", 0),
    ],
)
def test_native_generic_annotation_scope_preserves_provider_identity(source: str, expected: int) -> None:
    assert len(_check(source)) == expected


@pytest.mark.parametrize(
    ("field", "first", "second", "annotation", "expected"),
    [
        ("state", "queued", "done", "str | None", 1),
        ("interpolation", "hold", "cubic", "str", 1),
        ("output_format", "json", "sarif", "str", 1),
        ("scheme", "http", "https", "str", 0),
        ("encoding", "utf-8", "utf-8-sig", "str", 0),
        ("mode", "rb", "wb", "str", 0),
        ("name", "invoice", "receipt", "str", 0),
        ("state", "queued", "queued", "str", 0),
        ("state", "queued", "done", "Literal['queued', 'done']", 0),
    ],
)
def test_field_comparisons_form_one_module_domain(
    field: str, first: str, second: str, annotation: str, expected: int
) -> None:
    source = f"""from typing import Literal

class Record:
    {field}: {annotation}

def first(record: Record) -> bool:
    return {first!r} == record.{field}

def second(record: Record) -> bool:
    return record.{field} != {second!r}
"""
    diagnostics = _check(source, "app/records.py")
    assert len(diagnostics) == expected
    if expected:
        assert [(item.line, item.col, item.severity) for item in diagnostics] == [(4, 5, Severity.WARNING)]


@pytest.mark.parametrize(
    ("declaration", "tests_path", "expected"),
    [
        ("    state: str", "app/records.py", 1),
        ("    state: str  # sarj-noqa: SARJ006", "app/records.py", 0),
        ("    state: str", "tests/test_records.py", 0),
        ("    state: str", "generated/records.py", 0),
    ],
)
def test_declared_field_membership_respects_suppressions_and_path(
    declaration: str, tests_path: str, expected: int
) -> None:
    source = f"""class Record:
{declaration}

def ready(record: Record) -> bool:
    return record.state in {{'queued', 'done'}}
"""
    assert len(_check(source, tests_path)) == expected


def test_compared_field_defers_to_existing_rejecting_dispatch() -> None:
    source = """class Record:
    state: str

    def validate(self) -> None:
        if self.state not in {'queued', 'done'}:
            raise ValueError(self.state)
"""
    [diagnostic] = _check(source, "app/records.py")
    assert (diagnostic.line, diagnostic.severity) == (5, Severity.ERROR)


@pytest.mark.parametrize("other_distribution", [False, True])
def test_compared_field_abstains_on_conflicting_distribution_annotation(
    tmp_path: Path, *, other_distribution: bool
) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'records'\n", encoding="utf-8")
    declarations = tmp_path / "other"
    declarations.mkdir()
    if other_distribution:
        (declarations / "pyproject.toml").write_text("[project]\nname = 'other'\n", encoding="utf-8")
    (declarations / "record.py").write_text(
        "from typing import Literal\nclass Other:\n    state: Literal['open', 'closed']\n", encoding="utf-8"
    )
    source = tmp_path / "record.py"
    source.write_text(
        "class Record:\n    state: str\ndef ready(record: Record) -> bool:\n    return record.state in ('queued', 'done')\n",
        encoding="utf-8",
    )
    diagnostics = analyze(["prefer-str-enum"], [source])
    assert len(diagnostics) == int(other_distribution)


def test_field_comparison_does_not_join_two_local_owners_with_different_types() -> None:
    source = """from typing import Literal

class Record:
    state: str

class Other:
    state: Literal['open', 'closed']

def ready(record: Record) -> bool:
    return record.state in {'queued', 'done'}
"""
    assert _check(source, "app/records.py") == []


def test_compared_field_does_not_borrow_literals_from_foreign_typed_receiver() -> None:
    source = """from another_module import Other

class Record:
    state: str

def ready(record: Record) -> bool:
    return record.state == 'queued'

def complete(other: Other) -> bool:
    return other.state == 'done'
"""
    assert _check(source, "app/records.py") == []


@pytest.mark.parametrize(("suppression", "expected_code"), [("", "SARJ006"), ("  # sarj-noqa: SARJ006", "SARJ530")])
def test_specific_closed_field_advice_takes_precedence(tmp_path: Path, suppression: str, expected_code: str) -> None:
    source = tmp_path / "records.py"
    source.write_text(
        f"""from dataclasses import dataclass

@dataclass
class Record:
    state: str = 'queued'{suppression}

def ready(record: Record) -> bool:
    return record.state in ('queued', 'done')
""",
        encoding="utf-8",
    )
    diagnostics = analyze(["prefer-str-enum", "prefer-typed-settings-field"], [source])
    assert [(item.code, item.line, item.severity) for item in diagnostics] == [(expected_code, 5, Severity.WARNING)]


@pytest.mark.parametrize(
    ("returns", "expected"),
    [(("first", "2-3", "4+"), 1), (("1", "2"), 0), (("[EMAIL]", "[CARD]"), 0), (("slow lane", "fast lane"), 0)],
    ids=["digit-led-buckets", "digits-only", "placeholders", "prose"],
)
def test_literal_returns_accept_short_digit_led_tokens(returns: tuple[str, ...], expected: int) -> None:
    branches = "".join(
        f"    if turn == {index}:\n        return {value!r}\n" for index, value in enumerate(returns[:-1])
    )
    source = f"def turn_bucket(turn: int) -> str:\n{branches}    return {returns[-1]!r}\n"
    assert [item.severity for item in _check(source)] == [Severity.ERROR] * expected
