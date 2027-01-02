from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final

from pydantic import NonNegativeInt
import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from sarj_standards.libs.yaml_boundary import compose_yaml, mapping_items, scalar_text, sequence_items


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path


PIPEFAIL_SHELL = re.compile(r"(?:(?:/usr)?/bin/)?bash(?:\s(?:.*\s)?-[a-zA-Z]*o\s+pipefail\b.*)?")
_HEREDOC_TOKEN: Final = re.compile(r"(?<!<)<<-?(?!<)\s*(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z0-9_.-]+))")
CACHE_ACTIONS: Final = frozenset(
    {
        "actions/cache",
        "actions/cache/restore",
        "blacksmith/cache",
        "buildjet/cache",
        "runs-on/cache",
    }
)
YAML_NULL_TAG: Final = "tag:yaml.org,2002:null"
_FALSE_IFS: Final = frozenset({"false", "${{ false }}"})
_CLAUSE_SEPARATORS: Final = frozenset({";", "|", "&", "(", ")", "{", "}"})
_WRAPPER_WORDS: Final = frozenset({"env", "time", "sudo", "exec", "command", "nohup", "nice", "!"})
_SHELL_KEYWORDS: Final = frozenset({"if", "elif", "then", "else", "do"})
COMMAND_PREFIX_WORDS: Final = _SHELL_KEYWORDS | _WRAPPER_WORDS
_REDIR_STANDALONE: Final = re.compile(r"^(?:[0-9]*[<>]{1,2}|&>{1,2})$")
_REDIR_ATTACHED: Final = re.compile(r"^(?:[0-9]*[<>](?:&[0-9-]+|.+)|&>.+)$")
GITHUB_EXPR: Final = re.compile(r"\$\{\{[^}]*\}\}")


class WorkflowTargetKind(StrEnum):
    WORKFLOW = "workflow"
    ACTION = "action"


@dataclass(slots=True)
class _ClauseScan:
    buf: list[str] = field(default_factory=list)
    quote: str | None = None
    index: NonNegativeInt = 0
    brace_depth: NonNegativeInt = 0
    paren_depth: NonNegativeInt = 0


def step_containers(root: MappingNode, kind: WorkflowTargetKind) -> Iterator[Node | None]:
    if kind is WorkflowTargetKind.ACTION:
        runs = mapping_value(root, "runs")
        if isinstance(runs, MappingNode):
            yield mapping_value(runs, "steps")
        return
    jobs = mapping_value(root, "jobs")
    if not isinstance(jobs, MappingNode):
        return
    for _, job in mapping_items(jobs):
        if isinstance(job, MappingNode):
            yield mapping_value(job, "steps")


def step_is_disabled(step: MappingNode) -> bool:
    condition = mapping_value(step, "if")
    if not isinstance(condition, ScalarNode):
        return False
    return scalar_text(condition).strip().lower() in _FALSE_IFS


def iter_shell_clauses(script: str) -> Iterator[str]:
    heredoc_end: str | None = None
    buffer = ""
    for raw_line in script.splitlines():
        if heredoc_end is not None:
            if raw_line.lstrip("\t").strip() == heredoc_end:
                heredoc_end = None
            continue
        combined = f"{buffer} {raw_line.lstrip()}" if buffer else raw_line
        buffer = ""
        if combined.rstrip().endswith("\\"):
            buffer = combined.rstrip()[:-1]
            continue
        stripped = strip_inline_comment(combined)
        if not stripped:
            continue
        yield from split_shell_clauses(stripped)
        if (delimiter := find_heredoc_delimiter(stripped)) is not None:
            heredoc_end = delimiter
    if buffer and (stripped := strip_inline_comment(buffer)):
        yield from split_shell_clauses(stripped)


