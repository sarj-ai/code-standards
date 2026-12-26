/**
 * @fileoverview no-comment-cruft — commented-out code, section banners and file-header preambles are volume the reader pays for and nothing maintains.
 *
 * Port of the 18.x `no-comment-cruft` rule. The comment analysis is
 * unchanged; per-file state is reset in `before()`.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/no-comment-cruft.test.ts
 */

import type { Comment, Fix, FixFn } from "@oxlint/plugins";

import { defineRule, type Node, type SourceCode } from "../types.js";
import { commentLineEndings, ownLineCommentRemovalRange } from "../utils/comment-edits.js";
import {
  codeTokens,
  contentTokens,
  hasExternalReference,
  isProtected,
  restates,
  restatableStatementBelow,
  restatesStatementHead,
} from "../utils/comments.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const LEADING_PREAMBLE_MIN = 4;
const WALL_MIN_STATEMENTS = 4;
const WALL_MIN_COMMENTS = 3;
const WALL_MIN_COMMENTED_RATIO = 0.6;
const WALL_MIN_WEAK_RATIO = 0.75;
const WALL_MAX_WORDS = 18;
const WALL_MAX_NOVEL_WORDS = 2;
const RATIONALE_WORDS = [
  "when", "because", "if", "so that", "due to", "for", "instead of", "to prevent", "to avoid", "only",
] as const;
const WALL_NARRATION_RE =
  /^(?:first(?:ly)?|second(?:ly)?|third(?:ly)?|then|next|now|finally|lastly|add|append|assign|await|build|calculate|call|check|clear|close|compute|convert|copy|count|create|declare|define|delete|extract|fetch|filter|find|format|generate|get|handle|initialize|insert|iterate|join|load|log|loop|map|merge|open|parse|print|process|push|read|remove|render|reset|return|save|send|set|setup|sort|split|start|stop|store|update|validate|wrap|write)(?:s|es|d|ed|ing)?\b/i;
const WALL_STEP_PREFIX_RE = /^(?:\d+[.)]|(?:phase|step)\s+\d+\s*:)\s*/i;

// Require punctuation after step adverbs so ordinary prose does not match.
const STEP_NARRATION_RE =
  /^(?:first(?:ly)?|second(?:ly)?|third(?:ly)?|then|next|after(?:wards| that)?|finally|lastly|now)\s*[,:]\s*\S/i;

// These phrases name debt; `isBareDeferral` handles content-free `for now` notes.
const META_COMMENTARY_RE =
  /\b(?:keeping (?:it|this) simple|could be (?:refactored|improved|cleaned up|simplified)|refactor(?:ed|ing)? (?:later|this)|not sure (?:if|whether|why|how)|quick[- ](?:and[- ]dirty|fix)|(?:a |bit of a )?hacky|is a hack|temporary (?:solution|workaround|fix|hack)|revisit (?:this|later|below)|clean (?:this|it) up|not ideal|placeholder for now)\b/i;

const EDITORIAL_PLACEHOLDER_RE =
  /^(?:(?:implementation omitted|existing code here|your code here|rest of (?:the )?code (?:is )?unchanged|same as above|placeholder implementation)\s*[.!]?|in a real (?:app(?:lication)?|implementation),?\s+(?:this|we|you|it)\s+would\s+(?:call|fetch|generate|download|persist|save|send|store|write)\b[^,;]*[.!]?)$/i;

const FOR_NOW_RE = /\bfor now\b/i;
const JSDOC_DEBT_RE = /^@?(?:todo|fixme)\b/i;

// Stopwords do not identify what is deferred.
const DEFERRAL_STOPWORDS: ReadonlySet<string> = new Set([
  "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "could", "do",
  "does", "for", "from", "had", "has", "have", "here", "i", "in", "is", "it",
  "its", "just", "may", "might", "no", "not", "now", "of", "on", "only", "our",
  "shall", "should", "so", "still", "that", "the", "then", "there", "this",
  "to", "us", "was", "we", "were", "will", "with", "would", "you", "your",
]);

/** Most content words a `for now` comment may carry and still be pure deferral. */
const DEFERRAL_MAX_CONTENT_WORDS = 2;

function isSectionLabel(text: string): boolean {
  const match = SECTION_LABEL_RE.exec(text);
  return match !== null && SECTION_LABEL_WORDS.has((match[1] ?? "").toLowerCase());
}

// Suppression and tool directives are instructions, not prose.
const DIRECTIVE_RE =
  /^(eslint\b|eslint-|sarj-noqa\b|@ts-|prettier-ignore|prettier\b|biome-|c8\b|v8\b|istanbul\b|@type\b|@vite|webpack|<reference|<amd|global\b|noinspection|hack\b|xxx\b)/i;

const LICENSE_RE =
  /copyright|licen[cs]ed?|spdx|permission is hereby granted|all rights reserved/i;

