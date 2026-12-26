from __future__ import annotations

import re
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    ColumnEncoding,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._suppression_comments import scan_comments_or_none


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._suppression_comments import Comment


_INLINE_DIRECTIVE = (
    r"(?:noqa\s*:\s*[A-Z]+\d+(?:\s*,\s*[A-Z]+\d+)*|sarj-noqa\s*:\s*SARJ\d+(?:\s*,\s*SARJ\d+)*|"
    r"type\s*:\s*ignore\s*\[[^\]]+\]|(?:based)?pyright\s*:\s*ignore\s*\[[^\]]+\]|"
    r"ruff\s*:\s*ignore\s*\[[^\]]+\])"
)
_FILE_DIRECTIVE = (
    r"(?:ruff\s*:\s*(?:file-ignore\s*\[[^\]]+\]|noqa(?:\s*:\s*[A-Z]+\d+(?:\s*,\s*[A-Z]+\d+)*)?)|"
    r"flake8\s*:\s*noqa(?:\s*:\s*[A-Z]+\d+(?:\s*,\s*[A-Z]+\d+)*)?)"
)
_DIRECTIVE_START = rf"(?:{_INLINE_DIRECTIVE}|{_FILE_DIRECTIVE})"
_DIRECTIVE_RE = re.compile(
    rf"(?:^|#\s*)(?:(?P<inline>{_INLINE_DIRECTIVE})|(?P<file>{_FILE_DIRECTIVE}))"
    rf"(?P<description>.*?)(?=\s+#\s*{_DIRECTIVE_START}|\s*$)",
    re.IGNORECASE,
)
_VAGUE_RE = re.compile(
    r"^(?:(?:(?:because|just)\s+)?(?:needed|required|necessary|intentional(?:ly)?|ignore(?:d)?|"
    r"false[- ]positive|type error|typing issue|lint issue|known issue|expected|safe|harmless|todo|"
    r"upstream bug|tool limitation)(?:\s+(?:here|for now|workaround))?|"
    r"(?:temporary\s+)?workaround|by design|not an issue|fix later|same|n/?a|legacy|pre-existing,? out of scope|"
    r"(?:to satisfy|required by)\s+(?:the\s+)?(?:tool|linter|type checker|mypy|pyright|ruff)|"
    r"python|mypy|pyright|ruff)[.!?]?$",
    re.IGNORECASE,
)
_MISSING_RUNTIME_RE = re.compile(
    r"\bbare\s+(?:ci\s+)?python3?\b"
    r"|\bbefore\s+(?:any\s+|the\s+)?(?:dependenc(?:y|ies)|(?:app\s+|project\s+|environment\s+)?setup|install(?:ation|ing)?)\b"
    r"|\b(?:stdlib|standard[- ]library)(?:[- ]only)?\b"
    r"|\b(?:no|without)\s+(?:third[- ]party\s+)?(?:dependenc(?:y|ies)|typer|pydantic|virtualenv|venv)\b"
    r"|\b(?:dependenc(?:y|ies)|typer|pydantic)\s+(?:is\s+|are\s+)?(?:not\s+|un)(?:installed|available)\b",
    re.IGNORECASE,
)
_UV_BOOTSTRAP_RE = re.compile(r"\bbefore\s+`?uv`?\b.*\b(?:install|setup-uv|bootstrap)", re.IGNORECASE)
_TYPED_CLI_CODE_RE = re.compile(r"\bSARJ533\b", re.IGNORECASE)
_MISSING_RUNTIME_MESSAGE = (
    "Suppression reason says the script runs without its dependencies; declare an inline `# /// script` dependency "
    "block and start the file with `uv run --script`, or run it from the project environment, then declare the "
    "command with Typer."
)
_EDIT_STORY_RE = re.compile(
    r"\b(?:this\s+tooling\s+(?:upgrade|change)|during\s+(?:standards|nominal-id)\s+adoption)"
    r"(?=\s*(?:[.,;:)]|$|does\s+not\b))"
    r"|\b(?:former|removed)\s+cast\s+(?:did\s+not|narrowed)\b"
    r"|\bafter\s+(?:removing\s+its\s+static-only\s+cast|its\s+static-only\s+cast\s+is\s+removed|identity-cast\s+removal)\b",
    re.IGNORECASE,
)
_TRACKED_RE = re.compile(r"#\d|\b(?!(?:UTF|SHA|ISO|RFC|PEP)-)[A-Z]{2,}-\d|https?://")


