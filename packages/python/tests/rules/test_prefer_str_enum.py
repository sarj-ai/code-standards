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


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _base_model(body: str, *, name: str = "Rec", imports: str = "") -> str:
    indented = "\n".join(f"    {line}" for line in body.splitlines())
    return f"\nfrom pydantic import BaseModel\n{imports}\nclass {name}(BaseModel):\n{indented}\n"


def _record(body: str, *, prefix: str = "", suffix: str = "") -> str:
    indented = "\n".join(f"    {line}" for line in body.splitlines())
    return f"{prefix}class Record:\n{indented}\n{suffix}"


def _eq_pair(
    subject: str,
    values: tuple[str, str],
    *,
    sig: str = "status: str",
    prefix: str = "",
    local: str = "",
) -> str:
    setup = f"    {local}\n" if local else ""
    return (
        f"{prefix}def handle({sig}) -> int:\n{setup}"
        f"    if {subject} == {values[0]}:\n        return 1\n"
        f"    elif {subject} == {values[1]}:\n        return 2\n"
        "    else:\n        raise ValueError\n"
    )


def _render_not_in(
    *,
    prefix: str = "",
    sig: str = "kind: str",
    collection: str = '{"text", "image"}',
    body_prefix: str = "",
    comment: str = "",
) -> str:
    before = "".join(f"    {line}\n" for line in body_prefix.splitlines()) if body_prefix else ""
    return (
        f"{prefix}def render({sig}) -> str:\n{before}"
        f"    if kind not in {collection}:{comment}\n"
        "        raise ValueError(kind)\n"
        "    return kind\n"
    )


def _render_if_chain(else_body: str, *, prefix: str = "", body_prefix: str = "") -> str:
    before = "".join(f"    {line}\n" for line in body_prefix.splitlines()) if body_prefix else ""
    tail = "".join(f"        {line}\n" for line in else_body.splitlines())
    return (
        f"{prefix}def render(kind: str) -> str:\n{before}"
        '    if kind == "text":\n        return "Text"\n'
        '    elif kind == "image":\n        return "Image"\n'
        f"    else:\n{tail}"
    )


def _render_match(wildcard_body: str, *, prefix: str = "", body_prefix: str = "") -> str:
    before = "".join(f"    {line}\n" for line in body_prefix.splitlines()) if body_prefix else ""
    tail = "".join(f"            {line}\n" for line in wildcard_body.splitlines())
    return (
        f"{prefix}def render(kind: str) -> str:\n{before}"
        "    match kind:\n"
        '        case "text":\n            return "Text"\n'
        '        case "image":\n            return "Image"\n'
        f"        case _:\n{tail}"
    )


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


_LANE = 'return "freight" if parcel.heavy else "standard"\n'


@pytest.mark.parametrize(
    "source",
    [
        f"from psycopg2.sql import Identifier\ndef _lane(parcel) -> str:\n    {_LANE}order = Identifier(_lane(parcel))\n",
        f"import sqlalchemy as sa\ndef _lane(parcel) -> str:\n    {_LANE}order = sa.literal_column(_lane(parcel))\n",
        f"class Relay:\n    def __str__(self, parcel) -> str:\n        {_LANE}",
        f"import functools\n@functools.singledispatch\ndef lane(parcel) -> str:\n    {_LANE}",
        (
            "from functools import singledispatchmethod\nclass Courier:\n    @singledispatchmethod\n"
            f"    def lane(self, parcel) -> str:\n        {_LANE}"
        ),
        f"@lane.register\ndef _box(parcel: Box) -> str:\n    {_LANE}",
        f"@lane.register(Box)\ndef _box(parcel) -> str:\n    {_LANE}",
        f"def _lane(parcel) -> str:\n    {_LANE}order = t'ORDER BY {{_lane(parcel):i}}'\n",
        f"from sqlalchemy import column\ndef _lane(parcel) -> str:\n    {_LANE}order = column(_lane(parcel), String)\n",
        (
            "from psycopg import sql\nclass Store:\n"
            f"    def _lane(self, parcel) -> str:\n        {_LANE}"
            "    def read(self, parcel):\n        return sql.Identifier(self._lane(parcel))\n"
        ),
        (
            f"class Courier:\n    def lane(self, parcel) -> str:\n        {_LANE}"
            "class Regional(Courier):\n    def lane(self, parcel) -> str:\n        return self.region\n"
        ),
        (
            f"class Courier:\n    async def lane(self, parcel) -> str:\n        {_LANE}"
            "class Regional(Courier[Box]):\n    pass\n"
            "class Local(Regional):\n    async def lane(self, parcel) -> str:\n        return self.region\n"
        ),
    ],
    ids=[
        "psycopg2",
        "sqlalchemy-literal",
        "dunder",
        "dispatch",
        "dispatch-method",
        "registered",
        "registered-type",
        "template",
        "sqlalchemy",
        "psycopg-method",
        "overridden",
        "overridden-by-grandchild",
    ],
)
def test_literal_returns_leave_open_contracts_alone(source: str) -> None:
    assert _check(source) == []


