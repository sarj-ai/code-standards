from collections import deque
from dataclasses import dataclass
from pathlib import Path
import re
from typing import TYPE_CHECKING, Final, Literal, final, override

from pydantic import NonNegativeInt, PositiveInt

from sarj_standards.libs.adoption import tsconfigs
from sarj_standards.libs.json_boundary import parse_json, parse_jsonc
from sarj_standards.libs.linting.read_tracking import record_read
from sarj_standards.libs.linting.text_rule_base import Finding, Rule, RuleMeta
from sarj_standards.libs.rules import DefaultLevel, ExpectedOutcome, Language, RuleCategory, RuleExample


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from pydantic import JsonValue


_MANAGED_PREFIX: Final = "@sarj/tsconfig"
_EXAMPLE_PATH: Final = "tsconfig.json"
_MAX_EXTENDS_DEPTH: Final = 16
_RELAXED_TARGETS: Final[Mapping[str, bool]] = {
    "strict": False,
    "alwaysStrict": False,
    "noImplicitAny": False,
    "noImplicitThis": False,
    "strictBindCallApply": False,
    "strictBuiltinIteratorReturn": False,
    "strictFunctionTypes": False,
    "strictNullChecks": False,
    "strictPropertyInitialization": False,
    "useUnknownInCatchVariables": False,
    "noUncheckedIndexedAccess": False,
    "noUncheckedSideEffectImports": False,
    "exactOptionalPropertyTypes": False,
    "noImplicitOverride": False,
    "noImplicitReturns": False,
    "noFallthroughCasesInSwitch": False,
    "noPropertyAccessFromIndexSignature": False,
    "erasableSyntaxOnly": False,
    "skipLibCheck": True,
    "allowUnreachableCode": True,
    "allowUnusedLabels": True,
}
_JSONC_TOKEN: Final = re.compile(r'"(?:\\[\s\S]|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/|[{}\[\]:,]')
_SUPPRESSION: Final = re.compile(
    r"^sarj-noqa:\s*(?P<codes>SARJ[0-9]{3}(?:\s*,\s*SARJ[0-9]{3})*)\s+(?:--|[–—])\s+\S",
    re.IGNORECASE,
)

type _ContainerKind = Literal["root", "compiler_options", "object", "array"]
type _ExtendsScope = Literal["managed", "relative", "unmanaged"]


@dataclass(frozen=True, slots=True)
class _RelaxedFlag:
    name: str
    relaxed_value: bool


@dataclass(frozen=True, slots=True)
class _PendingParent:
    path: Path
    depth: PositiveInt


@dataclass(frozen=True, slots=True)
class _CompilerOptionLocations:
    compiler_options_line: NonNegativeInt
    option_lines: Mapping[str, PositiveInt]
    suppressed_lines: frozenset[PositiveInt]


@dataclass(slots=True)
class _OptionScanState:
    source: str
    code: str
    line: PositiveInt = 1
    last_line_pos: NonNegativeInt = 0
    last_code_end: NonNegativeInt = 0
    last_comment_end: NonNegativeInt = 0
    compiler_options_line: NonNegativeInt = 0
    expect_key: bool = False
    pending_compiler_options: bool = False

    def line_at(self, offset: int) -> PositiveInt:
        self.line += self.source.count("\n", self.last_line_pos, offset)
        self.last_line_pos = offset
        return self.line

    def record_comment(self, token: str, start: int, end: int, suppressed_lines: set[PositiveInt]) -> None:
        if token[1] == "/" and "noqa" in token.casefold() and _comment_suppresses_code(token, self.code):
            line = self.line_at(start)
            line_start = self.source.rfind("\n", 0, start) + 1
            has_code = self.last_code_end > line_start or bool(
                self.source[max(line_start, self.last_comment_end) : start].strip()
            )
            suppressed_lines.add(line if has_code else line + 1)
        self.last_comment_end = end

    def record_string(
        self, token: str, start: int, stack: Sequence[_ContainerKind], option_lines: dict[str, PositiveInt]
    ) -> None:
        if stack and self.expect_key:
            container = stack[-1]
            if container == "root":
                if _decode_json_string(token) == "compilerOptions":
                    self.compiler_options_line = self.line_at(start)
                    self.pending_compiler_options = True
                else:
                    self.pending_compiler_options = False
            elif container == "compiler_options":
                option_lines[_decode_json_string(token)] = self.line_at(start)
            self.expect_key = False
        else:
            self.pending_compiler_options = False

    def record_structural(self, first: str, stack: list[_ContainerKind], option_lines: dict[str, PositiveInt]) -> None:
        match first:
            case "{":
                if not stack:
                    stack.append("root")
                elif stack[-1] == "root" and self.pending_compiler_options:
                    stack.append("compiler_options")
                    option_lines.clear()
                else:
                    stack.append("object")
                self.pending_compiler_options = False
                self.expect_key = True
            case "[":
                stack.append("array")
                self.pending_compiler_options = False
                self.expect_key = False
            case "}" | "]":
                if stack:
                    stack.pop()
                self.pending_compiler_options = False
                self.expect_key = False
            case ":":
                self.expect_key = False
            case ",":
                self.pending_compiler_options = False
                self.expect_key = bool(stack) and stack[-1] != "array"
            case _:
                pass