@final
class NoVagueSuppressionDescription(Rule):
    id = "no-vague-suppression-description"
    code = "SARJ419"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        summary="Suppressions need a concrete description of the exception.",
        rationale="Generic reasons satisfy review conventions without making the suppressed risk auditable or removable.",
        remediation=(
            "Name the concrete tool mismatch or safety invariant and the condition that would allow removal. Cite an "
            "upstream issue or affected version when that is the durable boundary."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks missing descriptions and supported Python suppression descriptions that exactly match a bounded generic phrase. Multiple directives on one line may share its trailing boundary explanation.",
            "Blanket directives, formatter and coverage pragmas, Pylint directives, and whether a suppression is necessary remain outside this rule.",
            "Ordinary scoped directives must be attached to code; recognized Ruff and Flake8 file directives may stand alone.",
            "A sarj-noqa for SARJ533 whose reason is that the interpreter has no dependencies (bare Python, before dependencies or setup, standard library only) is reported. Declare Typer in an inline script dependency block. A reason that names the step installing uv after the script runs is accepted.",
            "A reason that refers to the edit which added it is a warning: this tooling upgrade or change, during Standards or nominal-ID adoption, or a cast that an earlier edit removed. Other wording is not detected, and a reason that cites an issue or link is accepted.",
            "Generated-source markers do not waive this check. Generated/vendor boundaries belong in explicit whole-path exclusions.",
        ),
        examples={
            "generic-suppression-reason": RuleExample(
                title="Generic reason does not make the suppression auditable",
                outcome=ExampleOutcome.MATCH,
                files={"adapter.py": "value = vendor.value  # ruff: ignore[attr-defined] -- false positive\n"},
                focus_path="adapter.py",
                expected_count=1,
                public=True,
            ),
            "concrete-suppression-reason": RuleExample(
                title="Concrete runtime mismatch explains the suppression",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "adapter.py": "value = vendor.value  # type: ignore[attr-defined] -- vendor stubs omit the runtime field\n"
                },
                focus_path="adapter.py",
                expected_count=0,
                public=True,
            ),
            "missing-suppression-reason": RuleExample(
                scenario="missing-reason",
                title="A scoped suppression still needs an explanation",
                outcome=ExampleOutcome.MATCH,
                files={"adapter.py": "value = vendor.value # pyright: ignore[reportAny]\n"},
                focus_path="adapter.py",
                expected_count=1,
                public=True,
            ),
            "missing-runtime-reason": RuleExample(
                scenario="missing-runtime",
                title="Missing dependencies do not justify hand-parsed arguments",
                outcome=ExampleOutcome.MATCH,
                files={
                    "scripts/resolve_environment.py": "import sys\narguments = sys.argv[1:]  # sarj-noqa: SARJ533 -- CI runs this resolver before dependencies.\n"
                },
                focus_path="scripts/resolve_environment.py",
                expected_count=1,
                public=True,
            ),
            "forwarding-reason": RuleExample(
                scenario="missing-runtime",
                title="Forwarding the vector to a typed command is a concrete reason",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "scripts/launcher.py": "import sys\nstatus = run(sys.argv[1:])  # sarj-noqa: SARJ533 -- forwards the vector unchanged to the pinned typed command\n"
                },
                focus_path="scripts/launcher.py",
                expected_count=0,
                public=True,
            ),
            "edit-story-reason": RuleExample(
                scenario="edit-story",
                title="The upgrade that added the comment does not explain the type error",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/widgets.py": "show(widget_id)  # pyright: ignore[reportArgumentType] -- keeps the existing value during this tooling upgrade\n"
                },
                focus_path="app/widgets.py",
                expected_count=1,
                public=True,
            ),
            "checker-mistake-reason": RuleExample(
                scenario="edit-story",
                title="Say what the checker gets wrong",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/widgets.py": "show(widget_id)  # pyright: ignore[reportArgumentType] -- the route pattern guarantees an ID; the stub types it as optional\n"
                },
                focus_path="app/widgets.py",
                expected_count=0,
                public=True,
            ),
            "explained-suppression-reason": RuleExample(
                scenario="missing-reason",
                title="Explain the concrete dependency typing boundary",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "adapter.py": "value = vendor.value # pyright: ignore[reportAny] -- the dependency's runtime value has no published stub\n"
                },
                focus_path="adapter.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        source = context.source
        comments = scan_comments_or_none(source)
        if comments is None:
            return []
        diagnostics: list[Diagnostic] = []
        for comment in comments:
            vague_reason = _vague_reason(comment)
            if vague_reason is None:
                if _missing_runtime_reason(comment):
                    diagnostics.append(
                        Diagnostic(
                            path=path,
                            line=comment.line,
                            col=comment.col,
                            code=self.code,
                            message=_MISSING_RUNTIME_MESSAGE,
                            severity=Severity.ERROR,
                            column_encoding=ColumnEncoding.CODEPOINTS,
                        )
                    )
                elif (phrase := _edit_story_phrase(comment)) is not None:
                    diagnostics.append(
                        Diagnostic(
                            path=path,
                            line=comment.line,
                            col=comment.col,
                            code=self.code,
                            message=(
                                f'Suppression reason says "{phrase}", which refers to a past edit; fix the code so the '
                                "suppression goes away, or say only why the finding is wrong here."
                            ),
                            severity=Severity.WARNING,
                            column_encoding=ColumnEncoding.CODEPOINTS,
                        )
                    )
                continue
            diagnostics.append(
                Diagnostic(
                    path=path,
                    line=comment.line,
                    col=comment.col,
                    code=self.code,
                    message=(
                        f'Suppression reason "{vague_reason}" is generic; name the concrete mismatch or safety invariant.'
                        if vague_reason
                        else "Suppression has no explanation; name the concrete tool mismatch or safety invariant."
                    ),
                    severity=Severity.ERROR,
                    column_encoding=ColumnEncoding.CODEPOINTS,
                )
            )
        return diagnostics


