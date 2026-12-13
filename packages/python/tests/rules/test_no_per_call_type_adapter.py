from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_per_call_type_adapter import NoPerCallTypeAdapter


def test_documented_examples() -> None:
    assert verify_native_rule(NoPerCallTypeAdapter, analyze) == 4


@pytest.mark.parametrize(
    ("source", "count"),
    [
        (
            "from pydantic import TypeAdapter\nclass Cache:\n    async def get(self, raw, kind):\n        adapter = TypeAdapter(kind)\n        return adapter.validate_json(raw)\n",
            1,
        ),
        ("import pydantic\nparse = lambda raw: pydantic.TypeAdapter(int).validate_python(raw)\n", 1),
        (
            "import pydantic\ndef parse(rows):\n    return [pydantic.TypeAdapter(int).validate_python(r) for r in rows]\n",
            1,
        ),
        (
            "import functools\nfrom pydantic import TypeAdapter\n@functools.cache\ndef adapter(kind):\n    return TypeAdapter(kind)\n",
            0,
        ),
        (
            (
                "from pydantic import TypeAdapter as Adapter\n"
                "def parse(rows):\n"
                "    return [[Adapter(int).validate_python(cell) for cell in row] for row in rows]\n"
            ),
            1,
        ),
        (
            (
                "from functools import lru_cache as memoize\n"
                "from pydantic.root_model import RootModel as Root\n"
                "@memoize(maxsize=8)\n"
                "def build(rows):\n"
                "    return [Root[int].model_validate(row).root for row in rows]\n"
            ),
            0,
        ),
        (
            (
                "from pydantic import TypeAdapter\n"
                "def parse(raw, adapter=TypeAdapter(int)):\n"
                "    return adapter.validate_python(raw)\n"
            ),
            0,
        ),
        ("from pydantic import TypeAdapter\nclass Rows:\n    ADAPTER = TypeAdapter(list[int])\n", 0),
        ("from vendor import TypeAdapter\ndef parse(raw):\n    return TypeAdapter(int).validate_python(raw)\n", 0),
    ],
)
def test_per_call_adapters(source: str, count: int) -> None:
    assert len(NoPerCallTypeAdapter().check(Path("app/parse.py"), source)) == count


def test_root_model_in_local_annotation() -> None:
    source = "from pydantic import RootModel\ndef parse(raw):\n    value: RootModel[list[int]] = make()\n"
    assert NoPerCallTypeAdapter().check(Path("app/parse.py"), source) == []


def test_skips_tests() -> None:
    source = (
        "from pydantic import TypeAdapter\ndef test_parse():\n    assert TypeAdapter(int).validate_python(1) == 1\n"
    )
    assert NoPerCallTypeAdapter().check(Path("tests/test_parse.py"), source) == []
