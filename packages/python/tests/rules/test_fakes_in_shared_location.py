from pathlib import Path
from textwrap import dedent

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules.fakes_in_shared_location import FakesInSharedLocation


_CLOCK = "class FakeClock:\n    pass\n"


def _findings(root: Path, modules: dict[str, str]) -> list[Diagnostic]:
    paths: list[Path] = []
    for name, source in {"pyproject.toml": '[project]\nname = "example"\n', **modules}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dedent(source), encoding="utf-8")
        paths.append(path)
    return analyze([FakesInSharedLocation.id], paths)


def _reported(root: Path, modules: dict[str, str]) -> list[str]:
    return sorted(finding.path.relative_to(root).as_posix() for finding in _findings(root, modules))


@pytest.mark.parametrize(
    "name", ["FakeClock", "StubGateway", "MockMailer", "InMemoryStore", "RecordingClient", "ScriptedClient"]
)
def test_reports_every_copy_of_a_recreated_double(tmp_path: Path, name: str) -> None:
    source = f"class {name}:\n    pass\n"

    findings = _findings(tmp_path, {"tests/test_checkout.py": source, "tests/test_refund.py": source})

    assert sorted(finding.path.name for finding in findings) == ["test_checkout.py", "test_refund.py"]
    assert {finding.code for finding in findings} == {"SARJ428"}
    assert {finding.severity for finding in findings} == {Severity.WARNING}


@pytest.mark.parametrize(
    ("path", "source"),
    [
        pytest.param("tests/test_refund.py", "from tests.test_checkout import FakeClock\n", id="absolute-import"),
        pytest.param("tests/test_refund.py", "from .test_checkout import FakeClock as Clock\n", id="relative-import"),
        pytest.param("tests/test_refund.py", "from test_checkout import FakeClock\n", id="rootdir-import"),
        pytest.param(
            "tests/test_refund.py", "from tests.test_checkout import *\n\nclock = FakeClock()\n", id="star-import"
        ),
        pytest.param(
            "tests/test_refund.py",
            "def test_refund():\n    from tests.test_checkout import FakeClock\n    assert FakeClock()\n",
            id="import-inside-a-test",
        ),
        pytest.param(
            "tests/test_refund.py",
            "from tests import test_checkout\n\nclock = test_checkout.FakeClock()\n",
            id="module-attribute",
        ),
        pytest.param("tests/fakes/clock.py", _CLOCK, id="copy-of-the-shared-fake"),
        pytest.param("tests/test_use.py", "import tests.test_checkout as cart\ncart.FakeClock()", id="module-alias"),
        pytest.param(
            "tests/test_use.py",
            "import tests.test_checkout as cart\nimport tests.test_checkout as cart\ncart.FakeClock()",
            id="repeated-alias",
        ),
        pytest.param(
            "tests/test_use.py", "import tests.test_checkout\ntests.test_checkout.FakeClock()", id="qualified"
        ),
        pytest.param("tests/test_use.py", "from . import test_checkout as cart\ncart.FakeClock()", id="relative-alias"),
        pytest.param(
            "tests/test_use.py",
            "def test_cart():\n    from . import test_checkout as cart\n    cart.FakeClock()",
            id="local-alias",
        ),
        pytest.param("app/testing.py", _CLOCK, id="copy-of-a-shipped-fake"),
        pytest.param(
            "tests/test_refund.py", "def test_refund():\n    class FakeClock:\n        pass\n", id="nested-copy"
        ),
    ],
)
def test_reports_a_double_another_module_shares(tmp_path: Path, path: str, source: str) -> None:
    assert _reported(tmp_path, {"tests/test_checkout.py": _CLOCK, path: source}) == ["tests/test_checkout.py"]


@pytest.mark.parametrize(
    ("use", "expected"),
    [
        pytest.param("", [], id="unrelated-definitions"),
        pytest.param("from .test_tokens import FakeModel as TokenModel", ["tests/test_tokens.py"], id="import"),
        pytest.param("model = test_tokens.FakeModel()", ["tests/test_tokens.py"], id="attribute"),
    ],
)
def test_same_name_with_disjoint_public_methods_needs_another_use(
    tmp_path: Path, use: str, expected: list[str]
) -> None:
    tokens = """
        class FakeModel:
            def __init__(self):
                self.ready = True

            def __reset(self):
                pass

            def _setup__(self):
                pass

            def tokenize(self, text):
                return text.split()
    """
    prompt = """
        def test_prompt():
            class FakeModel:
                def __init__(self):
                    self.ready = False

                def __reset(self):
                    pass

                def _setup__(self):
                    pass

                async def create_prompt(self, audio):
                    return audio.name
    """
    modules = {"tests/test_tokens.py": tokens, "tests/test_prompt.py": dedent(prompt) + use}

    assert _reported(tmp_path, modules) == expected


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(_CLOCK, id="no-methods-on-one-side"),
        pytest.param("class FakeClock:\n    async def now(self): pass\n    def tick(self): pass\n", id="overlap"),
    ],
)
def test_reports_same_name_with_overlapping_or_missing_public_methods(tmp_path: Path, other: str) -> None:
    source = "class FakeClock:\n    async def now(self): pass\n    def reset(self): pass\n"
    modules = {"tests/test_clock.py": source, "tests/test_time.py": other}

    assert _reported(tmp_path, modules) == sorted(modules)