@pytest.mark.parametrize(
    "source",
    [
        f"class Relay:\n    def __lane(self, parcel) -> str:\n        {_LANE}",
        f"class Relay:\n    def lane__(self, parcel) -> str:\n        {_LANE}",
        f"@router.get('/lane')\ndef lane(parcel) -> str:\n    {_LANE}",
        f"class Relay:\n    @staticmethod\n    def lane(parcel) -> str:\n        {_LANE}",
        f"@cached(ttl=5)\ndef lane(parcel) -> str:\n    {_LANE}",
        f"def _lane(parcel) -> str:\n    {_LANE}query = t'WHERE lane = {{_lane(parcel)}}'\n",
        f"from tables import column\ndef _lane(parcel) -> str:\n    {_LANE}order = column(_lane(parcel))\n",
        (
            "from sqlalchemy import column\n"
            f"def _lane(parcel) -> str:\n    {_LANE}order = column(_order(parcel), String)\n"
        ),
        (
            f"class Courier:\n    def lane(self, parcel) -> str:\n        {_LANE}"
            "class Regional(Courier):\n    def region(self) -> str:\n        return self.name\n"
            "class Other(Van):\n    def lane(self, parcel) -> str:\n        return self.name\n"
        ),
        f"import base\nclass Courier(base.Courier):\n    def lane(self, parcel) -> str:\n        {_LANE}",
        (
            f"import base\nclass Courier:\n    def lane(self, parcel) -> str:\n        {_LANE}"
            "class Regional(base.Courier):\n    def lane(self, parcel) -> str:\n        return self.region\n"
        ),
        f"class Courier(Courier):\n    def lane(self, parcel) -> str:\n        {_LANE}",
    ],
    ids=[
        "private",
        "trailing",
        "route",
        "static",
        "decorated",
        "bound-value",
        "other-column",
        "other-call",
        "extended-only",
        "same-name-base",
        "foreign-base",
        "rebuilt-base",
    ],
)
def test_literal_returns_report_closed_contracts(source: str) -> None:
    [diagnostic] = _check(source)
    assert "Returns only 2 fixed tokens" in diagnostic.message


def test_literal_returns_follow_an_override_in_another_module(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    _write(tmp_path / "pyproject.toml", "[project]\nname = 'parcels'\n")
    _write(tmp_path / "parcels/__init__.py", "")
    base = _write(
        tmp_path / "parcels/courier.py", f"class Courier:\n    def lane(self, parcel) -> str:\n        {_LANE}"
    )
    child = _write(
        tmp_path / "parcels/regional.py",
        "from parcels.courier import Courier\nclass Regional(Courier):\n    pass\nclass Other:\n    def lane(self, parcel) -> str:\n        return self.region\n",
    )
    assert len(analyze(["prefer-str-enum"], [base, child])) == 1
    _write(child, child.read_text().replace("pass", "def lane(self, parcel) -> str:\n        return self.region"))
    assert analyze(["prefer-str-enum"], [base, child]) == []
    double = _write(tmp_path / "tests/test_courier.py", child.read_text())
    child.unlink()
    assert len(analyze(["prefer-str-enum"], [base, double])) == 1


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        ("    @property\n    def text(self) -> str:\n        return self.raw\n", 0),
        ("    @cached_property\n    def text(self) -> str:\n        return self.raw\n", 0),
        ("    def text(self) -> str:\n        return self.raw\n", 1),
        ("    @property\n    def raw(self) -> str:\n        return ''\n", 1),
    ],
    ids=["property", "cached-property", "method", "other-property"],
)
def test_compared_field_ignores_a_name_shared_with_a_property(member: str, expected: int) -> None:
    source = (
        f"class Reply:\n    text: str\n\nclass Node:\n{member}\n"
        "def waiting(reply: Reply):\n    return reply.text == 'pending'\n\n"
        "def running(reply: Reply):\n    return reply.text == 'executing'\n\n"
        "REPLIES = (Reply(text='pending'), Reply(text='executing'))\n"
    )
    assert len(_check(source)) == expected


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
    assert (
        len(
            _check(_base_model('statuses = ("pending", "shipped", "delivered")\nstatus: str = "pending"', name="Order"))
        )
        == 1
    )


@pytest.mark.parametrize("attr", ["choices", "values", "allowed"])
def test_all_choices_attr_names_corroborate_free_name(attr: str):
    assert len(_check(_base_model(f'{attr} = ("a", "b")\nlabel: str = "a"'))) == 1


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
    assert len(_check(_base_model(f'choices = {coll}\nlabel: str = "a"'))) == 1


def test_django_choice_pairs_ignore_the_none_blank_sentinel():
    assert (
        len(
            _check(
                _record('status: str\nstatus_choices = ((None, "---"), ("active", "Active"), ("disabled", "Disabled"))')
            )
        )
        == 1
    )


def test_django_choice_mapping_ignores_the_none_blank_sentinel():
    assert (
        len(_check(_record('status: str\nstatus_choices = {None: "---", "active": "Active", "disabled": "Disabled"}')))
        == 1
    )


def test_choice_field_accepts_a_local_structural_string_alias():
    assert len(_check(_record('status: Text\nstatus_choices = ("active", "disabled")', prefix="Text = str\n"))) == 1


def test_choice_field_and_comparison_cluster_report_once():
    src = _record(
        'status: str\nstatus_choices = ("active", "disabled")\ndef enabled(self) -> bool:\n    return self.status == "active" or self.status == "disabled"'
    )
    assert len(_check(src)) == 1


@pytest.mark.parametrize("annotation", ["Literal['active', 'disabled']", "object", "int"])
def test_final_class_annotation_replaces_an_earlier_string_choice(annotation: str) -> None:
    source = _record(
        f"status_choices = ['active', 'disabled']\nstatus: str\nstatus: {annotation}",
        prefix="from typing import Literal\n",
    )
    assert _check(source) == []


def test_repeated_equivalent_string_fields_have_one_stable_diagnostic() -> None:
    source = _record("status_choices = ['active', 'disabled']\nstatus: str\nstatus: str")
    [finding] = _check(source)
    assert finding.line == 3
    suppressed = source.replace("status: str\n", "status: str  # sarj-noqa: SARJ006 -- external contract\n", 1)
    assert _check(suppressed) == []


