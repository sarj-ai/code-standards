import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_standards.libs.linting.devops_programs import ProgramProjectionError, execution_blocks
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from pathlib import Path

_DOCKERFILE = "Dockerfile"
_BASE = "FROM python:3.14-slim@sha256:" + "a" * 64 + "\n"
_FROM = re.compile(r"\s*FROM\s+\S", re.IGNORECASE)
_RUN = re.compile(r"\s*RUN\s+uv\s+sync\b", re.IGNORECASE)
_INSTALL_FLAGS: Final = frozenset(
    {
        "--frozen",
        "--locked",
        "--no-dev",
        "--no-editable",
        "--no-install-project",
        "--no-install-workspace",
    }
)


@final
class DockerUvSyncCache(Rule):
    id = "docker-uv-sync-cache"
    documentation = RuleMeta(
        code="SARJ342",
        default_level=DefaultLevel.WARNING,
        summary="Keep the uv package cache out of the final Docker image stage.",
        rationale=(
            "By default uv sync writes a persistent package cache alongside the installed environment. "
            "A final-stage RUN can ship those extra files in an image layer, even if a later layer deletes them."
        ),
        remediation=(
            "Use uv sync --no-cache or mount the uv cache with BuildKit. For a root build with the default "
            "cache path, use RUN --mount=type=cache,target=/root/.cache/uv uv sync."
        ),
        category=RuleCategory.PERFORMANCE,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/Dockerfile*", "**/*.Dockerfile"),
        references=("https://docs.astral.sh/uv/guides/integration/docker/#caching",),
        examples={
            "persistent-cache": RuleExample(
                title="A direct sync can leave its download cache in the image",
                outcome=ExpectedOutcome.MATCH,
                files={_DOCKERFILE: _BASE + "RUN uv sync --frozen\n"},
                focus_path=_DOCKERFILE,
                expected_count=1,
                public=True,
            ),
            "cache-mount": RuleExample(
                title="A BuildKit mount keeps the cache outside the layer",
                outcome=ExpectedOutcome.NO_MATCH,
                files={_DOCKERFILE: _BASE + "RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen\n"},
                focus_path=_DOCKERFILE,
                expected_count=0,
                public=True,
            ),
        },
        limitations=(
            "Checks only direct shell-form RUN uv sync in the last stage with common install flags.",
            "Skips RUN options, compound commands, custom shells and files with heredocs or explicit uv cache settings.",
            "Does not inspect base images, project configuration, build targets or the contents of a mount.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        name = path.name.casefold()
        if (
            name.endswith(".dockerignore")
            or not (name == "dockerfile" or name.startswith("dockerfile.") or name.endswith(".dockerfile"))
            or "sync" not in source
            or "<<" in source
        ):
            return []
        normalized = source.replace("\r\n", "\n")
        if "\r" in normalized:
            return []
        lines = normalized.split("\n")
        final_stage = max((i for i, line in enumerate(lines, 1) if _FROM.match(line)), default=0)
        if not final_stage:
            return []
        configured = next(
            (i for i, line in enumerate(lines, 1) if _cache_setting(line)),
            len(lines) + 1,
        )
        try:
            blocks = execution_blocks(name, normalized)
        except ProgramProjectionError:
            return []
        return [
            Finding(
                path,
                block.line,
                self.documentation.code,
                "This final-stage uv sync can bake the package cache into the image. "
                "Use uv sync --no-cache or a BuildKit cache mount for the uv cache directory.",
            )
            for block in blocks
            if final_stage < block.line < configured
            and _RUN.match(lines[block.line - 1])
            and lines[(block.end_line or block.line) - 1].strip()
            and _plain_sync(block.source)
        ]


def _cache_setting(line: str) -> bool:
    return not line.lstrip().startswith("#") and (
        "UV_NO_CACHE" in line or "UV_CACHE_DIR" in line or ("UV_LINK_MODE" in line and "symlink" in line)
    )


def _plain_sync(command: str) -> bool:
    words = command.split()
    return words[:2] == ["uv", "sync"] and _INSTALL_FLAGS.issuperset(words[2:])
