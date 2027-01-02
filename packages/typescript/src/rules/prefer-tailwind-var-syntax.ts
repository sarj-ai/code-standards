/**
 * @fileoverview prefer-tailwind-var-syntax — Prefer Tailwind CSS v4 parenthesized custom property syntax over bracket `var()` notation.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  collectClassFragments,
  isClassFnCall,
  isNestedInsideClassContext,
  replaceClassFragmentSource,
  tailwindVariantPrefix,
  templateQuasiBoundaryLocks,
  type ClassFragment,
} from "../utils/tailwind-fragments.js";
import { tailwindVersion, type TailwindVersion } from "../utils/tailwind-version.js";

const NAME = "prefer-tailwind-var-syntax";
const TOKEN_RE = /\S+/gu;
const BRACKET_VAR_RE =
  /^([a-z][a-z0-9-]*-)\[(?:([a-z][a-z0-9-]*):)?var\((--[a-zA-Z0-9_-]+)\)\]((?:\/[^\s]+)?)$/u;
const BRACKET_SHORTHAND_VAR_RE =
  /^([a-z][a-z0-9-]*-)\[(?:([a-z][a-z0-9-]*):)?(--[a-zA-Z0-9_-]+)\]((?:\/[^\s]+)?)$/u;

const DASHED_IDENT_UTILITY_PREFIXES: ReadonlySet<string> = new Set([
  "transition-",
  "will-change-",
  "anchor-",
  "position-anchor-",
  "timeline-",
  "scroll-timeline-",
  "view-timeline-",
  "view-transition-",
  "font-palette-",
]);

const TAILWIND_V4_DATA_TYPES: ReadonlySet<string> = new Set([
  "absolute-size",
  "angle",
  "bg-position",
  "bg-size",
  "color",
  "family-name",
  "generic-name",
  "image",
  "integer",
  "length",
  "line-width",
  "number",
  "percentage",
  "position",
  "ratio",
  "relative-size",
  "shadow",
  "size",
  "string",
  "time",
  "url",
]);

interface RewriteResult {
  readonly updated: string;
  readonly verbose: readonly string[];
  readonly replacements: readonly string[];
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description:
        "Prefer Tailwind CSS v4 parenthesized custom property syntax over bracket var() notation.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferVarSyntax:
        "Use Tailwind v4 shorthand '{{replacement}}' instead of '{{utility}}'.",
    },
  },
  createOnce(context) {
    const seen = new Set<string>();
    let version: TailwindVersion | null = null;

    function checkFragment(fragment: ClassFragment): void {
      const key = `${fragment.node.range[0]}:${fragment.node.range[1]}`;
      if (seen.has(key)) return;
      seen.add(key);

      const rewritten = rewriteFragment(fragment.value, fragment.node);
      if (rewritten === null) return;

      const fixedSource = replaceClassFragmentSource(
        fragment.node,
        fragment.value,
        rewritten.updated,
        context.sourceCode,
      );
      const report = {
        node: fragment.node,
        messageId: "preferVarSyntax",
        data: {
          utility: rewritten.verbose.join(" "),
          replacement: rewritten.replacements.join(" "),
        },
      };
      context.report(
        fixedSource === null
          ? report
          : { ...report, fix: (fixer) => fixer.replaceText(fragment.node, fixedSource) },
      );
    }

    return {
      before() {
        seen.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) {
          return false;
        }
        version = tailwindVersion(context.filename);
        if (version === null || version.major < 4) return false;
        return undefined;
      },
      "JSXAttribute[name.name='className']"(node: ESTree.JSXAttribute): void {
        for (const fragment of collectClassFragments(node.value)) {
          checkFragment(fragment);
        }
      },
      CallExpression(node: ESTree.CallExpression): void {
        if (!isClassFnCall(node) || isNestedInsideClassContext(node)) return;
        for (const fragment of collectClassFragments(node)) {
          checkFragment(fragment);
        }
      },
    };
  },
});

function rewriteFragment(value: string, node: Node): RewriteResult | null {
  if (!value.includes("[") || !value.includes("--")) return null;
  const tokenized = tokenizeWithGaps(value);
  if (tokenized === null) return null;

  const { rawTokens, gaps } = tokenized;
  const { lockFirst, lockLast } = templateQuasiBoundaryLocks(node, value);
  const existing = new Set(rawTokens);
  const verbose: string[] = [];
  const replacements: string[] = [];
  const keptTokens: string[] = [];
  const keptGaps: string[] = [gaps[0] ?? ""];

  for (let index = 0; index < rawTokens.length; index += 1) {
    const raw = rawTokens[index];
    if (raw === undefined) continue;
    const locked = (index === 0 && lockFirst) || (index === rawTokens.length - 1 && lockLast);
    const replacement = locked ? null : replacementForToken(raw);
    if (replacement === null) {
      keptTokens.push(raw);
      keptGaps.push(gaps[index + 1] ?? "");
      continue;
    }
    verbose.push(raw);
    replacements.push(replacement);
    if (!existing.has(replacement)) {
      existing.add(replacement);
      keptTokens.push(replacement);
      keptGaps.push(gaps[index + 1] ?? "");
    }
  }

  if (verbose.length === 0) return null;
  return { updated: rebuildText(keptTokens, keptGaps), verbose, replacements };
}

function replacementForToken(raw: string): string | null {
  const variant = tailwindVariantPrefix(raw);
  let body = raw.slice(variant.length);
  const preImportant = body.startsWith("!") ? "!" : "";
  if (preImportant !== "") body = body.slice(1);
  const postImportant = body.endsWith("!") ? "!" : "";
  if (postImportant !== "") body = body.slice(0, -1);
  const neg = body.startsWith("-") ? "-" : "";
  if (neg !== "") body = body.slice(1);

  const match = BRACKET_VAR_RE.exec(body) ?? matchBracketShorthand(body);
  if (match === null) return null;
  const [, prefix, dataType, varName, modifier] = match;
  if (
    prefix === undefined ||
    varName === undefined ||
    modifier === undefined ||
    (dataType !== undefined && !TAILWIND_V4_DATA_TYPES.has(dataType))
  ) {
    return null;
  }

  const inner = dataType === undefined ? varName : `${dataType}:${varName}`;
  return `${variant}${preImportant}${neg}${prefix}(${inner})${modifier}${postImportant}`;
}

function matchBracketShorthand(body: string): RegExpExecArray | null {
  const match = BRACKET_SHORTHAND_VAR_RE.exec(body);
  const prefix = match?.[1];
  if (match === null || prefix === undefined || DASHED_IDENT_UTILITY_PREFIXES.has(prefix)) {
    return null;
  }
  return match;
}

function tokenizeWithGaps(
  value: string,
): { readonly rawTokens: readonly string[]; readonly gaps: readonly string[] } | null {
  const rawTokens: string[] = [];
  const gaps: string[] = [];
  let cursor = 0;
  for (const match of value.matchAll(TOKEN_RE)) {
    const start = match.index;
    const raw = match[0];
    gaps.push(value.slice(cursor, start));
    rawTokens.push(raw);
    cursor = start + raw.length;
  }
  gaps.push(value.slice(cursor));
  return rawTokens.length === 0 ? null : { rawTokens, gaps };
}

function rebuildText(tokens: readonly string[], gaps: readonly string[]): string {
  let out = gaps[0] ?? "";
  for (let index = 0; index < tokens.length; index += 1) {
    out += (tokens[index] ?? "") + (gaps[index + 1] ?? "");
  }
  return out;
}
