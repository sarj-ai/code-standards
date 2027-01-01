import asyncio
from textwrap import dedent, indent
from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.autofix import fix_source
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_contextlib_closing import PreferContextlibClosing


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_IMPORTS: Final = "from contextlib import aclosing, closing\n\n\n"


def _source(body: str, *, header: str = "async def run(host, out):") -> str:
    return f"{_IMPORTS}{header}\n{indent(dedent(body), '    ', lambda _line: True)}"


def _analyze(root: Path, source: str) -> list[Diagnostic]:
    target = root / "resources.py"
    target.write_text(source, encoding="utf-8", newline="")
    return analyze([PreferContextlibClosing.id], [target])


def _fixed(root: Path, source: str) -> str:
    return fix_source(root / "resources.py", source, rule_ids=[PreferContextlibClosing.id])


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            """\
            x = open_it(host)
            try:
                return x.read()
            finally:
                x.close()
            """,
            """\
            with closing(open_it(host)) as x:
                return x.read()
            """,
            id="close",
        ),
        pytest.param(
            """\
            x = open_it(host)
            try:  # read once
                with x.stream() as stream:
                    return stream.read()
            except OSError as error:
                return x.retry(error)  # still open
            finally:
                x.close()
            """,
            """\
            with closing(open_it(host)) as x:
                try:  # read once
                    with x.stream() as stream:
                        return stream.read()
                except OSError as error:
                    return x.retry(error)  # still open
            """,
            id="keeps-inner-with-inside-try",
        ),
        pytest.param(
            """\
            x = await open_it(host)
            try:
                item = await x.read()
            except ValueError:
                raise
            except OSError:
                return '''two
            lines'''
            else:
                return x.decode(item)
            finally:
                await x.aclose()
            """,
            """\
            async with aclosing(await open_it(host)) as x:
                try:
                    item = await x.read()
                except ValueError:
                    raise
                except OSError:
                    return '''two
            lines'''
                else:
                    return x.decode(item)
            """,
            id="keeps-handlers-and-else-before-aclose",
        ),
        pytest.param(
            """\
            x = await open_it(host)
            try:
                async for item in x:
                    out.append(item)
            finally:
                await x.aclose()
            print(x)
            """,
            """\
            async with aclosing(await open_it(host)) as x:
                async for item in x:
                    out.append(item)
            print(x)
            """,
            id="aclose-and-name-read-later",
        ),
        pytest.param(
            """\
            x = open_it(  # why
                host,
            )

            try:
                x.send('''a
              b
            ''')  # sent

            finally: x.close()
            """,
            """\
            with closing(open_it(  # why
                host,
            )) as x:
                x.send('''a
              b
            ''')  # sent
            """,
            id="several-lines-and-a-multiline-string",
        ),
        pytest.param(
            """\
            x = (
                host.first or host.second
            )
            try: x.read()
            finally:
                x.close()
            """,
            """\
            with closing(
                host.first or host.second
            ) as x: x.read()
            """,
            id="parenthesized-value-and-one-line-block",
        ),
        pytest.param(
            """\
            x = open_it(host)  # opened late
            try:
                x.read()
            finally:
                x.close()
            """,
            """\
            with closing(open_it(host)) as x:  # opened late
                x.read()
            """,
            id="comment-behind-the-assignment",
        ),
        pytest.param(
            """\
            x = open_it(host)
            try:  # read once
                x.read()
            finally:
                x.close()
            """,
            """\
            with closing(open_it(host)) as x:  # read once
                x.read()
            """,
            id="comment-behind-try",
        ),
        pytest.param(
            """\
            x = open_it(host)
            try:
                out.append(1)
            finally:
                x.close()
            """,
            """\
            with closing(open_it(host)):
                out.append(1)
            """,
            id="name-never-read",
        ),
        pytest.param(
            """\
            with lock(host) as held:
                x = open_it(held)
                try:
                    x.send('''a
                b''')

                    x.read()
                finally:
                    x.close()
            """,
            """\
            with lock(host) as held, closing(open_it(held)) as x:
                x.send('''a
                b''')

                x.read()
            """,
            id="joins-the-block-around-it",
        ),
        pytest.param(
            """\
            with (
                lock(host) as held,
                lock(out),
            ):
                x = open_it(held)
                try:
                    x.read()
                finally:
                    x.close()
            """,
            """\
            with (
                lock(host) as held,
                lock(out), closing(open_it(held)) as x,
            ):
                x.read()
            """,
            id="joins-a-parenthesized-block-around-it",
        ),
        pytest.param(
            """\
            x = await open_it(host)
            try:
                async with x.stream(
                    1,
                ) as stream:
                    # drain
                    await stream.read()
            finally:
                await x.aclose()
            """,
            """\
            async with aclosing(await open_it(host)) as x, x.stream(
                    1,
                ) as stream:
                # drain
                await stream.read()
            """,
            id="joins-the-block-inside-it",
        ),
        pytest.param(
            """\
            async with lock(host):
                x = open_it(host)
                try:
                    with x.stream() as stream:
                        stream.read()
                finally:
                    x.close()
            """,
            """\
            async with lock(host):
                with closing(open_it(host)) as x, x.stream() as stream:
                    stream.read()
            """,
            id="keeps-a-block-of-the-other-kind",
        ),
        pytest.param(
            """\
            with lock(host):
                x = await open_it(host)
                try:
                    with x.stream() as stream:
                        stream.read()
                finally:
                    await x.aclose()
                out.append(1)
            """,
            """\
            with lock(host):
                async with aclosing(await open_it(host)) as x:
                    with x.stream() as stream:
                        stream.read()
                out.append(1)
            """,
            id="keeps-an-inner-block-of-the-other-kind",
        ),
        pytest.param(
            """\
            with lock(host):
                x = open_it(host)
                try:
                    with x.stream() as stream:
                        stream.read()
                    x.read()
                finally:
                    x.close()
                out.append(1)
            """,
            """\
            with lock(host):
                with closing(open_it(host)) as x:
                    with x.stream() as stream:
                        stream.read()
                    x.read()
                out.append(1)
            """,
            id="keeps-blocks-that-hold-more",
        ),
        pytest.param(
            """\
            x = open_it(host)
            try:
                y = open_it(x)
                try:
                    y.read()
                finally:
                    y.close()
            finally:
                x.close()
            """,
            """\
            with closing(open_it(host)) as x, closing(open_it(x)) as y:
                y.read()
            """,
            id="one-inside-the-other",
        ),
        pytest.param(
            """\
            x = (row for row in host)
            try:
                out.extend(x)
            finally:
                x.close()
            """,
            """\
            with closing(row for row in host) as x:
                out.extend(x)
            """,
            id="generator-expression",
        ),
        pytest.param(
            """\
            x = open_it(host)
            try:
                y = x.read()
            finally:
                x.close()
            return out
            """,
            """\
            with closing(open_it(host)) as x:
                y = x.read()
            return out
            """,
            id="another-name-is-returned",
        ),
        pytest.param(
            """\
            if out:
                x = open_it(host)
                try:
                    if host:
                        return x.read()
                finally:
                    x.close()
            return out
            """,
            """\
            if out:
                with closing(open_it(host)) as x:
                    if host:
                        return x.read()
            return out
            """,
            id="value-returned-after-the-outer-block",
        ),
        pytest.param(
            """\
            x = open_it(host)
            try:
                out.append(1)
                with lock(host):
                    return x.read()
            finally:
                x.close()
            """,
            """\
            with closing(open_it(host)) as x:
                out.append(1)
                with lock(host):
                    return x.read()
            """,
            id="inner-block-returns",
        ),
    ],
)
@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=("lf", "crlf"))
def test_ties_the_close_to_the_opening(tmp_path: Path, before: str, after: str, newline: str) -> None:
    source = _source(before).replace("\n", newline)
    findings = _analyze(tmp_path, source)
    fixed = _fixed(tmp_path, source)
    assert {(finding.code, finding.severity) for finding in findings} == {("SARJ819", Severity.WARNING)}
    assert fixed == _source(after).replace("\n", newline)
    assert _fixed(tmp_path, fixed) == fixed


