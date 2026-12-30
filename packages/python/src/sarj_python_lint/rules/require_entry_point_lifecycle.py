from __future__ import annotations

import ast
from pathlib import Path
import re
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
from sarj_python_lint.rules._ast_index import nodes
from sarj_python_lint.rules._entry_point_lifecycle import LIFECYCLE_MODES, entry_point, retirement_date
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._entry_point_lifecycle import EntryPoint


_MINIMUM_REASON_WORDS = 4
_DOCUMENTATION_SUFFIXES = frozenset({".adoc", ".md", ".mdc", ".mdx", ".rst", ".txt"})
_RUNBOOK_ROOTS = (".agents/", ".claude/agents/", ".claude/commands/", ".claude/skills/", ".cursor/")
_REMEDIATION = (
    'Declare one of __run_by__ = "<repository file that runs it>", __permanent__ = "<why people run it by hand>", '
    'or __retire_by__ = "YYYY-MM-DD" with __remove_when__ = "<condition and removal action>". '
    "A tool with several commands or callers belongs in a package with a [project.scripts] entry."
)
_SCRIPT = (
    "import typer\n\n\n"
    "def seed(database_url: str) -> None:\n"
    "    typer.echo(database_url)\n\n\n"
    'if __name__ == "__main__":\n'
    "    typer.run(seed)\n"
)
_DATED_SCRIPT = _SCRIPT.replace(
    "import typer\n\n\n",
    "import typer\n\n\n"
    '__retire_by__ = "2099-12-31"\n'
    '__remove_when__ = "Delete after every environment has an applied prompt version."\n\n\n',
)


