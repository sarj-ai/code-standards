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
    from collections.abc import Iterator, Mapping, Set as AbstractSet
    from pathlib import Path

    from yaml.nodes import Node

_CODE = "SARJ331"
_DIGEST = "@sha256:"
_FROM = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(?P<image>\S+)(?:\s+AS\s+(?P<stage>\S+))?", re.IGNORECASE)
_ARG = re.compile(r"^\s*ARG\s+(?P<declarations>.+)", re.IGNORECASE)
_ARG_DEFAULT = re.compile(r"""(?<!\S)(?P<name>\w+)=(?P<value>(?:"[^"]*"|'[^']*'|[^\s"'])*)""")
_VARIABLE = re.compile(r"\$(?:(?P<plain>\w+)|\{(?P<braced>\w+)(?::-(?P<fallback>[^${}]*))?\})")
_INVALID_REFERENCE = re.compile(r"(?:^|[/:@])(?:[-./:@]|$)|@(?!\w+:)")
_OFFICIAL = frozenset(
    {"alpine", "busybox", "debian", "golang", "nginx", "node", "postgres", "python", "redis", "rust", "ubuntu"}
)
_PRELOADED = re.compile(r"gcr\.io/cloud-builders/[\w-]+(?::latest)?")
_COMMAND_END = re.compile(r"[;&|()\n]+")
_BUILD = re.compile(r"(?:^\s*|\b(?:docker|podman|buildx)\s+)build\s(?P<options>.*)")
_BUILT = re.compile(r"(?<!\S)(?:--tag[=\s]|-\w*t\s|-t=?)\s*[\"']?(?P<image>[^\s\"']+)")
_PINNED = "gcr.io/google.com/cloudsdktool/google-cloud-cli@sha256:0000000000000000000000000000000000000000000000000000000000000000"


@final
class BuildImageDigest(Rule):
    id = "build-image-digest"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.ERROR,
        summary="Pin Cloud Build step images and Dockerfile base images by digest.",
        rationale="A tag can be moved or rebuilt upstream, so the same source builds a different image: a cloud-sdk:slim release that dropped python3 broke every deploy build that used the tag.",
        remediation="Reference the image as name@sha256:<digest>, keeping the tag before the digest for readers, and let the dependency updater move the digest.",
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/Dockerfile*", "**/*.Dockerfile", "**/cloudbuild*.yaml", "**/cloudbuild*.yml"),
        references=("https://docs.docker.com/reference/dockerfile/#from",),
        examples={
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
                        "steps:\n- name: gcr.io/google.com/cloudsdktool/google-cloud-cli:slim\n  args: [version]\n"
                        "options:\n  logging: CLOUD_LOGGING_ONLY\n"
                    )
                },
                focus_path="cloudbuild.yaml",
                expected_count=1,
                public=True,
                scenario="cloudbuild",
            ),
            "pinned-step": RuleExample(
                title="Digest-pinned, preloaded and substituted step images pass",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    "cloudbuild.yaml": (
                        f"steps:\n- name: {_PINNED}\n- name: gcr.io/cloud-builders/docker\n- name: $_BUILDER\n"
                        "options:\n  logging: CLOUD_LOGGING_ONLY\n"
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
            "An untagged or latest gcr.io/cloud-builders step passes: the worker already holds that image, and a digest makes every build pull it. Google can still change it between builds.",
            "A step image that an earlier step of the same file builds with docker build -t passes.",
            "A FROM without a registry or namespace is checked only for common Docker Hub official images, so a locally built tag such as app-runtime:test passes.",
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
        name.startswith("dockerfile") and not name.endswith((".dockerignore", ".md", ".mdx"))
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
            for default in _ARG_DEFAULT.finditer(argument["declarations"]):
                if (value := _expand(default["value"], arguments)) is None:
                    arguments.pop(default["name"], None)
                else:
                    arguments[default["name"]] = value
            continue
        if (match := _FROM.match(reference.text)) is None:
            continue
        global_scope = False
        image = _expand(match["image"], arguments)
        if image is not None and image.lower() not in stages and _is_registry_image(image):
            yield _Located(reference.line, image)
        if match["stage"]:
            stages.add(match["stage"].lower())


def _expand(text: str, arguments: Mapping[str, str]) -> str | None:
    def value(variable: re.Match[str]) -> str:
        name = variable["plain"] or variable["braced"]
        fallback = variable["fallback"]
        return arguments.get(name, variable[0] if fallback is None else fallback) or fallback or ""

    while (expanded := _VARIABLE.sub(value, text)) != text:
        text = expanded
    return None if "$" in text else text.replace('"', "").replace("'", "")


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
    return _INVALID_REFERENCE.search(image) is None and (
        "/" in image or image.split(":", 1)[0].split("@", 1)[0] in _OFFICIAL
    )


def _cloudbuild_images(source: str) -> Iterator[_Located]:
    documents: list[Node | None] = list(yaml.compose_all(source, Loader=yaml.SafeLoader))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType] -- PyYAML composer boundary.
    for document in documents:
        steps = _field(document, "steps")
        if not isinstance(steps, SequenceNode):
            continue
        built: set[str] = set()
        for step in sequence_items(steps):
            match _field(step, "name"):
                case ScalarNode() as name if not _is_available(image := scalar_text(name), built):
                    yield _Located(name.start_mark.line + 1, image)
                case _:
                    pass
            built.update(_built_images(_command(step)))


def _is_available(image: str, built: AbstractSet[str]) -> bool:
    return "$" in image or _PRELOADED.fullmatch(image) is not None or image.removesuffix(":latest") in built


def _built_images(commands: str) -> Iterator[str]:
    for command in _COMMAND_END.split(commands.replace("\\\n", " ")):
        if not command.lstrip().startswith("#") and (build := _BUILD.search(command)) is not None:
            yield from (match["image"].removesuffix(":latest") for match in _BUILT.finditer(build["options"]))


def _command(step: Node) -> str:
    words: list[str] = []
    for key in ("args", "script"):
        match _field(step, key):
            case SequenceNode() as arguments:
                words.extend(scalar_text(item) for item in sequence_items(arguments))
            case ScalarNode() as text:
                words.append(scalar_text(text))
            case _:
                pass
    return " ".join(words)


def _field(node: Node | None, key: str) -> Node | None:
    if not isinstance(node, MappingNode):
        return None
    return next((value for name, value in mapping_items(node) if scalar_text(name) == key), None)
