from pathlib import Path
import re
from typing import final, override

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.linting.text_rules._markdown_prose import is_history, prose_blocks
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


_THIS_PULL_REQUEST = re.compile(
    r"\b(?i:this)\s+(?:PR|(?i:pull request|merge request))\b(?!\s*:|\s*\(?(?:https?://|#\d)|\s+(?i:template)\b)"
)
_INSTRUCTION_ABOUT_A_PULL_REQUEST = re.compile(r"\b(?:approve|does|if|merge)\s+$", re.IGNORECASE)
_CONDITION = re.compile(r"\b(?:if|once|until|when|while)\s+$", re.IGNORECASE)
_THIS_CHANGE = re.compile(
    r"\b(?P<subject>this\s+change)\s+(?:is\s+prepared\s+for\s+review\b|"
    r"is\s+not\s+(?:yet\s+)?(?:deployed|merged|released)(?=\s*(?:[.,;*]|$))|"
    r"prepares\s+an?\s+(?:\w+\s+)?(?:PR|pull\s+request)\b)",
    re.IGNORECASE,
)
_CANDIDATE = re.compile(r"\bthis\s+(?:PR|pull|merge|change)\b", re.IGNORECASE)
_REFERENT_PULL_REQUEST = re.compile(
    r"(?<!\bthis\s)\b(?:PRs?\b(?!\s+#|/)|(?:pull|merge)\s+requests?\b)",
    re.IGNORECASE,
)
_NUMBERED_PULL_REQUEST = re.compile(r"\bPR\s+#\d|/pull/\d")
_IGNORED = re.compile(
    r"(?P<ticks>`+)(?!`).*?(?<!`)(?P=ticks)(?!`)|<!--.*?-->|!?\[[^\]]*\](?:\([^)]*\)|\[[^\]]*\])|\"[^\"]*\"|“[^”]*”|"
    r"(?<!\*)\*(?:\*\*)?(?=\w)[^*]+[.!?]\*",
    re.DOTALL,
)
_SUFFIXES = frozenset({".md", ".mdx"})
_EXCLUDED_NAME = re.compile(
    r"^(?:agents|claude|contributing|skill|updating|20\d{2}-\d{2}-\d{2})\b|"
    r"(?:^|[-_])(?:adr|checklist|notes|rfc|spec|template)(?:[-_.]|$)",
    re.IGNORECASE,
)
_EXCLUDED_DIRECTORY = re.compile(
    r"^(?:\.[^.].*|commands|prompts?|(?:.*[-_])?skills|contribut(?:ing|ors)|reviews?|"
    r"adrs?|decisions|decision[-_]records?|keps|proposals|rf[cd]s?|sips?|specs?|experiments|testdata|"
    r"archives?|_?blog|releases|upgrading|meeting[-_]?notes.*)$",
    re.IGNORECASE,
)
_EXAMPLE_PATH = "docs/usage-reports.md"


@final
class NoPullRequestVoiceInDocs(Rule):
    id = "no-pull-request-voice-in-docs"
    documentation = RuleMeta(
        code="SARJ328",
        default_level=DefaultLevel.WARNING,
        summary="Do not let maintained documentation speak as a pull request.",
        rationale=(
            'After the merge there is no "this PR": the reader cannot tell which change is meant or what is true now.'
        ),
        remediation=(
            "State the current behavior in the present tense, and delete what only the reviewer of the pull request "
            "needed."
        ),
        category=RuleCategory.MAINTAINABILITY,
        languages=frozenset({Language.MARKDOWN}),
        file_patterns=("**/*.{md,mdx}",),
        limitations=(
            (
                'Reports "this PR", "this pull request" and "this merge request". "This change" often means a step the '
                'text just described, so it is reported only in "this change is prepared for review", "is not deployed" '
                '(or merged, or released) and "prepares a pull request".'
            ),
            (
                'In "is not deployed" and its variants, a clause that starts with if, once, until, when or while is a '
                "condition and stays silent."
            ),
            (
                "Silent when the document has already spoken of pull requests, or the paragraph has named one by "
                "number or link, and in an instruction about a pull request. Code, quotations, links, italic sentences, "
                "blockquotes, tables and HTML comments are skipped."
            ),
            (
                "Out of scope by path: changelogs, release, upgrade and meeting notes, dated entries, archives, blogs, "
                "dot directories such as `.github`, templates, checklists, contributor, reviewer and agent "
                "instructions, skills, commands, prompts, decision records, proposals, specs, experiments and test data."
            ),
        ),
        examples={
            "pull-request-voice": RuleExample(
                title="The document describes its own pull request",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: "# Usage reports\n\nMetrics are out of scope for this PR.\n"},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "current-behavior": RuleExample(
                title="The document states the current behavior",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: "# Usage reports\n\nThe jobs export no metrics.\n"},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if _CANDIDATE.search(source) is None or not _is_maintained_document(path):
            return []
        return [
            Finding(
                path=path,
                line=line,
                code=self.documentation.code,
                message=(
                    f'"{phrase}" means nothing after the merge. State the current behavior in the present tense, and '
                    "delete what only the reviewer needed."
                ),
            )
            for line, phrase in _own_pull_request_lines(source).items()
        ]


def _is_maintained_document(path: Path) -> bool:
    directories = _directories_in_repository(path)
    return (
        path.suffix.casefold() in _SUFFIXES
        and not is_history(path)
        and _EXCLUDED_NAME.search(path.name) is None
        and not any(_EXCLUDED_DIRECTORY.match(part) for part in directories)
    )


def _directories_in_repository(path: Path) -> tuple[str, ...]:
    root = next((parent for parent in path.parents if (parent / ".git").exists()), None) if path.is_absolute() else None
    return path.parent.parts if root is None else path.parent.relative_to(root).parts


def _own_pull_request_lines(source: str) -> dict[int, str]:
    lines: dict[int, str] = {}
    known = False
    for block in prose_blocks(source):
        raw = "\n".join(line.text for line in block)
        text = _IGNORED.sub(_blank, raw)
        starts = [
            (match.start("subject"), match["subject"])
            for match in _THIS_CHANGE.finditer(text)
            if _CONDITION.search(text[: match.start()]) is None
        ]
        for match in _THIS_PULL_REQUEST.finditer(text):
            before = raw[: match.start()]
            known = known or _REFERENT_PULL_REQUEST.search(before) is not None
            if (
                not known
                and _NUMBERED_PULL_REQUEST.search(before) is None
                and _INSTRUCTION_ABOUT_A_PULL_REQUEST.search(before) is None
            ):
                starts.append((match.start(), match.group()))
        known = known or _REFERENT_PULL_REQUEST.search(raw) is not None
        for start, phrase in sorted(starts):
            lines.setdefault(block[text.count("\n", 0, start)].number, " ".join(phrase.split()))
    return lines


def _blank(match: re.Match[str]) -> str:
    return re.sub(r"[^\n]", "`", match.group())
