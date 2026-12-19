from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules._project_index import ProjectIndexSet
from sarj_python_lint.rules.no_raising_protocol_method import NoRaisingProtocolMethod


_RULE_ID = "no-raising-protocol-method"
_PATH = Path("app/sink.py")


def test_documented_examples() -> None:
    verify_native_rule(NoRaisingProtocolMethod, analyze)


@pytest.mark.parametrize(
    ("source", "count"),
    [
        (
            "import typing\nclass Sink(typing.Protocol):\n    def push(self, frame):\n        '''Push a frame.'''\n        raise NotImplementedError(frame)\n",
            1,
        ),
        (
            "from typing import Protocol\nclass Sink[T](Protocol[T]):\n    def push(self, frame: T) -> None:\n        raise NotImplementedError('push')\n",
            1,
        ),
        (
            "from typing import Protocol\nclass Sink(Protocol):\n    def push(self, frame):\n        raise NotImplementedError from None\n",
            0,
        ),
        (
            "from typing import Protocol\nclass Sink(Protocol):\n    def push(self, frame):\n        if frame:\n            raise NotImplementedError\n",
            0,
        ),
        (
            (
                "from typing import \N{FULLWIDTH LATIN CAPITAL LETTER P}rotocol as Shape\n"
                "class Sink(Shape):\n    def push(self, frame):\n        raise NotImplementedError\n"
            ),
            1,
        ),
        (
            (
                "from typing import Protocol\nclass Sink(Protocol):\n"
                "    def push(self, frame):\n        raise NotImplemented\N{FULLWIDTH LATIN CAPITAL LETTER E}rror\n"
            ),
            1,
        ),
        ("class Sink:\n    def push(self, frame):\n        raise NotImplementedError\n", 0),
        (
            "from typing import Protocol\nclass NotImplementedError(Exception): ...\nclass Sink(Protocol):\n    def push(self, frame):\n        raise NotImplementedError\n",
            0,
        ),
        (
            "class Protocol: ...\nclass Sink(Protocol):\n    def push(self, frame):\n        raise NotImplementedError\n",
            0,
        ),
    ],
)
def test_raising_protocol_methods(source: str, count: int) -> None:
    findings = NoRaisingProtocolMethod().check(_PATH, source)
    assert [item.severity for item in findings] == [Severity.ERROR] * count


def test_message_recommends_abc_only_when_every_method_raises() -> None:
    source = "from typing import Protocol\nclass Sink(Protocol):\n    def push(self, frame):\n        raise NotImplementedError\n    def close(self) -> None: ...\n"
    [diagnostic] = NoRaisingProtocolMethod().check(_PATH, source)
    assert "ABC" not in diagnostic.message


