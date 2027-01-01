from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.docker_uv_sync_cache import DockerUvSyncCache
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:docker-uv-sync-cache"))
    assert rule.spec.default_level is DefaultLevel.ERROR
    verify_examples(rule.spec.examples, rule.analyze)


def test_only_final_stage_installs_are_reported(tmp_path: Path) -> None:
    dockerfile = tmp_path / "Dockerfile.api"
    dockerfile.write_text(
        "FROM python AS builder\nRUN uv sync\n"
        "from --platform=$TARGETPLATFORM python AS runtime\n"
        "run uv sync --locked \\\n    --no-install-project\n"
        "COPY . .\nRUN uv sync --locked --no-dev\nRUN uv cache clean\n",
        encoding="utf-8",
    )
    findings = textlint.check_paths([str(dockerfile)], root=tmp_path, rule_ids=frozenset({DockerUvSyncCache.id}))
    assert [(finding.line, finding.code) for finding in findings] == [(4, "SARJ342"), (7, "SARJ342")]
    assert all("--no-cache" in finding.message for finding in findings)


@pytest.mark.parametrize(
    ("install", "exit_code"),
    [
        ("RUN uv sync --frozen", 1),
        ("RUN uv sync --frozen --no-cache", 0),
        ("RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen", 0),
    ],
    ids=["persistent-cache", "no-cache", "cache-mount"],
)
def test_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, install: str, exit_code: int) -> None:
    monkeypatch.chdir(tmp_path)
    dockerfile = Path("Dockerfile")
    dockerfile.write_text(f"FROM python\n{install}\n", encoding="utf-8")

    assert textlint.run([str(dockerfile)], rule_ids=frozenset({DockerUvSyncCache.id})) == exit_code


@pytest.fixture
def rule() -> DockerUvSyncCache:
    return DockerUvSyncCache()


def test_skips_unproven_installs(rule: DockerUvSyncCache, subtests: pytest.Subtests) -> None:
    for instructions in (
        "RUN uv sync --no-cache",
        "RUN uv sync -n",
        "RUN uv sync \\\n\n    --no-cache",
        "ENV UV_LINK_MODE=symlink\nRUN uv sync",
        "ENV UV_NO_CACHE=1\nRUN uv sync",
        "ENV UV_CACHE_DIR=/cache\nRUN --mount=type=cache,target=/cache uv sync",
        "RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked",
        "RUN uv sync --frozen && uv cache clean",
        "RUN uv sync --check",
        "RUN uv sync --dry-run",
        "RUN uv sync $FLAGS",
        "RUN echo 'uv sync'",
        "COPY <<EOF /tmp/example\nRUN uv sync\nEOF",
        "ONBUILD RUN uv sync",
        "RUN uv sync\nFROM scratch\nCOPY --from=0 /app /app",
        'SHELL ["python", "-c"]\nRUN uv sync',
        'RUN ["uv", "sync", "--no-cache"]',
        "RUN uv sync\nSHELL [broken",
    ):
        with subtests.test(instructions=instructions):
            assert not rule.check(Path("app.Dockerfile"), f"FROM python\n{instructions}\n")


@pytest.mark.parametrize("filename", ["Dockerfile.dockerignore", "README.md", "Makefile"])
def test_other_sources(rule: DockerUvSyncCache, filename: str) -> None:
    assert not rule.check(Path(filename), "FROM python\nRUN uv sync\n")


def test_comment_and_later_setting_cannot_protect_an_earlier_layer(rule: DockerUvSyncCache) -> None:
    source = "FROM python\r\n# UV_NO_CACHE\r\nRUN uv sync\r\nENV UV_NO_CACHE=1\r\nRUN uv sync\r\n"
    assert [finding.line for finding in rule.check(Path("Dockerfile"), source)] == [3]
