from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from yaml.nodes import Node

_CODE = "SARJ331"
_DIGEST = "@sha256:"
_FROM = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(?P<image>\S+)(?:\s+AS\s+(?P<stage>\S+))?", re.IGNORECASE)
_COPY = re.compile(r"^\s*COPY\s+(?:--\S+\s+)*?--from=(?P<image>\S+)", re.IGNORECASE)
_ARG = re.compile(r"^\s*ARG\s+(?P<name>\w+)=(?P<value>\S+)", re.IGNORECASE)
_VARIABLE = re.compile(r"^\$\{?(?P<name>\w+)\}?$")
_OFFICIAL = frozenset(
    {"alpine", "busybox", "debian", "golang", "nginx", "node", "postgres", "python", "redis", "rust", "ubuntu"}
)
_PINNED = "gcr.io/cloud-builders/docker@sha256:0000000000000000000000000000000000000000000000000000000000000000"


@final
class BuildImageDigest(Rule):
    id = "build-image-digest"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary="Pin Cloud Build steps, Dockerfile bases and external COPY images by digest.",
        rationale="A tag can be moved or rebuilt upstream, so the same source builds a different image: a cloud-sdk:slim release that dropped python3 broke every deploy build that used the tag.",
        remediation="Append @sha256:<digest> to the image name. Keep the tag for readers and refresh the digest when upgrading.",
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/Dockerfile*", "**/*.Dockerfile", "**/cloudbuild*.yaml", "**/cloudbuild*.yml"),
        references=("https://docs.docker.com/reference/dockerfile/#from", "https://docs.docker.com/reference/dockerfile/#copy---from"),
        examples={
            "tagged-copy": RuleExample(
                title="An external COPY can fetch a different binary when its tag moves",
                outcome=ExpectedOutcome.MATCH,
                files={"Dockerfile": "FROM scratch\nCOPY --from=example.org/tools:1 /bin/tool /bin/\n"},
                focus_path="Dockerfile",
                expected_count=1,
                public=True,
                scenario="copy",
            ),
            "pinned-copy": RuleExample(
                title="Copy binaries from a digest-pinned image",
                outcome=ExpectedOutcome.NO_MATCH,
                files={"Dockerfile": f"FROM scratch\nCOPY --from=example.org/tools:1@sha256:{'0' * 64} /bin/tool /bin/\n"},
                focus_path="Dockerfile",
                expected_count=0,
                public=True,
                scenario="copy",
            ),
            "tagged-base": RuleExample(
                title="A Dockerfile base image by tag can change between builds",
                outcome=ExpectedOutcome.MATCH,
                files={"Dockerfile": "FROM python:3.14-slim\nRUN true\n"},
                focus_path="Dockerfile",
                expected_count=1,
                public=True,
            ),
            "pinned-base": RuleExample(
                title="Digests, build stages and unresolved arguments pass",
                outcome=ExpectedOutcome.NO_MATCH,
                files={"Dockerfile": f"ARG BASE_IMAGE\nFROM {_PINNED} AS build\nFROM ${{BASE_IMAGE}}\nFROM build\n"},
                focus_path="Dockerfile",
                expected_count=0,
                public=True,
            ),
            "tagged-step": RuleExample(
                title="A Cloud Build step image by tag can change between builds",
                outcome=ExpectedOutcome.MATCH,
                files={
                    "cloudbuild.yaml": (
                        "steps:\n- name: gcr.io/cloud-builders/gcloud\n  args: [version]\n"
                        "options:\n  logging: CLOUD_LOGGING_ONLY\n"
                    )
                },
                focus_path="cloudbuild.yaml",
                expected_count=1,
                public=True,
                scenario="cloudbuild",
            ),
            "pinned-step": RuleExample(
                title="Digest-pinned and substituted step images pass",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    "cloudbuild.yaml": (
                        f"steps:\n- name: {_PINNED}\n- name: $_BUILDER\noptions:\n  logging: CLOUD_LOGGING_ONLY\n"
                    )
                },
                focus_path="cloudbuild.yaml",
                expected_count=0,
                public=True,
                scenario="cloudbuild",
            ),
        },
        limitations=(
            "Checks Cloud Build files named or placed under cloudbuild and Dockerfiles. A FROM argument resolves through a global ARG default; an argument without a default, or a substituted step image, is left to the build that supplies it.",
            "FROM and COPY --from check unqualified names only for common Docker Hub official images. COPY skips prior stages, numeric indexes and variables. Named build contexts that resemble images cannot be distinguished from them.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if _is_dockerfile(path):
            images = list(_dockerfile_images(source))
        elif _is_cloudbuild(path):
            try:
                images = list(_cloudbuild_images(source))
            except yaml.YAMLError:
                return []
        else:
            return []
        return [
            Finding(path, item.line, _CODE, f"Image {item.text!r} is not pinned by digest; append @sha256:<digest>.")
            for item in images
            if _DIGEST not in item.text
        ]


@dataclass(frozen=True, slots=True)
class _Located:
    line: int
    text: str


def _is_dockerfile(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith((".dockerfile", ".dockerfile.j2")) or (
        name.startswith("dockerfile") and not name.endswith(".dockerignore")
    )


def _is_cloudbuild(path: Path) -> bool:
    return path.suffix.lower() in {".yaml", ".yml"} and (
        "cloudbuild" in path.stem.lower() or "cloudbuild" in path.parts[:-1]
    )


def _dockerfile_images(source: str) -> Iterator[_Located]:
    arguments: dict[str, str] = {}
    stages: set[str] = {"scratch"}
    global_scope = True
    for reference in _logical_lines(source):
        if (argument := _ARG.match(reference.text)) is not None and global_scope:
            arguments[argument["name"]] = argument["value"].strip("\"'")
            continue
        if (match := _FROM.match(reference.text)) is not None:
            global_scope = False
            image = match["image"]
            if (variable := _VARIABLE.match(image)) is not None:
                image = arguments.get(variable["name"], "$")
        elif not global_scope and (copy := _COPY.match(reference.text)) is not None:
            image = copy["image"].strip("\"'")
        else:
            continue
        if image.lower() not in stages and "$" not in image and _is_registry_image(image):
            yield _Located(reference.line, image)
        if match is not None and match["stage"]:
            stages.add(match["stage"].lower())


def _logical_lines(source: str) -> Iterator[_Located]:
    start = 0
    parts: list[str] = []
    for number, line in enumerate(source.splitlines(), start=1):
        if not parts:
            start = number
        if line.rstrip().endswith("\\"):
            parts.append(line.rstrip().removesuffix("\\"))
            continue
        parts.append(line)
        yield _Located(start, " ".join(parts))
        parts = []


def _is_registry_image(image: str) -> bool:
    return "/" in image or image.split(":", 1)[0].split("@", 1)[0] in _OFFICIAL


def _cloudbuild_images(source: str) -> Iterator[_Located]:
    documents: list[Node | None] = list(yaml.compose_all(source, Loader=yaml.SafeLoader))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType] -- PyYAML composer boundary.
    for document in documents:
        steps = _field(document, "steps")
        if not isinstance(steps, SequenceNode):
            continue
        for step in sequence_items(steps):
            match _field(step, "name"):
                case ScalarNode() as name if "$" not in scalar_text(name):
                    yield _Located(name.start_mark.line + 1, scalar_text(name))
                case _:
                    pass


def _field(node: Node | None, key: str) -> Node | None:
    if not isinstance(node, MappingNode):
        return None
    return next((value for name, value in mapping_items(node) if scalar_text(name) == key), None)