def test_final_string_field_replaces_a_previously_closed_type() -> None:
    source = _record(
        "status_choices = ['active', 'disabled']\nstatus: Literal['active', 'disabled']\nstatus: str",
        prefix="from typing import Literal\n",
    )
    [finding] = _check(source)
    assert finding.line == 5


def test_latest_default_controls_a_generic_choice_collection() -> None:
    source = _record("choices = ['active', 'disabled']\nstatus: str = 'active'\nstatus: str = 'free-form'")
    assert _check(source) == []


def test_choices_attr_name_is_case_insensitive():
    assert len(_check(_base_model('CHOICES = ["a", "b"]\nlabel: str = "a"'))) == 1


def test_choices_attr_annassign_form_corroborates():
    assert len(_check(_base_model('choices: list = ["a", "b"]\nlabel: str = "a"'))) == 1


def test_empty_choices_collection_is_not_evidence():
    assert _check(_base_model("choices = []\nlabel: str")) == []


def test_choices_does_not_fan_out_to_unrelated_fields():
    assert _check(_base_model('choices = ["a", "b"]\nlabel: str\ncaption: str')) == []


def test_non_string_collection_does_not_corroborate():
    assert _check(_base_model("choices = [1, 2, 3]\nlabel: str")) == []


def test_scalar_string_choices_does_not_corroborate():
    assert _check(_base_model('choices = "active"\nlabel: str')) == []


def test_unrecognised_collection_attr_does_not_corroborate():
    assert _check(_base_model('options = ["a", "b"]\nlabel: str')) == []


def test_choices_attr_without_str_field_is_silent():
    assert _check(_base_model('choices = ["a", "b"]\ncount: int')) == []


def test_field_col_offset_is_reported():
    [diag] = _check(_base_model('choices = ["a", "b"]\nstatus: str = "a"'))
    assert diag.line == 6
    assert diag.col == 5


@pytest.mark.parametrize("ann", ["list[str]", "dict[str, str]", "tuple[str, ...]"])
def test_non_bare_str_annotation_not_flagged(ann: str):
    assert _check(_base_model(f'choices = ["a", "b"]\nstatus: {ann}', imports="from typing import Optional\n")) == []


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
    assert len(_check(_base_model(f'choices = ["a", "b"]\nstatus: {annotation} = "a"'))) == 1


@pytest.mark.parametrize("annotation", [r'"\x73tr"', '"s" "tr"'])
def test_encoded_string_choice_findings_do_not_depend_on_hint_comments(annotation: str) -> None:
    source = _record(f'choices = ("a", "b")\nstatus: {annotation} = "a"')
    commented = source.replace("class Record:", "class Record: # str")
    assert ast.dump(ast.parse(source)) == ast.dump(ast.parse(commented))

    findings = _check(source)

    assert len(findings) == 1
    assert _check(commented) == findings


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_record(r"choices = (1, 2)" + "\n" + r'status: "\x73tr" = "a"'), id="non-string-choices"),
        pytest.param(
            _record(r'choices = ("a", "b")' + "\n" + r'status: "\x73tr" = "a"', prefix="from application import str\n"),
            id="foreign-string-provider",
        ),
        pytest.param(
            _record(r'choices = ("a", "b")' + "\n" + r'status: "\x73tr" = "a"', prefix="str = int\n"),
            id="rebound-builtin",
        ),
        pytest.param(
            _record('choices = ("a", "b")\nstatus: "Unknown" = "a"', prefix="from application import Unknown\n"),
            id="unproven-annotation",
        ),
        pytest.param(
            _record(
                r'choices = ["a", "b"]' + "\n" + r'status: "\x73tr" = "a"',
                suffix="Record.choices.extend(runtime_choices)\n",
            ),
            id="mutated-class-collection",
        ),
    ],
)
def test_encoded_choice_hint_retains_semantic_exclusions(source: str) -> None:
    assert _check(source) == []
    assert _check(source.replace("class Record:", "class Record: # str")) == []


def test_bare_assignment_without_annotation_not_flagged():
    assert _check(_base_model('choices = ["a", "b"]\nstatus = "pending"')) == []


@pytest.mark.parametrize(
    "field",
    ["status", "state", "kind", "role", "priority", "severity", "direction", "tier", "stage", "type", "mode"],
)
def test_bare_choice_like_name_alone_not_flagged(field: str):
    assert _check(_base_model(f"{field}: str", name="Config")) == []


def test_bare_status_suffix_name_not_flagged():
    assert _check(_base_model("payment_status: str\ncall_direction: str", name="Call")) == []


@pytest.mark.parametrize("field", ["name", "email", "provider_name", "description", "url"])
def test_free_text_names_not_flagged(field: str):
    assert _check(_base_model(f"{field}: str", name="User")) == []


def test_allows_literal_type():
    assert (
        _check(
            _base_model(
                'status: Literal["pending", "shipped", "delivered"]',
                name="Order",
                imports="from typing import Literal\n",
            )
        )
        == []
    )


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
    assert _check(_eq_pair("status", ('"ACTIVE"', '"INACTIVE"'))) == []


def test_allows_long_literal_cluster():
    assert (
        _check(
            _eq_pair(
                "msg",
                (
                    '"this-is-a-very-long-free-text-message-not-a-token"',
                    '"another-extremely-long-free-text-message-here-too"',
                ),
                sig="msg: str",
            )
        )
        == []
    )


def test_one_bad_literal_disqualifies_the_cluster():
    src = """
def handle(status: str) -> int:
    if status == "active":
        return 1
    elif status == "Not A Token!":
        return 2
    elif status == "inactive":
        return 3
    else:
        raise ValueError
"""
    assert _check(src) == []


def test_ignores_fstring_and_attribute_comparands():
    assert _check(_eq_pair("status", ('f"{expected}-suffix"', "Status.ACTIVE"), sig="status: str, expected: str")) == []