def split_shell_clauses(line: str) -> Iterator[str]:
    scan = _ClauseScan()
    length = len(line)
    while scan.index < length:
        if scan.quote is not None:
            _advance_quoted(line, scan)
            continue
        if _try_advance_expansion(line, scan):
            continue
        char = line[scan.index]
        if char in {"'", '"'}:
            scan.quote = char
            scan.buf.append(char)
        elif char == "\\" and scan.index + 1 < length:
            scan.buf.extend((char, line[scan.index + 1]))
            scan.index += 1
        elif _is_clause_boundary(line, scan):
            if clause := "".join(scan.buf).strip():
                yield clause
            scan.buf.clear()
            if scan.index + 1 < length and line[scan.index + 1] == char and char in {"|", "&"}:
                scan.index += 1
        else:
            scan.buf.append(char)
        scan.index += 1
    if tail := "".join(scan.buf).strip():
        yield tail


def _try_advance_expansion(line: str, scan: _ClauseScan) -> bool:
    idx = scan.index
    char = line[idx]
    if char == "$" and idx + 1 < len(line):
        nxt = line[idx + 1]
        if nxt == "{":
            scan.brace_depth += 1
            scan.buf.extend((char, nxt))
            scan.index += 2
            return True
        if nxt == "(":
            scan.paren_depth += 1
            scan.buf.extend((char, nxt))
            scan.index += 2
            return True
    if scan.brace_depth > 0 and char in {"{", "}"}:
        scan.brace_depth += 1 if char == "{" else -1
        scan.buf.append(char)
        scan.index += 1
        return True
    if scan.paren_depth > 0 and char in {"(", ")"}:
        scan.paren_depth += 1 if char == "(" else -1
        scan.buf.append(char)
        scan.index += 1
        return True
    return False


def _is_clause_boundary(line: str, scan: _ClauseScan) -> bool:
    if scan.brace_depth > 0 or scan.paren_depth > 0:
        return False
    idx = scan.index
    char = line[idx]
    if char not in _CLAUSE_SEPARATORS:
        return False
    if char == "&":
        prev_char = line[idx - 1] if idx > 0 else ""
        next_char = line[idx + 1] if idx + 1 < len(line) else ""
        if prev_char in {">", "<"} or next_char == ">":
            return False
    return True


def _advance_quoted(line: str, scan: _ClauseScan) -> None:
    char = line[scan.index]
    if char == "\\" and scan.quote == '"' and scan.index + 1 < len(line):
        scan.buf.extend((char, line[scan.index + 1]))
        scan.index += 2
        return
    scan.buf.append(char)
    if char == scan.quote:
        scan.quote = None
    scan.index += 1


def strip_command_prefixes(words: Sequence[str]) -> list[str]:
    index = 0
    while index < len(words):
        word = words[index]
        if word in _SHELL_KEYWORDS or word in _WRAPPER_WORDS or is_env_assignment(word):
            index += 1
            continue
        break
    return list(words[index:])


def is_env_assignment(word: str) -> bool:
    name, separator, _ = word.partition("=")
    return bool(separator) and name.isidentifier()


def normalize_executable(word: str) -> str:
    base = PurePosixPath(word.replace("\\", "/")).name.lower()
    base = base.removesuffix(".cmd").removesuffix(".exe")
    return base.split("@", 1)[0]


def redirection_step(word: str, *, has_next: bool) -> NonNegativeInt:
    if _REDIR_STANDALONE.match(word) is not None:
        return 2 if has_next else 1
    if _REDIR_ATTACHED.match(word) is not None:
        return 1
    return 0


def normalize_flag(word: str) -> str:
    raw_flag = word.split("=", 1)[0]
    return raw_flag.lower() if raw_flag.startswith("--") else raw_flag


def workflow_steps(path: Path, source: str, *, needle: str) -> list[MappingNode]:
    kind = target_kind(path)
    if kind is None or needle not in source.lower():
        return []
    try:
        root = compose_yaml(source)
    except yaml.YAMLError:
        return []
    if not isinstance(root, MappingNode):
        return []
    return list(_step_nodes(root, kind))


