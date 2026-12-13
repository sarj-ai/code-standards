/**
 * @fileoverview no-test-comments — Express test behavior through names, fixtures and assertions instead of prose comments.
 *
 * Port of the 18.x `no-test-comments` rule. File gates move to
 * `before()`.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/no-test-comments.test.ts
 */

import type { Comment } from "@oxlint/plugins";

import { defineRule, type SourceCode } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { commentLineEndings, wholeLineRemovalRange, type CommentRemoval } from "../utils/comment-edits.js";
import { docsUrl } from "../utils/docs-url.js";
import { isFrontendSource } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { emptyCommentFix } from "./_empty-comment-fix.js";

interface Options { readonly allFiles?: boolean }

const DIRECTIVE = /^(?:eslint(?:-\S+)?\b|@effect-diagnostics(?:-next-line)?\b|(?:biome|oxlint|jshint|jslint|c8|v8|istanbul|vitest|prettier|dprint)\b|@(?:ts-(?:check|nocheck|expect-error|ignore)|vitest-environment|jest-environment|jsx\w*|license|preserve)\b|[#!]\s*__(?:PURE|NO_SIDE_EFFECTS)__|\/\s*<(?:reference|amd-module|amd-dependency)\b)/u;
const BEHAVIORAL_DIRECTIVE = /(?:[@#]__(?:PURE|NO_SIDE_EFFECTS)__|@vite-ignore\b|\bwebpack(?:ChunkName|Mode|Exports|FetchPriority|Include|Exclude|Prefetch|Preload|Ignore|EntryOptions)\s*:)/u;
const LEGAL = /(?:^|\n)\s*\*?\s*(?:Copyright\b|SPDX-(?:License-Identifier|FileCopyrightText|FileContributor):|Licensed under\b|@license\b|@preserve\b)/iu;
const TYPE_CONTRACT = /@(?:type|typedef|template|param|returns?|satisfies|callback|overload|implements|extends|augments|enum|this|import)\b/u;

const DETECT_SECRETS_COMMENT_MARKERS = [
  { start: "#", end: "" },
  { start: "//", end: "" },
  { start: "/\\*", end: " *\\*/" },
  { start: "'", end: "" },
  { start: "--", end: "" },
  { start: "<!--[# \\t]*?", end: " *?-->" },
] as const;
const DETECT_SECRETS_PRAGMAS = DETECT_SECRETS_COMMENT_MARKERS.flatMap(({ start, end }) => [
  { nextLine: false, pattern: new RegExp(`[ \\t]*${start} *pragma: ?(?:allow|white)list[ -]secret[^\\n]*?${end}[ \\t]*(?![\\s\\S])`, "u") },
  { nextLine: true, pattern: new RegExp(`^[ \\t]*${start} *pragma: ?allowlist[ -]nextline[ -]secret[^\\n]*?${end}[ \\t]*(?![\\s\\S])`, "u") },
]);
const PYTHON_WHITESPACE = /\p{White_Space}/u;
const PYTHON_EXTRA_WHITESPACE: ReadonlySet<string> = new Set(["\u001c", "\u001d", "\u001e", "\u001f"]);
const PHASE_WORD = String.raw`arrange|act|assert(?:ion)?s?|given|when|then|exercise|execute|verif(?:y|ication)|cleanup|prepare|sanity(?:\s+check)?`;
const PHASE_RE = new RegExp(
  String.raw`^[-=~*_#.\s]{0,40}(?:${PHASE_WORD})(?:\s*(?:[/&+,|]|->|and)\s*(?:${PHASE_WORD}))*[-=~*_#.\s:;!–—]{0,40}$`,
  "iu",
);
const TEST_FRAMEWORKS: readonly string[] = ["vitest", "@jest/globals", "@playwright/test", "bun:test", "node:test"];

export interface TestCommentFile {
  readonly filename: string;
  readonly cwd: string;
  readonly sourceCode: Pick<SourceCode, "ast">;
}

/** True when no-test-comments, not no-frontend-comments, owns this file's comments. */
export function ownsTestComments(context: TestCommentFile): boolean {
  if (!isTestFile(context)) return false;
  const filename = scopedFilename(context);
  const unambiguous = /(?:^|\/)(?:tests?|__tests__|fixtures|__fixtures__|__mocks__)\//u.test(filename) || /\.(?:test|spec|e2e|integration)\.[cm]?[jt]sx?$/u.test(filename);
  const framework = context.sourceCode.ast.body.some(statement => statement.type === "ImportDeclaration" && statement.importKind !== "type" &&
    (statement.specifiers.length === 0 || statement.specifiers.some(specifier => specifier.type !== "ImportSpecifier" || specifier.importKind !== "type")) &&
    TEST_FRAMEWORKS.includes(statement.source.value));
  return unambiguous || framework;
}

export function legalNoticeComments(comments: readonly Comment[]): ReadonlySet<Comment> {
  const legal = new Set<Comment>();
  for (const [index, comment] of comments.entries()) {
    if (legal.has(comment) || comment.type !== "Line" || !LEGAL.test(comment.value)) continue;
    legal.add(comment);
    for (const direction of [-1, 1]) {
      let previous = comment;
      for (let next = index + direction; next >= 0 && next < comments.length; next += direction) {
        const neighbor = comments[next];
        if (neighbor?.type !== "Line" || Math.abs(neighbor.loc.start.line - previous.loc.start.line) !== 1) break;
        legal.add(neighbor);
        previous = neighbor;
      }
    }
  }
  return legal;
}

export function isDirectiveOrLegalComment(comment: Comment, text: string, legal: ReadonlySet<Comment>): boolean {
  return DIRECTIVE.test(comment.value.trim().replace(/^\*\s*/u, "")) || BEHAVIORAL_DIRECTIVE.test(comment.value) ||
    LEGAL.test(comment.value) || legal.has(comment) || hasDetectSecretsPragma(comment, text);
}

function hasDetectSecretsPragma(comment: Comment, text: string): boolean {
  if (!comment.value.includes("pragma:")) return false;
  let lineStart = Math.max(text.lastIndexOf("\r", comment.range[0] - 1), text.lastIndexOf("\n", comment.range[0] - 1)) + 1;
  const readerLineEndings = /\r\n?|\n/gu;
  readerLineEndings.lastIndex = lineStart;
  while (lineStart < comment.range[1]) {
    const ending = readerLineEndings.exec(text);
    const lineEnd = ending?.index ?? text.length;
    if (hasPragmaInReaderLine(comment, text.slice(lineStart, lineEnd), lineStart)) return true;
    lineStart = lineEnd + (ending?.[0].length ?? 1);
  }
  return false;
}

function hasPragmaInReaderLine(comment: Comment, rawLine: string, lineStart: number): boolean {
  const sameLine = stripPythonTrailingWhitespace(rawLine);
  for (const { nextLine, pattern } of DETECT_SECRETS_PRAGMAS) {
    const column = nextLine ? 0 : Math.max(0, comment.range[0] - lineStart);
    const match = pattern.exec((nextLine ? rawLine : sameLine).slice(column));
    if (match === null) continue;
    const pragmaStart = lineStart + column + match.index + match[0].indexOf("pragma:");
    if (pragmaStart >= comment.range[0] && pragmaStart < comment.range[1]) return true;
  }
  return false;
}

function stripPythonTrailingWhitespace(value: string): string {
  let end = value.length;
  while (end > 0) {
    const character = value.charAt(end - 1);
    if (!PYTHON_WHITESPACE.test(character) && !PYTHON_EXTRA_WHITESPACE.has(character)) break;
    end--;
  }
  return value.slice(0, end);
}

/** The whole-line removal of a bare Arrange/Act/Assert-style label, or null when the comment is anything else. */
function phaseLabelRemoval(sourceCode: Readonly<SourceCode>, comments: readonly Comment[], index: number): CommentRemoval | null {
  const comment = comments[index];
  if (comment?.type !== "Line" || !PHASE_RE.test(comment.value.trim())) return null;
  const removal = wholeLineRemovalRange(sourceCode.text, comment);
  return removal === null || insideExpression(sourceCode, comment) || continuesProseRun(comments, index) ? null : removal;
}

function insideExpression(sourceCode: Readonly<SourceCode>, comment: Comment): boolean {
  const token = sourceCode.getTokenAfter(comment, { includeComments: false });
  if (token === null) return false;
  for (let node = sourceCode.getNodeByRangeIndex(token.range[0]); node !== null && node.type !== "Program"; node = parentOf(node)) {
    if (
      node.type === "ArrayExpression" ||
      node.type === "ObjectExpression" ||
      node.type === "CallExpression" ||
      node.type === "NewExpression"
    ) return node.loc.start.line < comment.loc.start.line;
    if (/Statement$/u.test(node.type) || /Declaration$/u.test(node.type)) return false;
  }
  return false;
}

function continuesProseRun(comments: readonly Comment[], index: number): boolean {
  const comment = comments[index];
  if (comment?.type !== "Line") return false;
  return [comments[index - 1], comments[index + 1]].some(
    (neighbor) =>
      neighbor?.type === "Line" &&
      Math.abs(neighbor.loc.start.line - comment.loc.start.line) === 1 &&
      !PHASE_RE.test(neighbor.value.trim()),
  );
}

export default defineRule({
  meta: {
    defaultOptions: [{}],
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Express test behavior through names, fixtures and assertions instead of prose comments.",
      url: docsUrl("no-test-comments"),
    },
    schema: [{ type: "object", properties: { allFiles: { description: "Check every eligible test file without requiring frontend framework ownership.", type: "boolean" } }, additionalProperties: false }],
    messages: {
      testComment: "Express this explanation in the test name, fixture or assertion, then remove the comment.",
      toolDirective: "Move this tool directive or legal notice into configuration (test environment, secret-scan baseline, lint override, license file) instead of deleting it.",
      phaseLabel: "Bare test phase label — delete it and let the test names and helpers carry the structure.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let owns = false;
    let frontend = false;
    return {
      before() {
        sourceCode = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd, sourceCode };
        if (!isTestFile(file) || isGeneratedFile(file, sourceCode.text)) return false;
        const [options] = context.options as unknown as readonly [Options?];
        owns = ownsTestComments(file);
        frontend = owns && (options?.allFiles === true || isFrontendSource(file));
        return undefined;
      },
      Program(): void {
        const text = sourceCode.text;
        const comments = sourceCode.getAllComments();
        const legal = owns ? legalNoticeComments(comments) : new Set<Comment>();
        for (const [index, comment] of comments.entries()) {
          const removal = phaseLabelRemoval(sourceCode, comments, index);
          if (removal !== null) {
            context.report({ node: comment, messageId: "phaseLabel", fix: (fixer) => {
              const endings = commentLineEndings(text, removal);
              return endings === null ? null : fixer.replaceTextRange([...removal.range], endings);
            } });
          } else if (owns && isDirectiveOrLegalComment(comment, text, legal)) {
            if (frontend) context.report({ node: comment, messageId: "toolDirective" });
          } else if (owns && (frontend || !TYPE_CONTRACT.test(comment.value))) {
            context.report({
              node: comment,
              messageId: "testComment",
              fix: () => frontend ? null : emptyCommentFix(text, comment, comments[index - 1], comments[index + 1]),
            });
          }
        }
      },
    };
  },
});