// Multiple explanatory list items form a walkthrough, not a content-free preamble.
const ENUMERATED_ITEM_RE = /^(?:\d+[.):]|[-*•])\s+\S/;
const ENUMERATED_ITEM_MIN_WORDS = 3;
const ENUMERATED_PREAMBLE_MIN_ITEMS = 2;

const BANNER_FULL_RE = /^[\s\-=*#~_+.]{4,}$/;
const CRON_WILDCARDS_RE = /^\*(?:[\t ]+\*)+$/u;
const FRAME_OR_COLUMN_RULE_RE = /[+~_]|[-=*#]{2}[\t ]+[-=*#]{2}/u;
const FRAMED_LICENSE_RE = /\([cC]\) ?\d|©|\bMIT\b|\bApache\b|Source Code Form/u;
const INTRODUCES_SAMPLE_RE = /(?:\S+\s+){3,}\S*:$/u;
const ENDS_IN_NUMBER_RE = /\d$/u;
const DRAWN_CELL_RE = /[|\u2500-\u257F]|[^\s.!?:](?:\t| {2,})\S/u;
const BANNER_RUN_RE = /={4,}|-{4,}|#{4,}|\*{4,}|~{4,}|[\u2500-\u257f]{4,}/;

const REGION_MARKER_RE = /^#?(?:end)?region\b(.*)$/i;
const REGION_TITLE_RE = /^[\s:\-\u2013\u2014]*\w[\w \-/&+]*$/;
const REGION_TITLE_MAX_WORDS = 5;
const REGION_PROSE_VERB_RE =
  /^(?:is|are|was|were|comes?|defaults?|derives?|inherits?|depends?|uses?|maps?|resolves?)\b/i;

// A triple-slash `///` directive keeps its third `/` after ESLint strips the
// leading `//`, so strip 1–2 leading slashes (not exactly two) for `<reference`.
function stripCommentMarker(line: string): string {
  return line.replace(/^\s*\/{1,2}/, "").replace(/^\s*\*+/, "").trim();
}

const SECTION_LABEL_WORDS: ReadonlySet<string> = new Set([
  "actions", "components", "config", "configuration", "constant", "constants",
  "enums", "exports", "fixtures", "getters", "globals", "handler", "handlers",
  "helper", "helpers", "hook", "hooks", "imports", "interfaces", "main",
  "mocks", "models", "mutations", "props", "queries", "reducers", "routes",
  "schemas", "selectors", "setters", "setup", "state", "styles", "teardown",
  "type", "types", "util", "utilities", "utils",
]);
const SECTION_LABEL_RE = /^([A-Za-z]+)\s*:?\s*$/;

function isDirective(text: string): boolean {
  return DIRECTIVE_RE.test(text.trim());
}

// Match two-to-four shouted words; preserve acronyms and numbered standards.
const SHOUTED_LABEL_RE = /^[A-Z]{2,}(?:[ -][A-Z]{2,}){1,3}$/;

const HELPER_OPENER_RE = /^(?:a\s+)?helper\s+(?:function|method|component|hook|class|type|util(?:ity)?)\b/i;

// Match walkthrough `let's`, but preserve third-person `lets` explanations.
const LETS_RE =
  /^let'?s\s+(?:not\s+|just\s+|now\s+|first\s+)?(?:add|append|assign|await|build|calculate|call|check|clear|close|compute|convert|copy|count|create|declare|decrement|define|delete|extract|fetch|filter|find|format|generate|get|handle|increment|init|initialise|initialize|insert|iterate|join|load|log|loop|map|merge|open|parse|print|process|push|read|remove|render|reset|return|save|send|set|setup|sort|split|start|stop|store|update|validate|wrap|write)(?:s|es|ed|ing)?\b/i;

// Flag an isolated numbered step; preserve walkthrough runs and JSX labels.
const ENUMERATION_RE = /^(?:\d+[.)]\s+\S|(?:phase|step)\s+\d+\b)/i;

const DUMMY_TRANSLATION_RE = /^(?:increment|return|returns|get|gets|set\b(?! up\b)|sets\b(?! up\b)|function to|method to)\b/i;

const DIAGRAM_ARROW_RE = /[-=~]{2,}>|<[-=~]{2,}/;

const CODE_KEYWORD_RE =
  /^(import |export |const |let |var |function\b|class |interface |type \w|enum |return\b|throw |await |async |if\s*\(|for\s*\(|while\s*\(|switch\s*\(|new |console\.)/;
const CODE_TAIL_RE = /[;{}()]\s*$|=>\s*$|,\s*$/;
// Require an identifier LHS and code tail so prose equations do not match.
const ASSIGN_RE = /^[A-Za-z_$][\w.$[\]]*\s*(?:=(?![=>])|\+=|-=|\*=)\s*\S.*[;)}\]]\s*$/;
const DECLARATION_RE = /^(?:export\s+)?(?:declare\s+)?(?:const|let|var)\s+[A-Za-z_$][\w$]*(?:\s*:\s*[^=]+)?\s*=\s*(?:[A-Za-z_$][\w.$]*(?:\s*\(|\s*$)|["'`]|\[|\{|\d|true\b|false\b|null\b|undefined\b|new\b|await\b|async\b|function\b|class\b)/;
const CALL_RE = /^[A-Za-z_$][\w.$]*\([^)]*\)\s*;?\s*$/;
const ASSERTION_CODE_RE = /^(?:await\s+)?(?:expect(?:TypeOf)?|assert(?:\.\w+)?)\s*\(/;

// Route contracts are documentation even when their request/response examples
// contain braces, assignments and arrows that individually resemble code.
const HTTP_CONTRACT_RE =
  /\b(?:GET|HEAD|OPTIONS|PATCH|POST|PUT|DELETE)\s+(?:https?:\/\/|\/|\{[A-Za-z_$])/;

// `baseline = the least valuable use (what the land yields untouched)` is an
// equation in prose, not a disabled assignment. The explanatory relative
// clause is deliberately required so ordinary call assignments still match.
const PROSE_ASSIGNMENT_RE =
  /^[A-Za-z_$][\w.$[\]]*\s*=\s*[A-Za-z][A-Za-z '-]{2,}\s+\((?:how|what|when|where|which|who|why)\b[^)]*\)[.!]?$/i;

// Placeholders that only appear in grammar productions / desugaring examples,
// never in real code: `%sent%`, `[opt]`, a standalone `<FunctionBody>`, `…` / `...`.
const PSEUDOCODE_RE =
  /%\w+%|\[opt\]|(?:^|\s)<[A-Za-z]\w*>|\b[A-Za-z_$][\w$]*\s+x\d+\b|…|\.\.\./;
const CALL_LABEL_RE = /^([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\([^;{}]*\)$/;
const MULTIPLIER_PSEUDOCODE_RE = /\b[A-Za-z_$][\w$]*\s+x\d+\b/;

function isBanner(text: string): boolean {
  const t = text.trim();
  if (!t) return false;
  if (BANNER_FULL_RE.test(t) || isRegionMarker(t)) return true;
  return BANNER_RUN_RE.test(t) && !DIAGRAM_ARROW_RE.test(t);
}

function isRegionMarker(text: string): boolean {
  const match = REGION_MARKER_RE.exec(text);
  if (match === null) return false;
  const title = (match[1] ?? "").trim();
  if (title.length === 0) return true;
  if (REGION_PROSE_VERB_RE.test(title) || !REGION_TITLE_RE.test(title)) return false;
  return title.split(/\s+/).length <= REGION_TITLE_MAX_WORDS;
}

function looksLikeCode(text: string, allowCall = true): boolean {
  const t = text.trim();
  if (!t || PROSE_ASSIGNMENT_RE.test(t)) return false;
  if (CODE_KEYWORD_RE.test(t) && CODE_TAIL_RE.test(t) || DECLARATION_RE.test(t) || ASSIGN_RE.test(t) || ASSERTION_CODE_RE.test(t)) return true;
  return allowCall && CALL_RE.test(t);
}

function hasPseudocode(text: string): boolean {
  return PSEUDOCODE_RE.test(text);
}

function testCallMatrixStems(comments: readonly Comment[]): ReadonlySet<string> {
  const stems = new Set<string>();
  for (const comment of comments) {
    const body = stripCommentMarker(comment.value);
    const stem = CALL_LABEL_RE.exec(body)?.[1];
    if (stem !== undefined && MULTIPLIER_PSEUDOCODE_RE.test(body)) stems.add(stem);
  }
  return stems;
}

/** An explanatory item of a numbered/bulleted walkthrough. */
function isEnumeratedProseItem(text: string): boolean {
  const t = text.trim();
  return ENUMERATED_ITEM_RE.test(t) && t.split(/\s+/).length >= ENUMERATED_ITEM_MIN_WORDS;
}

// A prose lead-in preceding a code-shaped line marks that line as an
// illustration (`// For example:`, a grammar production `FunctionExpression:`),
// not commented-out code.
function isProse(text: string): boolean {
  const t = text.trim();
  if (!t) return false;
  if (t.endsWith(":") || /[.!?]$/.test(t) &&
    /\s/.test(t) &&
    /[a-z]/.test(t) &&
    !looksLikeCode(t) &&
    t.split(/\s+/).length >= 3) return true;
  return false;
}

function isRedundantNarration(
  body: string,
  statementBelow: string | null,
  { standalone, isolatedEnumeration, nested }: { standalone: boolean; isolatedEnumeration: boolean; nested: boolean },
): boolean {
  const t = body.trim();
  if (!t || looksLikeCode(t) || hasPseudocode(t)) return false;
  if (!standalone) return restatesStatementHead(t, statementBelow);
  if (isNarrationPhrase(t) || isDummyTranslation(t, statementBelow) || !nested && isSectionLabel(t) || isolatedEnumeration && ENUMERATION_RE.test(t)) return true;
  return restatesStatementHead(t, statementBelow);
}

/** Wording that narrates by itself: unjustified step adverbs, debt meta-commentary or bare deferrals, helper openers, `let's`. */
function isNarrationPhrase(text: string): boolean {
  if ((STEP_NARRATION_RE.test(text) || META_COMMENTARY_RE.test(text) || isBareDeferral(text)) && !JUSTIFICATION_RE.test(text)) return true;
  return HELPER_OPENER_RE.test(text) || LETS_RE.test(text);
}

/** A two-to-four word `returns x` / `set y` gloss, with no rationale, that restates the whole statement below. */
function isDummyTranslation(text: string, statementBelow: string | null): boolean {
  const words = text.split(/\s+/);
  if (words.length <= 1 || words.length > 4 || !DUMMY_TRANSLATION_RE.test(text) || /[():=]/.test(text)) return false;
  const lower = text.toLowerCase();
  return !RATIONALE_WORDS.some((word) => lower.includes(word)) && restatesWholeStatement(text, statementBelow);
}

const JUSTIFICATION_RE =
  /\b(?:because|since|until|due to|so that|so we|so it|so the|otherwise|which is why|in order to|to avoid|to work around|to prevent|backwards? compat(?:ibility)?|for compatibility)\b/i;

/** Match `for now` only when at most two content words identify the deferral. */
function isBareDeferral(text: string): boolean {
  if (!FOR_NOW_RE.test(text)) return false;
  const rest = text.replace(FOR_NOW_RE, " ");
  const content = (rest.match(/[A-Za-z][\w']*/g) ?? []).filter(
    (word) => !DEFERRAL_STOPWORDS.has(word.toLowerCase()),
  );
  return content.length <= DEFERRAL_MAX_CONTENT_WORDS;
}

/** Apply total corroboration to the whole statement, including call arguments. */
function restatesWholeStatement(body: string, statement: string | null): boolean {
  return statement !== null && restatesStatementHead(body, statement.replaceAll("(", " "));
}

// Outside these containers, a short label groups expression elements.
const STATEMENT_CONTAINERS: ReadonlySet<string> = new Set([
  "Program",
  "BlockStatement",
  "ClassBody",
  "StaticBlock",
  "SwitchCase",
  "TSModuleBlock",
  "TSInterfaceBody",
]);

interface CommentWall {
  readonly leader: Comment;
  readonly members: ReadonlySet<Comment>;
}

interface WallEntry {
  readonly comment: Comment;
  /** The commented statement's index among its container's statements. */
  readonly index: number;
  readonly weak: boolean;
}

/** Group a container's commented statements into runs at most two statements apart. */
function statementClusters(entries: readonly WallEntry[]): WallEntry[][] {
  const clusters: WallEntry[][] = [];
  for (const entry of entries.toSorted((left, right) => left.index - right.index)) {
    const cluster = clusters.at(-1);
    const previous = cluster?.at(-1);
    if (cluster !== undefined && previous !== undefined && entry.index <= previous.index + 2) cluster.push(entry);
    else clusters.push([entry]);
  }
  return clusters;
}

/** The wall a cluster forms when it spans enough statements and most of its comments are weak walkthrough. */
function clusterWall(cluster: readonly WallEntry[]): CommentWall | null {
  const first = cluster[0];
  const last = cluster.at(-1);
  if (first === undefined || last === undefined) return null;
  const span = last.index - first.index + 1;
  const weak = cluster.filter((entry) => entry.weak).map((entry) => entry.comment);
  const leader = weak[0];
  if (
    leader === undefined ||
    span < WALL_MIN_STATEMENTS ||
    weak.length < WALL_MIN_COMMENTS ||
    cluster.length / span < WALL_MIN_COMMENTED_RATIO ||
    weak.length / cluster.length < WALL_MIN_WEAK_RATIO
  ) {
    return null;
  }
  return { leader, members: new Set(weak) };
}

interface WallAttachment {
  readonly container: Node;
  readonly index: number;
  readonly statement: string;
}

function statementAttachmentBelow(
  comment: Comment,
  sourceCode: Pick<SourceCode, "getNodeByRangeIndex" | "getTokenAfter" | "getText">,
): WallAttachment | null {
  const token = sourceCode.getTokenAfter(comment, { includeComments: false });
  if (
    token === null ||
    token.loc.start.line !== comment.loc.end.line + 1 ||
    token.loc.start.column !== comment.loc.start.column
  ) {
    return null;
  }
  for (
    let node: Node | null | undefined = sourceCode.getNodeByRangeIndex(token.range[0]);
    node?.parent != null;
    node = node.parent
  ) {
    if (!STATEMENT_CONTAINERS.has(node.parent.type) || !WALL_STATEMENTS.has(node.type)) {
      continue;
    }
    const siblings = directStatements(node.parent);
    const index = siblings.indexOf(node);
    return index < 0
      ? null
      : { container: node.parent, index, statement: sourceCode.getText(node) };
  }
  return null;
}

const WALL_STATEMENTS: ReadonlySet<string> = new Set([
  "ExpressionStatement",
  "ReturnStatement",
  "ThrowStatement",
  "VariableDeclaration",
  "IfStatement",
  "ForStatement",
  "ForOfStatement",
  "ForInStatement",
  "WhileStatement",
  "DoWhileStatement",
  "SwitchStatement",
  "TryStatement",
]);

function directStatements(container: Node): readonly Node[] {
  switch (container.type) {
    case "Program":
    case "BlockStatement":
    case "ClassBody":
    case "StaticBlock":
    case "TSModuleBlock":
    case "TSInterfaceBody":
      return container.body;
    case "SwitchCase":
      return container.consequent;
    default:
      return [];
  }
}

function isWeakWalkthroughComment(body: string, statement: string): boolean {
  const normalized = body.replace(WALL_STEP_PREFIX_RE, "");
  if (
    normalized.length === 0 ||
    normalized.endsWith("?") ||
    normalized.split(/\s+/).length > WALL_MAX_WORDS ||
    isDirective(normalized) ||
    isProtected(normalized) ||
    !WALL_NARRATION_RE.test(normalized)
  ) {
    return false;
  }
  const words = contentTokens(normalized);
  const described = words.slice(1);
  if (described.length === 0) return false;
  const code = codeTokens(statement);
  const matched = described.filter((word) => restates([word], code)).length;
  return (
    matched / described.length >= 0.5 &&
    described.length - matched <= WALL_MAX_NOVEL_WORDS
  );
}

/** Type-member containers cannot contain bare call statements. */
const TYPE_MEMBER_CONTAINERS: ReadonlySet<string> = new Set([
  "TSInterfaceBody",
  "TSTypeLiteral",
]);

/** Preserve an entire contiguous comment run when any line cites a reference. */
function runCitesAReference(comments: readonly Comment[], index: number): boolean {
  for (let i = index;i >= 0;i--) {
    if (i < index && !areAdjacentLineComments(comments[i], comments[i + 1])) break;
    if (hasExternalReference(stripCommentMarker(comments[i]?.value ?? ""))) return true;
  }
  for (let i = index + 1;i < comments.length;i++) {
    if (!areAdjacentLineComments(comments[i - 1], comments[i])) break;
    if (hasExternalReference(stripCommentMarker(comments[i]?.value ?? ""))) return true;
  }
  return false;
}

/** True when `a` and `b` are `//` comments on consecutive lines. */
function areAdjacentLineComments(
  a: Comment | undefined,
  b: Comment | undefined,
): boolean {
  return (
    a !== undefined &&
    b !== undefined &&
    a.type === "Line" &&
    b.type === "Line" &&
    b.loc.start.line === a.loc.end.line + 1
  );
}

/** Index of the first comment in the current contiguous `//` run. */
function lineRunStart(comments: readonly Comment[], index: number): number {
  let start = index;
  while (start > 0 && areAdjacentLineComments(comments[start - 1], comments[start])) {
    start -= 1;
  }
  return start;
}

/** Preserve request/response examples as a unit, including their arrow lines. */
function runDocumentsHttpContract(
  comments: readonly Comment[],
  index: number,
): boolean {
  const start = lineRunStart(comments, index);
  for (let i = start;i < comments.length;i++) {
    if (i > start && !areAdjacentLineComments(comments[i - 1], comments[i])) break;
    if (HTTP_CONTRACT_RE.test(stripCommentMarker(comments[i]?.value ?? ""))) return true;
  }
  return false;
}

/**
 * True when the comment at `index` is one line of a contiguous `//` block rather
 * than a lone annotation.
 */
function isInsideCommentRun(comments: readonly Comment[], index: number): boolean {
  const comment = comments[index];
  return (
    areAdjacentLineComments(comments[index - 1], comment) ||
    areAdjacentLineComments(comment, comments[index + 1])
  );
}

/** How far back the illustration lead-in scan walks within one `//` block. */
const LEAD_IN_SCAN_LIMIT = 24;

function hasIllustrationLeadInAbove(
  comments: readonly Comment[],
  index: number,
): boolean {
  for (let i = index - 1;i >= 0 && index - i <= LEAD_IN_SCAN_LIMIT;i--) {
    if (!areAdjacentLineComments(comments[i], comments[i + 1])) return false;
    const body = stripCommentMarker(comments[i]?.value ?? "");
    if (body.length > 0 && body.endsWith(":")) return true;
  }
  return false;
}

/** Whether the `//` line right above `comment` is prose that introduces it. */
function followsProseLine(comments: readonly Comment[], index: number, comment: Comment): boolean {
  const prev = comments[index - 1];
  return (
    prev !== undefined &&
    prev.type === "Line" &&
    prev.loc.end.line === comment.loc.start.line - 1 &&
    isProse(stripCommentMarker(prev.value))
  );
}

/** A comment whose every content line is a banner. */
function isPureBannerComment(comment: Comment): boolean {
  const lines = comment.value.split("\n").map(stripCommentMarker).filter(Boolean);
  return lines.length > 0 && lines.every((line) => BANNER_FULL_RE.test(line));
}

/** The raw body lines of the own-line comments that touch `comments[index]`. A JSDoc block belongs to the code below it. */
function touchingCommentLines(comments: readonly Comment[], index: number, isStandalone: (comment: Comment) => boolean): string[] {
  const touches = (above: Comment | undefined, below: Comment | undefined): boolean =>
    above !== undefined && below !== undefined && below.loc.start.line === above.loc.end.line + 1 &&
    [above, below].every((comment) => isStandalone(comment) && (comment === comments[index] || !comment.value.startsWith("*") || LICENSE_RE.test(comment.value) || FRAMED_LICENSE_RE.test(comment.value)));
  let start = index;
  let end = index;
  while (touches(comments[start - 1], comments[start])) start -= 1;
  while (touches(comments[end], comments[end + 1])) end += 1;
  return comments.slice(start, end + 1)
    .flatMap((comment) => comment.value.split("\n").map((line) => comment.type === "Block" ? line.replace(/^\s*\*(?=\s|$)/u, "") : line))
    .map((line) => line.trimEnd())
    .filter((line) => line.trim().length > 0);
}

/** Lines that are only punctuation can still be a cron schedule, a table or box border, or the frame of a licence. */
function punctuationCarriesMeaning(lines: readonly string[]): boolean {
  const rules = lines.filter((line) => BANNER_FULL_RE.test(line.trim()));
  const content = lines.filter((line) => !BANNER_FULL_RE.test(line.trim()));
  if (rules.some((line) => CRON_WILDCARDS_RE.test(line.trim()))) return true;
  if (content.length === 0) return false;
  const margin = Math.min(...content.map((line) => line.search(/\S/u)));
  if (content.filter((line) => ENDS_IN_NUMBER_RE.test(line)).length > 1) return true;
  return content.some((line) => LICENSE_RE.test(line) || FRAMED_LICENSE_RE.test(line) || INTRODUCES_SAMPLE_RE.test(line.trim()) || DRAWN_CELL_RE.test(line.trim())) ||
    rules.some((line) => FRAME_OR_COLUMN_RULE_RE.test(line.trim()) || line.search(/\S/u) > Math.max(margin, 1));
}

function hasCommentedOutCode(
  texts: readonly string[],
  { precedingProse, allowCall }: { precedingProse: boolean; allowCall: boolean },
): boolean {
  for (let i = 0;i < texts.length;i++) {
    const line = texts[i];
    if (line === undefined || !looksLikeCode(line, allowCall) || hasPseudocode(line)) {
      continue;
    }
    const prev = i > 0 ? texts[i - 1] : undefined;
    if (prev !== undefined ? isProse(prev) : precedingProse) continue;
    return true;
  }
  return false;
}
export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description:
        "Flag commented-out code, section-banner comments, and leading file-header comment preambles.",
      url: docsUrl("no-comment-cruft"),
    },
    schema: [],
    messages: {
      commentedOutCode:
        "Commented-out code — delete it; git history remembers.",
      sectionBanner:
        "Section-banner / region comment — remove the decoration or replace it with a named code boundary.",
      fileHeaderPreamble:
        "File-header comment preamble — use a brief doc comment for the why, not a block of `//` lines.",
      commentWall:
        "Statement comment wall ({{count}} narrated steps) — delete the walkthrough and name the operations in code; keep only constraints or rationale.",
      redundantNarration:
        "Comment narrates the code — delete it; if the code still needs explanation, use clearer names or extract a named helper. Keep only constraints or rationale.",
      placeholderImplementation:
        "Placeholder implementation comment — implement the behavior or use an explicit unsupported path.",
      untrackedTodo:
        "Untracked TODO/FIXME marker — add an issue ticket or context link.",
    },
  },
  createOnce(context) {
    // Per-file; set in `before()`.
    let sourceCode: SourceCode;
    let testFile = false;

    function isStandalone(comment: Comment): boolean {
      const before = sourceCode.getTokenBefore(comment, {
        includeComments: false,
      });
      return !before || before.loc.end.line < comment.loc.start.line;
    }

    function isJsDoc(comment: Comment): boolean {
      return comment.type === "Block" && comment.value.startsWith("*");
    }

    /** True for a block comment that is the sole JSX expression content. */
    function isJsxOnlyComment(comment: Comment): boolean {
      for (
        let node: Node | null | undefined = sourceCode.getNodeByRangeIndex(
          comment.range[0],
        );
        node != null;
        node = node.parent
      ) {
        if (node.type === "JSXExpressionContainer") {
          return node.expression.type === "JSXEmptyExpression";
        }
        if (node.type === "Program") return false;
      }
      return false;
    }

    function findCommentWalls(comments: readonly Comment[]): CommentWall[] {
      const attached = new Map<Node, WallEntry[]>();
      for (const comment of comments) {
        if (comment.type !== "Line" || !isStandalone(comment)) continue;
        const attachment = statementAttachmentBelow(comment, sourceCode);
        if (attachment === null) continue;
        const body = stripCommentMarker(comment.value);
        const entries = attached.get(attachment.container) ?? [];
        entries.push({
          comment,
          index: attachment.index,
          weak: isWeakWalkthroughComment(body, attachment.statement),
        });
        attached.set(attachment.container, entries);
      }

      return [...attached.values()].flatMap(statementClusters).map(clusterWall).filter((wall) => wall !== null);
    }

    /** Remove a pure banner comment, with the pure banners in its `//` run. */
    function bannerFix(comments: readonly Comment[], index: number): FixFn | undefined {
      const comment = comments[index];
      if (comment === undefined || !isPureBannerComment(comment) || punctuationCarriesMeaning(touchingCommentLines(comments, index, isStandalone))) return undefined;
      const start = lineRunStart(comments, index);
      let end = index;
      while (end + 1 < comments.length && areAdjacentLineComments(comments[end], comments[end + 1])) end += 1;
      const text = sourceCode.text;
      const removals = comments.slice(start, end + 1).filter(isPureBannerComment).map((candidate) => ownLineCommentRemovalRange(text, candidate));
      if (!removals.every((removal) => removal !== null)) return undefined;
      return (fixer) => {
        const fixes: Fix[] = [];
        for (const removal of removals) {
          const endings = commentLineEndings(text, removal);
          if (endings === null) return null;
          fixes.push(fixer.replaceTextRange([removal.range[0], removal.range[1]], endings));
        }
        return fixes;
      };
    }

    function isSectionJsDoc(comment: Comment): boolean {
      const texts = comment.value
        .split("\n")
        .map(stripCommentMarker)
        .filter((line) => line.length > 0 && !isDirective(line));
      return (
        texts.length > 0 &&
        texts.every(
          (text) =>
            !isProtected(text) &&
            (isBanner(text) ||
              isSectionLabel(text) ||
              SHOUTED_LABEL_RE.test(text.replace(/[.:]$/, ""))),
        )
      );
    }

    function reportLeadingPreamble(
      comments: readonly Comment[],
      firstCodeLine: number,
    ): void {
      const leading: Comment[] = [];
      let prevLine: number | null = null;
      for (const comment of comments) {
        if (comment.type !== "Line" || comment.loc.start.line >= firstCodeLine || !isStandalone(comment)) break;
        const body = stripCommentMarker(comment.value);
        if (isDirective(body) || body.startsWith("!")) continue;
        if (prevLine !== null && comment.loc.start.line !== prevLine + 1) break;
        leading.push(comment);
        prevLine = comment.loc.start.line;
      }
      const first = leading[0];
      if (first === undefined || leading.length < LEADING_PREAMBLE_MIN) return;
      const bodies = leading.map((c) => stripCommentMarker(c.value));
      if (bodies.some((body) => LICENSE_RE.test(body))) return;
      // A preamble carrying at least one prose sentence is documentation — the
      // "why" the rule wants — regardless of which comment syntax carries it.
      if (bodies.some((body) => isProse(body))) return;
      if (bodies.filter(isEnumeratedProseItem).length >= ENUMERATED_PREAMBLE_MIN_ITEMS) {
        return;
      }
      context.report({ node: first, messageId: "fileHeaderPreamble" });
    }

    return {
      before(): boolean | void {
        sourceCode = context.sourceCode;
        const text = sourceCode.text;
        if (!text.includes("//") && !text.includes("/*")) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        if (isGeneratedFile(file, text)) return false;
        testFile = isTestFile(file);
      },
      Program(): void {
        const comments = sourceCode.getAllComments();
        const [firstComment] = comments;
        if (firstComment === undefined) return;
        const callMatrixStems = testFile
          ? testCallMatrixStems(comments)
          : new Set<string>();
        let lineCommentCount = 0;
        for (const comment of comments) {
          if (comment.type === "Line") lineCommentCount += 1;
        }
        const walls = lineCommentCount >= WALL_MIN_COMMENTS ? findCommentWalls(comments) : [];
        const wallByLeader = new Map(walls.map((wall) => [wall.leader, wall]));
        const wallMembers = new Set(walls.flatMap((wall) => [...wall.members]));
        const mayHaveLeadingPreamble = lineCommentCount >= LEADING_PREAMBLE_MIN && firstComment.type === "Line";
        const firstCodeLine = mayHaveLeadingPreamble
          ? (sourceCode.ast.tokens[0]?.loc.start.line ?? Number.MAX_SAFE_INTEGER)
          : 0;
        const enumerated = comments.filter(
          (c) => c.type === "Line" && ENUMERATION_RE.test(stripCommentMarker(c.value)),
        );
        const reportedBannerRuns = new Set<number>();
        const reportedCodeRuns = new Set<number>();

        function reportBanner(comment: Comment, i: number): void {
          const fix = bannerFix(comments, i);
          context.report(fix === undefined
            ? { node: comment, messageId: "sectionBanner" }
            : { node: comment, messageId: "sectionBanner", fix });
        }

        function checkComment(i: number): void {
          const comment = comments[i];
          if (comment === undefined) return;
          const wall = wallByLeader.get(comment);
          if (wall !== undefined) {
            context.report({
              node: comment,
              messageId: "commentWall",
              data: { count: String(wall.members.size) },
            });
            return;
          }
          if (wallMembers.has(comment)) return;
          if (isJsDoc(comment)) {
            const debt = comment.value
              .split("\n")
              .map(stripCommentMarker)
              .find((line) => JSDOC_DEBT_RE.test(line));
            if (debt !== undefined && !runCitesAReference(comments, i)) {
              context.report({ node: comment, messageId: "untrackedTodo" });
              return;
            }
            // JSDoc is preserved unless its entire body is a section signpost.
            if (isStandalone(comment) && isSectionJsDoc(comment)) {
              reportBanner(comment, i);
            }
            return;
          }
          if (LICENSE_RE.test(comment.value)) return;
          const texts = comment.value
            .split("\n")
            .map(stripCommentMarker)
            .filter((l) => l.length > 0 && !isDirective(l));

          // JSX comments are normally UI labels and remain exempt. Decorative
          // banner shapes are the one unambiguous exception.
          if (!isStandalone(comment)) {
            if (isJsxOnlyComment(comment) && texts.some(isBanner)) {
              reportBanner(comment, i);
            }
            return;
          }

          checkStandaloneComment(comment, texts, i);
        }

        function checkStandaloneComment(comment: Comment, texts: readonly string[], i: number): void {
          const [firstText] = texts;
          if (firstText === undefined) return;
          const firstTextStem = CALL_LABEL_RE.exec(firstText)?.[1];
          if (firstTextStem !== undefined && texts.length === 1 && callMatrixStems.has(firstTextStem)) return;
          if (/^(?:todo|fixme)\b/i.test(firstText)) {
            if (!runCitesAReference(comments, i)) context.report({ node: comment, messageId: "untrackedTodo" });
            return;
          }
          if (texts.length === 1 && EDITORIAL_PLACEHOLDER_RE.test(firstText) && !runCitesAReference(comments, i)) {
            context.report({ node: comment, messageId: "placeholderImplementation" });
            return;
          }

          const runStart = lineRunStart(comments, i);
          if (texts.some(isBanner)) {
            if (!reportedBannerRuns.has(runStart)) {
              reportBanner(comment, i);
              reportedBannerRuns.add(runStart);
            }
            return;
          }
          const container = sourceCode.getNodeByRangeIndex(comment.range[0]);
          if (isCommentedOutCode(comment, texts, i, container)) {
            if (!reportedCodeRuns.has(runStart)) {
              context.report({ node: comment, messageId: "commentedOutCode" });
              reportedCodeRuns.add(runStart);
            }
            return;
          }
          checkNarration(comment, texts, i, container);
        }

        /** Code-shaped lines that no prose lead-in or HTTP contract example introduces. */
        function isCommentedOutCode(comment: Comment, texts: readonly string[], i: number, container: Node | null): boolean {
          const inTypeMembers = container !== null && TYPE_MEMBER_CONTAINERS.has(container.type);
          return hasCommentedOutCode(texts, { precedingProse: followsProseLine(comments, i, comment), allowCall: !inTypeMembers }) &&
            !hasIllustrationLeadInAbove(comments, i) &&
            !runDocumentsHttpContract(comments, i);
        }

        function checkNarration(comment: Comment, texts: readonly string[], i: number, container: Node | null): void {
          // Narration only for single-line comments (a multi-line block is
          // usually a real doc).
          const [onlyText, extraText] = texts;
          if (comment.type === "Line" && onlyText !== undefined && extraText === undefined) {
            const body = onlyText;
            const statement = restatableStatementBelow(comment, sourceCode);
            const standalone = !isInsideCommentRun(comments, i);
            const nested = container !== null && !STATEMENT_CONTAINERS.has(container.type);
            if (
              body !== undefined &&
              !runCitesAReference(comments, i) &&
              isRedundantNarration(body, statement, { standalone, isolatedEnumeration: enumerated.length === 1, nested })
            ) {
              context.report({ node: comment, messageId: "redundantNarration" });
            }
          }
        }

        for (let i = 0;i < comments.length;i++) { checkComment(i); }

        if (mayHaveLeadingPreamble) reportLeadingPreamble(comments, firstCodeLine);
      },
    };
  },
});
