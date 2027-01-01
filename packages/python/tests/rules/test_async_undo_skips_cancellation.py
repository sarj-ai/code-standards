from pathlib import Path
from textwrap import dedent

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.async_undo_skips_cancellation import AsyncUndoSkipsCancellation


_PUBLISH = """\
async def publish(storage, catalog, path, attempts):
    try:
        await catalog.add(path)
    except Exception:
        await storage.delete(path)
        raise
"""
_UNDO = "        await storage.delete(path)\n"


def _lines(source: str, path: str = "app/publish.py") -> list[int]:
    return [finding.line for finding in AsyncUndoSkipsCancellation().check(Path(path), dedent(source))]


def test_documented_examples() -> None:
    verify_native_rule(AsyncUndoSkipsCancellation, analyze)


def test_message_names_the_skipped_call_and_the_fix() -> None:
    (finding,) = AsyncUndoSkipsCancellation().check(Path("app/publish.py"), _PUBLISH)
    assert (finding.line, finding.col) == (4, 5)
    assert finding.message == (
        "`await delete(...)` is skipped when this task is cancelled: CancelledError is a BaseException, "
        "so `except Exception` does not catch it. Undo and re-raise under `except BaseException`, "
        "or in `finally` unless the work succeeded."
    )


_REPORTED = {
    "tuple": _PUBLISH.replace("except Exception:", "except (ValueError, Exception) as error:"),
    "private-helper": _PUBLISH.replace("storage.delete(path)", "_discard_upload(path)"),
    "two-word-verb": _PUBLISH.replace("storage.delete(path)", "clean_up_upload(path)"),
    "in-a-thread": _PUBLISH.replace("storage.delete(path)", "asyncio.to_thread(storage.delete, path)"),
    "bounded-undo": _PUBLISH.replace("storage.delete(path)", "asyncio.wait_for(storage.delete(path), 2)"),
    "translated-error": _PUBLISH.replace("        raise\n", "        raise PublishError(path) from None\n"),
    "raises-after-retries": _PUBLISH.replace("        raise\n", "        if attempts == 0:\n            raise\n"),
    "undo-only-when-created": _PUBLISH.replace(_UNDO, "        if path:\n    " + _UNDO),
    "undo-may-fail": _PUBLISH.replace(_UNDO, f"        try:\n    {_UNDO}        except OSError:\n            pass\n"),
    "context-manager-body": _PUBLISH.replace("await catalog.add(path)", "yield path"),
    "async-with-body": _PUBLISH.replace("        await catalog.add(path)", "        async with catalog: pass"),
    "finally-does-not-undo": _PUBLISH.replace(
        "        raise\n", "        raise\n    finally:\n        await catalog.flush()\n"
    ),
    "finally-closes-something-else": _PUBLISH.replace(
        "        raise\n", "        raise\n    finally:\n        await catalog.close()\n"
    ),
    "gathered-undo": _PUBLISH.replace("storage.delete(path)", "asyncio.gather(storage.delete(path), catalog.flush())"),
    "gathered-loop": _PUBLISH.replace("storage.delete(path)", "asyncio.gather(*(storage.delete(p) for p in path))"),
    "shielded-task": _PUBLISH.replace(
        "storage.delete(path)", "asyncio.shield(asyncio.create_task(storage.delete(path)))"
    ),
    "in-an-executor": _PUBLISH.replace("storage.delete(path)", "loop.run_in_executor(None, storage.delete, path)"),
    "error-tested-after-the-undo": _PUBLISH.replace("except Exception:", "except Exception as error:").replace(
        "        raise\n",
        "        if isinstance(error, Duplicate):\n            raise Conflict from error\n        raise\n",
    ),
}


def test_reports_undo_that_cancellation_skips(subtests: pytest.Subtests) -> None:
    for case, source in _REPORTED.items():
        with subtests.test(case):
            assert _lines(source) == [4]


