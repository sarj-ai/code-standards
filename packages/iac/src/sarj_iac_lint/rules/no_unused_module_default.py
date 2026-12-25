from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_iac_lint._hcl import suppression_comment_lines
from sarj_iac_lint.module_outputs import module_consumers
from sarj_iac_lint.rule_base import (
    AutofixPolicy,
    DefaultLevel,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    is_suppressed,
)


if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from sarj_iac_lint.module_outputs import UnusedModuleInput


def unused_module_defaults(sources: Mapping[PurePosixPath, str]) -> tuple[UnusedModuleInput, ...]:
    analysis = module_consumers({path.as_posix(): source for path, source in sources.items()})
    return _unsuppressed(analysis.unused_defaults or (), sources)


def _unsuppressed(
    defaults: Collection[UnusedModuleInput], sources: Mapping[PurePosixPath, str]
) -> tuple[UnusedModuleInput, ...]:
    return tuple(
        item
        for item in defaults
        if not is_suppressed(
            sources[PurePosixPath(item.path)].splitlines(),
            item.line,
            NoUnusedModuleDefault.code,
            comments=suppression_comment_lines(sources[PurePosixPath(item.path)]),
        )
    )


@final
class NoUnusedModuleDefault(Rule):
    id = "no-unused-module-default"
    code = "SARJ264"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Find module input defaults that every caller overrides.",
        rationale=(
            "When every module block sets an input, its default never applies. It still reads like the value in use, "
            "drifts away from the caller's own default, and lets a new caller forget the argument without an error."
        ),
        remediation=(
            "Delete the default. The input becomes required, so terraform validate names a caller that forgets it."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Uses the complete selected Git HEAD/index module graph, including unchanged callers. Only modules that a module block in the repository calls by relative path are checked; roots with a backend are not. A called module that is also applied on its own without a backend block needs a reasoned suppression.",
            "Terragrunt files, Terraform Stacks and OpenTofu's .tofu files are not read as callers. The automatic fix does nothing in a repository that has them. Files that Git ignores are not read either.",
            "Callers in other repositories are not visible. A module published for them needs a reasoned suppression.",
            "Inputs with nullable = false are skipped: a caller that passes null gets the default.",
            "Terraform override files and arguments without a declaration make the graph incomplete: the run reports that instead of findings.",
            "Modules that a *.tftest.hcl or *.tftest.json file may run are skipped: a test may rely on the default.",
            "The automatic fix deletes a default that fits on one line. It leaves the edit to the author when a comment or the description talks about a default or an optional value, when the variable has a comment inside or nothing but the default, when another rule would then report the module, and in modules that configure a provider, hold tfvars files, read their own source, run a provisioner or are generated.",
        ),
        examples={
            "every-caller-sets-it": RuleExample(
                title="The only caller sets the input",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'variable "disk" {\n  type    = number\n  default = 10\n}\nmodule "sql" {\n  source = "./sql"\n  disk   = var.disk\n}\n',
                    "sql/main.tf": 'variable "disk" {\n  type    = number\n  default = 20\n}\n',
                },
                focus_path="sql/main.tf",
                fixed_files={
                    "main.tf": 'variable "disk" {\n  type    = number\n  default = 10\n}\nmodule "sql" {\n  source = "./sql"\n  disk   = var.disk\n}\n',
                    "sql/main.tf": 'variable "disk" {\n  type = number\n}\n',
                },
                expected_count=1,
                public=True,
            ),
            "one-caller-relies-on-it": RuleExample(
                title="One of two callers leaves the input out",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'module "small" {\n  source = "./sql"\n}\nmodule "large" {\n  source = "./sql"\n  disk   = 100\n}\n',
                    "sql/main.tf": 'variable "disk" {\n  type    = number\n  default = 20\n}\n',
                },
                focus_path="sql/main.tf",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check(self, path: Path, source: str) -> list[Diagnostic]:
        return []

    @classmethod
    def check_project(cls, root: Path, sources: Mapping[PurePosixPath, str]) -> list[Diagnostic]:
        analysis = module_consumers({path.as_posix(): source for path, source in sources.items()})
        return cls.diagnostics(root, analysis.unused_defaults or (), sources)

    @classmethod
    def diagnostics(
        cls, root: Path, defaults: Collection[UnusedModuleInput], sources: Mapping[PurePosixPath, str]
    ) -> list[Diagnostic]:
        return [
            Diagnostic(
                path=root / item.path,
                line=item.line,
                col=1,
                code=cls.code,
                message=f"Every caller sets {item.name!r}, so its default never applies; delete the default to make the input required",
                severity=DefaultLevel.WARNING,
            )
            for item in _unsuppressed(defaults, sources)
        ]