@pytest.mark.parametrize(
    ("imports", "added", "helper"),
    [
        pytest.param("import asyncio\nimport os\n", "import asyncio\nfrom contextlib import closing\nimport os\n", "closing", id="new"),
        pytest.param("from contextlib import suppress\n", "from contextlib import closing, suppress\n", "closing", id="extended"),
        pytest.param("import contextlib\n", "import contextlib\n", "contextlib.closing", id="module"),
        pytest.param("from contextlib import closing as shut\n", "from contextlib import closing as shut\n", "shut", id="alias"),
    ],
)  # fmt: skip
def test_adds_or_reuses_the_import(tmp_path: Path, imports: str, added: str, helper: str) -> None:
    before = "\n\ndef run(host):\n    x = open_it(host)\n    try:\n        x.read()\n    finally:\n        x.close()\n"
    after = f"\n\ndef run(host):\n    with {helper}(open_it(host)) as x:\n        x.read()\n"
    assert _fixed(tmp_path, imports + before) == added + after


_PLAIN: Final = "x = open_it(host)\ntry:\n    x.read()\nfinally:\n    x.close()\n"
_HANDLED: Final = _PLAIN.replace("finally", "except OSError:\n    pass\nfinally")


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_source(_PLAIN.replace("x =", "x: Reader =")), id="annotated"),
        pytest.param(_source(_HANDLED.replace("try:\n    x.read()", "try: x.read()")), id="inline-try-with-handler"),
        pytest.param(_source(_HANDLED.replace("pass", "pass  # noqa: S110")), id="tool-comment-in-handler"),
        pytest.param(_source(_HANDLED.replace("finally", "# done\nfinally")), id="after-handler"),
        pytest.param(_source("with lock(host):\n" + indent(_HANDLED, "    ")), id="outer-with-around-handler"),
        pytest.param(
            _IMPORTS.replace(", closing", ", closing as __closing")
            + "class Reader:\n    def read(self, host):\n" + indent(_HANDLED, "        "),
            id="mangled-helper-in-method",
        ),
        pytest.param(
            _IMPORTS.replace(", closing", ", closing as __class__")
            + "class Reader:\n    def read(self, host):\n" + indent(_HANDLED, "        "),
            id="class-cell-shadows-helper",
        ),
        pytest.param(_source(_HANDLED).replace(", closing\n", ", closing\nfrom os import *\n"), id="wildcard-import"),
        pytest.param(_source(_HANDLED.replace("x.read()", "out.clear()")), id="unread-resource-with-handler"),
        pytest.param(
            _source(_HANDLED, header="def read[T](host: T):").replace(", closing", ", closing as T"),
            id="type-parameter-shadows-helper",
        ),
        pytest.param(
            _source(_HANDLED, header="def read[contextlib](host):").replace(_IMPORTS, "import contextlib\n\n\n"),
            id="type-parameter-shadows-contextlib",
        ),
        pytest.param(
            _source("with (\n    lock(host),  # one reader\n):\n" + indent(_PLAIN, "    ")), id="comment-on-outer-item"
        ),
        pytest.param(_source(_PLAIN.replace("\ntry", "\n# read it\ntry")), id="comment-before-try"),
        pytest.param(_source(_PLAIN.replace("finally", "# always\nfinally")), id="comment-before-finally"),
        pytest.param(_source(_PLAIN.replace("x.close()", "x.close()  # always")), id="comment-behind-close"),
        pytest.param(_source(_PLAIN + "    # closed\n"), id="comment-below-close"),
        pytest.param(
            _source(_PLAIN.replace("(host)\ntry:", "(host)  # late\ntry:  # once")), id="two-header-comments"
        ),
        pytest.param(_source("y = 1; " + _PLAIN), id="shared-line"),
        pytest.param(_source(_PLAIN).replace("aclosing, closing", "aclosing") + "closing = 1\n", id="name-taken"),
        pytest.param(
            _source("with lock(host):\n" + indent(_PLAIN.replace("(host)", "(host)  # late"), "    ")),
            id="comment-in-a-joined-header",
        ),
        pytest.param(
            _source("with lock(host):\n" + indent(_PLAIN.replace("try:\n    x.read()", "try: x.read()"), "    ")),
            id="one-line-block-in-a-joined-header",
        ),
        pytest.param(
            _source(_PLAIN) + "\n\ndef other():\n    from tools import closing\n", id="helper-name-imported-elsewhere"
        ),
        pytest.param(
            _source("with a, (lock(host)):\n" + indent(_PLAIN, "    ")), id="parenthesized-last-item-around-it"
        ),
        pytest.param(
            _source(_PLAIN.replace("x.read()", "with (\n        a as b,\n    ):\n        x.read()")),
            id="parenthesized-block-inside-it",
        ),
        pytest.param(
            _source("with lock(host):\n" + indent(_PLAIN.replace("x.read()", "with a:\n        x.read()"), "    ")),
            id="blocks-around-and-inside-it",
        ),
        pytest.param(
            _source("with lock(host):\n" + indent(_PLAIN.replace("x.read()", "x.read()\n    # done\n    x.read()"), "    ")).replace("            # done", "# done"),
            id="outdented-comment-in-a-moved-block",
        ),
        pytest.param(
            _source("with (lock := make(host)):\n" + indent(_PLAIN.replace("x.read()", "lock.read()"), "    ")),
            id="named-expression-around-it",
        ),
        pytest.param(
            _source("with a, (host or lock()):\n" + indent(_PLAIN.replace("x.read()", "host.read()"), "    ")),
            id="parenthesized-choice-around-it",
        ),
        pytest.param(
            _source("with (yield host):\n" + indent(_PLAIN.replace("x.read()", "host.read()"), "    "), header="def run(host):"),
            id="yield-around-it",
        ),
        pytest.param(_PLAIN + "\nfrom contextlib import closing\n", id="imported-too-late"),
        pytest.param(
            _source("with lock(host):\n    # one client per lock\n" + indent(_PLAIN, "    ")),
            id="comment-about-the-assignment-in-a-joined-block",
        ),
        pytest.param(_source(_PLAIN.replace("(host)\n", "(host)  # noqa: S310\n")), id="tool-comment-on-the-assignment"),
        pytest.param(
            _source(_PLAIN.replace("x.read()", "with x.s():  # noqa: SIM117\n        x.read()")),
            id="tool-comment-on-the-inner-block",
        ),
        pytest.param(
            _source("with lock(host):  # type: ignore[misc]\n" + indent(_PLAIN, "    ")),
            id="tool-comment-on-the-outer-block",
        ),
        pytest.param(_source(_PLAIN).replace("run(host, out)", "run(host, x)"), id="name-is-a-parameter"),
        pytest.param(_source(_PLAIN.replace("x.read()", "out = x.read()") + "return out\n"), id="last-value-returned"),
        pytest.param(
            _source("with lock(host):\n" + indent(_PLAIN.replace("x.read()", "out = x.read()"), "    ") + "\nreturn out\n"),
            id="last-value-returned-after-the-outer-block",
        ),
        pytest.param(
            _source(_PLAIN.replace("x.read()", "if out:\n        return x.read()")), id="end-without-the-returned-value"
        ),
        pytest.param(
            _source("for x in host:\n" + indent(_PLAIN.replace("x.read()", "out.read()"), "    ")),
            id="unread-name-hides-another",
        ),
        pytest.param(
            _source(_PLAIN.replace("x.read()", "out.read()") + "out.extend([x for x in host])\n"),
            id="only-an-inner-scope-reads-the-name",
        ),
        pytest.param(
            _source("x = host.first\nout.append(x)\n" + _PLAIN.replace("x.read()", "out.clear()")),
            id="only-an-earlier-binding-is-read",
        ),
        pytest.param(
            _source(
                "match host:\n    case 1:\n" + indent(_PLAIN, "        ") + "    case _:\n        return 2\n",
            ),
            id="end-of-a-case-without-the-returned-value",
        ),
        pytest.param(
            "from contextlib import closing, contextmanager\n\n\n@contextmanager\ndef run(host):\n"
            + indent(_PLAIN.replace("x.read()", "yield x\n    x.commit()"), "    "),
            id="context-manager-goes-on-after-yield",
        ),
        pytest.param(
            _source(
                "try:\n    out.clear()\nexcept KeyError:\n"
                + indent(_PLAIN.replace("x.read()", "raise ValueError"), "    ")
            ),
            id="raise-in-a-handler",
        ),
    ],
)  # fmt: skip
def test_reports_without_a_fix(tmp_path: Path, source: str) -> None:
    findings = _analyze(tmp_path, source)
    assert [finding.fixes for finding in findings] == [()]
    assert _fixed(tmp_path, source) == source


