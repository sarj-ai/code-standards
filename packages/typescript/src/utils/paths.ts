/**
 * @fileoverview paths — shared file-kind predicates, so "is this a test / script / generated file?" is answered in exactly one place.
 *
 * A path joins a shared default only if its NAME makes a claim true for every rule; anything one rule needs alone is a named gate that rule opts into.
 *
 */

import { posix, win32 } from "node:path";

import type { SourceCode } from "../types.js";

export const DECLARATION_FILE_RE = /\.d\.(?:[cm]?ts|[^/.]+\.ts)$/;
export const JAVASCRIPT_FILE_RE = /\.(?:js|jsx|mjs|cjs)$/iu;
export const NEXT_CONFIG_RE = /(?:^|\/)next\.config\.[cm]?[jt]s$/;

const LINE_TERMINATOR_RE = /[\n\r\u2028\u2029]/u;

const SCRIPT_FILE_RE = /(?:^|[\\/])scripts[\\/]|\.mjs$/;

const STORY_FILE_RE = /\.stories\.[cm]?[jt]sx?$/i;
const STORY_TREE_RE = /(^|\/)stories(?:[_-][^/]*)?\//i;

// These directory names explicitly identify upstream-owned code, so every rule
// may safely ignore them.
const GENERATED_FILE_RE =
  /((?:^|[\\/])(?:generated|__generated__|openapi-gen|graphql[\\/]types|vendor|vendored|third[-_]?party)[\\/])|(\.gen\.[cm]?[jt]sx?$)|(\.generated\.[cm]?[jt]sx?$)|(\.d\.[cm]?ts$)/i;
// `externalTree` stays opt-in because `external/` often contains first-party
// integration code.
const EXTERNAL_TREE_RE = /[\\/]external[\\/]/;