@pytest.mark.parametrize(("name", "expected"), [("RecordingSleeper", ["tests/test_retry.py"]), ("Sleeper", [])])
def test_a_shared_special_method_counts_only_for_same_name_doubles(
    tmp_path: Path, name: str, expected: list[str]
) -> None:
    sleeper = """
        class {name}:
            def __init__(self):
                self.delays = []

            async def __call__(self, delay):
                self.delays.append(delay)

            def {helper}(self):
                pass
    """
    modules = {
        "tests/test_retry.py": sleeper.format(name="RecordingSleeper", helper="elapsed"),
        "tests/fakes.py": sleeper.format(name=name, helper="reset"),
    }

    assert _reported(tmp_path, modules) == expected


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("def test_refund():\n    assert True\n", id="unrelated-module"),
        pytest.param('NOTE = "FakeClock lives in test_checkout"\n', id="name-in-a-string"),
        pytest.param("# FakeClock lives in test_checkout\n", id="name-in-a-comment"),
        pytest.param("class FakeClockFactory:\n    pass\n", id="longer-name"),
        pytest.param("from vendor_clock import FakeClock\n", id="same-name-from-another-module"),
        pytest.param("import vendor_clock\nclock = vendor_clock.FakeClock()", id="unrelated-attribute"),
        pytest.param("import vendor_clock as test_checkout\ntest_checkout.FakeClock()", id="unrelated-alias"),
        pytest.param("def test_time(obj):\n    obj.FakeClock()", id="unrelated-object"),
        pytest.param("def test_time(obj):\n    obj.test_checkout.FakeClock()", id="unrelated-chain"),
        pytest.param(
            "import tests.test_checkout as cart\nimport vendor_clock as cart\ncart.FakeClock()", id="conflicting-alias"
        ),
        pytest.param(
            "import tests.test_checkout as cart\ndef test_time(cart):\n    cart.FakeClock()", id="shadowed-module"
        ),
        pytest.param("test_checkout.FakeClock = replacement", id="attribute-write"),
        pytest.param("from tests.test_checkout import make_order\n", id="other-name-from-the-module"),
    ],
)
def test_accepts_a_double_only_its_own_module_uses(tmp_path: Path, source: str) -> None:
    own = _CLOCK + "\n\ndef test_checkout():\n    assert FakeClock()\n"

    assert _reported(tmp_path, {"tests/test_checkout.py": own, "tests/test_refund.py": source}) == []


@pytest.mark.parametrize(
    "path",
    [
        "tests/fakes/clock.py",
        "tests/testing/clock.py",
        "tests/helpers.py",
        "tests/support/clock.py",
        "tests/test_utils.py",
        "tests/conftest.py",
        "tests/analytics_data.py",
        "examples/test_checkout.py",
        "benchmarks/test_checkout.py",
        "vendor/tests/test_checkout.py",
        "app/clock.py",
    ],
)
def test_allows_shared_support_and_production_locations(tmp_path: Path, path: str) -> None:
    user = "from clock import FakeClock\nfrom helpers import FakeClock as B\nfrom test_checkout import FakeClock as C\n"

    assert _reported(tmp_path, {path: _CLOCK, "tests/test_user.py": user}) == []


_RECORDER = """
    class RecordingClient:
        def __init__(self) -> None:
            self.rows: list[str] = []

        def publish(self, row: str) -> None:
            self.rows.append(row)
"""


_PRIVATE_RECORDER = _RECORDER.replace("RecordingClient", "_RecordingClient")


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        pytest.param(_PRIVATE_RECORDER, 2, id="identical-behaviour"),
        pytest.param(_PRIVATE_RECORDER.replace("append(row)", "extend(row)"), 0, id="different-behaviour"),
        pytest.param("from .test_checkout import _RecordingClient", 1, id="explicit-import"),
        pytest.param("import tests.test_checkout as cart\ncart._RecordingClient()", 1, id="private-alias"),
        pytest.param("from vendor.test_checkout import _RecordingClient", 0, id="other-package"),
        pytest.param("import vendor.test_checkout as cart\ncart._RecordingClient()", 0, id="other-package-alias"),
        pytest.param("def test_use(obj):\n    obj.test_checkout._RecordingClient()", 0, id="private-object-chain"),
        pytest.param("from .test_checkout import *\n_RecordingClient = object", 0, id="private-name-not-exported"),
    ],
)
def test_private_double_needs_a_copy_or_explicit_use(tmp_path: Path, other: str, expected: int) -> None:
    modules = {"tests/test_checkout.py": _PRIVATE_RECORDER, "tests/test_refund.py": other}

    assert len(_reported(tmp_path, modules)) == expected


def test_two_private_placeholders_do_not_share_behaviour(tmp_path: Path) -> None:
    placeholder = _CLOCK.replace("FakeClock", "_FakeClock")

    assert not _reported(tmp_path, {"tests/test_a.py": placeholder, "tests/test_b.py": placeholder})


