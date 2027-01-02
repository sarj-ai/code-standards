from __future__ import annotations

from pathlib import Path

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_raw_redirect_target_check import NoRawRedirectTargetCheck


_PATH = Path("app/login.py")
_HEADER = "from urllib.parse import urlparse, urlsplit\nfrom starlette.responses import RedirectResponse\n"


@pytest.mark.parametrize(
    ("body", "lines"),
    [
        pytest.param(
            "def finish(target: str):\n"
            "    if target.startswith('/'):\n"
            "        return RedirectResponse(target)\n"
            "    return RedirectResponse('/')\n",
            [5],
            id="startswith-slash",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if not target.startswith(('/', 'https://app.example')):\n"
            "        target = '/'\n"
            "    return RedirectResponse(url=f'{target}?done=1')\n",
            [6],
            id="tuple-prefix-and-fstring",
        ),
        pytest.param(
            "def finish(target: str, host: str):\n"
            "    if urlparse(target).netloc not in ('', host):\n"
            "        target = '/'\n"
            "    return RedirectResponse(target + '#top')\n",
            [6],
            id="inline-netloc",
        ),
        pytest.param(
            "def finish(target: str, host: str, response):\n"
            "    parts = urlsplit(target)\n"
            "    if parts.netloc == host:\n"
            "        response.headers['Location'] = target\n"
            "    return response\n",
            [6],
            id="bound-netloc-location-header",
        ),
        pytest.param(
            "from flask import redirect\n"
            "def finish(target: str):\n"
            "    if not target.startswith('/'):\n"
            "        target = '/'\n"
            "    return redirect(target)\n",
            [7],
            id="framework-redirect",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if target.startswith('/') and not target.startswith('//'):\n"
            "        return RedirectResponse(target)\n",
            [5],
            id="double-slash-rejected-but-backslash-passes",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if not target.startswith('/') or '\\\\' in target:\n"
            "        target = '/'\n"
            "    return RedirectResponse(target)\n",
            [6],
            id="backslash-rejected-but-double-slash-passes",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if urlparse(target).netloc:\n"
            "        target = '/'\n"
            "    return RedirectResponse(target)\n",
            [6],
            id="netloc-truthiness",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    parts = urlsplit(target)\n"
            "    if not parts.netloc and parts.path:\n"
            "        return RedirectResponse(target)\n",
            [6],
            id="negated-bound-netloc",
        ),
        pytest.param(
            "def finish(target: str):\n    return RedirectResponse(target if target.startswith('/') else '/')\n",
            [4],
            id="conditional-expression-target",
        ),
        pytest.param(
            "def finish(target: str):\n    if target.startswith('/'):\n        return RedirectResponse(str(target))\n",
            [5],
            id="str-wrapped-target",
        ),
        pytest.param(
            "from starlette.responses import Response\n"
            "def finish(target: str):\n"
            "    if target.startswith('/'):\n"
            "        return Response(status_code=302, headers={'Location': target})\n",
            [6],
            id="location-header-dict",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if target.strip().startswith('/'):\n"
            "        return RedirectResponse(target)\n",
            [5],
            id="strip-startswith",
        ),
        pytest.param(
            "def finish(target: str):\n    if target and target[0] == '/':\n        return RedirectResponse(target)\n",
            [5],
            id="index-zero-slash",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if '/' != target.strip()[:1]:\n"
            "        target = '/'\n"
            "    return RedirectResponse(target)\n",
            [6],
            id="slice-prefix-slash",
        ),
        pytest.param(
            "def finish(target: str, host: str):\n"
            "    if urlparse(target).hostname == host:\n"
            "        return RedirectResponse(target)\n",
            [5],
            id="inline-hostname",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    parts = urlsplit(target)\n"
            "    if not parts.hostname:\n"
            "        return RedirectResponse(target)\n",
            [6],
            id="bound-hostname-truthiness",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    parts: object = urlparse(target)\n"
            "    if not parts.netloc:\n"
            "        return RedirectResponse(target)\n",
            [6],
            id="annassign-urlparse",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if not (parts := urlparse(target)).netloc:\n"
            "        return RedirectResponse(target)\n",
            [5],
            id="walrus-urlparse",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if urlparse(url=target.strip()).hostname:\n"
            "        target = '/'\n"
            "    return RedirectResponse(target)\n",
            [6],
            id="keyword-url-strip-hostname",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    host = urlparse(target).netloc\n"
            "    if not host:\n"
            "        return RedirectResponse(target)\n",
            [6],
            id="bound-authority-var-tested",
        ),
        pytest.param(
            "def finish(next_url: str):\n"
            "    if not next_url.startswith('/'):\n"
            "        return RedirectResponse('/')\n"
            "    target = next_url\n"
            "    return RedirectResponse(target)\n",
            [7],
            id="forward-alias-copy",
        ),
        pytest.param(
            "def finish(next_url: str):\n"
            "    cleaned = next_url.strip()\n"
            "    if cleaned.startswith('/'):\n"
            "        return RedirectResponse(next_url)\n",
            [6],
            id="backward-alias-strip",
        ),
        pytest.param(
            "def finish(next_url: str):\n"
            "    target = next_url if next_url.startswith('/') else '/'\n"
            "    return RedirectResponse(target)\n",
            [5],
            id="conditional-alias-copy",
        ),
        pytest.param(
            "def finish(target: str, response):\n"
            "    if target.startswith('/'):\n"
            "        response.headers.append('Location', target)\n",
            [5],
            id="headers-append-location",
        ),
        pytest.param(
            "def finish(target: str, response):\n"
            "    if target.startswith('/'):\n"
            "        response.headers.setdefault('Location', target)\n",
            [5],
            id="headers-setdefault-location",
        ),
        pytest.param(
            "def finish(target: str, response):\n"
            "    if target.startswith('/'):\n"
            "        response.headers.update(Location=target)\n",
            [5],
            id="headers-update-location-kwarg",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if target.startswith('/'):\n"
            "        return RedirectResponse(target.strip() or '/')\n",
            [5],
            id="strip-or-fallback-sink",
        ),
    ],
)
def test_reports_raw_checks(body: str, lines: list[int]) -> None:
    diagnostics = NoRawRedirectTargetCheck().check(_PATH, _HEADER + body)

    assert [issue.line for issue in diagnostics] == lines
    assert all(issue.severity is Severity.ERROR and not issue.fixes for issue in diagnostics)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "def finish(target: str):\n"
            "    if target and target[0] == '/' and target[:2] != '//' and '\\\\' not in target:\n"
            "        return RedirectResponse(target)\n",
            id="hardened-slice-and-backslash",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if target and target[0] == '/' and target[1:2] != '/' and '\\\\' not in target:\n"
            "        return RedirectResponse(target)\n",
            id="hardened-second-char-and-backslash",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    cleaned = target.strip()\n"
            "    if cleaned.startswith('/') and not target.startswith('//') and '\\\\' not in cleaned:\n"
            "        return RedirectResponse(cleaned)\n",
            id="hardening-across-alias-group",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    host = urlparse(target).hostname\n"
            "    return RedirectResponse(target, headers={'X-Host': host or ''})\n",
            id="hostname-read-outside-a-test",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if target.startswith('/'):\n"
            "        safe = safe_redirect_target(target)\n"
            "        return RedirectResponse(safe)\n",
            id="helper-breaks-alias",
        ),
        pytest.param(
            "def finish(path: str, origin: str):\n"
            "    if path.startswith('/'):\n"
            "        dest = f'{origin}{path}'\n"
            "        return RedirectResponse(dest)\n",
            id="origin-prefixed-alias",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if not target.startswith('/') or target.startswith('//') or '\\\\' in target:\n"
            "        target = '/'\n"
            "    return RedirectResponse(target)\n",
            id="hardened-in-function",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if not target.startswith('/') or target.startswith(('//', '/\\\\')):\n"
            "        target = '/'\n"
            "    return RedirectResponse(target)\n",
            id="hardened-by-tuple-prefix",
        ),
        pytest.param(
            "def finish(target: str, host: str):\n"
            "    netloc = urlparse(target).netloc\n"
            "    return RedirectResponse(target, headers={'X-Host': netloc})\n",
            id="netloc-read-outside-a-test",
        ),
        pytest.param(
            "def finish(target: str):\n    return RedirectResponse(safe_redirect_target(target))\n",
            id="shared-helper",
        ),
        pytest.param(
            "def finish(path: str, origin: str):\n"
            "    if path.startswith('/'):\n"
            "        return RedirectResponse(f'{origin}{path}')\n",
            id="fixed-origin-prefix-is-a-different-name",
        ),
        pytest.param(
            "def finish(path: str):\n"
            "    if path.startswith('/'):\n"
            "        return RedirectResponse(f'https://app.example{path}')\n",
            id="literal-origin-prefix",
        ),
        pytest.param(
            "def is_local(target: str) -> bool:\n    return target.startswith('/')\n", id="check-without-redirect"
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    def check():\n"
            "        return target.startswith('/')\n"
            "    return RedirectResponse(target)\n",
            id="check-in-nested-function",
        ),
        pytest.param(
            "def finish(target: str):\n"
            "    if target.startswith('/'):\n"
            f"        return RedirectResponse(target)  # sarj-noqa: {NoRawRedirectTargetCheck.code} -- fixed table\n",
            id="suppressed",
        ),
    ],
)
def test_near_misses(body: str) -> None:
    assert not NoRawRedirectTargetCheck().check(_PATH, _HEADER + body)


@pytest.mark.parametrize(("path", "prefix"), [("tests/test_login.py", ""), ("app/login.py", "# @generated\n")])
def test_file_exclusions(path: str, prefix: str) -> None:
    source = prefix + _HEADER + "def finish(t: str):\n    if t.startswith('/'):\n        return RedirectResponse(t)\n"

    assert not NoRawRedirectTargetCheck().check(Path(path), source)