@pytest.mark.parametrize("comment", ["", "  # pragma: no cover"])
def test_reports_a_raising_body_without_rewriting_inherited_behavior(comment: str) -> None:
    source = (
        "from typing import Protocol\n\n\n"
        "class Sink(Protocol):\n"
        "    async def push(self, frame):\n"
        f"        raise NotImplementedError(frame){comment}\n\n\n"
        "class LocalSink(Sink):\n"
        "    pass\n"
    )
    [finding] = NoRaisingProtocolMethod().check(_PATH, source)
    assert (finding.line, finding.fixes) == (6, ())
    fixed = fix_source(_PATH, source, rule_ids=[_RULE_ID])
    assert fixed == source
    assert fix_source(_PATH, fixed, rule_ids=[_RULE_ID]) == fixed


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            (
                "from typing import Protocol\n\n\n"
                "class _Sink(Protocol):\n"
                "    async def push(self, frame: bytes) -> None:\n"
                '        """Push a frame."""\n'
                '        raise NotImplementedError("push; sync")\n'
                "    def close(self) -> None:\n"
                "        raise NotImplementedError\n\n\n"
                "async def send(sink: _Sink | None) -> _Sink | None:\n"
                "    return sink\n"
            ),
            (
                "from typing import Protocol\n\n\n"
                "class _Sink(Protocol):\n"
                "    async def push(self, frame: bytes) -> None:\n"
                '        """Push a frame."""\n'
                "        ...\n"
                "    def close(self) -> None:\n"
                "        ...\n\n\n"
                "async def send(sink: _Sink | None) -> _Sink | None:\n"
                "    return sink\n"
            ),
            id="docstring-and-multiple-methods",
        ),
        pytest.param(
            (
                "from collections.abc import Callable\n"
                "from typing import Protocol\n\n"
                '__all__ = ["run"]\n\n\n'
                "class _Pool[T](Protocol[T]):\n"
                "    @property\n"
                "    def size(self) -> int: raise NotImplementedError\n\n\n"
                "def run(factory: Callable[[_Pool[int]], None]) -> None:\n"
                "    pass\n"
            ),
            (
                "from collections.abc import Callable\n"
                "from typing import Protocol\n\n"
                '__all__ = ["run"]\n\n\n'
                "class _Pool[T](Protocol[T]):\n"
                "    @property\n"
                "    def size(self) -> int: ...\n\n\n"
                "def run(factory: Callable[[_Pool[int]], None]) -> None:\n"
                "    pass\n"
            ),
            id="generic-property-static-dunder-all-and-inline-body",
        ),
        pytest.param(
            (
                "from typing import Protocol\r\n\r\n"
                "class _Sink(Protocol):\r\n"
                "    def push(self, frame: bytes) -> None:\r\n"
                "        raise NotImplementedError(frame)\r\n\r\n"
                "def emit(sink: _Sink) -> None:\r\n"
                "    sink.push(b'')\r\n"
            ),
            (
                "from typing import Protocol\r\n\r\n"
                "class _Sink(Protocol):\r\n"
                "    def push(self, frame: bytes) -> None:\r\n"
                "        ...\r\n\r\n"
                "def emit(sink: _Sink) -> None:\r\n"
                "    sink.push(b'')\r\n"
            ),
            id="crlf-preserved",
        ),
        pytest.param(
            (
                "from typing import Protocol\n\n"
                "class _Sink(Protocol):\n"
                "    def push(self) -> None:\n"
                "        raise NotImplementedError  # keep\n"
                "    def close(self) -> None:\n"
                "        raise NotImplementedError\n"
            ),
            (
                "from typing import Protocol\n\n"
                "class _Sink(Protocol):\n"
                "    def push(self) -> None:\n"
                "        raise NotImplementedError  # keep\n"
                "    def close(self) -> None:\n"
                "        ...\n"
            ),
            id="partial-fix-skips-commented-line",
        ),
    ],
)
def test_autofixes_private_annotation_only_protocol(source: str, expected: str) -> None:
    fixed = fix_source(_PATH, source, rule_ids=[_RULE_ID])
    assert fixed == expected
    assert fix_source(_PATH, fixed, rule_ids=[_RULE_ID]) == fixed
    assert fix_source(_PATH, source, rule_ids=[]) == source


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "from typing import Protocol\nclass PublicSink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\n",
            id="public-protocol",
        ),
        pytest.param(
            "from typing import Protocol\nclass __DunderSink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\n",
            id="dunder-protocol",
        ),
        pytest.param(
            "from typing import Protocol\ndef factory() -> None:\n    class _LocalSink(Protocol):\n        def push(self) -> None:\n            raise NotImplementedError\n",
            id="nested-protocol",
        ),
        pytest.param(
            "from typing import Protocol, runtime_checkable\n@runtime_checkable\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\n",
            id="decorated-protocol",
        ),
        pytest.param(
            'from typing import Protocol\n__all__ = ["_Sink"]\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\n',
            id="exported-in-dunder-all",
        ),
        pytest.param(
            'from typing import Protocol\n__all__ = ["ok"]\n__all__.append("_Sink")\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\n',
            id="appended-to-dunder-all",
        ),
        pytest.param(
            "from typing import Protocol\n__all__ = list(OTHER)\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\n",
            id="dynamic-dunder-all",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\n_Sink = object\n",
            id="rebound-protocol",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\n_Sink.tag = 1\n",
            id="mutated-protocol",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\nclass Impl(_Sink):\n    pass\n",
            id="locally-subclassed",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\nALIAS = _Sink\n",
            id="runtime-value-reference",
        ),
        pytest.param(
            "from typing import Annotated, Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\ndef f(x: Annotated[int, _Sink()]) -> None:\n    pass\n",
            id="call-inside-annotation",
        ),
        pytest.param(
            "from other import *\nfrom typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\n",
            id="wildcard-import",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\ndef f() -> object:\n    return globals()\n",
            id="dynamic-namespace",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\ndef f(obj: object) -> object:\n    return getattr(obj, 'push')\n",
            id="reflective-getattr",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\ndef f(obj: object) -> object:\n    return vars(obj)\n",
            id="reflective-vars",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\ndef f() -> object:\n    return Protocol.__subclasses__()\n",
            id="reflective-subclasses",
        ),
        pytest.param(
            "from typing import Protocol, get_type_hints\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError\ndef f(sink: _Sink) -> object:\n    return get_type_hints(f)\n",
            id="annotation-introspection",
        ),
        pytest.param(
            'from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError(\n            "push"\n        )\n',
            id="multiline-raise",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError  # todo\n",
            id="comment-on-raise-line",
        ),
        pytest.param(
            'from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        "doc"; raise NotImplementedError\n',
            id="semicolon-before-raise",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def push(self) -> None:\n        raise NotImplementedError;\n",
            id="semicolon-after-raise",
        ),
        pytest.param(
            "from typing import Protocol\ndef wrap(fn):\n    return fn\nclass _Sink(Protocol):\n    @wrap\n    def push(self) -> None:\n        raise NotImplementedError\n",
            id="custom-method-decorator",
        ),
        pytest.param(
            "from typing import Protocol\nclass _Sink(Protocol):\n    def __class_getitem__(cls, item: object) -> object:\n        raise NotImplementedError\n",
            id="runtime-class-getitem",
        ),
    ],
)
def test_bail_outs_report_diagnostic_without_rewriting(source: str) -> None:
    findings = NoRaisingProtocolMethod().check(_PATH, source)
    assert len(findings) == 1
    assert findings[0].fixes == ()
    assert fix_source(_PATH, source, rule_ids=[_RULE_ID]) == source


