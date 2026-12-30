from pathlib import Path

import pytest
from sarj_rule_contracts import EvaluationCase, ExpectedOutcome, Language

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.stale_docstring_parameter import StaleDocstringParameter


_BASE = '''\
def render_routes(routes, /, *, queue_slug):
    """Build the routing report.

    :param routes: Destinations in failover order.
    :param queue_name: Queue identifier for the heading.
    """
    return f"{queue_slug} -> {' / '.join(routes)}"
'''
_CURRENT = _BASE.replace("queue_name", "queue_slug")
_SINGLE = '''\
def queue_heading(queue_slug: str) -> str:
    """Label the queue in the shift handover.

    :param queue_name: Queue identifier from the routing table.
    """
    return queue_slug.title()
'''
_LITERAL_TYPE = '''\
def set_mode(mode: Literal["foo bar: baz"], strict: bool) -> None:
    """Configure mode.

    :param Literal["foo bar: baz"] mode: Mode value.
    :param bool strict: Strict checking.
    """
'''
_CASES = (
    EvaluationCase("sole-parameter", Language.PYTHON, _SINGLE, ExpectedOutcome.MATCH),
    EvaluationCase("current-sole-parameter", Language.PYTHON, _SINGLE.replace("queue_name", "queue_slug")),
    EvaluationCase(
        "sole-method-parameter",
        Language.PYTHON,
        '''\
class Router:
    def label(self, queue_slug: str) -> str:
        """Label a queue.

        :param queue_name: Queue identifier.
        """
        return queue_slug
''',
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "no-non-self-parameter",
        Language.PYTHON,
        '''\
class Router:
    def reset(self) -> None:
        """Reset router state.

        :param queue_name: Unused field on a zero-argument method.
        """
''',
    ),
    EvaluationCase(
        "staticmethod-stale",
        Language.PYTHON,
        '''\
class Router:
    @staticmethod
    def label(queue_slug: str) -> str:
        """Label a queue.

        :param queue_name: Queue identifier.
        """
        return queue_slug
''',
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "following-literal-block",
        Language.PYTHON,
        _BASE.replace(":param routes:", "Sample output::\n\n        [EU] Billing\n\n    :param routes:"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "inside-literal-block",
        Language.PYTHON,
        _CURRENT.replace(":param routes:", "Old syntax::\n\n        :param old: Removed.\n\n    :param routes:"),
    ),
    EvaluationCase(
        "indented-after-colon-intro",
        Language.PYTHON,
        '''\
def format_field(name: str) -> str:
    """Render a Sphinx parameter line:

        :param timeout: Seconds before aborting.
    """
    return name
''',
    ),
    EvaluationCase(
        "indented-after-rst-directive",
        Language.PYTHON,
        '''\
def format_field(name: str) -> str:
    """.. code-block:: rst

        :param timeout: Seconds before aborting.
    """
    return name
''',
    ),
    EvaluationCase(
        "first-line-literal-block",
        Language.PYTHON,
        _BASE.replace("Build the routing report.", "Sample output::"),
    ),
    EvaluationCase("renamed-keyword", Language.PYTHON, _BASE, ExpectedOutcome.MATCH),
    EvaluationCase("current-keyword", Language.PYTHON, _CURRENT),
    EvaluationCase(
        "typed-async",
        Language.PYTHON,
        "async " + _BASE.replace(":param queue_name:", ":param str queue_name:"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "generic-type",
        Language.PYTHON,
        _BASE.replace(":param queue_name:", ":param dict[str, int] queue_scores:"),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase("literal-type-with-colon-current", Language.PYTHON, _LITERAL_TYPE),
    EvaluationCase(
        "literal-type-with-colon-stale",
        Language.PYTHON,
        _LITERAL_TYPE.replace("mode: Mode value.", "mode_name: Mode value."),
        ExpectedOutcome.MATCH,
    ),
    EvaluationCase(
        "optional-modifier",
        Language.PYTHON,
        _CURRENT.replace(":param queue_slug:", ":param queue_slug, optional:"),
    ),
    EvaluationCase(
        "default-modifier",
        Language.PYTHON,
        _CURRENT.replace(":param queue_slug:", ":param queue_slug, default None:"),
    ),
    EvaluationCase(
        "parenthetical-type-note",
        Language.PYTHON,
        _CURRENT.replace(":param queue_slug:", ":param queue_slug (in ascii: str):"),
    ),
    EvaluationCase(
        "sphinx-role-in-description",
        Language.PYTHON,
        _CURRENT.replace("Queue identifier", "What :meth:`select` returns"),
    ),
    EvaluationCase("no-matching-sibling", Language.PYTHON, _BASE.replace(":param routes:", ":param paths:")),
    EvaluationCase("kwargs", Language.PYTHON, _BASE.replace("queue_slug):", "queue_slug, **options):")),
    EvaluationCase("varargs", Language.PYTHON, _BASE.replace("*,", "*rest,")),
    EvaluationCase("decorated", Language.PYTHON, "@route('/queues')\n" + _BASE),
    EvaluationCase(
        "http-request-fields",
        Language.PYTHON,
        _BASE.replace("render_routes(routes", "get(self, request, routes"),
    ),
    EvaluationCase("nested-field", Language.PYTHON, _BASE.replace(":param queue_name:", "    :param queue_name:")),
    EvaluationCase(
        "example-heading-with-trailing-space",
        Language.PYTHON,
        _CURRENT.replace(
            '"""\n    return',
            "\n    Examples: \n\n    :param demo: Example field syntax.\n    " + '"""\n    return',
        ),
    ),
    EvaluationCase(
        "markdown-example-heading",
        Language.PYTHON,
        _CURRENT.replace(
            '"""\n    return',
            "\n    ## Examples\n\n    :param demo: Example field syntax.\n    " + '"""\n    return',
        ),
    ),
    EvaluationCase(
        "code-fence",
        Language.PYTHON,
        _BASE.replace(":param routes:", "```rst\n    :param routes:").replace("heading.", "heading.\n    ```"),
    ),
    EvaluationCase("not-a-docstring", Language.PYTHON, _BASE.replace('"""Build', 'help_text = """Build')),
    EvaluationCase("generated", Language.PYTHON, "# @generated\n" + _BASE),
    EvaluationCase(
        "suppressed",
        Language.PYTHON,
        _BASE.replace("queue_slug):", "queue_slug):  # sarj-noqa: SARJ826 -- help describes external options"),
    ),
    EvaluationCase("malformed", Language.PYTHON, _BASE + "if ("),
)


@pytest.mark.parametrize("case", _CASES, ids=tuple(case.case_id for case in _CASES))
def test_labeled_cases(case: EvaluationCase) -> None:
    findings = StaleDocstringParameter().check(Path("app/routes.py"), case.source)
    expected: dict[ExpectedOutcome, list[Severity]] = {
        ExpectedOutcome.MATCH: [Severity.WARNING],
        ExpectedOutcome.NO_MATCH: [],
    }
    assert [finding.severity for finding in findings] == expected[case.expected]
    assert all(finding.fixes == () for finding in findings)


@pytest.mark.parametrize("field", ["param", "parameter", "arg", "argument", "keyword", "kwarg", "kwparam"])
def test_reports_stale_names_once_per_signature(field: str) -> None:
    source = '''\
class Job:
    @classmethod
    def run(cls, job_id, max_attempts):
        """Wait for completion.

        :param job_id: Job to monitor.
        :param maxAttempts: Maximum attempts.
        :param int delay: Time between retries.
        """
'''.replace(":param ", f":{field} ")
    findings = StaleDocstringParameter().check(Path("app/jobs.py"), source)
    assert [(item.line, item.col, item.code) for item in findings] == [(3, 5, "SARJ826")]
    assert "`delay`, `maxAttempts`" in findings[0].message
