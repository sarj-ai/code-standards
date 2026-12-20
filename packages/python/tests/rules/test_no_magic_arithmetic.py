from __future__ import annotations

from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze, main
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_magic_arithmetic import NoMagicArithmetic


def test_documented_examples() -> None:
    verify_native_rule(NoMagicArithmetic, analyze)


@pytest.mark.parametrize(
    "source",
    [
        "def normalize(sample: int):\n    return sample / 32768\n",
        "def scale(delay: float):\n    return delay * 1000\n",
        "def discount(price: float):\n    return price * 0.85\n",
        "def bucket(value: int):\n    return value % 100\n",
        "def frames(data):\n    return data[0:640]\n",
        "def send(data):\n    return range(0, len(data), 640)\n",
        "import asyncio\nasync def run():\n    async with asyncio.timeout(10):\n        await work()\n",
        "import asyncio as a\nasync def run():\n    await a.sleep(0.05)\n",
        "from time import sleep as pause\ndef run():\n    pause(10)\n",
        "def convert(x):\n    x *= 32000\n    return x\n",
        "def configure():\n    class Options:\n        def scale(self, value):\n            return value / 640\n    return Options\n",
        "def convert(delay):\n    value = delay * 1000\n    return value\n",
        "import time\ndef wait():\n    time.sleep(15)\n",
        "def clip(text):\n    return text[:128]\n",
        "def chunk(data):\n    return data[:4096]\n",
        "def score(ratio):\n    return ratio * 37\n",
        "def elapsed_ms(delay):\n    return delay * 37\n",
        "def scale(values):\n    return [value * 1000 for value in values][:1]\n",
        "def total(count, size):\n    return f'{count}' * size * 1000\n",
        "import anyio\ndef run():\n    with anyio.fail_after(15):\n        pass\n",
        "import anyio\ndef run():\n    with anyio.move_on_after(30):\n        pass\n",
        "import trio\ndef run():\n    with trio.fail_after(20):\n        pass\n",
        "import trio\ndef run():\n    with trio.move_on_after(45):\n        pass\n",
    ],
)
def test_runtime_factors_and_limits_are_named(source: str) -> None:
    assert len(NoMagicArithmetic().check(Path("app/audio.py"), source)) == 1


@pytest.mark.parametrize(
    "source",
    [
        "PCM_SCALE = 2 ** 15\n",
        "class Constants:\n    PCM_SCALE = 2 ** 15\n",
        "def run():\n    PCM_SCALE = 2 ** 15\n    return PCM_SCALE\n",
        "SCALE = 32768\ndef normalize(sample):\n    return sample / SCALE\n",
        "def average(a, b):\n    return (a + b) / 2\n",
        "def next_index(index):\n    return index + 1\n",
        "def midpoint(data):\n    return data[1:-1]\n",
        "def rounded(value):\n    return round(value, 3)\n",
        "def run(timeout: float = 60):\n    return timeout\n",
        "class FieldSpec:\n    timeout: float = 60\n",
        "def configure():\n    class Options:\n        timeout_seconds = 10 * 60\n    return Options\n",
        "def configure():\n    class Options:\n        timeout_seconds: int = 10 * 60\n    return Options\n",
        "def run(asyncio):\n    asyncio.timeout(10)\n",
        "def range(*args): ...\ndef run(data):\n    return range(0, len(data), 640)\n",
        "def run(value):\n    return value / 32768  # sarj-noqa: SARJ570 -- This standard-defined transform is kept inline for review.\n",
        "text = 'value / 32768'\n",
        "def elapsed_ms(start: float, now: float) -> int:\n    return round((now - start) * 1000)\n",
        "def budget(budget_seconds):\n    timeout_millis = int(budget_seconds * 1000)\n    return timeout_millis\n",
        "def report(delta):\n    record(latency_ms=delta * 1000)\n",
        "def banner():\n    print('=' * 80)\n",
        "def pad(size):\n    return [0.5] * 16 + [None] * size\n",
        "async def wait(config):\n    await asyncio.sleep(config.batch_wait_ms / 1000.0)\n",
        "def seconds(delta):\n    return delta.total_seconds() * 1e3\n",
        "def report(delta):\n    record(delivery_ms=max(0, round(delta / 1_000_000)))\n",
        "def memory_mib(total):\n    return total // 1024\n",
        "def latencies_ms(replies):\n    return [reply * 1000 for reply in replies]\n",
        "def rate(done, total):\n    success_pct = done / total * 100 if total else 0\n    return success_pct\n",
        "invalid python !\n",
    ],
)
def test_named_declarations_trivial_math_and_external_contracts(source: str) -> None:
    assert NoMagicArithmetic().check(Path("app/audio.py"), source) == []


def test_test_data_is_excluded() -> None:
    source = "def test_audio():\n    assert normalize(32768) == 1\n"
    assert NoMagicArithmetic().check(Path("tests/test_audio.py"), source) == []


def test_arithmetic_blocks_cli_without_growing_accepted_debt(tmp_path: Path) -> None:
    path = tmp_path / "audio.py"
    path.write_text("def normalize(sample):\n    return sample / 32768\n")
    baseline = tmp_path / "baseline.json"
    arguments = ["check", "--rule", NoMagicArithmetic.id, str(path)]

    assert [finding.severity for finding in analyze([NoMagicArithmetic.id], [path])] == [Severity.ERROR]
    assert main(arguments) == 1
    assert main([*arguments, "--update-baseline", str(baseline)]) == 0
    assert main([*arguments, "--baseline", str(baseline)]) == 0

    path.write_text("def normalize(sample):\n    return sample / 32768 + sample * 1000\n")
    assert main([*arguments, "--baseline", str(baseline)]) == 1
    path.write_text(
        "def normalize(sample):\n"
        "    return sample / 32768  # sarj-noqa: SARJ570 -- Keep the standard's inline formula for comparison.\n"
    )
    assert main(arguments) == 0