def target_kind(path: Path) -> WorkflowTargetKind | None:
    if path.suffix.lower() not in {".yml", ".yaml"}:
        return None
    if path.parent.name == "workflows" and path.parent.parent.name == ".github":
        return WorkflowTargetKind.WORKFLOW
    parts = path.parts
    if path.name.lower() in {"action.yml", "action.yaml"} and any(
        parts[index : index + 2] == (".github", "actions") for index in range(len(parts) - 2)
    ):
        return WorkflowTargetKind.ACTION
    return None


def _step_nodes(root: MappingNode, kind: WorkflowTargetKind) -> Iterator[MappingNode]:
    if kind is WorkflowTargetKind.ACTION:
        runs = mapping_value(root, "runs")
        steps = mapping_value(runs, "steps") if isinstance(runs, MappingNode) else None
        yield from mapping_sequence(steps)
        return
    jobs = mapping_value(root, "jobs")
    if not isinstance(jobs, MappingNode):
        return
    for _, job in mapping_items(jobs):
        if isinstance(job, MappingNode):
            yield from mapping_sequence(mapping_value(job, "steps"))


def mapping_sequence(node: Node | None) -> Iterator[MappingNode]:
    if not isinstance(node, SequenceNode):
        return
    for item in sequence_items(node):
        if isinstance(item, MappingNode):
            yield item


def with_input_node(step: MappingNode, input_name: str) -> Node | None:
    with_node = mapping_value(step, "with")
    if not isinstance(with_node, MappingNode):
        return None
    lower = input_name.lower()
    return next(
        (value for key, value in reversed(mapping_items(with_node)) if scalar_text(key).lower() == lower),
        None,
    )


def uses_action(step: MappingNode, actions: frozenset[str]) -> ScalarNode | None:
    uses = mapping_value(step, "uses")
    if not isinstance(uses, ScalarNode):
        return None
    action, separator, ref = scalar_text(uses).strip().partition("@")
    if not (separator and ref.strip()) or action.lower() not in actions:
        return None
    return uses


def is_github_expression(text: str) -> bool:
    start = text.find("${{")
    if start == -1:
        return False
    end = text.find("}}", start + 3)
    return end != -1 and bool(text[start + 3 : end].strip())


def mapping_value(node: MappingNode, name: str) -> Node | None:
    return next((value for key, value in mapping_items(node) if scalar_text(key) == name), None)


def find_heredoc_delimiter(line: str) -> str | None:
    unquoted = _strip_arithmetic_and_quotes(line)
    if (match := _HEREDOC_TOKEN.search(unquoted)) is None:
        return None
    return match.group(1) or match.group(2) or match.group(3)


def _strip_arithmetic_and_quotes(line: str) -> str:
    cleaned = re.sub(r"\$\(\([^)]*\)\)", "", line)
    out: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(cleaned):
        char = cleaned[index]
        if quote is None and char in {"'", '"'}:
            if _follows_heredoc_operator(out):
                end = cleaned.find(char, index + 1)
                if end != -1:
                    out.append(cleaned[index : end + 1])
                    index = end + 1
                    continue
            quote = char
            out.append(" ")
        elif quote is not None:
            if char == "\\" and quote == '"' and index + 1 < len(cleaned):
                index += 1
            elif char == quote:
                quote = None
            out.append(" ")
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _follows_heredoc_operator(chars: Sequence[str]) -> bool:
    return "".join(chars).rstrip().endswith(("<<", "<<-"))


def strip_inline_comment(raw_line: str) -> str:
    quote: str | None = None
    index = 0
    while index < len(raw_line):
        char = raw_line[index]
        if quote is None:
            if char in {"'", '"'}:
                quote = char
            elif char == "\\" and index + 1 < len(raw_line):
                index += 1
            elif char == "#" and (index == 0 or raw_line[index - 1].isspace()):
                return raw_line[:index].strip()
        elif char == "\\" and quote == '"' and index + 1 < len(raw_line):
            index += 1
        elif char == quote:
            quote = None
        index += 1
    return raw_line.strip()