_ACCEPTED = {
    "base-exception": _PUBLISH.replace("except Exception:", "except BaseException:"),
    "bare-except": _PUBLISH.replace("except Exception:", "except:"),
    "names-both": _PUBLISH.replace("except Exception:", "except (Exception, asyncio.CancelledError):"),
    "trio-cancellation": _PUBLISH.replace(
        "    except Exception:", f"    except trio.Cancelled:\n{_UNDO}        raise\n    except Exception:"
    ),
    "own-cancellation-handler": _PUBLISH.replace(
        "    except Exception:",
        f"    except asyncio.CancelledError:\n{_UNDO}        raise\n    except Exception:",
    ),
    "computed-exception-type": _PUBLISH.replace(
        "except Exception:", "except (Exception, anyio.get_cancelled_exc_class()):"
    ),
    "named-exception": _PUBLISH.replace("except Exception:", "except ValueError:"),
    "finally-undoes": _PUBLISH.replace(
        "        raise\n", "        raise\n    finally:\n        await storage.delete(path)\n"
    ),
    "error-swallowed": _PUBLISH.replace("        raise\n", ""),
    "not-an-undo": _PUBLISH.replace("storage.delete(path)", "storage.record_failure(path)"),
    "transaction-rollback": _PUBLISH.replace("storage.delete(path)", "storage.rollback()"),
    "verb-is-a-whole-word": _PUBLISH.replace("storage.delete(path)", "storage.deleted_paths()"),
    "sync-undo": _PUBLISH.replace("await storage.delete(path)", "storage.delete(path)"),
    "body-never-waits": _PUBLISH.replace("await catalog.add(path)", "catalog.add(path)"),
    "body-waits-for-shielded-work": _PUBLISH.replace("catalog.add(path)", "asyncio.shield(catalog.add(path))"),
    "undo-depends-on-the-error": _PUBLISH.replace("except Exception:", "except Exception as error:").replace(
        _UNDO, f"        if not isinstance(error, Uncertain):\n    {_UNDO}"
    ),
    "leaves-before-the-undo-for-one-error": _PUBLISH.replace("except Exception:", "except Exception as error:").replace(
        _UNDO, f"        if isinstance(error, Uncertain):\n            raise\n{_UNDO}"
    ),
    "undo-depends-on-a-copy-of-the-error": _PUBLISH.replace("except Exception:", "except Exception as error:").replace(
        _UNDO, f"        safe = not isinstance(error, Uncertain)\n        if safe:\n    {_UNDO}"
    ),
    "undo-depends-on-who-owns-it": _PUBLISH.replace(
        _UNDO, f"        if path is not None and not caller_owns_path:\n    {_UNDO}"
    ),
    "aliased-cancellation": "from asyncio import CancelledError as Cut\n"
    + _PUBLISH.replace("except Exception:", "except (Cut, Exception):"),
    "assigned-cancellation": "STOPPED = (asyncio.CancelledError, OSError)\n"
    + _PUBLISH.replace("    except Exception:", f"    except STOPPED:\n{_UNDO}        raise\n    except Exception:"),
    "bounded-wait-for-shielded-work": _PUBLISH.replace(
        "catalog.add(path)", "asyncio.wait_for(asyncio.shield(catalog.add(path)), 5)"
    ),
    "undo-in-nested-function": _PUBLISH.replace(
        _UNDO, f"        async def later():\n    {_UNDO}        schedule(later)\n"
    ),
    "enclosing-cancellation-handler": """\
            async def publish(storage, catalog, path):
                try:
                    try:
                        await catalog.add(path)
                    except Exception:
                        await storage.delete(path)
                        raise
                except asyncio.CancelledError:
                    await storage.delete(path)
                    raise
            """,
    "enclosing-finally": """\
            async def publish(storage, catalog, path):
                try:
                    try:
                        await catalog.add(path)
                    except Exception:
                        await storage.release(path)
                        raise
                finally:
                    await storage.release(path)
            """,
    "shielded-scope": """\
            async def publish(storage, catalog, path):
                with anyio.CancelScope(shield=True):
                    try:
                        await catalog.add(path)
                    except Exception:
                        await storage.delete(path)
                        raise
            """,
}


def test_accepts_handled_cancellation_and_near_misses(subtests: pytest.Subtests) -> None:
    for case, source in _ACCEPTED.items():
        with subtests.test(case):
            assert _lines(source) == []


def test_enclosing_handler_of_another_function_does_not_count() -> None:
    source = """\
    async def outer(storage, catalog, path):
        try:
            async def publish():
                try:
                    await catalog.add(path)
                except Exception:
                    await storage.delete(path)
                    raise
            schedule(publish)
        except BaseException:
            raise
    """
    assert _lines(source) == [6]


def test_an_enclosing_handler_does_not_cover_its_own_body() -> None:
    source = """\
    async def publish(storage, catalog, path):
        try:
            await catalog.open()
        except BaseException:
            try:
                await catalog.add(path)
            except Exception:
                await storage.delete(path)
                raise
            raise
    """
    assert _lines(source) == [7]


@pytest.mark.parametrize(
    "handled", ["raise", "self._logger.info('cut off', path=str(path))\n        raise"], ids=["bare", "logged"]
)
def test_a_cancellation_handler_that_undoes_nothing_does_not_count(handled: str) -> None:
    source = _PUBLISH.replace(
        "    except Exception:", f"    except asyncio.CancelledError:\n        {handled}\n    except Exception:"
    )
    assert _lines(source) == [source.splitlines().index("    except Exception:") + 1]


def test_skips_tests_and_honours_suppressions() -> None:
    assert _lines(_PUBLISH, "tests/test_publish.py") == []
    suppressed = _PUBLISH.replace("except Exception:", "except Exception:  # sarj-noqa: SARJ860 -- cancelled upstream")
    assert _lines(suppressed) == []
