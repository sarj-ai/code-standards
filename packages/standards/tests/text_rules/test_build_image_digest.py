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


def test_reports_images_that_instructions_copy_from(subtests: pytest.Subtests) -> None:
    rule = BuildImageDigest()
    for name, instruction, images in (
        ("registry", "COPY --from=ghcr.io/acme/tool:1 /a /b", ["ghcr.io/acme/tool:1"]),
        ("official", "COPY --from=node:24 /a /b", ["node:24"]),
        ("untagged-official", "COPY --from=rust /a /b", ["rust"]),
        ("lowercase", "copy --from=node:24 /a /b", ["node:24"]),
        ("indented", "  COPY --from=node:24 /a /b", ["node:24"]),
        ("later-flag", "COPY --link --from=node:24 --chown=1:1 /a /b", ["node:24"]),
        ("continued", "COPY \\\n  --from=node:24 \\\n  /a /b", ["node:24"]),
        ("onbuild", "ONBUILD COPY --from=node:24 /a /b", ["node:24"]),
        ("onbuild-mount", "ONBUILD RUN --mount=from=node:24 true", ["node:24"]),
        ("comment-between", "COPY \\\n# note\n  --from=node:24 /a /b", ["node:24"]),
        ("quoted", 'COPY --from="node:24" /a /b', ["node:24"]),
        ("mount", "RUN --mount=type=bind,from=node:24,target=/n true", ["node:24"]),
        ("mount-first-option", "RUN --mount=from=node:24,target=/n true", ["node:24"]),
        ("quoted-mount", 'RUN --mount="type=bind,from=node:24" true', ["node:24"]),
        ("quoted-mount-first-option", "RUN --mount='from=node:24,target=/n' true", ["node:24"]),
        ("two-mounts", "RUN --mount=from=node:24 --mount=from=ruby:3 true", ["node:24", "ruby:3"]),
        ("same-image-twice", "RUN --mount=from=node:24,target=/a --mount=from=node:24,target=/b true", ["node:24"]),
    ):
        with subtests.test(name):
            findings = rule.check(Path("Dockerfile"), f"FROM scratch\n{instruction}\n")
            assert [(finding.line, finding.message.split("'")[1]) for finding in findings] == [(2, i) for i in images]


def test_reports_bases_and_copies_in_file_order(lines: Callable[[str, str], list[int]]) -> None:
    assert lines("Dockerfile", "FROM node:24\nCOPY --from=ruby:3 /a /b\nFROM php:8\n") == [1, 2, 3]


def test_copies_from_stages_contexts_and_variables_pass(
    lines: Callable[[str, str], list[int]], subtests: pytest.Subtests
) -> None:
    for name, source in (
        ("stage", "FROM scratch AS node\nFROM scratch\nCOPY --from=node /a /b\n"),
        ("stage-in-other-case", "FROM scratch AS Node\nFROM scratch\nCOPY --from=node /a /b\n"),
        ("later-stage", "FROM scratch\nCOPY --from=node /a /b\nFROM scratch AS node\n"),
        ("mounted-stage", "FROM scratch AS node\nFROM scratch\nRUN --mount=from=node true\n"),
        ("number", "FROM scratch\nFROM scratch\nCOPY --from=0 /a /b\n"),
        ("build-context", "FROM scratch\nCOPY --from=web-assets /a /b\n"),
        ("digest", f"FROM scratch\nCOPY --from=node:24{_DIGEST} /a /b\n"),
        ("global-argument", "ARG V=24\nFROM scratch\nCOPY --from=node:$V /a /b\n"),
        ("stage-argument", "FROM scratch\nARG V=24\nCOPY --from=node:${V} /a /b\n"),
        ("fallback", "FROM scratch\nCOPY --from=${IMAGE:-node:24} /a /b\n"),
        ("no-source-image", "FROM scratch\nCOPY --chown=1:1 /a /b\n"),
        ("copied-path", "FROM scratch\nCOPY /a --from=node:24 /b\n"),
        ("other-flag", "FROM scratch\nCOPY --exclude=x--from=node:24 /a /b\n"),
        ("command-option", "FROM scratch\nRUN docker run --mount=type=bind,from=node:24 x\n"),
        ("command-copy", "FROM scratch\nRUN --network=none tool --from=node:24\n"),
        ("run-without-mount", "FROM scratch\nRUN --from=node:24 true\n"),
        ("other-mount-option", "FROM scratch\nRUN --mount=type=cache,xfrom=node:24 true\n"),
        ("comment", "FROM scratch\n# COPY --from=node:24 /a /b\n"),
        ("template", "FROM scratch\nCOPY --from=ghcr.io/acme/tool:%%VERSION%% /a /b\n"),
    ):
        with subtests.test(name):
            assert lines("Dockerfile", source) == []