def test_ignores_subscripted_left_hand_side():
    assert _check(_eq_pair('payload["status"]', ('"active"', '"inactive"'), sig="payload: dict")) == []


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
    source = _eq_pair("status", ('"active"', '"inactive"'))
    assert len(_check(source, "app/handlers.py")) == 1
    assert _check(source, path=path) == []


def test_sibling_choices_still_applies_in_test_files():
    assert (
        len(_check(_base_model('choices = ["a", "b"]\npayment_status: str = "a"', name="Order"), path="test_models.py"))
        == 1
    )


def test_mid_uppercase_literal_disqualifies_cluster():
    assert _check(_eq_pair("status", ('"activeState"', '"inactive"'))) == []


def test_thirtytwo_char_token_disqualifies_cluster():
    long = "a" + "b" * 31
    assert len(long) == 32
    assert len(_check(_eq_pair("s", ('"active"', f'"{long[:-1]}"'), sig="s: str"))) == 1
    assert _check(_eq_pair("s", ('"active"', f'"{long}"'), sig="s: str")) == []


def test_external_attribute_membership_not_flagged():
    src = """
def build(url) -> None:
    if url.scheme not in ("http", "https", "socks5", "socks5h"):
        raise ValueError()
"""
    assert _check(src) == []


def test_external_attribute_equality_cluster_not_flagged():
    assert _check(_eq_pair("field.mode", ('"validation"', '"serialization"'), sig="field")) == []


def test_deep_attribute_chain_not_flagged():
    assert _check(_eq_pair("ctx.call.direction", ('"inbound"', '"outbound"'), sig="ctx")) == []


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
    source = _eq_pair(
        "status",
        ('"active"', '"inactive"'),
        sig='status: Literal["active", "inactive"]',
        prefix="from typing import Literal\n",
    )
    assert _check(source) == []


def test_typealias_statement_literal_not_flagged():
    source = _eq_pair(
        "mode",
        ('"on"', '"off"'),
        sig="mode: Mode",
        prefix='from typing import Literal\ntype Mode = Literal["on", "off"]\n',
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "name", ["language", "lang", "country", "country_code", "currency", "timezone", "tz", "locale", "region", "code"]
)
def test_open_domain_code_cluster_not_flagged(name: str):
    src = f"""
def regions({name}: str) -> int:
    if {name} == "en":
        return 1
    elif {name} == "zh":
        return 2
    elif {name} == "es":
        return 3
    else:
        raise ValueError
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
    assert _check(_eq_pair("status", ("default()", "fallback()"))) == []


def test_non_string_constant_comparand_excluded():
    assert _check(_eq_pair("code", ("1", "2"), sig="code: str")) == []


def test_chained_comparison_excluded():
    src = """
def handle(status: str) -> bool:
    return "active" == status == "inactive"
