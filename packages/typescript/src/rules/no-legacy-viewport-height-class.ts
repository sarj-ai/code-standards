/**
 * @fileoverview no-legacy-viewport-height-class — Prefer dynamic or small viewport height utilities (dvh/svh) over legacy vh/h-screen classes.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { staticPropertyKey } from "../utils/tailwind.js";
import {
  classTokens,
  collectClassFragments,
  isClassFnCall,
  isDirectlyReplaceableString,
  isNestedInsideClassContext,
  tailwindVariantPrefix,
  type ClassFragment,
} from "../utils/tailwind-fragments.js";

const NAME = "no-legacy-viewport-height-class";
const CASE_INSENSITIVE_100VH_RE = /100vh/iu;
const ESCAPED_CLASS_CONTEXT_RE =
  /(?:\bclassName\s*=\s*(?:["'][^"'\n]{0,200}&#|\{\s*["'`][^"'`\n]{0,200}\\(?:u|x))|\b(?:cn|clsx|cva|tv|cx|twMerge|classnames|classNames)\s*\([^)\n]{0,200}\\(?:u|x))/u;
const EXEMPT_VARIANT_RE = /(?:^|:)print:/u;

const EXACT_DVH_REPLACEMENTS: Readonly<Record<string, string>> = {
  "h-screen": "h-dvh",
  "min-h-screen": "min-h-dvh",
  "max-h-screen": "max-h-dvh",
  "h-[100vh]": "h-dvh",
  "min-h-[100vh]": "min-h-dvh",
  "max-h-[100vh]": "max-h-dvh",
  "[height:100vh]": "h-dvh",
  "[min-height:100vh]": "min-h-dvh",
  "[max-height:100vh]": "max-h-dvh",
};

const EXACT_SVH_REPLACEMENTS: Readonly<Record<string, string>> = {
  "h-screen": "h-svh",
  "min-h-screen": "min-h-svh",
  "max-h-screen": "max-h-svh",
  "h-[100vh]": "h-svh",
  "min-h-[100vh]": "min-h-svh",
  "max-h-[100vh]": "max-h-svh",
  "[height:100vh]": "h-svh",
  "[min-height:100vh]": "min-h-svh",
  "[max-height:100vh]": "max-h-svh",
};

const ARBITRARY_HEIGHT_RE =
  /^(?:(?:min-|max-)?h-\[|\[(?:min-|max-)?(?:height|block-size):)[^[\]]+\]$/iu;
const VAR_OR_VH_100_RE = /--[a-zA-Z0-9_-]+|(?<![0-9a-zA-Z.])100vh(?![a-zA-Z0-9])/giu;
const INLINE_HEIGHT_PROPS: ReadonlySet<string> = new Set([
  "height",
  "minHeight",
  "maxHeight",
  "blockSize",
  "minBlockSize",
  "maxBlockSize",
]);

function visitStaticStringLeaves(node: Node, visit: (leaf: Node, value: string) => void): void {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Literal" && typeof unwrapped.value === "string") {
    visit(unwrapped, unwrapped.value);
    return;
  }
  if (unwrapped.type === "TemplateLiteral" && unwrapped.expressions.length === 0) {
    const cooked = unwrapped.quasis[0]?.value.cooked;
    if (typeof cooked === "string") visit(unwrapped, cooked);
    return;
  }
  if (unwrapped.type === "ConditionalExpression") {
    visitStaticStringLeaves(unwrapped.consequent, visit);
    visitStaticStringLeaves(unwrapped.alternate, visit);
    return;
  }
  if (unwrapped.type === "LogicalExpression") {
    visitStaticStringLeaves(unwrapped.left, visit);
    visitStaticStringLeaves(unwrapped.right, visit);
  }
}

interface ReplacementPair {
  readonly dvh: string;
  readonly svh: string;
}

function hasLegacyHeightSubstring(text: string): boolean {
  if (text.includes("h-screen") || text.includes("100vh")) return true;
  return (text.includes("100V") || text.includes("100v")) && CASE_INSENSITIVE_100VH_RE.test(text);
}

function mayContainLegacyViewportHeight(text: string): boolean {
  if (hasLegacyHeightSubstring(text)) return true;
  if (!text.includes("\\u") && !text.includes("\\x") && !text.includes("&#")) return false;
  return ESCAPED_CLASS_CONTEXT_RE.test(text);
}

function replacementsFor(token: string): ReplacementPair | null {
  if (!hasLegacyHeightSubstring(token)) return null;
  const variant = tailwindVariantPrefix(token);
  if (EXEMPT_VARIANT_RE.test(variant)) return null;
  const raw = token.slice(variant.length);
  const prefix = raw.startsWith("!") ? "!" : "";
  const suffix = raw.endsWith("!") ? "!" : "";
  const base = raw.slice(prefix.length, suffix === "" ? undefined : -1);
  const normalizedBase = base.toLowerCase();
  if (Object.hasOwn(EXACT_DVH_REPLACEMENTS, normalizedBase)) {
    const dvhBase = EXACT_DVH_REPLACEMENTS[normalizedBase];
    const svhBase = EXACT_SVH_REPLACEMENTS[normalizedBase];
    if (dvhBase === undefined || svhBase === undefined) return null;
    return {
      dvh: variant + prefix + dvhBase + suffix,
      svh: variant + prefix + svhBase + suffix,
    };
  }
  if (ARBITRARY_HEIGHT_RE.test(base)) {
    const dvh = replace100Vh(base, "100dvh");
    const svh = replace100Vh(base, "100svh");
    if (dvh !== null && svh !== null) {
      return {
        dvh: variant + prefix + dvh + suffix,
        svh: variant + prefix + svh + suffix,
      };
    }
  }
  return null;
}

function replace100Vh(base: string, unit: "100dvh" | "100svh"): string | null {
  let changed = false;
  const updated = base.replace(VAR_OR_VH_100_RE, (match) => {
    if (match.startsWith("--")) return match;
    changed = true;
    return unit;
  });
  return changed ? updated : null;
}

function lastClassNameAttribute(node: ESTree.JSXOpeningElement): ESTree.JSXAttribute | null {
  for (let index = node.attributes.length - 1; index >= 0; index -= 1) {
    const attribute = node.attributes[index];
    if (
      attribute?.type === "JSXAttribute" &&
      attribute.name.type === "JSXIdentifier" &&
      attribute.name.name === "className"
    ) {
      return attribute;
    }
  }
  return null;
}

function rewriteClassValue(value: string, changes: ReadonlyMap<string, string>): string {
  const targets = new Set(changes.values());
  const tokens = classTokens(value);
  if (!hasDuplicateReplacementTarget(tokens, changes, targets)) {
    return value.replace(/\S+/gu, (utility) => changes.get(utility) ?? utility);
  }
  const kept: string[] = [];
  const emittedTargets = new Set<string>();
  for (const token of tokens) {
    const mapped = changes.get(token) ?? token;
    if (targets.has(mapped)) {
      if (emittedTargets.has(mapped)) continue;
      emittedTargets.add(mapped);
    }
    kept.push(mapped);
  }
  const leading = /^\s*/u.exec(value)?.[0] ?? "";
  const trailing = /\s*$/u.exec(value)?.[0] ?? "";
  return `${leading}${kept.join(" ")}${trailing}`;
}