const GENERATED_MARKER_RE =
  /(?:@generated\b|(?:^|[.!?;:([\]*=\u2014\u2013-]\s*|@fileoverview\s+|\b(?:note|warning),?\s+)this file (?:is|was|has been)[\w\s,'-]{0,40}?generated|auto-?generated file\b|code\s+generated (?:with|by)|^generated\s+(?:with|by)\b|^auto-?generated\s+(?:from|by|with|using)\s+\S*(?:\/|\.(?:[cm]?[jt]sx?|py|sh|sql|json|ya?ml|csv|xlsx?|svg)\b)|(?:^|[.!?]\s+|[\u2014\u2013]\s+)(?:auto-?)?generated\s+(?:from|by|with|using)\s+(?!https?:\/\/)\S*\.(?:[cm]?[jt]sx?|py|sh|sql|json|ya?ml|csv|xlsx?|svg)\b|generated (?:graphql )?types|\bgenerated\b.*\bdo not edit\b|\bdo not edit\b.*\bgenerated\b|do not (?:modify|change) this file)/i;
const DO_NOT_EDIT_RE = /^do not edit(?: directly| manually)?[.!]?$/i;
const AI_ATTRIBUTION_RE =
  /\b(?:@?generated|authored|written)(?:\s+\w+){0,2}\s+(?:by|with|using|via)\s+(?:an?\s+)?(?:ai|llm|openai|anthropic|chatgpt|chat-gpt|claude|codex|(?:github\s+)?copilot|gemini|gpt\s*-?\s*\d[\w.]*|cursor|amazon\s+q|language\s+model|assistant)\b/i;
const TEST_BASENAME_RE = /[.\-_](test|spec|e2e)\.[cm]?[jt]sx?$/;
const TEST_INTEGRATION_BASENAME_RE = /\.integration\.[cm]?[jt]sx?$/;
// Double-underscore fixture directories are alternate spellings of `fixtures/`.
const TEST_DIR_RE = /(^|\/)(tests?|__tests__|__mocks__|fixtures|__fixtures__|__testfixtures__|e2e|integration)\//;
// Singular `fixture/` stays opt-in because it can contain production seeders.
const FIXTURE_TREE_RE = /(^|\/)fixture\//;

/** Extra path gates that `isGeneratedFile` honours on request. */
export type GeneratedPathGate = "externalTree";

/** Extra path gates `isTestFile` honours on request. */
export type TestPathGate = "fixtureTree";

/** Extra path gates `isStoryFile` honours on request. */
export type StoryPathGate = "storyTree";

/** ESLint contexts bound directory ownership to cwd; filename-only callers keep their supplied path. */
export type FilePath = string | { readonly filename: string; readonly cwd: string };

export function isTestFile(filename: FilePath, gates: readonly TestPathGate[] = []): boolean {
  const normalized = scopedFilename(filename);
  const base = normalized.slice(normalized.lastIndexOf("/") + 1);
  if (TEST_BASENAME_RE.test(base) || TEST_INTEGRATION_BASENAME_RE.test(base) || TEST_DIR_RE.test(normalized)) {
    return true;
  }
  return gates.includes("fixtureTree") && FIXTURE_TREE_RE.test(normalized);
}

/** A file that Vitest runs by default, unlike a setup file such as `tests/setup.ts` or `vitest.setup.integration.ts`. */
export function isVitestTestFile(filename: string): boolean {
  return /\.(?:test|spec)\.[cm]?[jt]sx?$/u.test(filename);
}

export function isStoryFile(filename: FilePath, gates: readonly StoryPathGate[] = []): boolean {
  const normalized = scopedFilename(filename);
  if (STORY_FILE_RE.test(normalized)) {
    return true;
  }
  return gates.includes("storyTree") && STORY_TREE_RE.test(normalized);
}

export function isGeneratedFile(
  filename: FilePath,
  sourceText = "",
  gates: readonly GeneratedPathGate[] = [],
): boolean {
  const normalized = scopedFilename(filename);
  if (GENERATED_FILE_RE.test(normalized) || gates.includes("externalTree") && EXTERNAL_TREE_RE.test(normalized)) {
    return true;
  }
  return generatedHeader(sourceText);
}

// Every rule asks about the same file in turn, so remember the last header verdict.
let lastHeaderText: string | undefined;
let lastHeaderGenerated = false;

function generatedHeader(sourceText: string): boolean {
  if (sourceText === lastHeaderText) return lastHeaderGenerated;
  let result = false;
  if (mayStartWithComment(sourceText)) {
    const headerBodies = leadingCommentBodies(sourceText.slice(0, 2048));
    const nonAi = headerBodies.filter((body) => !AI_ATTRIBUTION_RE.test(body));
    result = nonAi.some((body) => GENERATED_MARKER_RE.test(body)) || (
      !headerBodies.some((body) => AI_ATTRIBUTION_RE.test(body)) &&
      headerBodies.some((body) => DO_NOT_EDIT_RE.test(body))
    );
  }
  lastHeaderGenerated = result;
  lastHeaderText = sourceText;
  return result;
}

/** Fast check avoiding slices and regexes for files that begin directly with code. */
function mayStartWithComment(sourceText: string): boolean {
  const len = Math.min(sourceText.length, 2048);
  let i = 0;
  while (i < len) {
    const code = sourceText.charCodeAt(i);
    if (code === 32 || code === 9 || code === 10 || code === 13) {
      i += 1;
      continue;
    }
    return code === 47 || code === 35 || code === 42 || code >= 128;
  }
  return false;
}

/** Read only leading comment trivia, so strings and comments after code cannot claim ownership. */
function leadingCommentBodies(sourceText: string): string[] {
  const bodies: string[] = [];
  let index = 0;
  if (sourceText.startsWith("#!")) {
    const shebangEnd = commentLineEnd(sourceText, 2);
    index = shebangEnd === sourceText.length ? sourceText.length : shebangEnd + 1;
  }
  while (index < sourceText.length) {
    while (/\s/u.test(sourceText[index] ?? "")) index++;
    if (sourceText.startsWith("//", index)) {
      const stop = commentLineEnd(sourceText, index + 2);
      bodies.push(sourceText.slice(index + 2, stop).trim());
      index = stop;
      continue;
    }
    if (sourceText.startsWith("/*", index)) {
      const end = sourceText.indexOf("*/", index + 2);
      if (end === -1) break;
      bodies.push(
        ...sourceText
          .slice(index + 2, end)
          .split(LINE_TERMINATOR_RE)
          .map((line) => line.replace(/^\s*\*?\s?/u, "").trim())
          .filter((line) => line.length > 0),
      );
      index = end + 2;
      continue;
    }
    // Some callers pass an extracted JSDoc body rather than a full file.
    if (sourceText[index] === "*") {
      const stop = commentLineEnd(sourceText, index + 1);
      bodies.push(sourceText.slice(index + 1, stop).trim());
      index = stop;
      continue;
    }
    break;
  }
  return bodies;
}

export function isScriptFile(filename: FilePath): boolean {
  return SCRIPT_FILE_RE.test(scopedFilename(filename));
}

export function hasNodeRuntimeProof(sourceCode: Readonly<SourceCode>): boolean {
  return /^#![^\n\r]*\bnode\b/.test(sourceCode.text) || sourceCode.ast.body.some((statement) =>
    statement.type === "ImportDeclaration" && statement.importKind !== "type" &&
    typeof statement.source.value === "string" && statement.source.value.startsWith("node:")
  );
}

/** Keep checkout ancestors outside path-based source ownership decisions. */
export function scopedFilename(input: FilePath): string {
  if (typeof input === "string") return input.replaceAll("\\", "/");
  if (input.filename === lastScopedFilename && input.cwd === lastScopedCwd) return lastScoped;
  lastScoped = computeScopedFilename(input);
  lastScopedFilename = input.filename;
  lastScopedCwd = input.cwd;
  return lastScoped;
}

// Every rule asks about the same file in turn, so remember the last answer.
let lastScopedFilename: string | undefined;
let lastScopedCwd: string | undefined;
let lastScoped = "";

function computeScopedFilename(input: { readonly filename: string; readonly cwd: string }): string {
  const filename = input.filename.replaceAll("\\", "/");
  const cwd = input.cwd.replaceAll("\\", "/");
  const fileWindows = windowsAbsolute(filename);
  const cwdWindows = windowsAbsolute(cwd);
  let scoped = filename;
  if (fileWindows && cwdWindows) scoped = win32.relative(cwd, filename).replaceAll("\\", "/");
  else if (!fileWindows && !cwdWindows && posix.isAbsolute(filename) && posix.isAbsolute(cwd)) {
    scoped = posix.relative(cwd, filename);
  }
  if (windowsAbsolute(scoped) || posix.isAbsolute(scoped)) return scoped;
  // Keep a root separator for gates such as externalTree without retaining checkout ancestors.
  return `./${posix.normalize(scoped)}`;
}

function windowsAbsolute(filename: string): boolean {
  return /^[A-Za-z]:\//u.test(filename) || filename.startsWith("//");
}

/** Match configured globs consistently across native path separators. */
export function matchesAnyPattern(filename: string, patterns: readonly string[]): boolean {
  const normalized = filename.replaceAll("\\", "/");
  return patterns.some((pattern) => posix.matchesGlob(normalized, pattern.replaceAll("\\", "/")));
}

function commentLineEnd(sourceText: string, start: number): number {
  const end = sourceText.slice(start).search(LINE_TERMINATOR_RE);
  return end === -1 ? sourceText.length : start + end;
}