@final
class RequireEntryPointLifecycle(Rule):
    id = "require-entry-point-lifecycle"
    code = "SARJ720"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Python entry points declare what runs them, why they stay, or when they retire.",
        rationale="A temporary script can stay in a repository indefinitely when its caller or removal condition is missing.",
        remediation=(
            "Name the file containing the command that runs this entry point in `__run_by__`, give the reason people "
            "run it by hand in `__permanent__`, or set `__retire_by__` and `__remove_when__` and remove the entry point "
            "by that date. Move tools with several commands or callers into a package with a `[project.scripts]` entry."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks direct module-level `if __name__ == '__main__'` guards in either operand order and `__main__.py`.",
            "Without a guard, a file with a Python shebang is an entry point when a top-level statement is a bare call.",
            "Skips stubs, unparseable files, tests, test support, generated files and console or GUI script targets in the nearest pyproject.toml.",
            "A `_tests.py` launcher that calls imported `pytest.main` is test support.",
            "Each declaration is a single-name assignment or annotated assignment to a string literal at module level.",
            "A reason and a removal condition are reviewed as prose.",
            "The caller must be a checkout-relative file other than the entry point, documentation, tests or agent runbooks.",
            "A filename or module name in the caller's text, or a Python caller that imports the module, is enough, so this can miss indirect references or accept callers that never run.",
            "Modules with the same dotted name in two projects of one checkout are not told apart.",
            "Cached analysis may take until the next UTC day to reflect an edit to a non-Python caller.",
            "Dates are inclusive UTC calendar dates with no maximum duration. Other languages are outside this rule.",
        ),
        examples={
            "undeclared-seed-command": RuleExample(
                title="A prompt-version seed command lacks a lifecycle",
                outcome=ExampleOutcome.MATCH,
                files={"scripts/seed.py": _SCRIPT},
                focus_path="scripts/seed.py",
                expected_count=1,
                public=True,
            ),
            "dated-seed-command": RuleExample(
                title="The seed command declares when it can be removed",
                outcome=ExampleOutcome.NO_MATCH,
                files={"scripts/seed.py": _DATED_SCRIPT},
                focus_path="scripts/seed.py",
                expected_count=0,
                public=True,
            ),
            "make-runs-check": RuleExample(
                title="A Make target runs the declared entry point",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "scripts/check.py": '__run_by__ = "Makefile"\n\n\nif __name__ == "__main__":\n    check()\n',
                    "Makefile": "check:\n\tpython scripts/check.py\n",
                },
                focus_path="scripts/check.py",
                expected_count=0,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        entry = entry_point(context)
        if (
            entry is None
            or context.suppressions.is_suppressed(entry.line, self.code)
            or (issue := _lifecycle_issue(context.path, entry)) is None
        ):
            return []
        return [
            Diagnostic(context.path, entry.line, 1, self.code, f"Entry point {issue}. {_REMEDIATION}", Severity.ERROR)
        ]


def _lifecycle_issue(path: Path, entry: EntryPoint) -> str | None:
    modes = entry.declarations.keys() & LIFECYCLE_MODES
    if len(modes) > 1:
        return "declares more than one lifecycle"
    values: dict[str, str] = {}
    for name, declarations in entry.declarations.items():
        if len(declarations) != 1:
            return f"assigns {name} more than once"
        value = declarations[0].value
        if value is None:
            return f"{name} must be a string literal"
        values[name] = value
    if "__remove_when__" in values and "__retire_by__" not in values:
        return "has a removal condition without a retirement date"
    if not modes:
        return "has no lifecycle declaration"
    if (caller := values.get("__run_by__")) is not None and not _caller_names_entry(path, entry, caller):
        return f"declares a caller that does not run this file ({caller!r})"
    if (reason := values.get("__permanent__")) is not None and len(reason.split()) < _MINIMUM_REASON_WORDS:
        return "has no permanent rationale"
    if (deadline := values.get("__retire_by__")) is not None:
        if retirement_date(deadline) is None:
            return "retirement date must be a literal YYYY-MM-DD date"
        if not values.get("__remove_when__", "").strip():
            return "needs a __remove_when__ condition and removal action"
    return None


def _caller_names_entry(path: Path, entry: EntryPoint, caller: str) -> bool:
    relative = Path(caller)
    if entry.root is None or relative.is_absolute() or ".." in relative.parts:
        return False
    try:
        resolved = (entry.root / relative).resolve(strict=True)
        if (
            not resolved.is_relative_to(entry.root)
            or resolved == path.resolve()
            or _excluded_caller(relative)
            or _excluded_caller(resolved.relative_to(entry.root))
            or not resolved.is_file()
        ):
            return False
        text = resolved.read_text(encoding="utf-8")
    except OSError, UnicodeError, ValueError:
        return False
    names = [path.name]
    if entry.module is not None:
        names.append(entry.module)
        if entry.module.endswith(".__main__"):
            names.append(entry.module.removesuffix(".__main__"))
    return any(re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w.-])", text) for name in names) or (
        resolved.suffix == ".py" and path.stem in text and _imports_entry(text, resolved, path.resolve(), entry.module)
    )


def _imports_entry(source: str, caller: Path, path: Path, module: str | None) -> bool:
    try:
        tree = ast.parse(source)
    except SyntaxError, RecursionError:
        return False
    target = path.with_suffix("")
    roots = [caller.parent]
    if module is not None:
        roots.extend(target.parents[module.count(".") : module.count(".") + 1])
    imported = [
        root.joinpath(*alias.name.split("."))
        for node in nodes(tree, ast.Import)
        for alias in node.names
        for root in roots
    ]
    for node in nodes(tree, ast.ImportFrom):
        for root in caller.parents[node.level - 1 : node.level] if node.level else roots:
            package = root.joinpath(*(node.module or "").split("."))
            imported.extend((package, *(package / alias.name for alias in node.names)))
    return target in imported


def _excluded_caller(path: Path) -> bool:
    return (
        path.suffix.lower() in _DOCUMENTATION_SUFFIXES
        or path.as_posix().startswith(_RUNBOOK_ROOTS)
        or is_test_path(path)
        or is_test_support_path(path)
    )
