from pathlib import Path

import pytest

from sarj_python_lint.rules.require_tenacity_reraise import RequireTenacityReraise


_PATH = Path("app/client.py")
_NAMES = (
    "AsyncRetrying, Retrying, retry, retry_all, retry_any, retry_if_exception_type, retry_if_not_result, "
    "retry_if_result, stop_after_attempt, stop_never, wait_fixed"
)


def _module(source: str) -> str:
    return f"import tenacity\nfrom tenacity import {_NAMES}\n\n{source}\n"


_REPORTED = {
    "async-policy": "policy = AsyncRetrying(stop=stop_after_attempt(3))",
    "sync-policy": "policy = Retrying(stop=stop_after_attempt(3), wait=wait_fixed(1))",
    "module-name": "policy = tenacity.AsyncRetrying(stop=tenacity.stop_after_attempt(3))",
    "decorator": "@retry(stop=stop_after_attempt(3))\ndef read():\n    return fetch()",
    "loop": "for attempt in Retrying(stop=stop_after_attempt(3)):\n    with attempt:\n        fetch()",
    "injected-stop": "def policy(stop):\n    return AsyncRetrying(stop=stop)",
    "imported-condition": "policy = AsyncRetrying(stop=stop_after_attempt(3), retry=safe_to_resend)",
    "errors-or-results": (
        "policy = Retrying(stop=stop_after_attempt(3), retry=retry_if_result(bool) | retry_if_exception_type(OSError))"
    ),
    "wrapped": "read = AsyncRetrying(stop=stop_after_attempt(3)).wraps(fetch)",
    "other-handler": (
        "policy = Retrying(stop=stop_after_attempt(3))\ntry:\n    policy(fetch)\nexcept (OSError, ValueError):\n    pass"
    ),
    "bare-handler": "policy = Retrying(stop=stop_after_attempt(3))\ntry:\n    policy(fetch)\nexcept:\n    raise",
    "any-error-or-result": (
        "policy = Retrying(stop=stop_after_attempt(3), retry=retry_any(retry_if_result(bool), retry_if_exception_type()))"
    ),
    "other-retry-error": (
        "import other\n\npolicy = Retrying(stop=stop_after_attempt(3))\ntry:\n    policy(fetch)\n"
        "except other.RetryError:\n    pass"
    ),
    "copied-without-reraise": "policy = Retrying(stop=stop_after_attempt(3)).copy(wait=wait_fixed(1))",
}

_SILENT = {
    "reraised": "policy = AsyncRetrying(stop=stop_after_attempt(3), reraise=True)",
    "kept-on-purpose": "policy = AsyncRetrying(stop=stop_after_attempt(3), reraise=False)",
    "chosen-by-caller": "def policy(reraise):\n    return Retrying(stop=stop_after_attempt(3), reraise=reraise)",
    "fallback": "policy = Retrying(stop=stop_after_attempt(3), retry_error_callback=give_up)",
    "own-error": "policy = Retrying(stop=stop_after_attempt(3), retry_error_cls=Unreachable)",
    "expanded-options": "policy = Retrying(stop=stop_after_attempt(3), **options)",
    "never-stops": "policy = Retrying(wait=wait_fixed(1))",
    "never-stops-by-name": "policy = Retrying(stop=stop_never)",
    "results-only": "policy = Retrying(stop=stop_after_attempt(3), retry=retry_if_result(bool))",
    "two-results": (
        "policy = Retrying(stop=stop_after_attempt(3), retry=retry_if_result(bool) | tenacity.retry_if_not_result(bool))"
    ),
    "handled": (
        "policy = Retrying(stop=stop_after_attempt(3))\ntry:\n    policy(fetch)\n"
        "except (OSError, tenacity.RetryError):\n    pass"
    ),
    "combined-results": (
        "policy = Retrying(stop=stop_after_attempt(3), retry=retry_all(retry_if_result(bool), retry_if_result(len)))"
    ),
    "suppressed-error": (
        "import contextlib\n\npolicy = Retrying(stop=stop_after_attempt(3))\n"
        "with contextlib.suppress(tenacity.RetryError):\n    policy(fetch)"
    ),
    "locally-imported-error": (
        "policy = Retrying(stop=stop_after_attempt(3))\n\n\ndef read():\n    from tenacity import RetryError\n\n"
        "    try:\n        policy(fetch)\n    except RetryError:\n        pass"
    ),
    "copied-with-callback": (
        "policy = Retrying(stop=stop_after_attempt(3))\nquiet = policy.copy(retry_error_callback=give_up)"
    ),
    "copied-with-reraise": "policy = Retrying(stop=stop_after_attempt(3))\nstrict = policy.copy(reraise=True)",
    "other-library": "import other\n\npolicy = other.retry(stop=stop_after_attempt(3))",
    "shadowed": "def retry(stop):\n    return stop\n\n\npolicy = retry(stop=3)",
    "suppressed": "policy = Retrying(stop=stop_after_attempt(3))  # sarj-noqa: SARJ877 - callers expect it",
}


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _REPORTED.items()])
def test_reports_a_policy_that_hides_the_last_error(source: str) -> None:
    [finding] = RequireTenacityReraise().check(_PATH, _module(source))
    assert finding.code == "SARJ877"
    assert "reraise=True" in finding.message


@pytest.mark.parametrize("source", [pytest.param(source, id=name) for name, source in _SILENT.items()])
def test_leaves_other_policies_alone(source: str) -> None:
    assert RequireTenacityReraise().check(_PATH, _module(source)) == []


@pytest.mark.parametrize("path", ["tests/test_client.py", "app/tests/client.py", "conftest.py"])
def test_skips_test_files(path: str) -> None:
    source = _module(_REPORTED["async-policy"])
    assert RequireTenacityReraise().check(Path(path), source) == []


def test_reports_every_policy_in_order() -> None:
    source = _module(f"{_REPORTED['sync-policy']}\n{_REPORTED['module-name']}")
    assert [finding.line for finding in RequireTenacityReraise().check(_PATH, source)] == [4, 5]


def test_accepts_a_very_long_condition() -> None:
    condition = " | ".join(["retry_if_result(bool)"] * 3000)
    assert RequireTenacityReraise().check(_PATH, _module(f"policy = Retrying(stop=3, retry={condition})")) == []