@final
class NoTsconfigStrictnessRelaxation(Rule):
    id = "no-tsconfig-strictness-relaxation"
    documentation = RuleMeta(
        code="SARJ332",
        default_level=DefaultLevel.WARNING,
        summary="Reject tsconfig overrides that relax @sarj/tsconfig strictness flags.",
        rationale=(
            "Extending `@sarj/tsconfig/*` directly or through local relative bases and then disabling strict "
            "compiler flags or enabling `skipLibCheck`, `allowUnreachableCode`, or `allowUnusedLabels` "
            "silently reopens soundness holes across the TypeScript project."
        ),
        remediation=(
            "Remove the strictness relaxation override from `compilerOptions` and fix the underlying type errors "
            "or adopt `@sarj/tsconfig/react.json` / `@sarj/tsconfig/next.json` for frontend emit defaults."
        ),
        category=RuleCategory.CORRECTNESS,
        languages=frozenset({Language.CONFIG}),
        file_patterns=("**/tsconfig.json", "**/tsconfig.*.json"),
        limitations=(
            (
                "Inspects `tsconfig.json` and `tsconfig.*.json` files whose `extends` directly or transitively "
                "(via local relative paths) references `@sarj/tsconfig` or `@sarj/tsconfig/*`. Emit and build "
                "overrides such as `isolatedDeclarations: false` are allowed."
            ),
            (
                "An inline or immediately preceding justified `// sarj-noqa: SARJ332 -- <reason>` comment "
                "suppresses a specific option line; malformed JSONC documents are ignored."
            ),
        ),
        references=("https://www.typescriptlang.org/tsconfig/",),
        examples={
            "relaxed-strict-flag": RuleExample(
                title="Do not disable strictness flags when extending @sarj/tsconfig",
                outcome=ExpectedOutcome.MATCH,
                files={
                    _EXAMPLE_PATH: (
                        '{\n  "extends": "@sarj/tsconfig/react.json",\n'
                        '  "compilerOptions": {\n    "strictNullChecks": false\n  }\n}\n'
                    )
                },
                focus_path=_EXAMPLE_PATH,
                expected_count=1,
                public=True,
            ),
            "preserved-strict-flags": RuleExample(
                title="Preserve all strictness flags inherited from @sarj/tsconfig",
                outcome=ExpectedOutcome.NO_MATCH,
                files={
                    _EXAMPLE_PATH: (
                        '{\n  "extends": "@sarj/tsconfig/react.json",\n'
                        '  "compilerOptions": {\n    "paths": { "@/*": ["./src/*"] }\n  }\n}\n'
                    )
                },
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )

    @override
    def check(self, path: Path, source: str) -> list[Finding]:
        if not tsconfigs.is_tsconfig_name(path.name) or (
            ('"extends"' not in source or '"compilerOptions"' not in source) and "\\u" not in source
        ):
            return []
        try:
            document = parse_jsonc(source)
        except ValueError, RecursionError:
            return []
        match document:
            case {"extends": str() | list() as extends, "compilerOptions": dict() as compiler_options}:
                relaxed = _relaxed_flags(compiler_options)
            case _:
                return []
        if not relaxed or not _extends_managed_tsconfig(path, document, extends):
            return []
        code = self.documentation.code
        locations = _scan_compiler_options(source, code)
        fallback_line = locations.compiler_options_line or 1
        findings: list[Finding] = []
        for flag in relaxed:
            line = locations.option_lines.get(flag.name, fallback_line)
            if line in locations.suppressed_lines:
                continue
            findings.append(
                Finding(
                    path=path,
                    line=line,
                    code=code,
                    message=_relaxation_message(flag),
                )
            )
        return findings


def _relaxed_flags(compiler_options: Mapping[str, JsonValue]) -> tuple[_RelaxedFlag, ...]:
    present = {
        flag
        for flag, value in compiler_options.items()
        if isinstance(value, bool) and _RELAXED_TARGETS.get(flag) is value
    }
    return tuple(_RelaxedFlag(flag, _RELAXED_TARGETS[flag]) for flag in _RELAXED_TARGETS if flag in present)


def _extends_managed_tsconfig(path: Path, document: Mapping[str, JsonValue], extends: str | list[JsonValue]) -> bool:
    scope = _direct_extends_scope(extends)
    if scope != "relative":
        return scope == "managed"
    return _inherits_managed_parent(tsconfigs.normalized(path.absolute()), document)


def _direct_extends_scope(extends: str | list[JsonValue]) -> _ExtendsScope:
    match extends:
        case str() as parent:
            if _is_managed_preset(parent):
                return "managed"
            return "relative" if parent.startswith(".") else "unmanaged"
        case list() as entries:
            has_relative = False
            for entry in entries:
                match entry:
                    case str() as parent if _is_managed_preset(parent):
                        return "managed"
                    case str() as parent if parent.startswith("."):
                        has_relative = True
                    case _:
                        continue
            return "relative" if has_relative else "unmanaged"


def _inherits_managed_parent(origin: Path, document: Mapping[str, JsonValue]) -> bool:
    seen: set[Path] = {origin}
    queue: deque[_PendingParent] = deque()
    for parent in tsconfigs.parents(origin, document):
        if parent not in seen:
            seen.add(parent)
            queue.append(_PendingParent(path=parent, depth=1))
    while queue:
        current = queue.popleft()
        record_read(current.path)
        match _read_tsconfig_jsonc(current.path):
            case dict() as parent_doc:
                if _enqueue_or_match_managed(current, parent_doc, seen, queue):
                    return True
            case _:
                continue
    return False


def _enqueue_or_match_managed(
    current: _PendingParent,
    parent_doc: Mapping[str, JsonValue],
    seen: set[Path],
    queue: deque[_PendingParent],
) -> bool:
    for entry in tsconfigs.inheritance(current.path, parent_doc):
        match entry:
            case str() as preset if _is_managed_preset(preset):
                return True
            case Path() as parent if current.depth < _MAX_EXTENDS_DEPTH and parent not in seen:
                seen.add(parent)
                queue.append(_PendingParent(path=parent, depth=current.depth + 1))
            case _:
                continue
    return False


def _is_managed_preset(entry: str) -> bool:
    return entry == _MANAGED_PREFIX or entry.startswith(f"{_MANAGED_PREFIX}/")


def _read_tsconfig_jsonc(path: Path) -> JsonValue | None:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError, UnicodeDecodeError:
        return None
    try:
        return parse_jsonc(text)
    except ValueError, RecursionError:
        return None


def _scan_compiler_options(source: str, code: str) -> _CompilerOptionLocations:
    state = _OptionScanState(source=_normalize_jsonc_newlines(source), code=code)
    option_lines: dict[str, PositiveInt] = {}
    suppressed_lines: set[PositiveInt] = set()
    stack: list[_ContainerKind] = []

    for match in _JSONC_TOKEN.finditer(state.source):
        token = match.group()
        first = token[0]
        if first == "/":
            state.record_comment(token, match.start(), match.end(), suppressed_lines)
            continue
        state.last_code_end = match.end()
        if first == '"':
            state.record_string(token, match.start(), stack, option_lines)
        else:
            state.record_structural(first, stack, option_lines)

    return _CompilerOptionLocations(
        compiler_options_line=state.compiler_options_line,
        option_lines=option_lines,
        suppressed_lines=frozenset(suppressed_lines),
    )


def _normalize_jsonc_newlines(source: str) -> str:
    clean_source = source.removeprefix("\ufeff")
    if "\r" in clean_source:
        return clean_source.replace("\r\n", "\n").replace("\r", "\n")
    return clean_source


def _decode_json_string(token: str) -> str:
    if "\\" not in token:
        return token[1:-1]
    match parse_json(token):
        case str() as decoded:
            return decoded
        case _:
            return token[1:-1]


def _comment_suppresses_code(comment: str, code: str) -> bool:
    match = _SUPPRESSION.match(comment[2:].strip())
    if match is None:
        return False
    return code in {item.strip().upper() for item in match.group("codes").split(",")}


def _relaxation_message(flag: _RelaxedFlag) -> str:
    if flag.relaxed_value:
        if flag.name == "skipLibCheck":
            return "`compilerOptions.skipLibCheck: true` weakens `@sarj/tsconfig` type checking; remove this override."
        return (
            f"`compilerOptions.{flag.name}: true` relaxes `@sarj/tsconfig` strictness; "
            "remove this override so strict type checking remains enforced."
        )
    return (
        f"`compilerOptions.{flag.name}: false` relaxes `@sarj/tsconfig` strictness; "
        "remove this override so strict type checking remains enforced."
    )