def test_suppressed_private_protocol_is_not_rewritten() -> None:
    source = (
        "from typing import Protocol\n\n"
        "class _Sink(Protocol):\n"
        "    def push(self) -> None:\n"
        "        raise NotImplementedError  # sarj-noqa: SARJ752\n"
    )
    assert NoRaisingProtocolMethod().check(_PATH, source) == []
    assert fix_source(_PATH, source, rule_ids=[_RULE_ID]) == source


def test_physical_line_unicode_separator_is_preserved() -> None:
    source = (
        "from typing import Protocol\n\n"
        'SENTINEL = "before\u2028after"\n\n'
        "class _Sink(Protocol):\n"
        "    def push(self) -> None:\n"
        "        raise NotImplementedError\n"
    )
    fixed = fix_source(_PATH, source, rule_ids=[_RULE_ID])
    assert 'SENTINEL = "before\u2028after"' in fixed
    assert fix_source(_PATH, fixed, rule_ids=[_RULE_ID]) == fixed


@pytest.fixture
def analysis_session() -> AnalysisSession:
    return AnalysisSession()


def test_project_index_subclass_blocks_autofix(tmp_path: Path, analysis_session: AnalysisSession) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    protocol_path = package / "proto.py"
    impl_path = package / "impl.py"
    proto_src = (
        "from typing import Protocol\n\n"
        "class _Sink(Protocol):\n"
        "    def push(self) -> None:\n"
        "        raise NotImplementedError\n"
    )
    impl_src = "from pkg.proto import _Sink\n\nclass RealSink(_Sink):\n    pass\n"
    protocol_path.write_text(proto_src, encoding="utf-8")
    impl_path.write_text(impl_src, encoding="utf-8")
    analysis_session.project = ProjectIndexSet.build(
        [protocol_path, impl_path], {protocol_path: proto_src, impl_path: impl_src}
    )
    [finding] = NoRaisingProtocolMethod().check_context(
        PythonFileContext(protocol_path, proto_src, session=analysis_session)
    )
    assert finding.fixes == ()


def test_project_index_annotation_only_consumer_allows_autofix(
    tmp_path: Path, analysis_session: AnalysisSession
) -> None:
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    protocol_path = package / "proto.py"
    consumer_path = package / "consumer.py"
    proto_src = (
        "from typing import Protocol\n\n"
        "class _Sink(Protocol):\n"
        "    def push(self) -> None:\n"
        "        raise NotImplementedError\n"
    )
    consumer_src = "from pkg.proto import _Sink\n\ndef send(sink: _Sink) -> None:\n    sink.push()\n"
    protocol_path.write_text(proto_src, encoding="utf-8")
    consumer_path.write_text(consumer_src, encoding="utf-8")
    analysis_session.project = ProjectIndexSet.build(
        [protocol_path, consumer_path], {protocol_path: proto_src, consumer_path: consumer_src}
    )
    [finding] = NoRaisingProtocolMethod().check_context(
        PythonFileContext(protocol_path, proto_src, session=analysis_session)
    )
    assert len(finding.fixes) == 1