@pytest.mark.parametrize(
    "path", ["tests/fakes/events.py", "tests/test_refund.py", "app/testing.py"], ids=["shared-fake", "test", "shipped"]
)
def test_reports_a_copy_under_another_name(tmp_path: Path, path: str) -> None:
    copied = """
        class EventPublisherDouble:
            def __init__(self):
                self.published = []

            def publish(self, row):
                self.published.append(row)
    """

    (finding,) = _findings(tmp_path, {"tests/test_checkout.py": _RECORDER, path: copied})

    assert "`RecordingClient` repeats most of `EventPublisherDouble`" in finding.message


def test_reports_a_copy_that_gained_a_few_statements(tmp_path: Path) -> None:
    shared = """
        class {name}:
            def decode(self, audios, sessions):
                assert len(audios) == len(sessions)
                self.calls += 1
                for session in sessions:
                    if session in self.failing:
                        raise RuntimeError(session)
                {extra}
                return [session.id for session in sessions]
    """
    modules = {
        "tests/test_file.py": shared.format(name="RecordingFileDecoder", extra="self.times.append(1)"),
        "tests/test_stream.py": shared.format(name="RecordingBatchDecoder", extra="self.sizes.append(2)"),
    }

    assert _reported(tmp_path, modules) == ["tests/test_file.py", "tests/test_stream.py"]


def test_matching_guards_with_different_bodies_do_not_count_as_copied_behavior(tmp_path: Path) -> None:
    ordered = """
        class RecordingClosePublisher:
            def close(self, wait):
                if self.order is not None:
                    self.order.append("close")
                self.waits.append(wait)
    """
    failing = """
        class RecordingPublisher:
            def close(self, wait):
                self.waits.append(wait)
                if self.error is not None:
                    raise self.error
    """

    assert _reported(tmp_path, {"tests/test_order.py": ordered, "tests/test_errors.py": failing}) == []


def test_counts_a_copied_guard_and_its_normalized_body(tmp_path: Path) -> None:
    writer = """
        class RecordingWriter:
            def write(self, item):
                if self.enabled:
                    self.rows: list[str] = [item]
    """
    copy = """
        class BufferedSink:
            def write(self, item):
                if self.active:
                    self.pending = [item]
    """

    assert _reported(tmp_path, {"tests/test_writer.py": writer, "tests/test_sink.py": copy}) == ["tests/test_writer.py"]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        pytest.param("tests/test_refund.py", "self.sent = row\n                raise OSError", id="other-behaviour"),
        pytest.param("tests/test_refund.py", "pass", id="empty-body"),
        pytest.param("app/events.py", "self.rows.append(row)", id="production-class"),
        pytest.param("app/helpers.py", "self.rows.append(row)", id="production-helper"),
    ],
)
def test_accepts_the_same_interface_with_other_behaviour(tmp_path: Path, path: str, body: str) -> None:
    other = f"""
        class Publisher:
            def __init__(self):
                self.rows = []

            def publish(self, row):
                {body}
    """

    assert _reported(tmp_path, {"tests/test_checkout.py": _RECORDER, path: other}) == []


@pytest.mark.parametrize(
    ("body", "other"),
    [
        ("...", "pass"),
        ("return True", "return True"),
        ("raise NotImplementedError", "raise NotImplementedError"),
        ("self.closed = True", "self.disposed = True"),
        ('"Close."\n        pass', '"Close."\n        pass'),
        ("self.status: int\n        self.closed = True", "self.status: str\n        self.closed = True"),
        ("server = self.server\n        server.quit()", "server = self.server\n        server.stop()"),
    ],
)
def test_accepts_doubles_with_too_little_behaviour_to_compare(tmp_path: Path, body: str, other: str) -> None:
    modules = {
        "tests/test_checkout.py": f"class FakeMailer:\n    def close(self):\n        {body}\n",
        "tests/test_refund.py": f"class FakeSms:\n    def close(self):\n        {other}\n",
    }

    assert _reported(tmp_path, modules) == []


def test_names_the_same_copy_whatever_the_file_order(tmp_path: Path) -> None:
    modules = {
        "tests/test_checkout.py": _RECORDER,
        "tests/test_a.py": _RECORDER.replace("RecordingClient", "Second"),
        "tests/test_z.py": _RECORDER.replace("RecordingClient", "First"),
    }

    (finding,) = _findings(tmp_path, modules)

    assert "`First`" in finding.message


def test_ignores_nested_doubles_and_descriptive_names(tmp_path: Path) -> None:
    source = """
        class PaymentGatewayFakeFactory:
            pass


        def test_clock():
            class FakeClock:
                pass
    """

    assert _reported(tmp_path, {"tests/test_checkout.py": source, "tests/test_refund.py": source}) == []


def test_support_ancestor_outside_test_root_does_not_hide_a_collected_test_module(tmp_path: Path) -> None:
    modules = {"support/tests/test_checkout.py": _CLOCK, "support/tests/test_refund.py": _CLOCK}

    assert _reported(tmp_path, modules) == sorted(modules)