def test_heredoc_bodies_are_not_instructions(lines: Callable[[str, str], list[int]], subtests: pytest.Subtests) -> None:
    for name, source, expected in (
        ("copy", "FROM scratch\nCOPY <<EOF /a\nFROM node:24\nEOF\nFROM node:24\n", [5]),
        ("quoted", "FROM scratch\nCOPY <<'EOF' /a\nFROM node:24\nEOF\nFROM node:24\n", [5]),
        ("tabs", "FROM scratch\nRUN <<-EOF\n\tFROM node:24\n\tEOF\nFROM node:24\n", [5]),
        ("two", "FROM scratch\nCOPY <<A <<B /x/\nFROM node:1\nA\nFROM node:2\nB\nFROM node:24\n", [7]),
        ("apostrophe", "FROM scratch\nCOPY <<EOF /a\nit's\nEOF\nFROM node:24\nRUN echo 'x'\n", [5]),
        ("continued", "FROM scratch\nRUN cat \\\n <<EOF\nFROM node:24\nEOF\nFROM node:24\n", [6]),
        ("redirected", "FROM scratch\nRUN cat <<EOF \\\n > /a\nFROM node:24\nEOF\nFROM node:24\n", [6]),
        ("last", "FROM scratch\nCOPY <<EOF /a\nFROM node:24\nEOF\n", []),
        ("backslash", "FROM scratch\nCOPY <<EOF /a\nx \\\nEOF\nFROM node:24\n", [5]),
        ("add", "FROM scratch\nADD <<EOF /a\nFROM node:24\nEOF\nFROM node:24\n", [5]),
        ("onbuild", "FROM scratch\nONBUILD RUN <<EOF\nFROM node:24\nEOF\nFROM node:24\n", [5]),
        ("comment-before", "FROM scratch\nRUN a \\\n # it's\n && cat <<EOF\nFROM node:24\nEOF\nFROM node:24\n", [7]),
        ("maintainer", "FROM scratch\nMAINTAINER O'Brien <<a@b.c>>\nFROM node:24\nRUN echo 'x'\n", [3]),
        ("label", "FROM scratch\nLABEL d=it's<<x\nFROM node:24\nRUN echo it's\n", [3]),
        ("command", "FROM scratch\nCMD cat <<EOF\nFROM node:24\nEOF\n", [3]),
        ("commented-marker", "FROM scratch\n# RUN cat <<EOF\nFROM node:24\nEOF\n", [3]),
        ("comment-ending-in-backslash", "FROM scratch\n# note \\\nFROM node:24\n", [3]),
        ("here-string", "FROM scratch\nRUN cat <<<EOF\nFROM node:24\n", [3]),
        ("shift", "FROM scratch\nRUN echo $((1<<3))\nFROM node:24\n", [3]),
    ):
        with subtests.test(name):
            assert lines("Dockerfile", source) == expected


def test_reports_official_images_without_a_digest(
    lines: Callable[[str, str], list[int]], subtests: pytest.Subtests
) -> None:
    for image in ("php:8.3", "ruby", "maven:3.9", "eclipse-temurin:25-jre", "caddy:2", "mysql:8.4"):
        with subtests.test(image):
            assert lines("Dockerfile", f"FROM {image}\n") == [1]
            assert lines("Dockerfile", f"FROM {image}{_DIGEST}\n") == []


def test_joins_continued_from_lines(lines: Callable[[str, str], list[int]]) -> None:
    assert lines("app.Dockerfile", "FROM \\\n  python:3.14-slim\n") == [1]


@pytest.mark.parametrize(
    "image",
    [
        pytest.param("conversations-migrations:source", id="local-tag"),
        pytest.param("sarj-kamailio-python:5.8.6", id="local-versioned-tag"),
        pytest.param("app-runtime", id="build-context"),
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
