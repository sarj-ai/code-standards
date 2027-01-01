from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, final, override

import yaml
from yaml.nodes import MappingNode, ScalarNode, SequenceNode

from sarj_standards.libs.linting.shell_code_lines import shell_code_lines
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample
from sarj_standards.libs.yaml_boundary import mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from yaml.nodes import Node

_CODE = "SARJ331"
_DIGEST = "@sha256:"
_FROM = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(?P<image>\S+)(?:\s+AS\s+(?P<stage>\S+))?", re.IGNORECASE)
_IMAGE_COPY = re.compile(r"^\s*(?:ONBUILD\s+)?(?:COPY|(?P<run>RUN))\s+(?P<flags>(?:--\S+\s+)+)", re.IGNORECASE)
_HEREDOC = re.compile(r"^\s*(?:ONBUILD\s+)?(?:RUN|COPY|ADD)\s.*<<", re.IGNORECASE)
_COPY_FROM = re.compile(r"(?<!\S)--from=(?P<image>\S+)", re.IGNORECASE)
_MOUNT_FROM = re.compile(r"""(?<!\S)--mount=["']?(?:[^\s,]+,)*from=(?P<image>[^\s,]+)""", re.IGNORECASE)
_ARG = re.compile(r"^\s*ARG\s+(?P<declarations>.+)", re.IGNORECASE)
_ARG_DEFAULT = re.compile(r"""(?<!\S)(?P<name>\w+)=(?P<value>(?:"[^"]*"|'[^']*'|[^\s"'])*)""")
_VARIABLE = re.compile(r"\$(?:(?P<plain>\w+)|\{(?P<braced>\w+)(?::-(?P<fallback>[^${}]*))?\})")
_INVALID_REFERENCE = re.compile(r"[^\w./:@-]|(?:^|[/:@])(?:[-./:@]|$)|@(?!\w+:)")
_OFFICIAL = frozenset(
    {
        "adminer",
        "aerospike",
        "almalinux",
        "alpine",
        "amazoncorretto",
        "amazonlinux",
        "api-firewall",
        "arangodb",
        "archlinux",
        "azul-zulu",
        "bash",
        "bonita",
        "buildpack-deps",
        "busybox",
        "caddy",
        "cassandra",
        "chronograf",
        "cirros",
        "clearlinux",
        "clickhouse",
        "clojure",
        "composer",
        "convertigo",
        "couchbase",
        "couchdb",
        "dart",
        "debian",
        "docker",
        "drupal",
        "eclipse-mosquitto",
        "eclipse-temurin",
        "eggdrop",
        "elasticsearch",
        "elixir",
        "emqx",
        "erlang",
        "espocrm",
        "fedora",
        "flink",
        "fluentd",
        "friendica",
        "gazebo",
        "gcc",
        "geonetwork",
        "ghost",
        "golang",
        "gradle",
        "groovy",
        "haproxy",
        "haskell",
        "haxe",
        "hello-world",
        "httpd",
        "hylang",
        "ibm-semeru-runtimes",
        "ibmjava",
        "influxdb",
        "irssi",
        "jetty",
        "joomla",
        "jruby",
        "julia",
        "kapacitor",
        "kibana",
        "kong",
        "krakend",
        "lightstreamer",
        "liquibase",
        "logstash",
        "mageia",
        "mariadb",
        "matomo",
        "maven",
        "mediawiki",
        "memcached",
        "mongo",
        "mongo-express",
        "monica",
        "mysql",
        "nats",
        "neo4j",
        "neurodebian",
        "nextcloud",
        "nginx",
        "nim",
        "node",
        "odoo",
        "open-liberty",
        "openjdk",
        "oraclelinux",
        "orientdb",
        "percona",
        "perl",
        "photon",
        "php",
        "php-zendserver",
        "phpmyadmin",
        "plone",
        "postfixadmin",
        "postgres",
        "pypy",
        "python",
        "r-base",
        "rabbitmq",
        "rakudo-star",
        "redis",
        "redmine",
        "registry",
        "rethinkdb",
        "rocket.chat",
        "rockylinux",
        "ros",
        "ruby",
        "rust",
        "sapmachine",
        "satosa",
        "silverpeas",
        "solr",
        "sonarqube",
        "spiped",
        "swift",
        "swipl",
        "teamspeak",
        "telegraf",
        "tomcat",
        "tomee",
        "traefik",
        "ubuntu",
        "varnish",
        "websphere-liberty",
        "wordpress",
        "xwiki",
        "yourls",
        "znc",
        "zookeeper",
    }
)
_PRELOADED = re.compile(r"gcr\.io/cloud-builders/[\w-]+(?::latest)?")
_BUILT = re.compile(r"""(?<!\S)["']?(?:--tag[=\s]|-\w*?t=?)\s*["']?(?P<image>[^\s"';&|()<>]+)""")
_PINNED = "gcr.io/google.com/cloudsdktool/google-cloud-cli@sha256:0000000000000000000000000000000000000000000000000000000000000000"


