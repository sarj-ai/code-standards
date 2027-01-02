from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.api import Standards
from sarj_standards.libs.linting import runner
from sarj_standards.libs.linting.text_rules.kotlin_swallowed_cancellation import KotlinSwallowedCancellation
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


_PATH = Path("sdk/src/main/kotlin/Sessions.kt")
_KEY = "text:kotlin-swallowed-cancellation"
_IMPORTS = "import kotlinx.coroutines.*\nimport kotlinx.coroutines.flow.*\n"
_LINE = 6
_REPORT = "catch (e: Exception) { report(e) }"


def _source(body: str, handlers: str = _REPORT, *, imports: str = _IMPORTS, tail: str = "") -> str:
    return f"{imports}suspend fun load() {{\n  try {{\n    {body}\n  }} {handlers}\n  {tail}\n}}\n"


def _lines(source: str, path: Path = _PATH) -> list[int]:
    return [finding.line for finding in KotlinSwallowedCancellation().check(path, source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse(_KEY))
    assert rule.spec.default_level is DefaultLevel.WARNING
    verify_examples(rule.spec.examples, rule.analyze)


def test_both_commands_read_kotlin(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "Sessions.kt"
    path.write_text(_source("delay(5)"))

    report = Standards(tmp_path).analyze([path.name], rules=[_KEY])
    status = runner.run([str(path)])

    found = [item.code for tool in report.tools for item in tool.diagnostics]
    assert found == ["SARJ379"]
    assert status == 0
    assert f":{_LINE}:1: SARJ379 warning:" in capsys.readouterr().out


def test_warns_about_a_suspending_call(subtests: pytest.Subtests) -> None:
    for body in (
        "delay(5)",
        "withContext(Dispatchers.IO) { read() }",
        "withTimeout(5) { read() }",
        "val answer = pending.await()",
        "source.collect { show(it) }",
        "source.collect(screen)",
        "events.emit(1)",
        "load()",
        "if (ready) { delay(5) } else { stop() }",
        "when (state) { State.Ready -> { delay(5) } }",
        "answer.fold(onSuccess = { emit(it) }, onFailure = { fail(it) })",
        'log("${names["a"]} {"); delay(5)',
        "read { it }; items.forEach { delay(5) }",
        "try { delay(5) } finally { close() }",
        "try { delay(5) } catch (e: CancellationException) { throw e }",
    ):
        with subtests.test(body=body):
            assert _lines(_source(body)) == [_LINE]


def test_warns_about_each_type_that_includes_cancellation(subtests: pytest.Subtests) -> None:
    for caught in ("Exception", "Throwable", "RuntimeException", "IllegalStateException", "kotlin.Exception"):
        with subtests.test(caught=caught):
            assert _lines(_source("delay(5)", f"catch (e: {caught}) {{ report(e) }}")) == [_LINE]


def test_warns_after_a_narrow_handler() -> None:
    assert _lines(_source("delay(5)", f"catch (e: IOException) {{ retry() }} {_REPORT}")) == [_LINE]


def test_says_what_a_second_emit_does() -> None:
    attempt = "try { emit(1) } catch (e: Exception) { emit(2) }"
    shared = _source("delay(5)", "catch (e: Exception) { events.emit(2) }")
    assert (
        "then emits"
        in KotlinSwallowedCancellation().check(_PATH, f"{_IMPORTS}fun all() = flow {{ {attempt} }}")[0].message
    )
    assert "ensureActive" in KotlinSwallowedCancellation().check(_PATH, shared)[0].message


def test_reports_the_handler_that_receives_the_cancellation() -> None:
    inner = f"try {{ delay(5) }} {_REPORT}"
    assert _lines(_source(inner)) == [_LINE - 1]
    assert _lines(_source(f"{inner}; delay(5)")) == [_LINE - 1, _LINE]


def test_accepts_handlers_that_let_cancellation_pass(subtests: pytest.Subtests) -> None:
    for handlers in (
        f"catch (e: CancellationException) {{ throw e }} {_REPORT}",
        f"catch (e: kotlinx.coroutines.CancellationException) {{ throw e }} {_REPORT}",
        "catch (e: Exception) { currentCoroutineContext().ensureActive(); report(e) }",
        "catch (e: Exception) { if (!isActive) return; report(e) }",
        "catch (e: Exception) { e.rethrowIfCancelled(); report(e) }",
        "catch (e: Exception) { throw LoadFailed(e) }",
        "catch (e: IOException) { report(e) }",
        "catch (e: Exception) { channel.close(e) }",
        "catch (e: Exception) { answer.completeExceptionally(e) }",
        "catch (_: Exception) { }",
        "finally { close() }",
    ):
        with subtests.test(handlers=handlers):
            assert _lines(_source("delay(5)", handlers)) == []


def test_accepts_a_check_after_the_try() -> None:
    assert _lines(_source("delay(5)", tail="currentCoroutineContext().ensureActive()")) == []


def test_accepts_work_that_is_not_cancelled_here(subtests: pytest.Subtests) -> None:
    for body in (
        "read()",
        "scope.launch { delay(5) }",
        "val answer = scope.async { delay(5) }",
        "val numbers = flow { emit(1) }",
        "listener.onReady = { runBlocking { delay(5) } }",
        "withContext(NonCancellable) { delay(5) }",
        "clock.delay(5)",
        "numbers.catch { emit(0) }",
        "other.load()",
        "// delay(5)",
        'log("delay(5)")',
        "names.stream().collect(Collectors.toList())",
    ):
        with subtests.test(body=body):
            assert _lines(_source(body)) == []


def test_accepts_calls_of_other_libraries(subtests: pytest.Subtests) -> None:
    for name, source in (
        ("own-delay", _source("delay(5)", imports="\n\n")),
        (
            "latch",
            _source(
                "latch.await()",
                imports="import java.util.concurrent.CountDownLatch\nimport kotlinx.coroutines.launch\n",
            ),
        ),
        ("overload", f"{_source('load()')}fun load(id: Int) = id\n"),
        ("own-emit", f"{_source('emit(5)')}private fun emit(id: Int) = show(id)\n"),
        ("helper", f"{_source('delay(5)')}fun report(e: Exception) {{ if (e !is IOException) throw e }}\n"),
        ("unbalanced", f"{_source('delay(5)')}}}\n"),
    ):
        with subtests.test(name=name):
            assert _lines(source) == []


def test_ignores_tests_and_other_files(subtests: pytest.Subtests) -> None:
    for name in (
        "sdk/src/test/kotlin/A.kt",
        "sdk/src/androidTest/kotlin/A.kt",
        "sdk/src/commonTest/kotlin/A.kt",
        "sdk/src/testDebug/kotlin/A.kt",
        "sdk/jvm/test/A.kt",
        "A.java",
    ):
        with subtests.test(name=name):
            assert _lines(_source("delay(5)"), Path(name)) == []
