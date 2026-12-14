from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING, final, override

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path


_WINDOW = 10
_SUFFIXES = frozenset({".sh", ".bash", ".py", ".yml", ".yaml", ".toml", ".mjs", ".cjs", ".js", ".ts", ".mts"})
_SHRINK = re.compile(r"shrink[- ]only|only\s+(?:ever\s+)?shrink|only\s+be\s+(?:shrunk|reduced)", re.IGNORECASE)
_BASELINE = re.compile(r"baseline|allow-?list|ratchet|suppression", re.IGNORECASE)
_COMMAND = re.compile(
    r"""
    (?<![\w-])(?:make|just)\s+(?!(?:sure|sense|it|this|that|the|a|an|your|any|all|them|changes|no|one|each|every|to|in|for|and|or|as|delete|remove|edit|run|add|fix|use|rm|ignore|change|bump|accept)(?![\w:.-]))[\w:.-]+
    |\buv\s+run\b
    |\bpython3?\s+(?:-m\s+\S+|\S+\.py)
    |\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?[\w:-]+
    |\bnode\s+\S+\.[cm]?[jt]s
    |\bpre-commit\s+run\b
    |(?:\./|\bscripts?/)[\w./-]+\.(?:sh|py|mjs|js|ts)
    """,
    re.VERBOSE,
)
_PROSE_KEY = re.compile(r"""^\s*(?:-\s*)?["']?(?:reason|description)["']?\s*[:=]""")
_UPDATE_FLAG = re.compile(
    r"--(?:update|regenerate|rebaseline)\b|\b(?:update|regenerate|rewrite|write)[-_]baselines?\b", re.IGNORECASE
)
_EXAMPLE_PATH = "check_baseline.py"
_BAD = 'print("Baseline entries may only shrink; remove the fixed entries.")\n'
_GOOD = 'print("Baseline entries may only shrink; regenerate with: make update-baseline")\n'


@final
class BaselineGateRegenerationCommand(Rule):
    id = "baseline-gate-regeneration-command"
    documentation = RuleMeta(
        code="SARJ322",
        default_level=DefaultLevel.WARNING,
        summary="A shrink-only baseline gate must show the command that regenerates the baseline.",
        rationale=(
            "A fail-closed ratchet that only says the baseline may shrink leaves the author guessing when a file "
            "moves or a count drops. Without the regeneration command beside the warning, ordinary refactors block "
            "every change until someone rediscovers the tool."
        ),
        remediation=(
            "Put the exact command that rewrites the baseline (for example `make update-baseline` or "
            "`uv run <tool> --update`) in the same message or within a few lines of it."
        ),
        category=RuleCategory.MAINTAINABILITY,
        languages=frozenset({Language.SHELL, Language.PYTHON, Language.TYPESCRIPT, Language.CONFIG}),
        file_patterns=("**/*.{sh,bash,py,yml,yaml,toml,mjs,cjs,js,ts,mts}",),
        since="9.217.0",
        limitations=(
            (
                "Matches the phrases `shrink-only`, `only shrink` and `only be shrunk or reduced` in a script, "
                "program or configuration file, on a line that also mentions a baseline, allowlist, ratchet or "
                "suppression (a message split across lines is missed). Markdown is not checked, nor are Python docstrings or YAML/TOML `reason` and "
                "`description` lines: documentation describes a gate rather than emitting its warning."
            ),
            (
                f"A command is any `make`, `just`, `uv run`, `python`, package-manager, `node`, `pre-commit run` or "
                f"script invocation within {_WINDOW} lines before or after the phrase. A file that spells an update "
                "flag or option (`--update`, `--regenerate`, `--rebaseline`, `update_baseline`, `write-baseline`) "
                "anywhere is treated as documenting its regeneration. The command is not proven to regenerate the "
                "baseline."
            ),
        ),
        examples={
            "shrink-only-without-command": RuleExample(
                title="The gate tells the author the baseline may only shrink and stops there",
                outcome=ExpectedOutcome.MATCH,
                files={_EXAMPLE_PATH: _BAD},
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "shrink-only-with-command": RuleExample(
                title="The same warning names the command that rewrites the baseline",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _GOOD},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if (
            path.suffix.casefold() not in _SUFFIXES
            or _SHRINK.search(source) is None
            or _BASELINE.search(source) is None
            or _UPDATE_FLAG.search(source) is not None
        ):
            return []
        return [
            Finding(
                path=path,
                line=line,
                code=self.documentation.code,
                message=(
                    f"Shrink-only baseline warning has no regeneration command within {_WINDOW} lines; "
                    "name the command that rewrites the baseline."
                ),
            )
            for line in _uncovered(source.splitlines(), _prose_lines(path.suffix.casefold(), source))
        ]


def _uncovered(lines: list[str], documentation: frozenset[int]) -> list[int]:
    found: list[int] = []
    for index, line in enumerate(lines):
        if _SHRINK.search(line) is None or _BASELINE.search(line) is None or index + 1 in documentation:
            continue
        window = lines[max(0, index - _WINDOW) : index + _WINDOW + 1]
        if not any(_COMMAND.search(candidate) for candidate in window):
            found.append(index + 1)
    return found


def _prose_lines(suffix: str, source: str) -> frozenset[int]:
    if suffix == ".py":
        return _docstring_lines(source)
    if suffix in {".toml", ".yml", ".yaml"}:
        return frozenset(number for number, line in enumerate(source.splitlines(), 1) if _PROSE_KEY.match(line))
    return frozenset()


def _docstring_lines(source: str) -> frozenset[int]:
    try:
        tree = ast.parse(source)
    except SyntaxError, ValueError:
        return frozenset()
    lines: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        match node.body:
            case [ast.Expr(value=ast.Constant(value=str()) as text), *_] if text.end_lineno is not None:
                lines.update(range(text.lineno, text.end_lineno + 1))
            case _:
                pass
    return frozenset(lines)