@pytest.mark.parametrize(
    "change",
    [
        "contextlib.closing = contextlib.nullcontext",
        "other = contextlib\nother.closing = contextlib.nullcontext",
        "monkeypatch.setattr(contextlib, 'closing', contextlib.nullcontext)",
        "setattr(contextlib, 'closing', contextlib.nullcontext)",
        "delattr(contextlib, 'closing')",
        "patch.object(contextlib, 'closing', contextlib.nullcontext).start()",
        "patch('contextlib.closing', contextlib.nullcontext).start()",
        "patch('contextlib.closing.__exit__', contextlib.nullcontext.__exit__).start()",
        "monkeypatch.setattr(contextlib.closing, '__exit__', contextlib.nullcontext.__exit__)",
        "import contextlib as lib\nlib.closing = lib.nullcontext",
    ],
)
def test_does_not_trust_a_patched_contextlib_helper(tmp_path: Path, change: str) -> None:
    source = _source(f"{change}\n{_HANDLED}").replace(_IMPORTS, "import contextlib\n\n\n")
    [finding] = _analyze(tmp_path, source)
    assert finding.fixes == ()
    assert _fixed(tmp_path, source) == source


@pytest.mark.parametrize(
    "change",
    ["closing.__exit__ = nullcontext.__exit__", "monkeypatch.setattr(closing, '__exit__', nullcontext.__exit__)"],
)
def test_does_not_trust_a_patched_exit(tmp_path: Path, change: str) -> None:
    source = _source(f"{change}\n{_HANDLED}").replace("aclosing, closing", "closing, nullcontext")
    [finding] = _analyze(tmp_path, source)
    assert finding.fixes == ()


