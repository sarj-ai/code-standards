from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.docker_uvicorn_shutdown_timeout import DockerUvicornShutdownTimeout
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:docker-uvicorn-shutdown-timeout"))
    assert rule.spec.default_level is DefaultLevel.WARNING
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.fixture
def rule() -> DockerUvicornShutdownTimeout:
    return DockerUvicornShutdownTimeout()


def test_reports_unbounded_uvicorn_launch_shapes(
    rule: DockerUvicornShutdownTimeout,
    subtests: pytest.Subtests,
) -> None:
    cases = (
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]', 2),
        (
            (
                'ENTRYPOINT ["dumb-init", "--"]\n'
                'CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080"]'
            ),
            3,
        ),
        (
            (
                'CMD ["sh", "-c", "exec .venv/bin/uvicorn receiver:cloud_app --factory '
                '--host 0.0.0.0 --port \\"${PORT:-8080}\\" --no-access-log"]'
            ),
            2,
        ),
        ("CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --no-access-log", 2),
        ('CMD ["python3", "-u", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0"]', 2),
        ('CMD ["uv", "run", "--no-sync", "uvicorn", "app.main:app", "--host", "0.0.0.0"]', 2),
        ('ENTRYPOINT ["uvicorn", "app.main:app", "--host", "0.0.0.0"]', 2),
        ("CMD uvicorn \\\n  app.main:app \\\n  --host 0.0.0.0", 2),
        ('CMD ["sh", "-c", "export FOO=1; exec uvicorn app.main:app --host 0.0.0.0"]', 2),
        (
            (
                "ENV UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=8\n"
                "ENV UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=\n"
                'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]'
            ),
            4,
        ),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-graceful-shutdown", "--no-access-log"]', 2),
    )
    for body, expected_line in cases:
        with subtests.test(body=body):
            findings = rule.check(Path("Dockerfile"), f"FROM python:3.14-slim\n{body}\n")
            assert [(finding.line, finding.code) for finding in findings] == [(expected_line, "SARJ358")]
            assert "--timeout-graceful-shutdown" in findings[0].message


def test_accepts_bounded_or_non_matching_dockerfiles(
    rule: DockerUvicornShutdownTimeout,
    subtests: pytest.Subtests,
) -> None:
    cases = (
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-graceful-shutdown", "8"]',
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-graceful-shutdown=8"]',
        'ENTRYPOINT ["uvicorn", "app.main:app", "--host", "0.0.0.0"]\nCMD ["--timeout-graceful-shutdown", "10"]',
        'ENV UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=8\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]',
        'ENV UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN 8\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]',
        'CMD ["env", "UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=8", "uvicorn", "app.main:app", "--host", "0.0.0.0"]',
        'ENV UVICORN_HOST=127.0.0.1\nCMD ["uvicorn", "app.main:app"]',
        "CMD uvicorn \\\n\n  app.main:app \\\n  --host 0.0.0.0 \\\n  --timeout-graceful-shutdown 8",
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--reload"]',
        'CMD ["uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8080"]',
        'CMD ["uvicorn", "app.main:app", "--host=localhost"]',
        'CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 $UVICORN_ARGS"]',
        '# CMD uvicorn app.main:app --host 0.0.0.0\nCMD ["python", "-m", "app"]',
        'COPY <<EOF /tmp/example\nCMD uvicorn app.main:app --host 0.0.0.0\nEOF\nCMD ["python", "-m", "app"]',
        'CMD ["uvicorn", "app.main:app"]\nFROM python:3.14-slim\nCMD ["python", "-m", "app"]',
        'RUN uv pip install uvicorn\nCMD ["python", "-m", "app"]',
        'CMD ["uvicorn", broken',
    )
    for body in cases:
        with subtests.test(body=body):
            assert not rule.check(Path("Dockerfile"), f"FROM python:3.14-slim\n{body}\n")


def test_inherits_shutdown_env_from_named_base_stage(rule: DockerUvicornShutdownTimeout) -> None:
    source = (
        "FROM python:3.14-slim AS base\n"
        "ENV UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN=8\n"
        "FROM base AS runtime\n"
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]\n'
    )
    assert not rule.check(Path("Dockerfile"), source)


def test_custom_escape_directive_is_skipped(rule: DockerUvicornShutdownTimeout) -> None:
    source = '# escape=`\nFROM python:3.14-slim\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]\n'
    assert not rule.check(Path("Dockerfile"), source)


def test_warning_does_not_fail_textlint_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    dockerfile = Path("Dockerfile.api")
    dockerfile.write_text(
        'FROM python:3.14-slim\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]\n',
        encoding="utf-8",
    )
    findings = textlint.check_paths(
        [str(dockerfile)],
        root=tmp_path,
        rule_ids=frozenset({DockerUvicornShutdownTimeout.id}),
    )
    assert [(finding.line, finding.code) for finding in findings] == [(2, "SARJ358")]
    assert textlint.run([str(dockerfile)], rule_ids=frozenset({DockerUvicornShutdownTimeout.id})) == 0


@pytest.mark.parametrize("filename", ["Dockerfile.dockerignore", "README.md", "Makefile"])
def test_other_sources_are_ignored(rule: DockerUvicornShutdownTimeout, filename: str) -> None:
    assert not rule.check(
        Path(filename),
        'FROM python:3.14-slim\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]\n',
    )
