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

    from sarj_iac_lint.module_outputs import DelayedModuleReads


@final
class NoDelayedModuleReads(Rule):
    id = "no-delayed-module-reads"
    code = "SARJ271"
    documentation = RuleDocumentation(
        default_level=DefaultLevel.WARNING,
        summary="Find depends_on on a module that reads data sources.",
        rationale=(
            "depends_on on a module applies to every data source inside it. While anything in the list has a pending "
            "change, Terraform reads those data sources during apply, not during plan. Resources "
            "that use the values they return then show up as changed, although nothing changes, and a provider may "
            "reject the values it gets later. terraform validate accepts it."
        ),
        remediation=(
            "Pass the module an attribute of the thing it needs, and use it in the resources that need the order: in an "
            "argument, or in their own depends_on = [var.name]. Check first what the whole list orders today: an "
            "attribute covers only the resource it comes from."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Uses the complete selected Git HEAD/index module graph. Modules called by registry or remote source are not read.",
            "Data sources of modules nested below the called module count, because they inherit its depends_on.",
            "A data source that can only be read after the dependency exists needs the delay on the first apply. Give that data source its own depends_on on a module input, or suppress with a reason on the depends_on line.",
            "Entries are not resolved, so a list whose entries can never have a pending change, such as a root variable or a resource with count = 0, is reported too. A list of data sources only is skipped.",
            "depends_on inside a data block, conditions on data sources and check blocks are not reported.",
        ),
        examples={
            "module-with-a-secret-read": RuleExample(
                title="A module that reads a secret waits for a whole cluster module",
                outcome=ExampleOutcome.MATCH,
                files={
                    "main.tf": 'module "cluster" {\n  source = "./cluster"\n}\nmodule "agent" {\n  source     = "./agent"\n  depends_on = [module.cluster]\n}\n',
                    "cluster/main.tf": 'resource "google_container_cluster" "main" {\n  name = "main"\n}\n',
                    "agent/main.tf": 'data "google_secret_manager_secret_version" "key" {\n  secret = "api-key"\n}\n',
                },
                focus_path="main.tf",
                expected_count=1,
                public=True,
            ),
            "module-without-data-sources": RuleExample(
                title="A module that only declares resources waits for a whole cluster module",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "main.tf": 'module "cluster" {\n  source = "./cluster"\n}\nmodule "agent" {\n  source     = "./agent"\n  depends_on = [module.cluster]\n}\n',
                    "cluster/main.tf": 'resource "google_container_cluster" "main" {\n  name = "main"\n}\n',
                    "agent/main.tf": 'resource "google_service_account" "agent" {\n  account_id = "agent"\n}\n',
                },
                focus_path="main.tf",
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
        return cls.diagnostics(root, analysis.delayed_reads, sources)

    @classmethod
    def diagnostics(
        cls, root: Path, delayed: Collection[DelayedModuleReads], sources: Mapping[PurePosixPath, str]
    ) -> list[Diagnostic]:
        return [
            Diagnostic(
                path=root / item.path,
                line=item.line,
                col=1,
                code=cls.code,
                message=(
                    f"depends_on delays every data source in module {item.name!r} until apply while a dependency has a "
                    f"pending change ({len(item.data_sources)}, such as {item.data_sources[0]}); pass an attribute of "
                    "the dependency, or order only the resources that need it"
                ),
                severity=DefaultLevel.WARNING,
            )
            for item in delayed
            if not is_suppressed(
                sources[PurePosixPath(item.path)].splitlines(),
                item.line,
                cls.code,
                comments=suppression_comment_lines(sources[PurePosixPath(item.path)]),
            )
        ]