"""
    assert _check(src) == []


def test_subscript_on_right_hand_side_excluded():
    assert _check(_eq_pair("status", ('data["x"]', 'data["y"]'), sig="status: str, data: dict")) == []


def test_empty_string_literal_disqualifies_cluster():
    assert _check(_eq_pair("status", ('""', '"active"'))) == []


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
    assert len(_check(_render_match("raise ValueError(kind)"))) == 1


def test_match_with_assert_never_wildcard_remains_a_closed_domain() -> None:
    assert len(_check(_render_match("assert_never(kind)", prefix="from typing import assert_never\n"))) == 1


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
    source = _eq_pair("status", ('"active"', '"inactive"'))
    assert len(_check(source, "app/client.py")) == 1
    assert _check(source, path=path) == []


def test_generated_banner_is_exempt():
    source = _eq_pair("status", ('"active"', '"inactive"'))
    assert len(_check(source)) == 1
    assert _check("# This file is auto-generated. Do not edit.\n" + source) == []


def test_destructured_wire_values_remain_open_vocabulary():
    assert (
        _check(
            _eq_pair("kind", ('"a"', '"b"'), sig="payload: dict[str, object]", local='kind, value = payload["pair"]')
        )
        == []
    )


def test_chained_wire_assignment_remains_open_vocabulary():
    assert (
        _check(
            _eq_pair(
                "kind", ('"a"', '"b"'), sig="payload: dict[str, object]", local='kind = alias = payload.get("kind")'
            )
        )
        == []
    )


def test_transformed_wire_value_remains_open_vocabulary():
    assert (
        _check(
            _eq_pair(
                "kind",
                ('"a"', '"b"'),
                sig="payload: dict[str, object]",
                local='kind = payload.get("kind").strip().lower()',
            )
        )
        == []
    )


def test_string_coerced_wire_value_remains_open_vocabulary():
    assert (
        _check(_eq_pair("kind", ('"a"', '"b"'), sig="item: dict[str, object]", local='kind = str(item.get("kind"))'))
        == []
    )


def test_cast_wire_value_remains_open_vocabulary():
    source = _eq_pair(
        "kind",
        ('"a"', '"b"'),
        sig="item: dict[str, object]",
        prefix="from typing import cast\n",
        local='kind = cast(str, item.get("kind"))',
    )
    assert _check(source) == []


def test_transformed_foreign_call_remains_open_vocabulary():
    source = _eq_pair(
        "os_type",
        ('"windows"', '"darwin"'),
        sig="",
        prefix="import platform\n",
        local="os_type = platform.system().lower()",
    )
    assert _check(source) == []


def test_annotated_nominal_enum_parameter_is_not_retreated_as_a_string():
    source = _eq_pair(
        "status",
        ('"a"', '"b"'),
        sig="status: Annotated[Status, Meta()]",
        prefix="from typing import Annotated\n",
    )
    assert _check(source) == []


@pytest.mark.parametrize(
    "annotation",
    ["Literal['a', 'b'] | None", "Annotated[Literal['a', 'b'], Meta()]", "Union[Literal['a'], Literal['b']]"],
)
def test_wrapped_literal_annotation_is_already_closed(annotation: str):
    assert _check(_eq_pair("status", ('"a"', '"b"'), sig=f"status: {annotation}")) == []


def test_wire_provenance_survives_fallback_expression():
    assert _check(_eq_pair("kind", ('"a"', '"b"'), sig="payload", local='kind = payload.kind or "unknown"')) == []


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
    assert _check(_eq_pair("status", ('"a"', '"b"'), sig='status: Literal["a"] | Literal["b"] | None')) == []


def test_subscript_bound_variable_is_exempt():
    # Minimized from pydantic's _schema_gather.py: `schema['type']` is another
    # system's wire format — a StrEnum cannot be imposed on it.
    source = _eq_pair(
        "schema_type", ('"definition-ref"', '"definitions"'), sig="schema", local='schema_type = schema["type"]'
    )
    assert _check(source) == []


def test_get_bound_variable_is_exempt():
    # Minimized from pydantic's json_schema.py `extra_fields_behavior` read.
    source = _eq_pair(
        "extra",
        ('"forbid"', '"allow"'),
        sig="schema",
        local='extra = schema.get("config", {}).get("extra_fields_behavior")',
    )
    assert _check(source) == []


def test_wire_compatibility_helper_bound_variable_is_exempt():
    source = _eq_pair(
        "item_type",
        ('"program"', '"program_output"'),
        sig="message",
        local='item_type = get_mapping_or_attr(message, "type")',
    )
    assert _check(source) == []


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
    source = _eq_pair("justify", ('"left"', '"center"'), sig=f"text, justify: {annotation}")
    assert _check(source) == []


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
    rejecting = _eq_pair("tool_choice", ('"auto"', '"required"'), sig=f"tool_choice: {annotation}")
    assert _check(rejecting) == []


@pytest.mark.parametrize(
    "name",
    ["name", "attr", "attribute", "action_name", "event_name", "extension", "key", "tool_name", "user_input"],
)
def test_generic_open_domain_names_are_not_inferred_as_enums(name: str):
    source = _eq_pair(name, ('"source_agent"', '"target_agent"'), sig=f"{name}: str")
    assert _check(source) == []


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
    elif behavior == 'preserve_metadata':
        return 2
    else:
        raise ValueError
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
    assert _check(_eq_pair(var, ('"text"', '"hardbreak"'), sig="token, tokens, cls", local=binding)) == []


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
        "transport_protocol",
        "username",
        "account_username",
        "date_str",
        "default_search",
        "format_key",
    ],
)
def test_standard_open_vocabulary_names_are_not_inferred_as_enums(name: str):
    source = _eq_pair(name, ('"first"', '"second"'), sig=f"{name}: str")
    assert _check(source) == []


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
    [diagnostic] = _check(_render_if_chain("log_error(kind)\nraise ValueError(kind)"))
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
    assert len(_check(_render_match('logger.error("unsupported")\nraise ValueError(kind)'))) == 1


def test_shadowed_assert_never_does_not_prove_rejection() -> None:
    prefix = "def assert_never(value):\n    return value\n"
    assert _check(_render_match("assert_never(kind)", prefix=prefix)) == []


def test_rejecting_not_in_guard_reports() -> None:
    assert len(_check(_render_not_in())) == 1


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
    assert _check(_render_not_in(body_prefix="if plugin(kind):\n    return forward(kind)")) == []


def test_rejecting_if_chain_after_open_return_is_open() -> None:
    assert (
        _check(_render_if_chain("raise ValueError(kind)", body_prefix="if plugin(kind):\n    return forward(kind)"))
        == []
    )


def test_rejecting_match_after_open_return_is_open() -> None:
    assert (
        _check(_render_match("raise ValueError(kind)", body_prefix="if plugin(kind):\n    return forward(kind)")) == []
    )


def test_closed_domain_dominance_scans_a_long_prefix_linearly(monkeypatch: pytest.MonkeyPatch) -> None:
    callback_state = _CallbackState(calls=0)

    def counted_fallthrough(_statement: ast.stmt) -> bool:
        callback_state.calls += 1
        return True

    monkeypatch.setattr(  # sarj-noqa: SARJ445 -- interception measures the global control-flow helper calls.
        "sarj_python_lint.rules.prefer_str_enum._statement_always_falls_through",
        counted_fallthrough,
    )
    prefix = "\n".join(f"value_{index} = {index}" for index in range(250))
    src = _render_if_chain("raise ValueError(kind)", body_prefix=prefix)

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
    target = _write(
        tmp_path / "order.py",
        'class Order:\n    statuses = ("pending", "shipped")\n    status: str = "pending"\n',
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
    source = _render_not_in(prefix='from typing import Literal\nOther = Literal["text", "image", "video"]\n')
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
    source = _render_not_in(prefix=f"ALLOWED = {collection}\n", collection="ALLOWED")
    [diagnostic] = _check(source, "app/render.py")
    assert (diagnostic.line, diagnostic.col) == (3, 8)


@pytest.mark.parametrize(
    "rebinding",
    [
        "status_choices = runtime_choices",
        "status_choices: object = runtime_choices",
        "status_choices += runtime_choices",
        "if configured:\n    status_choices = runtime_choices",
        "del status_choices",
        'status_choices.append("plugin")',
    ],
)
def test_rebound_class_choices_do_not_leave_stale_closed_domain_evidence(rebinding: str) -> None:
    assert _check(_record(f'status_choices = ["text", "image"]\n{rebinding}\nstatus: str')) == []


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
    source = _render_not_in(collection='{"text"}', body_prefix=f"if {unrelated}:\n    record(kind)")
    assert _check(source, "app/render.py") == []


def test_unrelated_free_text_comparison_does_not_hide_a_closed_domain() -> None:
    source = _render_not_in(body_prefix='if kind == "an unrelated human readable message":\n    record(kind)')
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
    source = _record(f'status_choices = ["text", "image"]\nstatus: str\ndef configure(self):\n    {mutation}')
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
    source = _record('status_choices = ["text", "image"]\nstatus: str', suffix=f"{mutation}\n")
    assert _check(source) == []


def test_membership_only_class_choice_reads_preserve_the_closed_domain() -> None:
    source = _record(
        'status_choices = ["text", "image"]\nstatus: str\ndef valid(self):\n    return self.status in self.status_choices'
    )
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
    source = _record(f'statuses = ("text", "image")\nstatus: {qualifier}.str', prefix=f"{declaration}\n")
    assert len(_check(source)) == 1


@pytest.mark.parametrize("binding", ["allowed", "Allowed", "ALLOWED"])
def test_proven_collection_closure_depends_on_values_and_bindings(binding: str) -> None:
    source = _render_not_in(prefix=f'{binding} = {{"text", "image"}}\n', collection=binding)
    assert len(_check(source, "app/render.py")) == 1


@pytest.mark.parametrize("member", ["str", "None"])
def test_deep_forward_string_unions_do_not_crash_the_rule(member: str) -> None:
    annotation = " | ".join(["str", *([member] * 3000)])
    source = _record(f'statuses = ("text", "image")\nstatus: {annotation!r}')
    diagnostics = _check(source)
    assert len(diagnostics) == int(member == "None")


def test_reusing_rule_instance_does_not_leak_closed_collections_between_sources() -> None:
    rule = PreferStrEnum()
    path = Path("app/render.py")
    body = _render_not_in(collection="ALLOWED")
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
    source = _render_not_in(comment=f"  # sarj-noqa: {suppression}")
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
        ("protocol_state", ("first", "second"), 1),
        ("username_policy", ("first", "second"), 1),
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
    source = _render_not_in(
        prefix="from typing import Literal as L\nfrom application.types import Domain\n",
        sig=f"kind: {annotation}",
    )
    assert _check(source, "app/render.py") == []


@pytest.mark.parametrize(
    "shadow",
    [
        "try:\n    record(kind)\nexcept Exception as ALLOWED:\n    pass",
        "match payload:\n    case ALLOWED:\n        pass",
        "match payload:\n    case [*ALLOWED]:\n        pass",
        'match payload:\n    case {"values": _, **ALLOWED}:\n        pass',
    ],
)
def test_exception_and_pattern_bindings_shadow_module_collection_evidence(shadow: str) -> None:
    source = _render_not_in(
        prefix='ALLOWED = {"text", "image"}\n',
        sig="kind: str, payload: object",
        collection="ALLOWED",
        body_prefix=shadow,
    )
    assert _check(source, "app/render.py") == []


def test_wildcard_import_can_replace_literal_module_collection() -> None:
    source = _render_not_in(
        prefix='ALLOWED = {"text", "image"}\nfrom application.choices import *\n',
        collection="ALLOWED",
    )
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
    source = _render_not_in(prefix=f"{declaration}\n", sig=f"kind: {annotation}")
    assert len(_check(source, "app/render.py")) == 1


def test_import_proven_annotated_alias_on_owned_field_preserves_raw_domain() -> None:
    source = _record(
        'kind: A[str, "meta"]\ndef render(self) -> str:\n    if self.kind not in {"text", "image"}:\n        raise ValueError(self.kind)\n    return self.kind',
        prefix="from typing import Annotated as A\n",
    )
    assert len(_check(source, "app/render.py")) == 1


@pytest.mark.parametrize(
    "declaration",
    [
        "from application import Annotated as A",
        "from typing import Annotated as A\nA = Domain",
    ],
)
def test_unproven_typing_aliases_remain_opaque(declaration: str) -> None:
    source = _render_not_in(prefix=f"{declaration}\n", sig="kind: A[str, 'meta']")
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
    source = _render_not_in(prefix=f"{declaration}\n", sig=f"kind: {annotation}", collection="{'text', 'image'}")
    assert _check(source, "app/render.py") == []


@pytest.mark.parametrize("declaration", ["status_choices = alias", "alias = status_choices"])
def test_chained_class_choice_binding_does_not_hide_mutation_through_an_alias(declaration: str) -> None:
    source = _record(
        f'{declaration} = ["text", "image"]\nalias.extend(runtime_choices)\nstatus: str',
        prefix="runtime_choices = get_runtime_choices()\n",
    )
    assert _check(source) == []


def test_single_class_choice_binding_without_alias_retains_closed_evidence() -> None:
    assert len(_check(_record('status_choices = ["text", "image"]\nstatus: str'))) == 1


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
    source = _record(
        "status_choices = ['text', 'image']\nstatus: str",
        suffix=f"{alias_chain}\nAlias.status_choices.extend(get_runtime_choices())\n",
    )
    assert _check(source) == []


@pytest.mark.parametrize("alias", ["Alias = Record", "Alias: type[Record] = Record"])
def test_class_alias_without_collection_mutation_preserves_choice_finding(alias: str) -> None:
    assert len(_check(_record("status_choices = ['text', 'image']\nstatus: str", suffix=f"{alias}\n"))) == 1


@pytest.mark.parametrize("alias", ["Alias = Other", "Alias: type[Other] = Other"])
def test_unrelated_class_alias_mutation_does_not_hide_choice_finding(alias: str) -> None:
    source = _record(
        "status_choices = ['text', 'image']\nstatus: str",
        suffix=f"class Other:\n    status_choices = []\n{alias}\nAlias.status_choices.extend(get_runtime_choices())\n",
    )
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
    source = _render_if_chain("typing.assert_never(kind)", prefix=f"import typing\nimport application\n{mutation}\n")
    assert len(_check(source, "app/render.py")) == 1


def test_readonly_typing_member_does_not_hide_assert_never_rejection() -> None:
    source = _render_if_chain("typing.assert_never(kind)", prefix="import typing\nmodule_name = typing.__name__\n")
    assert len(_check(source, "app/render.py")) == 1


def test_mutated_typing_namespace_does_not_hide_literal_raise_evidence() -> None:
    source = _render_not_in(prefix="import typing\ntyping.assert_never = replacement\n", collection="{'text', 'image'}")
    assert len(_check(source, "app/render.py")) == 1


@pytest.mark.parametrize("receiver", ["self", "cls"])
def test_nested_fresh_receiver_has_its_own_closed_domain(receiver: str) -> None:
    source = _record(
        f"status_choices = ['text', 'image']\nstatus: str\ndef outer(self):\n"
        f"    def inner({receiver}):\n        if {receiver}.status not in {{'ready', 'done'}}:\n"
        f"            raise ValueError({receiver}.status)\n        return {receiver}.status\n    return inner"
    )
    assert [finding.line for finding in _check(source, "app/render.py")] == [3, 6]


def test_nested_captured_receiver_keeps_the_class_field_diagnostic() -> None:
    source = _record(
        "status_choices = ['text', 'image']\nstatus: str\ndef outer(self):\n"
        "    def inner():\n        if self.status not in {'text', 'image'}:\n"
        "            raise ValueError(self.status)\n        return self.status\n    return inner"
    )
    assert [finding.line for finding in _check(source, "app/render.py")] == [3]


def test_nested_rebound_receiver_has_its_own_closed_domain() -> None:
    source = _record(
        "status_choices = ['text', 'image']\nstatus: str\ndef outer(self):\n"
        "    def inner(value):\n        self = value\n        if self.status not in {'ready', 'done'}:\n"
        "            raise ValueError(self.status)\n        return self.status\n    return inner"
    )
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

STATES = (Record({first!r}), Record({second!r}))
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

STATES = (Record('queued'), Record('done'))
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
    _write(tmp_path / "pyproject.toml", "[project]\nname = 'records'\n")
    if other_distribution:
        _write(tmp_path / "other/pyproject.toml", "[project]\nname = 'other'\n")
    _write(
        tmp_path / "other/record.py",
        "from typing import Literal\nclass Other:\n    state: Literal['open', 'closed']\n",
    )
    source = _write(
        tmp_path / "record.py",
        "class Record:\n    state: str\ndef ready(record: Record) -> bool:\n    return record.state in ('queued', 'done')\nSTATES = (Record('queued'), Record('done'))\n",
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

STATES = (Record('queued'), Record('done'))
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

STATES = (Record('queued'), Record('done'))
"""
    assert _check(source, "app/records.py") == []


