from pathlib import Path
import re
from types import MappingProxyType
from typing import Final

from sarj_standards.libs.adoption.tsconfigs import is_tsconfig_name


TEXT_SUFFIXES: Final = frozenset(
    {
        ".bash",
        ".cfg",
        ".conf",
        ".env",
        ".ini",
        ".jsonc",
        ".md",
        ".mdx",
        ".properties",
        ".sh",
        ".tf",
        ".tftpl",
        ".toml",
        ".yaml",
        ".yml",
        ".zsh",
    }
)
TEXT_NAMES: Final = frozenset({".gitattributes", "dockerfile", "gnumakefile", "justfile", "makefile", "wrangler.json"})
OPERATIONAL_ROOTS: Final = frozenset(
    {"cloudbuild", "deploy", "deployments", "iac", "infra", "k8s", "scripts", "terraform", "tools"}
)
SHELL_DIALECT_BY_SUFFIX: Final = MappingProxyType(
    {
        ".bash": "bash",
        ".bats": "bats",
        ".dash": "dash",
        ".ksh": "ksh",
        ".sh": "sh",
        ".zsh": "zsh",
    }
)
SHELL_HEADER_LIMIT: Final = 8192

_DOCKERFILE_VARIANT_RE: Final = re.compile(r"Dockerfile[-_][^.]*(?:\.\d[^.]*)*")
_SHELL_SHEBANG_RE: Final = re.compile(
    rb"^#!\s*(?:/(?:[^ \t\r\n/]+/)*env(?:\s+-S)?\s+|/(?:[^ \t\r\n/]+/)*)"
    rb"(?P<shell>bash|bats|busybox|dash|ksh|sh|zsh)(?:\s|$)"
)
_SHELL_DIRECTIVE_RE: Final = re.compile(r"^#[ \t]*shellcheck[ \t]+")
_SHELL_DIRECTIVE_FIELD_RE: Final = re.compile(
    r"(?P<key>[A-Za-z-]+)=(?:'(?P<single>[^'\r\n]+)'|\"(?P<double>[^\"\r\n]+)\"|(?P<plain>[^'\" \t\r\n]+))(?:[ \t]+|$)"
)


def is_dockerfile_name(name: str) -> bool:
    folded = name.casefold()
    return not folded.endswith(".dockerignore") and (
        folded == "dockerfile"
        or folded.startswith("dockerfile.")
        or folded.endswith(".dockerfile")
        or _DOCKERFILE_VARIANT_RE.fullmatch(name) is not None
    )


def is_dockerfile_path(path: Path) -> bool:
    return is_dockerfile_name(path.name) and (
        _DOCKERFILE_VARIANT_RE.fullmatch(path.name) is None or shell_dialect(path) is None
    )


def is_text_path(path: Path) -> bool:
    if path.name.lower().endswith(".dockerignore"):
        return False
    return _is_named_text_path(path) or shell_dialect(path) is not None


def is_text_path_with_dialect(path: Path, *, known_dialect: str | None) -> bool:
    if path.name.lower().endswith(".dockerignore"):
        return False
    return _is_named_text_path(path) or known_dialect is not None


def is_openapi_json_name(name: str) -> bool:
    folded = name.casefold()
    return folded.endswith(".json") and "openapi" in folded


def _is_named_text_path(path: Path) -> bool:
    name = path.name.lower()
    return (
        path.suffix.lower() in TEXT_SUFFIXES
        or name in TEXT_NAMES
        or name == ".env"
        or name.startswith(".env.")
        or is_dockerfile_name(path.name)
        or is_openapi_json_name(path.name)
        or (path.suffix.casefold() == ".json" and is_tsconfig_name(path.name))
        or (path.suffix.casefold() == ".json" and ".claude" in path.parts and name.startswith("settings"))
        or (
            path.suffix.casefold() == ".json"
            and ("cloudbuild" in name or any(part.casefold() in OPERATIONAL_ROOTS for part in path.parts))
        )
    )


def shell_dialect(path: Path) -> str | None:
    try:
        with path.open("rb") as stream:
            header = stream.read(SHELL_HEADER_LIMIT)
    except OSError:
        return SHELL_DIALECT_BY_SUFFIX.get(path.suffix.casefold())
    first_line = header.partition(b"\n")[0]
    if (match := _SHELL_SHEBANG_RE.match(first_line)) is not None:
        return match.group("shell").decode("ascii")
    if first_line.startswith(b"#!"):
        return None
    if not path.suffix or path.suffix.casefold() in SHELL_DIALECT_BY_SUFFIX:
        for line in shell_header_comments(header.decode("utf-8", errors="replace")):
            if (dialect := _shell_directive_dialect(line)) is not None:
                if dialect == "bash" and path.suffix.casefold() == ".bats":
                    return "bats"
                return dialect
    return SHELL_DIALECT_BY_SUFFIX.get(path.suffix.casefold())


def _shell_directive_dialect(line: str) -> str | None:
    prefix = _SHELL_DIRECTIVE_RE.match(line)
    if prefix is None:
        return None
    cursor = prefix.end()
    while (field := _SHELL_DIRECTIVE_FIELD_RE.match(line, cursor)) is not None:
        if field.group("key") == "shell":
            value = field.group("single") or field.group("double") or field.group("plain")
            return value if value in {"bash", "dash", "ksh", "sh"} else None
        cursor = field.end()
    return None


def shell_header_comments(source: str) -> tuple[str, ...]:
    comments: list[str] = []
    for raw in source[:SHELL_HEADER_LIMIT].split("\n"):
        line = raw.strip()
        if line and not line.startswith("#"):
            break
        if line:
            comments.append(line)
    return tuple(comments)
