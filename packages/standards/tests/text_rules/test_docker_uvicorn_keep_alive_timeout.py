from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
from sarj_standards.libs.linting.text_rules.docker_uvicorn_keep_alive_timeout import DockerUvicornKeepAliveTimeout
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import DefaultLevel, RuleSelector


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:docker-uvicorn-keep-alive-timeout"))
    assert rule.spec.default_level is DefaultLevel.WARNING
    verify_examples(rule.spec.examples, rule.analyze)


@pytest.fixture
def rule() -> DockerUvicornKeepAliveTimeout:
    return DockerUvicornKeepAliveTimeout()


def test_reports_missing_or_short_keep_alive_launch_shapes(
    rule: DockerUvicornKeepAliveTimeout,
    subtests: pytest.Subtests,
) -> None:
    cases = (
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]', 2),
        ('CMD\t["uvicorn", "app.main:app", "--host", "0.0.0.0"]', 2),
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
                '--host 0.0.0.0 --port \\"${PORT:-8080}\\" --no-access-log --timeout-graceful-shutdown 8"]'
            ),
            2,
        ),
        ("CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --no-access-log", 2),
        ('CMD ["python3", "-u", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0"]', 2),
        ('CMD ["uv", "run", "--no-sync", "uvicorn", "app.main:app", "--host", "0.0.0.0"]', 2),
        ('ENTRYPOINT ["uvicorn", "app.main:app", "--host", "0.0.0.0"]', 2),
        ("CMD uvicorn \\\n  app.main:app \\\n  --host 0.0.0.0", 2),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", "5"]', 2),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive=5"]', 2),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", "0"]', 2),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive=5.0"]', 2),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", ""]', 2),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", "--no-access-log"]', 2),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", "5s"]', 2),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", "${KEEP_ALIVE}"]', 2),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--", "--timeout-keep-alive", "65"]', 2),
        ('CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--header", "--timeout-keep-alive=65"]', 2),
        (
            'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", "65", "--timeout-keep-alive", "5"]',
            2,
        ),
        ('ENV UVICORN_TIMEOUT_KEEP_ALIVE=5\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]', 3),
        ('ENV UVICORN_TIMEOUT_KEEP_ALIVE 3\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]', 3),
        ('ENV UVICORN_TIMEOUT_KEEP_ALIVE=\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]', 3),
        (
            (
                "ENV UVICORN_TIMEOUT_KEEP_ALIVE=65\n"
                'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", "5"]'
            ),
            3,
        ),
        (
            (
                "ENV UVICORN_TIMEOUT_KEEP_ALIVE=65\n"
                'CMD ["env", "-u", "UVICORN_TIMEOUT_KEEP_ALIVE", "uvicorn", "app.main:app", "--host", "0.0.0.0"]'
            ),
            3,
        ),
        (
            (
                "ENV UVICORN_TIMEOUT_KEEP_ALIVE=65\n"
                'CMD ["env", "-uUVICORN_TIMEOUT_KEEP_ALIVE", "uvicorn", "app.main:app", "--host", "0.0.0.0"]'
            ),
            3,
        ),
        (
            ('ENV UVICORN_TIMEOUT_KEEP_ALIVE=65\nCMD ["env", "-", "uvicorn", "app.main:app", "--host", "0.0.0.0"]'),
            3,
        ),
        (
            'CMD ["sh", "-c", "export UVICORN_TIMEOUT_KEEP_ALIVE=5 && exec uvicorn app.main:app --host 0.0.0.0"]',
            2,
        ),
        (
            'CMD ["sh", "-c", "export FOO=1; exec uvicorn app.main:app --host 0.0.0.0"]',
            2,
        ),
        (
            'CMD ["sh", "-c", "export UVICORN_TIMEOUT_KEEP_ALIVE=5; exec uvicorn app.main:app --host 0.0.0.0"]',
            2,
        ),
        (
            (
                "ENV UVICORN_TIMEOUT_KEEP_ALIVE=65\n"
                'CMD ["sh", "-c", "unset UVICORN_TIMEOUT_KEEP_ALIVE; exec uvicorn app.main:app --host 0.0.0.0"]'
            ),
            3,
        ),
        (
            'CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --timeout-keep-alive 5;"]',
            2,
        ),
        (
            'RUN python -c "print(1 << n)"\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]',
            3,
        ),
    )
    for body, expected_line in cases:
        with subtests.test(body=body):
            findings = rule.check(Path("Dockerfile"), f"FROM python:3.14-slim\n{body}\n")
            assert [(finding.line, finding.code) for finding in findings] == [(expected_line, "SARJ364")]
            assert "--timeout-keep-alive" in findings[0].message


