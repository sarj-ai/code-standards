from collections.abc import Callable
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting.text_rules.build_image_digest import BuildImageDigest
from sarj_standards.libs.repository.rule_examples import selected
from sarj_standards.libs.rules import RuleSelector


_DIGEST = "@sha256:" + "0" * 64


@pytest.fixture
def lines() -> Callable[[str, str], list[int]]:
    rule = BuildImageDigest()
    return lambda path, source: [finding.line for finding in rule.check(Path(path), source)]


def test_documented_examples() -> None:
    rule = selected(RuleSelector.parse("text:build-image-digest"))
    verify_examples(rule.spec.examples, rule.analyze)


def test_reports_tagged_base_images_across_stages(lines: Callable[[str, str], list[int]]) -> None:
    source = (
        "FROM --platform=$BUILDPLATFORM node:24-alpine AS assets\n"
        "RUN npm ci\n"
        f"FROM ghcr.io/astral-sh/uv:0.12.24{_DIGEST} AS uv\n"
        "FROM assets AS test\n"
        "FROM nginx:alpine\n"
    )

    assert lines("products/web/Dockerfile.nginx", source) == [1, 5]


def test_resolves_global_argument_defaults(lines: Callable[[str, str], list[int]]) -> None:
    source = (
        "ARG BASE_IMAGE=nvcr.io/nvidia/tritonserver:24.12-py3\n"
        "ARG RUNTIME=${BASE_IMAGE}\n"
        "FROM ${BASE_IMAGE} AS build\n"
        "ARG BASE_IMAGE=python:3.14-slim\n"
        "FROM $BASE_IMAGE\n"
    )

    assert lines("image/Dockerfile", source) == [3, 5]


def test_joins_continued_from_lines(lines: Callable[[str, str], list[int]]) -> None:
    assert lines("app.Dockerfile", "FROM \\\n  python:3.14-slim\n") == [1]


def test_reports_external_copy_sources_on_the_instruction_line(lines: Callable[[str, str], list[int]]) -> None:
    source = (
        "FROM scratch\n"
        "COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/\n"
        "copy --link \\\n"
        '  --from="nginx:alpine" --chown=1000 /etc/nginx /etc/nginx\n'
    )

    assert lines("Dockerfile", source) == [2, 3]


def test_copy_skips_stages_and_non_image_sources(lines: Callable[[str, str], list[int]]) -> None:
    source = (
        "FROM scratch AS Python\n"
        "FROM scratch\n"
        "COPY --from=python /bin/tool /bin/\n"
        "COPY --from=0 /bin/tool /bin/\n"
        "COPY --from=assets /static /static\n"
        "COPY --from=$REGISTRY/tool:1 /bin/tool /bin/\n"
        f"COPY --from=ghcr.io/astral-sh/uv:0.13.13{_DIGEST} /uv /bin/\n"
        "COPY file --from=example.com/tool:1 /data/\n"
        "RUN echo COPY --from=nginx:alpine /etc/nginx /etc/nginx\n"
    )

    assert lines("Dockerfile", source) == []


@pytest.mark.parametrize(
    "image",
    [
        pytest.param("conversations-migrations:source", id="local-tag"),
        pytest.param("sarj-kamailio-python:5.8.6", id="local-versioned-tag"),
        pytest.param("scratch", id="scratch"),
    ],
)
def test_local_tags_and_scratch_pass(lines: Callable[[str, str], list[int]], image: str) -> None:
    assert lines("Dockerfile", f"FROM {image}\n") == []


def test_reports_tagged_cloudbuild_step_images(lines: Callable[[str, str], list[int]]) -> None:
    source = (
        "steps:\n"
        "- name: gcr.io/cloud-builders/docker\n"
        "  args: [build, .]\n"
        f"- name: gcr.io/cloud-builders/gcloud{_DIGEST}\n"
        "- name: ${_DEPLOYER}\n"
    )

    assert lines("deploy/cloudbuild/release.yaml", source) == [2]


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("Dockerfile.dockerignore", id="dockerignore"),
        pytest.param(".github/workflows/build.yml", id="workflow"),
        pytest.param("skaffold.yaml", id="skaffold"),
    ],
)
def test_ignores_other_files(lines: Callable[[str, str], list[int]], path: str) -> None:
    assert lines(path, "FROM python:3.14-slim\nsteps:\n- name: gcr.io/cloud-builders/docker\n") == []


def test_ignores_unparseable_cloudbuild(lines: Callable[[str, str], list[int]]) -> None:
    assert lines("cloudbuild.yaml", "steps: [\n") == []
