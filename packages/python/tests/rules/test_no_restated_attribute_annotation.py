import ast
from typing import TYPE_CHECKING, Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_restated_attribute_annotation import NoRestatedAttributeAnnotation


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_TYPES: Final = """\
from typing import Literal, NewType, TypeAlias

import psycopg


class Store:
    pass


class Channel:
    def __init__(self) -> None:
        self.channel = None


class Louder(Channel):
    pass


class Declared:
    channel: str | None


class Remote(psycopg.Connection):
    pass


OrgId = NewType("OrgId", str)
type Lookup = dict[OrgId, Store]
type Kind = Literal["sms", "email"]
Mode: TypeAlias = Literal["fast", "slow"]
Tone = Literal["loud", "quiet"]


def make_store() -> Store:
    return Store()
"""
_HEADER: Final = """\
import abc
import asyncio
import typing
from abc import ABC
from collections.abc import Callable, Mapping
from typing import Any, ClassVar, Final, Generic, Literal, Protocol, TypeVar

import psycopg

from app.reexport import OrgId as OrganizationId
from app.types import Channel, Declared, Kind, Lookup, Louder, Mode, OrgId, Remote, Store, Tone, make_store

T = TypeVar("T")


class Local:
    pass


"""


def _source(annotation: str, bases: str = "", *, parameter: str | None = None, before: str = "") -> str:
    return (
        f"class Mailer{bases}:\n"
        f"    def __init__(self, sender: str, channel: {parameter or annotation}) -> None:\n"
        f"{before}"
        f"        self.channel: {annotation} = channel\n"
    )


_PLAIN: Final = _source("str")


def _analyze(root: Path, source: str, header: str = _HEADER) -> list[Diagnostic]:
    package = root / "app"
    package.mkdir(exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "types.py").write_text(_TYPES, encoding="utf-8")
    (package / "reexport.py").write_text("from app.types import OrgId\n", encoding="utf-8")
    target = package / "mailer.py"
    target.write_text(header + source, encoding="utf-8", newline="")
    ast.parse(header + source)
    findings = analyze([NoRestatedAttributeAnnotation.id], sorted(package.glob("*.py")))
    assert {finding.path for finding in findings} <= {target}
    return findings


def test_documented_examples() -> None:
    assert verify_native_rule(NoRestatedAttributeAnnotation, analyze) == 2