@final
class BuildImageDigest(Rule):
    id = "build-image-digest"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.ERROR,
        summary="Pin Cloud Build step images and the images a Dockerfile builds on or copies from by digest.",
        rationale="A tag can be moved or rebuilt upstream, so the same source builds a different image: a cloud-sdk:slim release that dropped python3 broke every deploy build that used the tag.",
        remediation="Reference the image as name@sha256:<digest>, keeping the tag before the digest for readers, and let the dependency updater move the digest.",
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/Dockerfile*", "**/*.Dockerfile", "**/cloudbuild*.yaml", "**/cloudbuild*.yml"),
        references=(
            "https://docs.docker.com/reference/dockerfile/#from",
            "https://docs.docker.com/reference/dockerfile/#copy---from",
        ),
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
            "tagged-copy": RuleExample(
                title="An image that COPY or a RUN mount reads from can change too",
                outcome=ExpectedOutcome.MATCH,
                files={"Dockerfile": f"FROM {_PINNED}\nCOPY --from=ghcr.io/astral-sh/uv:0.14 /uv /usr/local/bin/uv\n"},
                focus_path="Dockerfile",
                expected_count=1,
                public=True,
                scenario="copy",
            ),
            "stage-copy": RuleExample(
                title="Copying from a build stage passes",
                outcome=ExpectedOutcome.NO_MATCH,
                files={"Dockerfile": f"FROM {_PINNED} AS build\nFROM scratch\nCOPY --from=build /app /app\n"},
                focus_path="Dockerfile",
                expected_count=0,
                public=True,
                scenario="copy",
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
            "COPY --from and RUN --mount from= are read like FROM, except that one with a variable passes: Docker does not expand variables there.",
            "An untagged or latest gcr.io/cloud-builders step passes: the worker already holds that image, and a digest makes every build pull it. Google can still change it between builds.",
            "A step image passes when an earlier step of the same file names it after -t or --tag, as docker build does. The command itself is not parsed, and common Docker Hub official images are always checked.",
            "A Dockerfile image without a registry or namespace is checked only for common Docker Hub official images, so a locally built tag or a named build context such as app-runtime passes. One named like an official image, such as node, is still reported: give it another name.",
        ),
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if _is_dockerfile(path):
            images = _dockerfile_images(source)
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


def _dockerfile_images(source: str) -> list[_Located]:
    instructions = list(_logical_lines(source))
    return sorted((*_base_images(instructions), *_copied_images(instructions)), key=lambda image: image.line)


def _base_images(instructions: Sequence[_Located]) -> Iterator[_Located]:
    arguments: dict[str, str] = {}
    stages: set[str] = {"scratch"}
    global_scope = True
    for reference in instructions:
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


def _copied_images(instructions: Sequence[_Located]) -> Iterator[_Located]:
    bases = (_FROM.match(instruction.text) for instruction in instructions)
    stages = {base["stage"].lower() for base in bases if base is not None and base["stage"]}
    for instruction in instructions:
        if (match := _IMAGE_COPY.match(instruction.text)) is None:
            continue
        source = _COPY_FROM if match["run"] is None else _MOUNT_FROM
        for image in dict.fromkeys(_unquoted(item["image"]) for item in source.finditer(match["flags"])):
            if image not in stages and _is_registry_image(image):
                yield _Located(instruction.line, image)


def _expand(text: str, arguments: Mapping[str, str]) -> str | None:
    def value(variable: re.Match[str]) -> str:
        name = variable["plain"] or variable["braced"]
        fallback = variable["fallback"]
        return arguments.get(name, variable[0] if fallback is None else fallback) or fallback or ""

    while (expanded := _VARIABLE.sub(value, text)) != text:
        text = expanded
    return None if "$" in text else _unquoted(text)


def _unquoted(text: str) -> str:
    return text.replace('"', "").replace("'", "")


def _logical_lines(source: str) -> Iterator[_Located]:
    start = resume = 0
    parts: list[str] = []
    lines = source.splitlines()
    for number, line in enumerate(lines, start=1):
        if number < resume or line.lstrip().startswith("#"):
            continue
        if not parts:
            start = number
        if line.rstrip().endswith("\\"):
            parts.append(line.rstrip().removesuffix("\\"))
            continue
        parts.append(line)
        text = " ".join(parts)
        yield _Located(start, text)
        if _HEREDOC.match(text) is not None:
            resume = _line_after_heredocs(lines, start, number)
        parts = []


def _line_after_heredocs(lines: Sequence[str], start: int, end: int) -> int:
    offset = start - 1
    code = (offset + line for line in shell_code_lines("\n".join(lines[offset:])))
    return next((line for line in code if line > end), len(lines) + 1)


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


def _built_images(command: str) -> Iterator[str]:
    for match in _BUILT.finditer(command):
        if match["image"].split(":", 1)[0] not in _OFFICIAL:
            yield match["image"].removesuffix(":latest")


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