def test_accepts_configured_or_non_matching_dockerfiles(
    rule: DockerUvicornKeepAliveTimeout,
    subtests: pytest.Subtests,
) -> None:
    cases = (
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", "60"]',
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive=65"]',
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", "5", "--timeout-keep-alive", "65"]',
        'ENTRYPOINT ["uvicorn", "app.main:app", "--host", "0.0.0.0"]\nCMD ["--timeout-keep-alive", "65"]',
        'ENV UVICORN_TIMEOUT_KEEP_ALIVE=60\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]',
        'ENV UVICORN_TIMEOUT_KEEP_ALIVE 65\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]',
        (
            "ENV UVICORN_TIMEOUT_KEEP_ALIVE=5\n"
            'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--timeout-keep-alive", "65"]'
        ),
        'CMD ["env", "UVICORN_TIMEOUT_KEEP_ALIVE=60", "uvicorn", "app.main:app", "--host", "0.0.0.0"]',
        'ENTRYPOINT ["env", "UVICORN_TIMEOUT_KEEP_ALIVE=65"]\nCMD uvicorn app.main:app --host 0.0.0.0',
        'CMD ["sh", "-c", "export UVICORN_TIMEOUT_KEEP_ALIVE=60 && exec uvicorn app.main:app --host 0.0.0.0"]',
        'CMD ["sh", "-c", "export UVICORN_TIMEOUT_KEEP_ALIVE=65; exec uvicorn app.main:app --host 0.0.0.0"]',
        'CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --timeout-keep-alive ${KEEP_ALIVE_SECONDS:-60}"]',
        'ENV UVICORN_TIMEOUT_KEEP_ALIVE=${KEEP_ALIVE_SECONDS}\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]',
        "CMD uvicorn \\\n\n  app.main:app \\\n  --host 0.0.0.0 \\\n  --timeout-keep-alive 65",
        'ENV FOO=1 \\\n\n  UVICORN_TIMEOUT_KEEP_ALIVE=65\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]',
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--reload"]',
        'ENV UVICORN_RELOAD=true\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]',
        'CMD ["uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8080"]',
        'CMD ["uvicorn", "app.main:app", "--host=localhost"]',
        'ENV UVICORN_HOST=127.0.0.1\nCMD ["uvicorn", "app.main:app", "--port", "8080"]',
        'CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 $UVICORN_ARGS"]',
        'CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --http2 $UVICORN_ARGS"]',
        '# CMD uvicorn app.main:app --host 0.0.0.0\nCMD ["python", "-m", "app"]',
        'COPY <<EOF /tmp/example\nCMD uvicorn app.main:app --host 0.0.0.0\nEOF\nCMD ["python", "-m", "app"]',
        'CMD ["uvicorn", "app.main:app"]\nFROM python:3.14-slim\nCMD ["python", "-m", "app"]',
        'RUN uv pip install uvicorn\nCMD ["python", "-m", "app"]',
        'CMD ["uvicorn", broken',
    )
    for body in cases:
        with subtests.test(body=body):
            assert not rule.check(Path("Dockerfile"), f"FROM python:3.14-slim\n{body}\n")


def test_inherits_keep_alive_env_from_named_base_stage(rule: DockerUvicornKeepAliveTimeout) -> None:
    source = (
        "FROM python:3.14-slim AS base\n"
        "ENV UVICORN_TIMEOUT_KEEP_ALIVE=60\n"
        "FROM base AS runtime\n"
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]\n'
    )
    assert not rule.check(Path("Dockerfile"), source)


def test_reports_when_child_stage_overrides_inherited_keep_alive_to_default(
    rule: DockerUvicornKeepAliveTimeout,
) -> None:
    source = (
        "FROM python:3.14-slim AS base\n"
        "ENV UVICORN_TIMEOUT_KEEP_ALIVE=60\n"
        "FROM base AS runtime\n"
        "ENV UVICORN_TIMEOUT_KEEP_ALIVE=5\n"
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]\n'
    )
    findings = rule.check(Path("Dockerfile"), source)
    assert [(finding.line, finding.code) for finding in findings] == [(5, "SARJ364")]


def test_custom_escape_directive_is_skipped(rule: DockerUvicornKeepAliveTimeout) -> None:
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
        rule_ids=frozenset({DockerUvicornKeepAliveTimeout.id}),
    )
    assert [(finding.line, finding.code) for finding in findings] == [(2, "SARJ364")]
    assert textlint.run([str(dockerfile)], rule_ids=frozenset({DockerUvicornKeepAliveTimeout.id})) == 0


@pytest.mark.parametrize("filename", ["Dockerfile.dockerignore", "README.md", "Makefile"])
def test_other_sources_are_ignored(rule: DockerUvicornKeepAliveTimeout, filename: str) -> None:
    assert not rule.check(
        Path(filename),
        'FROM python:3.14-slim\nCMD ["uvicorn", "app.main:app", "--host", "0.0.0.0"]\n',
    )
