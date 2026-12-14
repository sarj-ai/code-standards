from __future__ import annotations

from collections.abc import Set as AbstractSet
from typing import TYPE_CHECKING, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._suppression_comments import scan_comments_or_none
from sarj_python_lint.suppression_policy import PROTECTED_SUPPRESSION_CODES


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext


_PATH = "app/payload.py"
_BAD = (
    "def first(values: dict[str, int]) -> int | None:\n"
    '    return values.get("a")  # sarj-noqa: SARJ521 -- the vendor payload has no schema\n'
)
_GOOD = _BAD.replace("dict[str, int]) -> int | None", "dict) -> object")


@final
class NoUnusedSuppression(Rule):
    id = "no-unused-suppression"
    code = "SARJ709"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Delete sarj-noqa codes that suppress nothing on their line.",
        rationale=(
            "A `# sarj-noqa` code whose rule no longer reports that line is dead: it outlived a fix or a rule "
            "change, and it will silently hide the next real finding of that rule on the line."
        ),
        remediation="Delete the unused code from the comment, and the comment when no code remains.",
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Judges each code against the full default Python rule set of this run, even under a rule "
                "selection; a code is used when its rule's finding on that line was suppressed, including "
                "suppressions a rule checks itself."
            ),
            "Codes of other engines, retired or opt-in rules and protected suppression codes are not judged.",
        ),
        examples={
            "unused-code": RuleExample(
                title="The named rule reports nothing on the line",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "used-code": RuleExample(
                title="The comment suppresses the named rule's finding",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary
    _uses: frozenset[tuple[int, str]] = frozenset()
    _judged: frozenset[str] = frozenset()

    def judge(self, uses: AbstractSet[tuple[int, str]], judged: frozenset[str]) -> None:
        self._uses, self._judged = frozenset(uses), judged

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        return [
            Diagnostic(
                context.path,
                comment.line,
                comment.col,
                self.code,
                f"`# sarj-noqa: {code}` suppresses nothing on this line; delete {code} from the comment.",
                severity=Severity.ERROR,
            )
            for comment in scan_comments_or_none(context.source) or ()
            for code in sorted(context.suppressions.codes(comment.line))
            if code in self._judged
            and code not in PROTECTED_SUPPRESSION_CODES
            and code != self.code
            and (comment.line, code) not in self._uses
        ]
