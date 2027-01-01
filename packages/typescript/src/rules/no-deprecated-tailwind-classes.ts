/**
 * @fileoverview no-deprecated-tailwind-classes — Replace deprecated Tailwind utility aliases with their modern equivalents.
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

const NAME = "no-deprecated-tailwind-classes";
const TOKEN_RE = /\S+/gu;
const ARBITRARY_FLEX_SHRINK_RE = /^flex-shrink-(\[[^\]]+\])$/u;
const ARBITRARY_FLEX_GROW_RE = /^flex-grow-(\[[^\]]+\])$/u;

const UNIVERSAL_ALIASES: Readonly<Record<string, string>> = {
  "flex-shrink": "shrink",
  "flex-shrink-0": "shrink-0",
  "flex-grow": "grow",
  "flex-grow-0": "grow-0",
  "overflow-ellipsis": "text-ellipsis",
  "decoration-slice": "box-decoration-slice",
  "decoration-clone": "box-decoration-clone",
};

const V4_0_ALIASES: Readonly<Record<string, string>> = {
  "bg-gradient-to-t": "bg-linear-to-t",
  "bg-gradient-to-tr": "bg-linear-to-tr",
  "bg-gradient-to-r": "bg-linear-to-r",
  "bg-gradient-to-br": "bg-linear-to-br",
  "bg-gradient-to-b": "bg-linear-to-b",
  "bg-gradient-to-bl": "bg-linear-to-bl",
  "bg-gradient-to-l": "bg-linear-to-l",
  "bg-gradient-to-tl": "bg-linear-to-tl",
};

const V4_1_ALIASES: Readonly<Record<string, string>> = {
  "break-words": "wrap-break-word",
};

interface RewriteResult {
  readonly updated: string;
  readonly deprecated: readonly string[];
  readonly replacements: readonly string[];
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Replace deprecated Tailwind utility aliases with their modern equivalents.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      deprecatedUtility: "Use '{{replacement}}' instead of deprecated Tailwind utility '{{utility}}'.",
    },
  },
  createOnce(context) {
    const seen = new Set<string>();
    let version: TailwindVersion | null = null;

    function checkFragment(fragment: ClassFragment): void {
      const key = `${fragment.node.range[0]}:${fragment.node.range[1]}`;
      if (seen.has(key)) return;
      seen.add(key);

      const rewritten = rewriteFragment(fragment.value, fragment.node, version);
      if (rewritten === null) return;

      const fixedSource = replaceClassFragmentSource(
        fragment.node,
        fragment.value,
        rewritten.updated,
        context.sourceCode,
      );
      const report = {
        node: fragment.node,
        messageId: "deprecatedUtility",
        data: {
          utility: rewritten.deprecated.join(" "),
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

function rewriteFragment(
  value: string,
  node: Node,
  version: TailwindVersion | null,
): RewriteResult | null {
  const tokenized = tokenizeWithGaps(value);
  if (tokenized === null) return null;

  const { rawTokens, gaps } = tokenized;
  const { lockFirst, lockLast } = templateQuasiBoundaryLocks(node, value);
  const existing = new Set(rawTokens);
  const deprecated: string[] = [];
  const replacements: string[] = [];
  const keptTokens: string[] = [];
  const keptGaps: string[] = [gaps[0] ?? ""];

  for (let index = 0; index < rawTokens.length; index += 1) {
    const raw = rawTokens[index];
    if (raw === undefined) continue;
    const locked = (index === 0 && lockFirst) || (index === rawTokens.length - 1 && lockLast);
    const replacement = locked ? null : replacementForToken(raw, version);
    if (replacement === null) {
      keptTokens.push(raw);
      keptGaps.push(gaps[index + 1] ?? "");
      continue;
    }
    deprecated.push(raw);
    replacements.push(replacement);
    if (!existing.has(replacement)) {
      existing.add(replacement);
      keptTokens.push(replacement);
      keptGaps.push(gaps[index + 1] ?? "");
    }
  }

  if (deprecated.length === 0) return null;
  const updated = keptTokens.reduce(
    (result, token, index) => `${result}${token}${keptGaps[index + 1] ?? ""}`,
    keptGaps[0] ?? "",
  );
  return { updated, deprecated, replacements };
}

function tokenizeWithGaps(
  value: string,
): { readonly rawTokens: readonly string[]; readonly gaps: readonly string[] } | null {
  const matches = [...value.matchAll(TOKEN_RE)];
  if (matches.length === 0) return null;
  const rawTokens: string[] = [];
  const gaps: string[] = [];
  let cursor = 0;
  for (const match of matches) {
    if (match.index === undefined) continue;
    gaps.push(value.slice(cursor, match.index));
    rawTokens.push(match[0]);
    cursor = match.index + match[0].length;
  }
  gaps.push(value.slice(cursor));
  return { rawTokens, gaps };
}

function replacementForToken(token: string, version: TailwindVersion | null): string | null {
  const variant = tailwindVariantPrefix(token);
  let rest = token.slice(variant.length);
  const preImportant = rest.startsWith("!") && rest.length > 1 ? "!" : "";
  if (preImportant !== "") rest = rest.slice(1);
  const postImportant = rest.endsWith("!") && rest.length > 1 ? "!" : "";
  if (postImportant !== "") rest = rest.slice(0, -1);

  const modernBase = modernBaseFor(rest, version);
  if (modernBase === null) return null;
  return `${variant}${preImportant}${modernBase}${postImportant}`;
}

function modernBaseFor(base: string, version: TailwindVersion | null): string | null {
  if (Object.hasOwn(UNIVERSAL_ALIASES, base)) return UNIVERSAL_ALIASES[base] ?? null;
  const shrinkMatch = ARBITRARY_FLEX_SHRINK_RE.exec(base);
  if (shrinkMatch?.[1] !== undefined) return `shrink-${shrinkMatch[1]}`;
  const growMatch = ARBITRARY_FLEX_GROW_RE.exec(base);
  if (growMatch?.[1] !== undefined) return `grow-${growMatch[1]}`;

  if (version === null || version.major < 4) return null;
  if (Object.hasOwn(V4_0_ALIASES, base)) return V4_0_ALIASES[base] ?? null;
  if ((version.major > 4 || version.minor >= 1) && Object.hasOwn(V4_1_ALIASES, base)) {
    return V4_1_ALIASES[base] ?? null;
  }
  return null;
}