@pytest.mark.parametrize(
    ("imports", "opened", "advice"),
    [
        ("import httpx", "httpx.Client(timeout=1)", "with httpx.Client(...) as x:"),
        ("from zipfile import ZipFile", "ZipFile(host)", "with ZipFile(...) as x:"),
        ("from livekit import api", "api.LiveKitAPI()", "async with api.LiveKitAPI(...) as x:"),
        ("import httpx", "httpx.AsyncClient()", "async with httpx.AsyncClient(...) as x:"),
        ("import tarfile", "tarfile.open(host)", "with tarfile.open(...) as x:"),
        ("import os", "open(host)", "with open(...) as x:"),
        ("from contextlib import AsyncExitStack", "AsyncExitStack()", "async with AsyncExitStack(...) as x:"),
    ],
)
def test_names_the_own_with_of_a_known_class(tmp_path: Path, imports: str, opened: str, advice: str) -> None:
    close = "await x.aclose()" if advice.startswith("async") else "x.close()"
    source = f"{imports}\n{_source(_PLAIN.replace('open_it(host)', opened).replace('x.close()', close))}"
    [finding] = _analyze(tmp_path, source)
    assert f"`{advice}`" in finding.message
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_source(_PLAIN.replace("x.read()", "x = open_it(x)")), id="bound-again"),
        pytest.param(_source(_PLAIN.replace("x.read()", "del x")), id="deleted"),
        pytest.param(_source("global x\n" + _PLAIN), id="global"),
        pytest.param(_source("def swap():\n    nonlocal x\n    x = 1\n" + _PLAIN), id="nonlocal-elsewhere"),
        pytest.param(_source(_HANDLED.replace("OSError:", "OSError as x:")), id="except-target"),
        pytest.param(_source(_HANDLED.replace("pass", "x = other()")), id="handler-rebinds"),
        pytest.param(_source(_HANDLED.replace("finally", "else:\n    del x\nfinally")), id="else-deletes"),
        pytest.param(_source(_HANDLED.replace("except", "except*")), id="exception-group"),
        pytest.param(_IMPORTS + _HANDLED.replace("pass", "globals()['x'] = other()"), id="module-resource-rebound"),
        pytest.param(
            "from builtins import locals as bindings\n" + _source(_HANDLED.replace("x.read()", "bindings()['x']")),
            id="resource-visible-only-through-locals-alias",
        ),
        pytest.param(_source(_PLAIN.replace("x.close()", "x.close()\n    out.close()")), id="more-in-finally"),
        pytest.param(_source(_PLAIN.replace("x.close()", "x.close(1)")), id="argument"),
        pytest.param(_source(_PLAIN.replace("x.close()", "x.close(wait=1)")), id="keyword"),
        pytest.param(_source(_PLAIN.replace("x.close()", "y.close()")), id="another-name"),
        pytest.param(_source(_PLAIN.replace("x.close()", "x.y.close()")), id="attribute-of-the-name"),
        pytest.param(_source(_PLAIN.replace("x.close()", "await x.close()")), id="awaited-close"),
        pytest.param(_source(_PLAIN.replace("x.close()", "x.aclose()")), id="aclose-not-awaited"),
        pytest.param(_source(_PLAIN.replace("x.close()", "x.shutdown()")), id="shutdown"),
        pytest.param(_source(_PLAIN.replace("\ntry", "\nout.append(x)\ntry")), id="statement-between"),
        pytest.param(_source(_PLAIN.replace("x =", "x = y =")), id="two-targets"),
        pytest.param(_source(_PLAIN.replace("x =", "self.x =")), id="attribute"),
        pytest.param(_source(_PLAIN.replace("open_it(host)", "yield")), id="sent-value"),
        pytest.param(_source(_PLAIN.replace("x.read()", "yield x")), id="async-generator"),
        pytest.param(
            _source(_PLAIN.replace("x.read()", "yield x"), header="@cache\nasync def run(host):"),
            id="decorated-async-generator",
        ),
        pytest.param(
            _source(_PLAIN.replace("(host)", "(host)  # sarj-noqa: SARJ819 -- the reader outlives it")), id="suppressed"
        ),
    ],
)  # fmt: skip
def test_keeps_other_shapes(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(("resource", "alias"), [("__x", "_Reader__x"), ("_Reader__x", "__x")])
def test_handler_replaces_the_same_private_resource(tmp_path: Path, resource: str, alias: str) -> None:
    body = _HANDLED.replace("x =", f"{resource} =").replace("x.", f"{resource}.").replace("pass", f"{alias} = other()")
    source = _IMPORTS + "class Reader:\n    def read(self, host):\n" + indent(body, "        ")
    assert _analyze(tmp_path, source) == []


def test_nested_handler_edits_converge(tmp_path: Path) -> None:
    inner = "y = other()\ntry:\n    y.read()\nexcept OSError:\n    pass\nfinally:\n    y.close()\n"
    source = _source(_HANDLED.replace("    pass\n", indent(inner, "    ")))
    fixed = _fixed(tmp_path, source)
    assert fixed == _source("""\
        with closing(open_it(host)) as x:
            try:
                x.read()
            except OSError:
                with closing(other()) as y:
                    try:
                        y.read()
                    except OSError:
                        pass
        """)
    assert _fixed(tmp_path, fixed) == fixed


def test_keeps_handlers_inside_the_lifetime_even_for_files(tmp_path: Path) -> None:
    [finding] = _analyze(tmp_path, _source(_HANDLED.replace("open_it(host)", "open(host)")))
    assert "with contextlib.closing(...) as x:" in finding.message
    assert "handlers" in finding.message
    assert finding.fixes == ()


def test_indents_handler_with_tabs(tmp_path: Path) -> None:
    source = _source(_HANDLED).replace("    ", "\t")
    fixed = _fixed(tmp_path, source)
    assert "\t\ttry:\n\t\t\tx.read()\n\t\texcept OSError:\n\t\t\tpass" in fixed


@pytest.mark.parametrize("tail", ["x.retry()", "pass\nelse:\n    x.commit()"])
def test_keeps_a_name_read_only_after_the_try_body(tmp_path: Path, tail: str) -> None:
    source = _source(_HANDLED.replace("x.read()", "out.clear()").replace("pass", tail))
    assert "with closing(open_it(host)) as x:" in _fixed(tmp_path, source)


@pytest.mark.parametrize(
    "header",
    [
        "def run(host):",
        "@pytest.fixture\nasync def run(host):",
        "@pytest_asyncio.fixture(scope='session')\nasync def run(host):",
        "@contextlib.asynccontextmanager\nasync def run(host):",
    ],
)
def test_rewrites_a_yield_that_is_resumed(tmp_path: Path, header: str) -> None:
    before = _source(_PLAIN.replace("x.read()", "yield x"), header=header)
    assert _fixed(tmp_path, before) == _source("with closing(open_it(host)) as x:\n    yield x\n", header=header)


def test_a_generator_inside_the_block_is_not_the_async_generator(tmp_path: Path) -> None:
    source = _source(_PLAIN.replace("x.read()", "def items():\n        yield x\n    out.extend(items())"))
    assert "with closing(open_it(host)) as x:\n        def items():" in _fixed(tmp_path, source)


@pytest.mark.parametrize("later", ["x += 1", "return locals()['x']"])
def test_keeps_a_name_that_is_read_in_another_way(tmp_path: Path, later: str) -> None:
    source = _source(_PLAIN.replace("x.read()", "out.clear()") + later + "\n")
    assert "with closing(open_it(host)) as x:" in _fixed(tmp_path, source)


def test_reads_module_level_code(tmp_path: Path) -> None:
    source = "import contextlib\n\nx = open_it()\ntry:\n    print()\nfinally:\n    x.close()"
    assert _fixed(tmp_path, source) == "import contextlib\n\nwith contextlib.closing(open_it()) as x:\n    print()"


def test_keeps_aclose_for_python_without_aclosing(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\nversion = "1"\nrequires-python = ">=3.9"\n')
    assert _analyze(tmp_path, _source(_PLAIN)) != []
    assert _analyze(tmp_path, _source(_PLAIN.replace("x.close()", "await x.aclose()"))) == []


class _Resource:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    def close(self) -> None:
        self.log.append("closed")

    async def aclose(self) -> None:
        await asyncio.sleep(0)
        self.log.append("closed")


def _log_of_both(root: Path, body: str, *, header: str, driver: str) -> list[str]:
    before = _source(body, header=header)
    after = _fixed(root, before)
    assert "finally" not in after
    log = _log(before + dedent(driver))
    assert _log(after + dedent(driver)) == log
    return log


def _log(source: str) -> list[str]:
    log: list[str] = []
    exec(source, {"asyncio": asyncio, "log": log, "host": _Resource(log)})  # ruff: ignore[exec] -- The test runs its own generated sources to compare them.
    return log


@pytest.mark.parametrize("inside", ["log.append('used')", "return log.append('used')", "raise ValueError('failed')"])
def test_the_fixed_block_runs_the_same(tmp_path: Path, inside: str) -> None:
    body = f"x = host\ntry:\n    x.log.append('open')\n    {inside}\nfinally:\n    x.close()\nlog.append('after')\n"
    driver = """
        try:
            run(host)
        except ValueError as failure:
            log.append(str(failure))
    """
    assert "closed" in _log_of_both(tmp_path, body, header="def run(host):", driver=driver)


def test_only_errors_in_the_body_reach_the_handler(tmp_path: Path) -> None:
    body = """\
        x = open_it()
        try:
            x.read()
        except OSError:
            log.append("handled")
        finally:
            x.close()
    """
    driver = """
        class Broken:
            def __init__(self):
                if opening:
                    raise OSError("open")

            def read(self):
                raise OSError("read")

            def close(self):
                raise OSError("close")

        for opening in (True, False):
            try:
                run(Broken)
            except OSError as error:
                log.append(str(error))
    """
    assert _log_of_both(tmp_path, body, header="def run(open_it):", driver=driver) == ["open", "handled", "close"]


def test_the_fixed_generator_closes_when_abandoned(tmp_path: Path) -> None:
    body = "x = host\ntry:\n    yield x\nfinally:\n    x.close()\n"
    driver = """
        generator = run(host)
        next(generator)
        log.append("suspended")
        generator.close()
    """
    assert _log_of_both(tmp_path, body, header="def run(host):", driver=driver) == ["suspended", "closed"]


def test_the_fixed_block_closes_when_cancelled(tmp_path: Path) -> None:
    body = "x = host\ntry:\n    x.log.append('open')\n    await asyncio.sleep(60)\nfinally:\n    await x.aclose()\n"
    driver = """
        try:
            asyncio.run(asyncio.wait_for(run(host), 0.01))
        except TimeoutError:
            log.append("cancelled")
    """
    assert _log_of_both(tmp_path, body, header="async def run(host):", driver=driver) == ["open", "closed", "cancelled"]


def test_does_not_use_an_import_below_the_function(tmp_path: Path) -> None:
    source = (
        "def read(host):\n    reader = connect(host)\n    try:\n        return reader.read()\n"
        "    finally:\n        reader.close()\n\n\nFIRST = read('a')\n"
    )
    late_name = f"{source}from contextlib import closing\n"
    assert _fixed(tmp_path, late_name) == late_name
    fixed = _fixed(tmp_path, f"{source}import contextlib\n")
    assert fixed.startswith("from contextlib import closing\n")
    assert "with closing(connect(host)) as reader:" in fixed


def test_fixes_a_context_manager_that_ends_with_its_yield(tmp_path: Path) -> None:
    header = "from contextlib import closing, contextmanager\n\n\n@contextmanager\ndef run(host):\n"
    source = header + indent(_PLAIN.replace("x.read()", "yield x"), "    ")
    assert _fixed(tmp_path, source) == f"{header}    with closing(open_it(host)) as x:\n        yield x\n"


def test_nested_blocks_without_the_returned_value_stay(tmp_path: Path) -> None:
    inner = _PLAIN.replace("x", "y")
    source = _source("if out:\n    return 1\n" + _PLAIN.replace("    x.read()\n", indent(inner, "    ")))
    assert [finding.fixes for finding in _analyze(tmp_path, source)] == [(), ()]


def test_reads_a_long_chain_that_always_returns(tmp_path: Path) -> None:
    arms = "".join(f"    {'elif' if arm else 'if'} host == {arm}:\n        return {arm}\n" for arm in range(1200))
    source = _source(_PLAIN.replace("    x.read()\n", f"{arms}    else:\n        return x\n"))
    assert [len(finding.fixes) for finding in _analyze(tmp_path, source)] == [1]