@pytest.mark.parametrize(
    ("function", "expected"),
    [
        ("def f(x: Record):\n    return {}", 1),
        ("def f(x: Record | None):\n    return {}", 1),
        ("def f(xs: list[Record]):\n    return [x for x in xs if {}]", 1),
        ("def f(xs: list[Record]):\n    for x in xs:\n        print({})", 1),
        ("def f():\n    x = Record('a')\n    return {}", 1),
        ("def f():\n    x: Record = load()\n    return {}", 1),
        ("    def f(self):\n        x = self\n        return self.kind == 'a' or self.kind == 'b'", 1),
        ("def f(x):\n    return {}", 0),
        ("def f(x: Record | Other):\n    return {}", 0),
        ("def f():\n    x = Other('a')\n    return {}", 0),
        ("def f():\n    x = load()\n    return {}", 0),
        ("def f(xs: list[Other]):\n    return [x for x in xs if {}]", 0),
        ("def f(xs):\n    return [x for x in xs if {}]", 0),
        ("def f(x: Record):\n    return x.inner.kind == 'a' or x.inner.kind == 'b'", 0),
        ("def f(n: ast.AST):\n    return isinstance(n, ast.Name) and (n.kind == 'a' or n.kind == 'b')", 0),
        ("class Other:\n    def f(self):\n        return self.kind == 'a' or self.kind == 'b'", 0),
        ("def f(x: Record, y):\n    return x.kind == 'a' or y.kind == 'b'", 0),
    ],
)
def test_compared_field_counts_only_proven_receivers(function: str, expected: int) -> None:
    body = function.replace("{}", "(x.kind == 'a' or x.kind == 'b')")
    source = f"import ast\nclass Record:\n    kind: str\n{body}\nSTATES = (Record('a'), Record('b'))\n"
    assert len(_check(source, "app/records.py")) == expected


