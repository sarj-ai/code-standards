from textwrap import dedent, indent
from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_trailing_bare_return import NoTrailingBareReturn


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_RETURN: Final = "        return\n"
_TRY: Final = (
    "def notify(user, outbox):\n"
    "    try:\n"
    "        outbox.append(user)\n"
    "        return\n"
    "    except ValueError:\n"
    "        outbox.clear()\n"
)
_HANDLER: Final = (
    "def notify(user, outbox):\n"
    "    try:\n"
    "        outbox.append(user)\n"
    "    except ValueError:\n"
    "        outbox.clear()\n"
    "        return\n"
    "    finally:\n"
    "        outbox.sort()\n"
)
_IF: Final = "def notify(user, outbox):\n    if user:\n        outbox.append(user)\n        return\n"
_ELSE: Final = (
    "def notify(user, outbox):\n"
    "    if user:\n"
    "        outbox.append(user)\n"
    "    else:\n"
    "        outbox.clear()\n"
    "        return\n"
)
_TRY_ELSE: Final = (
    "def notify(user, outbox):\n"
    "    try:\n"
    "        outbox.append(user)\n"
    "    except ValueError:\n"
    "        outbox.clear()\n"
    "    else:\n"
    "        outbox.sort()\n"
    "        return\n"
)
_WITH: Final = "def notify(user, outbox, lock):\n    with lock:\n        outbox.append(user)\n        return\n"
_NESTED: Final = (
    "async def notify(user, outbox, lock):\n"
    "    async with lock:\n"
    "        if user:\n"
    "            outbox.append(user)\n"
    "            return\n"
)
_METHOD: Final = (
    "class Outbox:\n"
    "    def notify(self, user):\n"
    "        if user:\n"
    '            self.users.append("نعم")\n'
    "            return\n"
)


def _analyze(root: Path, source: str) -> list[Diagnostic]:
    target = root / "notify.py"
    target.write_text(source, encoding="utf-8", newline="")
    return analyze([NoTrailingBareReturn.id], [target])


def _without_return(source: str, indent: str = "        ") -> str:
    return source.replace(f"{indent}return\n", "")


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(_TRY, _without_return(_TRY), id="try-body"),
        pytest.param(_HANDLER, _without_return(_HANDLER), id="handler-before-finally"),
        pytest.param(_IF, _without_return(_IF), id="if"),
        pytest.param(_ELSE, _without_return(_ELSE), id="else"),
        pytest.param(_TRY_ELSE, _without_return(_TRY_ELSE), id="else-of-a-try"),
        pytest.param(_WITH, _without_return(_WITH), id="with"),
        pytest.param(
            _TRY.replace("    except ValueError:", "    finally:"),
            _without_return(_TRY).replace("    except ValueError:", "    finally:"),
            id="try-body-before-finally",
        ),
        pytest.param(_NESTED, _without_return(_NESTED, "            "), id="if-in-async-with"),
        pytest.param(_METHOD, _without_return(_METHOD, "            "), id="method-with-arabic-text"),
        pytest.param(_TRY.replace("\n", "\r\n"), _without_return(_TRY).replace("\n", "\r\n"), id="crlf"),
        pytest.param(_TRY.replace("\n", "\r"), _without_return(_TRY).replace("\n", "\r"), id="cr"),
        pytest.param(_IF.replace("\n", "\r"), _without_return(_IF).replace("\n", "\r"), id="cr-at-the-end-of-the-file"),
        pytest.param(
            _IF + "\n\ndef later():\n    pass",
            _without_return(_IF) + "\n\ndef later():\n    pass",
            id="file-without-final-line-end",
        ),
        pytest.param(
            _IF.replace(
                "outbox.append(user)\n", "async def later():\n            return user\n        outbox.append(later)\n"
            ),
            _without_return(_IF).replace(
                "outbox.append(user)\n", "async def later():\n            return user\n        outbox.append(later)\n"
            ),
            id="value-returned-by-an-inner-coroutine",
        ),
        pytest.param(_TRY.replace(_RETURN, "\n        \n" + _RETURN), _without_return(_TRY), id="blank-lines-above"),
        pytest.param(_IF.replace(_RETURN, "        return  \n"), _without_return(_IF), id="trailing-spaces"),
        pytest.param(
            _IF.replace("outbox.append(user)\n", "outbox.append(\n            user\n        )  # kept\n"),
            _without_return(_IF).replace(
                "outbox.append(user)\n", "outbox.append(\n            user\n        )  # kept\n"
            ),
            id="statement-above-spans-lines",
        ),
        pytest.param(
            _IF.replace(
                "outbox.append(user)\n", "def later():\n            return user\n        outbox.append(later)\n"
            ),
            _without_return(_IF).replace(
                "outbox.append(user)\n", "def later():\n            return user\n        outbox.append(later)\n"
            ),
            id="value-returned-by-an-inner-function",
        ),
        pytest.param(
            _IF.replace("outbox.append(user)\n", "outbox.append(lambda: user)\n        yield user\n"),
            _without_return(_IF).replace("outbox.append(user)\n", "outbox.append(lambda: user)\n        yield user\n"),
            id="generator",
        ),
    ],
)
def test_deletes_the_return(tmp_path: Path, before: str, after: str) -> None:
    [finding] = _analyze(tmp_path, before)
    assert (finding.code, finding.severity) == ("SARJ814", Severity.WARNING)
    assert apply_fixes(before, finding.fixes) == after
    assert _analyze(tmp_path, after) == []