@pytest.mark.parametrize(
    "annotation",
    [
        "str",
        "bool | None",
        "list[dict[str, int]]",
        "Any",
        "Callable[[str, int], None]",
        "Mapping[str, Store]",
        "typing.Any",
        "asyncio.Event",
        "Store",
        "Local",
        "OrgId",
        "OrganizationId",
        "Lookup | None",
    ],
)
def test_deletes_an_annotation_the_parameter_already_has(tmp_path: Path, annotation: str) -> None:
    [finding] = _analyze(tmp_path, _source(annotation))
    assert (finding.code, finding.severity) == ("SARJ815", Severity.WARNING)
    assert (finding.line, finding.col) == (_HEADER.count("\n") + 3, 9)
    fixed = apply_fixes(_HEADER + _source(annotation), finding.fixes)
    assert fixed == _HEADER + _source(annotation).replace(f"self.channel: {annotation} =", "self.channel =")
    assert _analyze(tmp_path, fixed, header="") == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_source("str", "(ABC)"), id="abstract-class"),
        pytest.param(_source("str", "(abc.ABC, object)"), id="dotted-abstract-class-and-object"),
        pytest.param(_source("str", "(Protocol)"), id="protocol"),
        pytest.param(_source("str", "(ValueError)"), id="builtin-exception"),
        pytest.param(_source("str", "(Generic[T])"), id="generic"),
        pytest.param(_source("str", "(Store, Local)"), id="project-bases"),
        pytest.param(_source("V", "[V]"), id="type-parameter"),
        pytest.param(_PLAIN.replace("channel: str)", "channel: str, /)"), id="positional-only"),
        pytest.param(_PLAIN.replace("sender: str,", "sender: str, *,"), id="keyword-only"),
        pytest.param(_PLAIN.replace("channel: str)", 'channel: str = "sms")'), id="default"),
        pytest.param(_PLAIN.replace("= channel", "= channel  # نعم"), id="comment-after-the-value"),
        pytest.param(_PLAIN.replace("\n", "\r\n"), id="crlf"),
        pytest.param(_source("str", before="        if sender:\n            print(sender)\n"), id="unrelated-branch"),
        pytest.param(_PLAIN + "\n    def read(self) -> str:\n        return self.channel\n", id="read-elsewhere"),
    ],
)
def test_fix_removes_only_the_annotation(tmp_path: Path, source: str) -> None:
    annotation = "V" if "[V]" in source else "str"
    [finding] = _analyze(
        tmp_path, source, header=(header := _HEADER.replace("\n", "\r\n") if "\r" in source else _HEADER)
    )
    expected = source.replace(f"self.channel: {annotation} =", "self.channel =")
    assert apply_fixes(header + source, finding.fixes) == header + expected


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_PLAIN.replace("self.channel: str", "self.channel: (str)"), id="parenthesized-annotation"),
        pytest.param(_PLAIN.replace("= channel", "= (channel)"), id="parenthesized-value"),
        pytest.param(_PLAIN.replace("= channel", "= \\\n            channel"), id="continued-line"),
    ],
)
def test_reports_without_a_fix(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_source("str | None", parameter="str"), id="wider-type"),
        pytest.param(_PLAIN.replace("channel: str)", "channel)"), id="parameter-without-annotation"),
        pytest.param(_PLAIN.replace("= channel", "= sender.strip()"), id="other-value"),
        pytest.param(_PLAIN.replace("sender: str, channel: str", "sender: str, *channel: str"), id="star-parameter"),
        pytest.param(_PLAIN.replace("self.channel:", "sender.channel:"), id="attribute-of-another-object"),
        pytest.param(_PLAIN.replace("__init__", "connect"), id="other-method"),
        pytest.param(_PLAIN + "\n    def mute(self) -> None:\n        self.channel = ''\n", id="assigned-again"),
        pytest.param(_PLAIN + "\n    def mute(self) -> None:\n        del self.channel\n", id="deleted-later"),
        pytest.param(_PLAIN.replace(":\n", ":\n    channel: str\n", 1), id="declared-in-the-class-body"),
        pytest.param(_source("str", before="        channel = channel or sender\n"), id="parameter-assigned-again"),
        pytest.param(
            _source("str | None", before="        if channel is None:\n            raise ValueError\n"),
            id="narrowed-by-if",
        ),
        pytest.param(_source("str | None", before="        assert channel\n"), id="narrowed-by-assert"),
        pytest.param(_source('"str"'), id="quoted-annotation"),
        pytest.param(_source('Literal["sms"]'), id="literal"),
        pytest.param(_source("typing.LiteralString"), id="literal-string"),
        pytest.param(_source("Kind"), id="alias-of-literal"),
        pytest.param(_source("Mode"), id="old-alias-of-literal"),
        pytest.param(_source("Tone"), id="plain-alias-of-literal"),
        pytest.param(_source("list[Kind]"), id="nested-alias-of-literal"),
        pytest.param(_source("make_store"), id="name-of-a-function"),
        pytest.param(_source("psycopg.Connection"), id="third-party-type"),
        pytest.param(_source("Unknown"), id="undefined-name"),
        pytest.param(_source("str", "(Channel)"), id="base-assigns-the-attribute"),
        pytest.param(_source("str", "(Louder)"), id="grandparent-assigns-the-attribute"),
        pytest.param(_source("str", "(Declared)"), id="base-declares-the-attribute"),
        pytest.param(_source("str", "(psycopg.Connection)"), id="third-party-base"),
        pytest.param(_source("str", "(Remote)"), id="third-party-grandparent"),
        pytest.param(_source("str", "(make_store())"), id="computed-base"),
        pytest.param(
            _source("int").replace("self.channel:", "self.errno:").replace("Mailer:", "Mailer(OSError):"),
            id="builtin-base-has-the-attribute",
        ),
        pytest.param(
            _PLAIN.replace("= channel", "= channel  # sarj-noqa: SARJ815 -- the stub reads it"), id="suppressed"
        ),
    ],
)
def test_stays_silent(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize("annotation", ["Final", "Final[str]", "ClassVar[str]"])
def test_keeps_qualifiers(tmp_path: Path, annotation: str) -> None:
    assert _analyze(tmp_path, _source(annotation, parameter="str")) == []


def test_generated_file_is_skipped(tmp_path: Path) -> None:
    assert _analyze(tmp_path, _PLAIN, header="# @generated\n") == []


def test_name_bound_twice_is_not_trusted(tmp_path: Path) -> None:
    twice = "if T:\n    class Choice:\n        pass\nelse:\n    Choice = Literal['a']\n\n\n"
    assert _analyze(tmp_path, twice + _source("Choice")) == []
