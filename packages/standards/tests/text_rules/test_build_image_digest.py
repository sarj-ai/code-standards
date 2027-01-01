from collections.abc import Callable
from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_examples

from sarj_standards.libs.linting import textlint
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


def test_reports_the_resolved_reference(subtests: pytest.Subtests) -> None:
    rule = BuildImageDigest()
    for name, source, image in (
        ("tag", "ARG V=3.13\nFROM python:${V}-slim\n", "python:3.13-slim"),
        ("plain-variable", "ARG V=3.13\nFROM python:$V\n", "python:3.13"),
        ("several-on-one-line", "ARG V=3.13 OS=slim\nFROM python:$V-${OS}\n", "python:3.13-slim"),
        ("continued-line", "ARG V=1 \\\n  OS=slim\nFROM python:$V-${OS}\n", "python:1-slim"),
        ("earlier-argument", "ARG V=3\nARG T=$V-slim\nARG V=4\nFROM python:$T\n", "python:3-slim"),
        ("registry", "ARG R=ghcr.io/acme\nFROM $R/app:1\n", "ghcr.io/acme/app:1"),
        ("official-name", "ARG N=python\nFROM $N:3.13\n", "python:3.13"),
        ("redeclared-keeps-default", "ARG V=3.13\nARG V\nFROM python:$V\n", "python:3.13"),
        ("quoted", 'ARG V="3.13"\nFROM "python:$V"\n', "python:3.13"),
        ("quoted-space", 'ARG V=3 X="a V=1"\nFROM python:$V\n', "python:3"),
        ("empty-prefix", "ARG R=\nFROM ${R}python:3\n", "python:3"),
        ("fallback", "FROM python:${V:-3.13}\n", "python:3.13"),
        ("fallback-for-empty", "ARG V=\nFROM python:${V:-3.13}\n", "python:3.13"),
        ("default-before-fallback", "ARG V=3.14\nFROM python:${V:-3.13}\n", "python:3.14"),
        ("nested-fallback", "ARG V=3\nFROM ${B:-python:${V}}\n", "python:3"),
        ("unused-nested-fallback", "ARG V=3 B=node:2\nFROM ${B:-python:${V}}\n", "node:2"),
        ("single-quoted", "ARG V='3'\nFROM python:$V\n", "python:3"),
        ("name-suffix", "ARG V=3 X-V=4\nFROM python:$V\n", "python:3"),
        ("empty-fallback", "FROM python:3${OS:-}\n", "python:3"),
    ):
        with subtests.test(name):
            messages = [finding.message for finding in rule.check(Path("Dockerfile"), source)]
            assert messages == [f"Image {image!r} is not pinned by digest; append @sha256:<digest>."]


def test_unresolved_pinned_and_local_references_pass(
    lines: Callable[[str, str], list[int]], subtests: pytest.Subtests
) -> None:
    for name, source in (
        ("no-default", "ARG V\nFROM python:${V}-slim\n"),
        ("one-without-default", "ARG V=3 OS\nFROM python:$V-$OS\n"),
        ("digest-without-default", "ARG V=3 D\nFROM python:$V@$D\n"),
        ("registry-without-default", "ARG V=3 R\nFROM $R/python:$V\n"),
        ("optional-digest", "ARG V=3\nFROM python:$V${D:+@$D}\n"),
        ("literal-digest", f"ARG V=3\nFROM python:$V{_DIGEST}\n"),
        ("default-digest", f"ARG V=3 D={_DIGEST[1:]}\nFROM python:$V@$D\n"),
        ("digest-in-tag", f"ARG V=3{_DIGEST}\nFROM python:$V\n"),
        ("later-argument", "ARG T=$V\nARG V=3\nFROM python:$T\n"),
        ("default-replaced", "ARG V=3\nARG V=$NEXT\nFROM python:$V\n"),
        ("stage-argument", "FROM scratch\nARG V=3\nFROM python:$V\n"),
        ("empty-tag", "ARG V=\nFROM python:$V\n"),
        ("empty-tag-start", "ARG V=\nFROM python:$V-slim\n"),
        ("empty-digest", "ARG D=\nFROM python:3@$D\n"),
        ("placeholder-digest", "ARG D=latest\nFROM python@$D\n"),
        ("empty-registry", "ARG R=\nFROM $R/python:3\n"),
        ("local-tag", "ARG V=1\nFROM app-runtime:$V\n"),
        ("stage-name", "ARG E=prod\nFROM scratch AS acme/prod\nFROM acme/$E\n"),
    ):
        with subtests.test(name):
            assert lines("Dockerfile", source) == []


def test_joins_continued_from_lines(lines: Callable[[str, str], list[int]]) -> None:
    assert lines("app.Dockerfile", "FROM \\\n  python:3.14-slim\n") == [1]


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
        "- name: gcr.io/google.com/cloudsdktool/cloud-sdk:slim\n"
        "  args: [gcloud, version]\n"
        f"- name: node:24{_DIGEST}\n"
        "- name: ${_DEPLOYER}\n"
        "- name: node:24\n"
    )

    assert lines("deploy/cloudbuild/release.yaml", source) == [2, 6]


