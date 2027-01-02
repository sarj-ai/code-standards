from dataclasses import dataclass
import re
import tomllib
from typing import TYPE_CHECKING, Final, Literal, final, override

from pydantic import NonNegativeInt, PositiveInt

from sarj_standards.libs.json_boundary import parse_json, parse_jsonc
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from pydantic import JsonValue


_CODE: Final = "SARJ360"
_WRANGLER_FILENAMES: Final = frozenset({"wrangler.jsonc", "wrangler.json", "wrangler.toml"})
_OPENNEXT_ASSETS_SUFFIX: Final = ".open-next/assets"
_JSONC_TOKEN: Final = re.compile(r'"(?:\\[\s\S]|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/|[{}\[\]:,]')
_TOML_STRING_OR_COMMENT: Final = re.compile(
    r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\\n])*"|\'[^\'\n]*\'|#[^\n]*'
)
_SUPPRESSION: Final = re.compile(
    r"^sarj-noqa:\s*(?P<codes>SARJ[0-9]{3}(?:\s*,\s*SARJ[0-9]{3})*)\s+(?:--|[–—])\s+\S",
    re.IGNORECASE,
)
_HTML_HANDLING_MESSAGE: Final = (
    'OpenNext assets with run_worker_first require html_handling = "none" so Cloudflare Static Assets does not '
    "redirect or rewrite ASSETS.fetch() ahead of Next.js routing."
)
_NOT_FOUND_HANDLING_MESSAGE: Final = (
    'OpenNext assets with run_worker_first require not_found_handling = "none" (or omitted) so Cloudflare Static '
    "Assets does not intercept Next.js 404 or SSR routes."
)

type _JsonScopeKind = Literal["root", "assets", "env", "env_entry", "object", "array"]


@final
@dataclass(frozen=True, slots=True)
class _JsonScope:
    kind: _JsonScopeKind
    env_name: str | None = None


@final
@dataclass(frozen=True, slots=True)
class _AssetsBlock:
    env_name: str | None
    directory: str
    run_worker_first: bool | tuple[str, ...] | None
    html_handling: str | None
    has_html_handling: bool
    not_found_handling: str | None
    has_not_found_handling: bool


@final
@dataclass(frozen=True, slots=True)
class _BlockLocations:
    assets_line: int
    key_lines: Mapping[str, int]


@final
@dataclass(frozen=True, slots=True)
class _ScanIndex:
    blocks: Mapping[str | None, _BlockLocations]
    suppressed_lines: frozenset[int]

    def line_for(self, env_name: str | None, key: str) -> int:
        if (block := self.blocks.get(env_name)) is None:
            return 1
        return block.key_lines.get(key, block.assets_line)