@pytest.mark.parametrize(
    ("owner", "origin", "expected"),
    [
        ("class Record:", "Record(1, 'a'), Record(1, 'b')", 1),
        ("class Record:", "Record(1, kind='a'), Record(1, kind='b')", 1),
        ("class Record(NamedTuple):", "Record(1, 'a'), Record(1, 'b')", 1),
        ("@dataclass\nclass Record(Base):", "Record(1, 'a'), Record(1, 'b')", 1),
        ("class Record:", "Record(1, Kind.LONG)", 1),
        ("class Record:", "Record(1, Kind.LONG.value)", 1),
        ("class Record:", "load()", 0),
        ("class Record:", "Record(1)", 0),
        ("class Record:", "Record(1, 'a')", 0),
        ("class Record:", "Record(1, None)", 0),
        ("class Record:", "Record(1, kind)", 0),
        ("class Record:", "Record(1, Kind.LONG), Record(1, kind)", 0),
        ("class Record:", "Record(1, other.kind)", 0),
        ("class Record:", "Record(1, node.value)", 0),
        ("class Record:", "Record(1, node.left.value)", 0),
        ("class Record:", "Record('a', kind), Record('b', kind)", 0),
        ("class Record:", "Record(1, 'a'), Record(1, 'b'), Record(1, data.get('kind'))", 0),
        ("class Record:", "Record(1, 'a'), Record(1, 'b'), Record(**data)", 0),
        ("class Record:", "Record(1, 'a'), Record(1, 'b'), Record(*data)", 0),
        ("class Record(BaseModel):", "Record(1, 'a'), Record(1, 'b')", 0),
    ],
)
def test_compared_field_needs_only_fixed_values(owner: str, origin: str, expected: int) -> None:
    source = f"""{owner}
    size: int
    kind: str
def f(x: Record):
    return x.kind in ('a', 'b')
START = {origin}
"""
    assert len(_check(source, "app/records.py")) == expected