def _vague_reason(comment: Comment) -> str | None:
    matches = tuple(_DIRECTIVE_RE.finditer(comment.body))
    scoped = [match for match in matches if not comment.standalone or match["file"] is not None]
    for match in scoped:
        reason = re.sub(r"^(?:--|—|–|-)\s*", "", match["description"].strip())
        if (not comment.standalone or match["file"] is not None) and _VAGUE_RE.fullmatch(reason) is not None:
            return reason
    if scoped and not any(re.sub(r"^(?:--|—|–|-)\s*", "", match["description"].strip()) for match in scoped):
        return ""
    return None


def _missing_runtime_reason(comment: Comment) -> bool:
    if comment.standalone:
        return False
    return any(
        match["inline"] is not None
        and _TYPED_CLI_CODE_RE.search(match["inline"]) is not None
        and _MISSING_RUNTIME_RE.search(match["description"]) is not None
        and _UV_BOOTSTRAP_RE.search(match["description"]) is None
        for match in _DIRECTIVE_RE.finditer(comment.body)
    )


def _edit_story_phrase(comment: Comment) -> str | None:
    for match in _DIRECTIVE_RE.finditer(comment.body):
        if comment.standalone and match["file"] is None:
            continue
        story = _EDIT_STORY_RE.search(match["description"])
        if story is not None and _TRACKED_RE.search(match["description"]) is None:
            return story[0]
    return None