@pytest.mark.parametrize(
    ("image", "expected"),
    [
        pytest.param("gcr.io/cloud-builders/docker", [], id="untagged"),
        pytest.param("gcr.io/cloud-builders/gke-deploy:latest", [], id="latest"),
        pytest.param("gcr.io/cloud-builders/docker:20.10.24", [2], id="other-tag"),
        pytest.param("gcr.io/cloud-builders-community/helm", [2], id="community"),
        pytest.param("gcr.io/google.com/cloudsdktool/cloud-sdk", [2], id="cloud-sdk"),
    ],
)
def test_only_google_preloaded_builders_pass(
    lines: Callable[[str, str], list[int]], image: str, expected: list[int]
) -> None:
    assert lines("cloudbuild.yaml", f"steps:\n- name: {image}\n") == expected


def test_reports_a_google_builder_as_dockerfile_base(lines: Callable[[str, str], list[int]]) -> None:
    assert lines("Dockerfile", "FROM gcr.io/cloud-builders/gcloud\n") == [1]


@pytest.mark.parametrize(
    "build",
    [
        pytest.param("  args: [build, -t, app-ci, .]\n", id="arguments"),
        pytest.param("  args: [build, --tag=app-ci:latest, .]\n", id="long-option"),
        pytest.param("  entrypoint: bash\n  args:\n  - -c\n  - docker build -t app-ci - <Dockerfile\n", id="shell"),
        pytest.param('  script: docker build -t "app-ci" .\n', id="script"),
        pytest.param('  script: "docker build . -t app-ci; docker images"\n', id="next-command"),
        pytest.param("  args: [build, -tapp-ci, .]\n", id="joined-option"),
        pytest.param("  args: [buildx, build, -qt, app-ci, .]\n", id="combined-options"),
        pytest.param("  args: [image, build, --build-arg, 'MSG=a (b)', -t, app-ci, .]\n", id="image-build"),
        pytest.param("  script: docker --debug build --label 'a=b;c' -t app-ci .\n", id="quoted-separator"),
        pytest.param("  script: docker build --build-arg V=$(git rev-parse HEAD) -t app-ci .\n", id="substitution"),
        pytest.param("  script: |\n    docker build \\\n      -t app-ci .\n", id="continued-line"),
    ],
)
def test_step_image_built_by_an_earlier_step_passes(lines: Callable[[str, str], list[int]], build: str) -> None:
    docker = f"- name: gcr.io/cloud-builders/docker\n{build}"
    use = "- name: app-ci\n  args: [pytest]\n"

    assert lines("cloudbuild.yaml", f"steps:\n{docker}{use}") == []
    assert lines("cloudbuild.yaml", f"steps:\n{use}{docker}") == [2]


@pytest.mark.parametrize(
    "command",
    [
        pytest.param("  args: [run, -t, 'node:24', node, --version]\n", id="run"),
        pytest.param("  args: [run, -t, 'node:24', npm, run, build]\n", id="run-build-script"),
        pytest.param('  script: "docker build -t app . && docker run -t node:24 node -v"\n', id="build-then-run"),
        pytest.param('  script: "# docker build -t node:24 ."\n', id="comment"),
        pytest.param("  args: [build, --target, 'node:24', .]\n", id="target"),
    ],
)
def test_image_that_no_earlier_step_builds_is_reported(lines: Callable[[str, str], list[int]], command: str) -> None:
    source = f"steps:\n- name: gcr.io/cloud-builders/docker\n{command}- name: node:24\n"

    assert lines("cloudbuild.yaml", source) == [4]


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("Dockerfile.dockerignore", id="dockerignore"),
        pytest.param("docs/dockerfile-tips.md", id="documentation"),
        pytest.param(".github/workflows/build.yml", id="workflow"),
        pytest.param("skaffold.yaml", id="skaffold"),
    ],
)
def test_ignores_other_files(lines: Callable[[str, str], list[int]], path: str) -> None:
    assert lines(path, "FROM python:3.14-slim\nsteps:\n- name: node:24\n") == []


def test_ignores_unparseable_cloudbuild(lines: Callable[[str, str], list[int]]) -> None:
    assert lines("cloudbuild.yaml", "steps: [\n") == []


@pytest.mark.parametrize(
    ("image", "exit_code"),
    [pytest.param("python:3.14-slim", 1, id="tag"), pytest.param(f"python:3.14-slim{_DIGEST}", 0, id="digest")],
)
def test_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, image: str, exit_code: int) -> None:
    monkeypatch.chdir(tmp_path)
    Path("Dockerfile").write_text(f"FROM {image}\n", encoding="utf-8")

    assert textlint.run(["Dockerfile"], rule_ids=frozenset({BuildImageDigest.id})) == exit_code