@final
class WranglerOpennextHtmlHandling(Rule):
    id = "wrangler-opennext-html-handling"
    documentation = RuleMeta(
        code=_CODE,
        default_level=DefaultLevel.WARNING,
        summary='An OpenNext Cloudflare worker with assets.run_worker_first needs html_handling set to "none".',
        rationale=(
            'Cloudflare Workers Static Assets defaults html_handling to "auto-trailing-slash". When an OpenNext '
            "worker enables assets.run_worker_first (true or a path pattern list with at least one positive pattern) "
            'against ".open-next/assets", OpenNext calls env.ASSETS.fetch(request) internally; without html_handling '
            'set to "none", Cloudflare\'s static asset layer can redirect or rewrite HTML/trailing-slash URLs and '
            "conflict with Next.js routing, middleware, or basePath. Setting not_found_handling to anything other "
            'than "none" similarly hijacks Next.js dynamic and 404 routes.'
        ),
        remediation=(
            'Set "html_handling": "none" (and keep "not_found_handling" as "none" or omitted) inside the OpenNext '
            "assets block of wrangler.jsonc, wrangler.json, or wrangler.toml."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/wrangler.jsonc", "**/wrangler.json", "**/wrangler.toml"),
        limitations=(
            'Applies only to wrangler.jsonc, wrangler.json, and wrangler.toml files whose assets.directory targets ".open-next/assets" and whose assets.run_worker_first is true or a list containing at least one positive pattern.',
            "Syntactically invalid JSON, JSONC, or TOML configs are skipped rather than reported.",
            "Suppress a finding in JSONC with `// sarj-noqa: SARJ360 -- <reason>` or `/* sarj-noqa: SARJ360 -- <reason> */`, and in TOML with `# sarj-noqa: SARJ360 -- <reason>`, inline or on the preceding line.",
        ),
        examples={
            "missing-html-handling": RuleExample(
                title="OpenNext worker enables run_worker_first without html_handling",
                outcome=ExpectedOutcome.MATCH,
                files={
                    "apps/web/wrangler.jsonc": (
                        "{\n"
                        '  "name": "web",\n'
                        '  "main": ".open-next/worker.js",\n'
                        '  "assets": {\n'
                        '    "directory": ".open-next/assets",\n'
                        '    "binding": "ASSETS",\n'
                        '    "run_worker_first": true\n'
                        "  }\n"
                        "}\n"
                    )
                },
                focus_path="apps/web/wrangler.jsonc",
                expected_count=1,
                public=True,
            ),
            "explicit-none-html-handling": RuleExample(
                title='OpenNext worker disables static HTML rewriting with html_handling: "none"',
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    "apps/web/wrangler.jsonc": (
                        "{\n"
                        '  "name": "web",\n'
                        '  "main": ".open-next/worker.js",\n'
                        '  "assets": {\n'
                        '    "directory": ".open-next/assets",\n'
                        '    "binding": "ASSETS",\n'
                        '    "run_worker_first": true,\n'
                        '    "html_handling": "none",\n'
                        '    "not_found_handling": "none"\n'
                        "  }\n"
                        "}\n"
                    )
                },
                focus_path="apps/web/wrangler.jsonc",
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if (
            path.name not in _WRANGLER_FILENAMES
            or (".open-next" not in source and "\\u" not in source)
            or (raw := _parse_raw_config(path.suffix, source)) is None
        ):
            return []
        blocks = _extract_opennext_assets_blocks(raw)
        if not blocks:
            return []
        normalized_source = source.replace("\r\n", "\n").replace("\r", "\n")
        index = (
            _scan_toml(normalized_source)
            if path.suffix == ".toml"
            else _scan_json(normalized_source, allow_comments=path.suffix == ".jsonc")
        )
        findings: list[Finding] = []
        for block in blocks:
            if _run_worker_first_enabled(block):
                findings.extend(_findings_for_block(block, index, path))
        return findings


def _findings_for_block(block: _AssetsBlock, index: _ScanIndex, path: Path) -> list[Finding]:
    findings: list[Finding] = []
    if block.html_handling != "none":
        target_key = "html_handling" if block.has_html_handling else "run_worker_first"
        line = index.line_for(block.env_name, target_key)
        if line not in index.suppressed_lines:
            findings.append(Finding(code=_CODE, message=_HTML_HANDLING_MESSAGE, path=path, line=line))
    if block.has_not_found_handling and block.not_found_handling != "none":
        line = index.line_for(block.env_name, "not_found_handling")
        if line not in index.suppressed_lines:
            findings.append(Finding(code=_CODE, message=_NOT_FOUND_HANDLING_MESSAGE, path=path, line=line))
    return findings


def _parse_raw_config(suffix: str, source: str) -> Mapping[str, JsonValue] | None:
    parser = tomllib.loads if suffix == ".toml" else (parse_jsonc if suffix == ".jsonc" else parse_json)
    try:
        parsed: object = parser(source)
    except ValueError, RecursionError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _extract_opennext_assets_blocks(raw: Mapping[str, JsonValue]) -> list[_AssetsBlock]:
    blocks: list[_AssetsBlock] = []
    if (top := _parse_assets_block(raw.get("assets"), env_name=None)) is not None:
        blocks.append(top)
    envs = raw.get("env")
    if isinstance(envs, dict):
        for env_name, env_value in envs.items():
            if not isinstance(env_value, dict):
                continue
            if (env_block := _parse_assets_block(env_value.get("assets"), env_name=env_name)) is not None:
                blocks.append(env_block)
    return blocks


def _parse_assets_block(value: JsonValue | None, *, env_name: str | None) -> _AssetsBlock | None:
    if not isinstance(value, dict):
        return None
    directory = value.get("directory")
    if not isinstance(directory, str) or not _is_opennext_directory(directory):
        return None
    rwf_raw = value.get("run_worker_first")
    rwf: bool | tuple[str, ...] | None
    if type(rwf_raw) is bool:
        rwf = rwf_raw
    elif isinstance(rwf_raw, list) and all(isinstance(item, str) for item in rwf_raw):
        rwf = tuple(item for item in rwf_raw if isinstance(item, str))
    else:
        rwf = None
    html_raw = value.get("html_handling")
    not_found_raw = value.get("not_found_handling")
    return _AssetsBlock(
        env_name=env_name,
        directory=directory,
        run_worker_first=rwf,
        html_handling=html_raw if isinstance(html_raw, str) else None,
        has_html_handling="html_handling" in value,
        not_found_handling=not_found_raw if isinstance(not_found_raw, str) else None,
        has_not_found_handling="not_found_handling" in value,
    )


def _is_opennext_directory(directory: str) -> bool:
    normalized = directory.replace("\\", "/").strip("/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized == _OPENNEXT_ASSETS_SUFFIX or normalized.endswith(f"/{_OPENNEXT_ASSETS_SUFFIX}")


def _run_worker_first_enabled(block: _AssetsBlock) -> bool:
    if block.run_worker_first is True:
        return True
    if isinstance(block.run_worker_first, tuple):
        return any((stripped := entry.strip()) and not stripped.startswith("!") for entry in block.run_worker_first)
    return False


@dataclass(slots=True)
class _JsonScanState:
    source: str
    allow_comments: bool
    line: PositiveInt = 1
    last_line_pos: NonNegativeInt = 0
    last_code_end: NonNegativeInt = 0
    last_comment_end: NonNegativeInt = 0
    expect_key: bool = False
    pending_key: str | None = None
    pending_key_line: PositiveInt = 1

    def line_at(self, offset: int) -> int:
        self.line += self.source.count("\n", self.last_line_pos, offset)
        self.last_line_pos = offset
        return self.line

    def record_comment(self, token: str, start: int, end: int, suppressed: set[int]) -> None:
        if self.allow_comments and "noqa" in token.casefold() and _jsonc_comment_suppresses(token):
            line = self.line_at(start)
            line_start = self.source.rfind("\n", 0, start) + 1
            has_code = self.last_code_end > line_start or bool(
                self.source[max(line_start, self.last_comment_end) : start].strip()
            )
            suppressed.add(line if has_code else self.line_at(end) + 1)
        self.last_comment_end = end


def _scan_json(source: str, *, allow_comments: bool) -> _ScanIndex:
    state = _JsonScanState(source=source, allow_comments=allow_comments)
    stack: list[_JsonScope] = []
    block_assets_lines: dict[str | None, int] = {}
    block_key_lines: dict[str | None, dict[str, int]] = {}
    suppressed: set[int] = set()

    for match in _JSONC_TOKEN.finditer(source):
        token = match.group()
        first = token[0]
        if first == "/":
            state.record_comment(token, match.start(), match.end(), suppressed)
            continue
        state.last_code_end = match.end()
        if first == '"':
            if stack and state.expect_key:
                decoded = _decode_json_string(token)
                line = state.line_at(match.start())
                current = stack[-1]
                if current.kind == "assets" and decoded is not None:
                    block_key_lines.setdefault(current.env_name, {})[decoded] = line
                state.pending_key = decoded
                state.pending_key_line = line
                state.expect_key = False
            else:
                state.pending_key = None
        else:
            _step_json_structural(first, stack, state, block_assets_lines, block_key_lines)

    return _ScanIndex(
        blocks={
            env_name: _BlockLocations(assets_line=line, key_lines=block_key_lines.get(env_name, {}))
            for env_name, line in block_assets_lines.items()
        },
        suppressed_lines=frozenset(suppressed),
    )


def _step_json_structural(
    token: str,
    stack: list[_JsonScope],
    state: _JsonScanState,
    block_assets_lines: dict[str | None, int],
    block_key_lines: dict[str | None, dict[str, int]],
) -> None:
    match token:
        case "{":
            if not stack:
                stack.append(_JsonScope(kind="root"))
            elif stack[-1].kind == "root" and state.pending_key == "assets":
                stack.append(_JsonScope(kind="assets", env_name=None))
                block_assets_lines[None] = state.pending_key_line
                block_key_lines[None] = {}
            elif stack[-1].kind == "root" and state.pending_key == "env":
                stack.append(_JsonScope(kind="env"))
            elif stack[-1].kind == "env" and state.pending_key is not None:
                stack.append(_JsonScope(kind="env_entry", env_name=state.pending_key))
            elif stack[-1].kind == "env_entry" and state.pending_key == "assets":
                env_name = stack[-1].env_name
                stack.append(_JsonScope(kind="assets", env_name=env_name))
                block_assets_lines[env_name] = state.pending_key_line
                block_key_lines[env_name] = {}
            else:
                stack.append(_JsonScope(kind="object"))
            state.pending_key = None
            state.expect_key = True
        case "[":
            stack.append(_JsonScope(kind="array"))
            state.pending_key = None
            state.expect_key = False
        case "}" | "]":
            if stack:
                stack.pop()
            state.pending_key = None
            state.expect_key = False
        case ",":
            state.pending_key = None
            state.expect_key = bool(stack) and stack[-1].kind != "array"
        case ":":
            state.expect_key = False
        case _:
            return


def _decode_json_string(token: str) -> str | None:
    try:
        parsed = parse_json(token)
    except ValueError:
        return None
    return parsed if isinstance(parsed, str) else None


def _jsonc_comment_suppresses(token: str) -> bool:
    if token.startswith("//"):
        body = token[2:].strip()
    elif token.startswith("/*") and token.endswith("*/"):
        body = token[2:-2].strip()
    else:
        return False
    return _comment_body_suppresses(body)


def _comment_body_suppresses(body: str) -> bool:
    if (match := _SUPPRESSION.match(body)) is None:
        return False
    return _CODE in {code.strip().upper() for code in match.group("codes").split(",")}


def _scan_toml(source: str) -> _ScanIndex:
    block_assets_lines: dict[str | None, int] = {}
    block_key_lines: dict[str | None, dict[str, int]] = {}
    suppressed: set[int] = set()
    table_path: tuple[str, ...] = ()

    code_without_comments = _strip_toml_comments_and_collect_suppressions(source, suppressed)
    for line_no, raw_line in enumerate(code_without_comments.splitlines(), start=1):
        table_path = _process_toml_line(raw_line.strip(), line_no, table_path, block_assets_lines, block_key_lines)

    return _ScanIndex(
        blocks={
            env_name: _BlockLocations(assets_line=line, key_lines=block_key_lines.get(env_name, {}))
            for env_name, line in block_assets_lines.items()
        },
        suppressed_lines=frozenset(suppressed),
    )


def _process_toml_line(
    stripped: str,
    line_no: int,
    table_path: tuple[str, ...],
    block_assets_lines: dict[str | None, int],
    block_key_lines: dict[str | None, dict[str, int]],
) -> tuple[str, ...]:
    if not stripped:
        return table_path
    if stripped.startswith("[["):
        return ()
    if stripped.startswith("[") and stripped.endswith("]"):
        if (header := _parse_toml_key_path(stripped[1:-1].strip())) is None:
            return table_path
        if (env_name := _assets_env_from_path(header)) is not None or header == ("assets",):
            block_assets_lines.setdefault(env_name, line_no)
        return header
    if (eq_index := _find_toml_equals(stripped)) is None or (
        key_path := _parse_toml_key_path(stripped[:eq_index].strip())
    ) is None:
        return table_path
    _record_toml_assignment(
        (*table_path, *key_path), stripped[eq_index + 1 :].strip(), line_no, block_assets_lines, block_key_lines
    )
    return table_path


def _strip_toml_comments_and_collect_suppressions(source: str, suppressed: set[int]) -> str:
    out: list[str] = []
    pos = 0
    for match in _TOML_STRING_OR_COMMENT.finditer(source):
        token = match.group()
        if not token.startswith("#"):
            out.append(source[pos : match.end()])
            pos = match.end()
            continue
        out.append(source[pos : match.start()])
        line_start = source.rfind("\n", 0, match.start()) + 1
        line_no = source.count("\n", 0, match.start()) + 1
        if "noqa" in token.casefold() and _comment_body_suppresses(token[1:].strip()):
            suppressed.add(line_no if bool(source[line_start : match.start()].strip()) else line_no + 1)
        pos = match.end()
    out.append(source[pos:])
    return "".join(out)


def _parse_toml_key_path(segment: str) -> tuple[str, ...] | None:
    try:
        parsed: JsonValue = tomllib.loads(f"{segment} = 0")
    except ValueError:
        return None
    parts: list[str] = []
    current: JsonValue = parsed
    while isinstance(current, dict) and len(current) == 1:
        key, value = next(iter(current.items()))
        parts.append(key)
        current = value
    return tuple(parts) if parts else None


def _assets_env_from_path(path: tuple[str, ...]) -> str | None:
    match path:
        case ("env", env_name, "assets"):
            return env_name
        case _:
            return None


def _find_toml_equals(line: str) -> int | None:
    in_quote: str | None = None
    escaped = False
    for idx, ch in enumerate(line):
        if in_quote is not None:
            if in_quote == '"' and not escaped and ch == "\\":
                escaped = True
                continue
            if not escaped and ch == in_quote:
                in_quote = None
            escaped = False
        elif ch in {'"', "'"}:
            in_quote = ch
        elif ch == "=":
            return idx
    return None


def _record_toml_assignment(
    full_path: tuple[str, ...],
    rhs: str,
    line_no: int,
    block_assets_lines: dict[str | None, int],
    block_key_lines: dict[str | None, dict[str, int]],
) -> None:
    match full_path:
        case ("assets",):
            _record_toml_inline_table(None, rhs, line_no, block_assets_lines, block_key_lines)
        case ("env", env_name, "assets"):
            _record_toml_inline_table(env_name, rhs, line_no, block_assets_lines, block_key_lines)
        case ("assets", key):
            block_assets_lines.setdefault(None, line_no)
            block_key_lines.setdefault(None, {})[key] = line_no
        case ("env", env_name, "assets", key):
            block_assets_lines.setdefault(env_name, line_no)
            block_key_lines.setdefault(env_name, {})[key] = line_no
        case _:
            return


def _record_toml_inline_table(
    env_name: str | None,
    rhs: str,
    line_no: int,
    block_assets_lines: dict[str | None, int],
    block_key_lines: dict[str | None, dict[str, int]],
) -> None:
    block_assets_lines[env_name] = line_no
    if not (rhs.startswith("{") and rhs.endswith("}")):
        return
    try:
        parsed_inline: Mapping[str, JsonValue] = tomllib.loads(f"assets = {rhs}")
    except ValueError:
        return
    inline: JsonValue = parsed_inline.get("assets")
    if isinstance(inline, dict):
        key_map = block_key_lines.setdefault(env_name, {})
        for key in inline:
            key_map[key] = line_no