function hasDuplicateReplacementTarget(
  tokens: readonly string[],
  changes: ReadonlyMap<string, string>,
  targets: ReadonlySet<string>,
): boolean {
  const seenTargets = new Set<string>();
  for (const token of tokens) {
    const mapped = changes.get(token) ?? token;
    if (!targets.has(mapped)) continue;
    if (seenTargets.has(mapped)) return true;
    seenTargets.add(mapped);
  }
  return false;
}

export default defineRule({
  meta: {
    type: "suggestion",
    hasSuggestions: true,
    docs: {
      description:
        "Prefer dynamic or small viewport height utilities (dvh/svh) over legacy vh/h-screen classes.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noLegacyViewportHeightClass:
        "Use '{{replacement}}' (or an svh equivalent) instead of '{{utility}}' so mobile browser chrome does not clip full-viewport layouts.",
      replaceWithDvh:
        "Replace legacy viewport height utility with its dynamic viewport (dvh) equivalent.",
      replaceWithSvh:
        "Replace legacy viewport height utility with its small viewport (svh) equivalent.",
    },
  },
  createOnce(context) {
    function replacedFragmentText(
      fragment: ClassFragment,
      utilities: readonly string[],
      replacements: readonly string[],
    ): string {
      const raw = context.sourceCode.getText(fragment.node);
      const changes = new Map(
        utilities.map((utility, index) => [utility, replacements[index] ?? utility]),
      );
      return `${raw.slice(0, 1)}${rewriteClassValue(fragment.value, changes)}${raw.slice(-1)}`;
    }

    function inspectFragment(fragment: ClassFragment): void {
      if (!hasLegacyHeightSubstring(fragment.value)) return;
      const utilities: string[] = [];
      const dvhReplacements: string[] = [];
      const svhReplacements: string[] = [];
      let seen: Set<string> | undefined;
      for (const token of classTokens(fragment.value)) {
        const pair = replacementsFor(token);
        if (pair === null) continue;
        if (seen === undefined) seen = new Set<string>();
        else if (seen.has(token)) continue;
        seen.add(token);
        utilities.push(token);
        dvhReplacements.push(pair.dvh);
        svhReplacements.push(pair.svh);
      }
      if (utilities.length === 0) return;
      const replaceable = isDirectlyReplaceableString(
        fragment.node,
        fragment.value,
        context.sourceCode,
      );
      context.report({
        node: fragment.node,
        messageId: "noLegacyViewportHeightClass",
        data: {
          utility: utilities.join(" "),
          replacement: dvhReplacements.join(" "),
        },
        suggest: replaceable
          ? [
              {
                messageId: "replaceWithDvh",
                fix(fixer) {
                  return fixer.replaceText(
                    fragment.node,
                    replacedFragmentText(fragment, utilities, dvhReplacements),
                  );
                },
              },
              {
                messageId: "replaceWithSvh",
                fix(fixer) {
                  return fixer.replaceText(
                    fragment.node,
                    replacedFragmentText(fragment, utilities, svhReplacements),
                  );
                },
              },
            ]
          : [],
      });
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file)) return false;
        const text = context.sourceCode.text;
        if (!mayContainLegacyViewportHeight(text) || isGeneratedFile(file, text)) return false;
        return undefined;
      },
      JSXOpeningElement(node) {
        const attribute = lastClassNameAttribute(node);
        if (attribute === null) return;
        for (const fragment of collectClassFragments(attribute.value)) inspectFragment(fragment);
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isClassFnCall(node) || isNestedInsideClassContext(node)) return;
        for (const fragment of collectClassFragments(node)) inspectFragment(fragment);
      },
      "JSXAttribute[name.name='style'] ObjectExpression > Property"(node: ESTree.ObjectProperty): void {
        const key = staticPropertyKey(node.key, node.computed);
        if (key === null || !INLINE_HEIGHT_PROPS.has(key)) return;
        visitStaticStringLeaves(node.value, (leaf, value) => {
          if (!hasLegacyHeightSubstring(value)) return;
          const dvh = replace100Vh(value, "100dvh");
          const svh = replace100Vh(value, "100svh");
          if (dvh === null || svh === null) return;
          const replaceable = isDirectlyReplaceableString(leaf, value, context.sourceCode);
          const raw = replaceable ? context.sourceCode.getText(leaf) : "";
          context.report({
            node: leaf,
            messageId: "noLegacyViewportHeightClass",
            data: { utility: `${key}: ${value}`, replacement: `${key}: ${dvh}` },
            suggest: replaceable
              ? [
                  {
                    messageId: "replaceWithDvh",
                    fix: (fixer) =>
                      fixer.replaceText(leaf, `${raw.slice(0, 1)}${dvh}${raw.slice(-1)}`),
                  },
                  {
                    messageId: "replaceWithSvh",
                    fix: (fixer) =>
                      fixer.replaceText(leaf, `${raw.slice(0, 1)}${svh}${raw.slice(-1)}`),
                  },
                ]
              : [],
          });
        });
      },
    };
  },
});
