from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING

from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rules.stepdown import Stepdown


if TYPE_CHECKING:
    import pytest


_PATH = Path("app/orders.py")


def _fixed(source: str) -> str:
    fixed = fix_source(_PATH, source, rule_ids=[Stepdown.id])
    assert fix_source(_PATH, fixed, rule_ids=[Stepdown.id]) == fixed
    return fixed


def test_moves_functions_whose_headers_only_load_names(subtests: pytest.Subtests) -> None:
    for header in [
        "value: str",
        "value: int | None",
        "value: dict[str, list[int]]",
        "value: Callable[[int], str]",
        'value: Literal["a", -1]',
        "value: collections.abc.Sequence[Order]",
        "*values: *tuple[int, ...]",
        "value: int = LIMIT",
        "value: int = Limits.orders",
    ]:
        helper = f"def _parse({header}) -> Order | None:\n    return build()\n"
        caller = f"def load({header.replace('value', 'other')}) -> Order | None:\n    return _parse(1)\n"
        with subtests.test(header):
            assert _fixed(f"{helper}\n\n{caller}") == f"{caller}\n\n{helper}"


def test_keeps_functions_whose_headers_may_run_code(subtests: pytest.Subtests) -> None:
    for header in [
        "value: str if ready else bytes",
        "value: f'{name}'",
        "value: [item for item in kinds]",
        "value: first or second",
        "value: first < second",
        "value: {'key': int}",
        "value: int = table[0]",
        "value: int = LIMIT + 1",
        "value: list[int] = []",
    ]:
        source = f"def _parse({header}) -> None:\n    build()\n\n\ndef load() -> None:\n    _parse(1)\n"
        with subtests.test(header):
            assert len(Stepdown().check(_PATH, source)) == 1
            assert _fixed(source) == source


def test_moves_a_method_below_its_caller_and_keeps_the_class_layout(subtests: pytest.Subtests) -> None:
    source = dedent(
        '''\
        class Orders:
            """Loads orders."""

            limit: int = 3

            def _parse(self, value: str) -> int:
                # The wire format is decimal.
                return int(value)

            async def load(self, value: str) -> int:
                return self._parse(value)

            def close(self) -> None: ...


        TOTAL = 1
        '''
    )
    expected = dedent(
        '''\
        class Orders:
            """Loads orders."""

            limit: int = 3

            async def load(self, value: str) -> int:
                return self._parse(value)

            def _parse(self, value: str) -> int:
                # The wire format is decimal.
                return int(value)

            def close(self) -> None: ...


        TOTAL = 1
        '''
    )
    last_method = "\n    def close(self) -> None: ...\n"
    for name, before, after in [
        ("between-methods", source, expected),
        ("last-method", source.replace(last_method, ""), expected.replace(last_method, "")),
        ("windows-lines", source.replace("\n", "\r\n"), expected.replace("\n", "\r\n")),
        (
            "end-of-file",
            "class A:\n    def _b(self):\n        return 1\n\n    def c(self):\n        return self._b()",
            "class A:\n    def c(self):\n        return self._b()\n\n    def _b(self):\n        return 1\n",
        ),
    ]:
        with subtests.test(name):
            assert _fixed(before) == after


def test_keeps_methods_that_cannot_move_safely(subtests: pytest.Subtests) -> None:
    source = dedent(
        """\
        class Orders:
            def _parse(self, value: str) -> int:
                return int(value)

            def load(self, value: str) -> int:
                return self._parse(value)
        """
    )
    for name, old, new in [
        ("decorated-helper", "    def _parse(self,", "    @staticmethod\n    def _parse("),
        ("members-are-listed", "return self._parse(value)", "return self._parse(value) + len(vars(Orders))"),
        ("comment-above", "    def _parse", "    # Parsing.\n    def _parse"),
        ("comment-between", "    def load", "    # Loading.\n    def load"),
        (
            "later-comment",
            "        return int(value)",
            "        # Shared with the next method.\n        return int(value)",
        ),
        (
            "caller-comment",
            "        return self._parse",
            "        # Uses the helper above.\n        return self._parse",
        ),
        (
            "helper-docstring",
            "        return int(value)",
            '        """Used by load below."""\n        return int(value)',
        ),
        (
            "caller-docstring",
            "        return self._parse",
            '        """Wrap the helper above."""\n        return self._parse',
        ),
        ("metaclass", "class Orders:", "class Orders(metaclass=Ordered):"),
        (
            "shared-attribute",
            "return int(value)\n\n    def load(self, value: str) -> int:\n",
            "self.raw = value\n        return int(value)\n\n    def load(self, value: str) -> int:\n        self.raw = None\n",
        ),
        ("directive", "return int(value)", "return int(value)  # pragma: no cover"),
        ("positional-comment", "        return int(value)", "        # Used by load below.\n        return int(value)"),
        (
            "computed-default",
            "value: str) -> int:\n        return int",
            "value: str = str()[0]) -> int:\n        return int",
        ),
    ]:
        changed = source.replace(old, new, 1)
        with subtests.test(name):
            assert changed != source
            assert _fixed(changed) == changed


def test_settles_a_chain_of_helpers_in_one_run() -> None:
    names = ["_c", "_b", "_a", "load"]
    bodies = {"load": "_a", "_a": "_b", "_b": "_c", "_c": "len"}
    functions = {name: f"def {name}(value: str) -> int:\n    return {bodies[name]}(value)\n" for name in names}

    assert _fixed("\n\n".join(functions[name] for name in names)) == "\n\n".join(
        functions[name] for name in reversed(names)
    )


def test_keeps_helpers_whose_comments_point_at_a_neighbour(subtests: pytest.Subtests) -> None:
    for comment in [
        "Must stay before load().",
        "Shares its format with `load`.",
        "See the parser underneath.",
        "Used by the method after this one.",
        "Called by the next one.",
        "The next two methods share this.",
        "Mirrors the prior helper.",
        "See the loader further down.",
    ]:
        source = f"def _parse():\n    # {comment}\n    return 1\n\n\ndef load():\n    return _parse()\n"
        with subtests.test(comment):
            assert _fixed(source) == source


def test_moves_comments_about_time_and_values(subtests: pytest.Subtests) -> None:
    for comment in ["Retry after a second.", "Read the next page.", "Strip before parsing."]:
        helper = f"def _parse():\n    # {comment}\n    return 1\n"
        caller = "def load():\n    return _parse()\n"
        with subtests.test(comment):
            assert _fixed(f"{helper}\n\n{caller}") == f"{caller}\n\n{helper}"