def test_reports_every_closing_block(tmp_path: Path) -> None:
    source = _HANDLER.replace("        outbox.append(user)\n", "        outbox.append(user)\n        return\n").replace(
        "    finally:\n        outbox.sort()\n", "    except KeyError:\n        outbox.sort()\n        return\n"
    )
    findings = _analyze(tmp_path, source)
    assert [(finding.line, finding.col) for finding in findings] == [(4, 9), (7, 9), (10, 9)]
    assert apply_fixes(source, [fix for finding in findings for fix in finding.fixes]) == source.replace(_RETURN, "")


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_IF + "    outbox.clear()\n", id="code-after-the-block"),
        pytest.param(_NESTED + "        outbox.clear()\n", id="code-after-an-outer-block"),
        pytest.param(_TRY + "    else:\n        outbox.sort()\n", id="try-body-with-an-else"),
        pytest.param(
            _HANDLER.replace("        outbox.sort()\n", "        outbox.sort()\n        return\n").replace(
                "        outbox.clear()\n        return\n", "        outbox.clear()\n"
            ),
            id="finally",
        ),
        pytest.param(_IF.replace("    if user:", "    for user in outbox:"), id="for"),
        pytest.param(_IF.replace("    if user:", "    while user:"), id="while"),
        pytest.param(
            "def notify(user, outbox):\n    for item in outbox:\n        if item:\n            user(item)\n            return\n",
            id="if-in-a-loop",
        ),
        pytest.param(
            "def notify(user, outbox):\n    match user:\n        case str():\n            outbox.append(user)\n"
            "            return\n",
            id="match",
        ),
        pytest.param(
            _TRY.replace("except ValueError", "except* ValueError").replace(_RETURN, "")
            + "    else:\n        outbox.sort()\n        return\n",
            id="else-of-an-except-star",
        ),
        pytest.param(_WITH + "    outbox.clear()\n", id="code-after-a-with"),
        pytest.param(_TRY + "    outbox.clear()\n", id="code-after-a-try"),
        pytest.param(
            _TRY + "    else:\n        outbox.sort()\n    finally:\n        outbox.clear()\n",
            id="try-body-with-else-and-finally",
        ),
        pytest.param(
            _TRY.replace(
                "    except ValueError:\n        outbox.clear()\n",
                "    finally:\n        outbox.clear()\n        return\n",
            ).replace("        outbox.append(user)\n        return\n", "        outbox.append(user)\n"),
            id="finally-without-handlers",
        ),
        pytest.param(_TRY.replace("except ValueError", "except* ValueError"), id="body-of-an-except-star"),
        pytest.param(
            _IF.replace("    if user:", "    for item in outbox:\n        user(item)\n    else:"), id="else-of-a-for"
        ),
        pytest.param(
            _IF.replace("    if user:", "    while outbox:\n        outbox.pop()\n    else:"), id="else-of-a-while"
        ),
        pytest.param(
            _NESTED.replace("    async with lock:\n        if user:", "    async for item in lock:\n        if user:"),
            id="if-in-an-async-for",
        ),
        pytest.param(
            _IF.replace("    if user:", "    with outbox:\n        if outbox:\n            return user\n    if user:"),
            id="value-returned-inside-a-with",
        ),
        pytest.param(
            _IF.replace("    if user:", "    for item in outbox:\n        return item\n    if user:"),
            id="value-returned-inside-a-loop",
        ),
        pytest.param(
            _IF.replace(_RETURN, "        # the caller hangs up\n\n" + _RETURN), id="comment-and-blank-line-above"
        ),
        pytest.param(_IF.replace("outbox.append(user)\n", "outbox.append(user); \\\n"), id="line-continuation-above"),
        pytest.param("def notify(user, outbox):\n    outbox.append(user)\n    return\n", id="function-body"),
        pytest.param("def notify(user, outbox):\n    if user:\n        return\n", id="only-statement"),
        pytest.param(_IF.replace(_RETURN, "        return None\n"), id="return-none"),
        pytest.param(
            _IF.replace("    if user:", "    if outbox is None:\n        return user\n    if user:"),
            id="function-returns-a-value",
        ),
        pytest.param(_IF.replace(_RETURN, "        return  # the caller hangs up\n"), id="comment-on-the-line"),
        pytest.param(_IF.replace(_RETURN, "        # the caller hangs up\n" + _RETURN), id="comment-line-above"),
        pytest.param(_IF.replace("\n        return\n", "; return\n"), id="shares-its-line"),
        pytest.param(_IF.replace(_RETURN, "        return;\n"), id="semicolon"),
        pytest.param(_IF.removesuffix("\n"), id="no-line-end"),
        pytest.param(_IF.replace(_RETURN, "        raise\n"), id="raise"),
    ],
)
def test_keeps_other_returns(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def _function(body: str) -> str:
    return f"async def notify(user, outbox, lock):\n{indent(dedent(body), '    ')}"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("if user:\n    pass\n    return\n", id="lone-pass"),
        pytest.param("if user:\n    outbox.clear()\nelse:\n    ...\n    return\n", id="lone-ellipsis"),
        pytest.param("if user:\n    if lock:\n        outbox.clear()\n    return\n", id="if-in-if"),
        pytest.param(
            "if user:\n    outbox.sort()\nelse:\n    if lock:\n        outbox.clear()\n    return\n", id="if-in-else"
        ),
        pytest.param("with user:\n    with lock:\n        outbox.clear()\n    return\n", id="with-in-with"),
        pytest.param(
            "async with user:\n    async with lock:\n        outbox.clear()\n    return\n",
            id="async-with-in-async-with",
        ),
        pytest.param("try:\n    outbox.clear()\n    return\nexcept KeyError:\n    pass\n", id="one-line-try"),
        pytest.param("try:\n    outbox.clear()\nexcept KeyError:\n    pass\n    return\n", id="handler-that-passes"),
        pytest.param("if user:\n    lock = 1\n    return\nelse:\n    lock = 2\n", id="assignment-in-both-arms"),
        pytest.param("if outbox.size < user:\n    outbox.size = user\n    return\n", id="maximum"),
        pytest.param("if user in outbox:\n    del outbox[user]\n    return\n", id="guarded-delete"),
        pytest.param("if user in outbox:\n    outbox.remove(user)\n    return\n", id="guarded-remove"),
        pytest.param(
            "if user:\n    outbox.clear()\n    return\nelif lock:\n    outbox.clear()\n", id="arms-become-equal"
        ),
        pytest.param(
            "if user:\n    with lock:\n        outbox.clear()\n        return\n"
            "elif lock:\n    with lock:\n        outbox.clear()\n",
            id="nested-arms-become-equal",
        ),
        pytest.param(
            "if user:\n    outbox.append(\n        'a',\n        user,\n    )\n    return\n"
            'elif lock:\n    outbox.append("a", user)\n',
            id="arms-equal-in-another-layout",
        ),
        pytest.param("if user.startswith('v'):\n    user = user[1:]\n    return\n", id="prefix"),
    ],
)
def test_withholds_a_fix_that_ruff_would_report(tmp_path: Path, body: str) -> None:
    assert [finding.fixes for finding in _analyze(tmp_path, _function(body))] == [()]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("try:\n    if user:\n        outbox.clear()\n    return\nexcept KeyError:\n    pass\n", id="block-in-a-try"),
        pytest.param("if user:\n    if lock:\n        outbox.clear()\n    else:\n        outbox.sort()\n    return\n", id="inner-else"),
        pytest.param("if user:\n    if lock:\n        outbox.clear()\n    return\nelse:\n    outbox.sort()\n", id="outer-else"),
        pytest.param("with user:\n    async with lock:\n        outbox.clear()\n    return\n", id="with-of-the-other-kind"),
        pytest.param("try:\n    outbox.clear()\n    return\nexcept KeyError:\n    pass\nfinally:\n    outbox.sort()\n", id="try-with-finally"),
        pytest.param("if user:\n    lock = 1\n    return\nelse:\n    user = 2\n", id="other-names"),
        pytest.param("if outbox.size < user:\n    outbox.size = lock\n    return\n", id="other-value"),
        pytest.param("if user:\n    del outbox[user]\n    return\n", id="unguarded-delete"),
        pytest.param("if user:\n    outbox.clear()\n    return\nelif lock:\n    outbox.sort()\n", id="arms-stay-different"),
    ],
)  # fmt: skip
def test_fixes_what_stays_apart(tmp_path: Path, body: str) -> None:
    [finding] = _analyze(tmp_path, _function(body))
    assert apply_fixes(_function(body), finding.fixes) == _function(body.replace("    return\n", ""))


def test_reads_very_long_expressions(tmp_path: Path) -> None:
    total = " + ".join(["user"] * 900)
    body = f"if user < lock:\n    lock = {total}\n    return\nelif lock:\n    outbox.append({total})\n    return\n"
    assert len(_analyze(tmp_path, _function(body))) == 2