@pytest.mark.parametrize(
    ("parameter", "value", "expected"),
    [
        ("kind: Kind", "kind.value", 1),
        ("kind: Annotated[Kind, 'help']", "kind.value", 1),
        ("kind: Kind", "kind", 0),
        ("kind: Kind", "'a'", 0),
        ("kind: Node", "kind.value", 0),
        ("kind: Kind, node", "node.value", 0),
    ],
)
def test_compared_field_reads_enum_parameters(parameter: str, value: str, expected: int) -> None:
    source = f"""class Kind(StrEnum):
    A = 'a'
class Node(Base): ...
class Record:
    kind: str
def make({parameter}):
    return Record({value})
def f(x: Record):
    return x.kind == 'a' or x.kind == 'b'
"""
    assert len(_check(source, "app/records.py")) == expected


@pytest.mark.parametrize(
    ("other", "expected"),
    [("summary", 1), ("Terms and conditions apply.", 0)],
)
def test_text_compared_on_an_unproven_receiver_leaves_the_field_open(other: str, expected: int) -> None:
    source = f"""class Record:
    kind: str
def f(x: Record):
    return x.kind in ('a', 'b')
def g(items):
    return [item for item in items if item.kind != {other!r}]
STATES = (Record('a'), Record('b'))
"""
    assert len(_check(source, "app/records.py")) == expected


@pytest.mark.parametrize(
    ("member", "expected"),
    [
        ("def change(self): self.kind = 'b'", 1),
        ("def change(self, kind): self.kind = 'b'; self.kind = kind", 0),
        ("def change(self, size): self.size = size; self.kind = 'b'", 1),
        ("def change(self, kind): self.kind: str = kind", 0),
        ("def change(self): self.kind: str = 'b'", 1),
        ("def change(self, kind): self.kind, self.size = kind, 1", 0),
        ("@classmethod\n    def make(cls, kind): return cls(kind), cls('b')", 0),
        ("@classmethod\n    def make(cls): return cls('b')", 1),
    ],
)
def test_compared_field_reads_assignments_and_cls(member: str, expected: int) -> None:
    source = f"""class Record:
    kind: str
    {member}
def f(x: Record):
    return x.kind in ('a', 'b')
STATES = (Record('a'), Record('c'))
"""
    assert len(_check(source, "app/records.py")) == expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("if x.type not in ('a', 'b'): raise ValueError", 1),
        ("if x.type == 'a': return 1\n    if x.type != 'b' or x.late: raise ValueError", 1),
        ("if x.type == 'a': return 1\n    if x.type != 'b' and x.late: raise ValueError", 0),
        ("if x.type != 'a' and x.type != 'b': raise ValueError", 1),
        ("if x.type == 'a' or x.type == 'b' or x.late: return 1\n    raise ValueError", 0),
        ("if not (x.type == 'a' or x.type == 'b' or x.late): raise ValueError", 0),
        ("if x.type == 'a': return 1\n    if x.type == 'b': return 2\n    raise ValueError", 1),
        ("if x.type == 'a': return 1\n    elif x.type == 'b': return 2\n    raise ValueError", 1),
        ("if x.type == 'a': pass\n    elif x.type == 'b': pass\n    else: raise ValueError", 1),
        ("if not (x.type == 'a' or x.type == 'b'): raise ValueError", 1),
        ("assert x.type in ('a', 'b')", 1),
        ("return x.type in ('a', 'b')", 0),
        ("assert x.type not in ('a', 'b')", 0),
        ("if x.type in ('a', 'b'): raise ValueError", 0),
        ("if x.type == 'a': return 1\n    return 2 if x.type == 'b' else 3", 0),
        ("if x.type != 'a': raise ValueError\ndef g(x: Frame):\n    return x.type == 'b'", 0),
    ],
)
def test_outside_field_needs_a_rejection(body: str, expected: int) -> None:
    source = f"""from pydantic import BaseModel
class Frame(BaseModel):
    type: str
def parse(raw):
    return Frame.model_validate_json(raw)
def f(x: Frame):
    {body}
"""
    assert len(_check(source, "app/records.py")) == expected


@pytest.mark.parametrize(("suppression", "expected_code"), [("", "SARJ006"), ("  # sarj-noqa: SARJ006", "SARJ530")])
def test_specific_closed_field_advice_takes_precedence(tmp_path: Path, suppression: str, expected_code: str) -> None:
    source = _write(
        tmp_path / "records.py",
        f"""from dataclasses import dataclass

@dataclass
class Record:
    state: str = 'queued'{suppression}

def ready(record: Record) -> bool:
    return record.state in ('queued', 'done')

STATES = (Record('queued'), Record('done'))
""",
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
