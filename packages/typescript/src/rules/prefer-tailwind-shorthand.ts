/**
 * @fileoverview prefer-tailwind-shorthand — Prefer Tailwind shorthand utilities over equivalent same-axis class pairs.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  collectClassFragments,
  isClassFnCall,
  isDirectlyReplaceableString,
  isNestedInsideClassContext,
  tailwindVariantPrefix,
  type ClassFragment,
} from "../utils/tailwind-fragments.js";

const NAME = "prefer-tailwind-shorthand";

const SPACING_VALUE_RE = /^(?:\d+(?:\.\d+)?|px|\[[^\]]+\]|\(--[^)]+\))$/u;
const MARGIN_VALUE_RE = /^(?:\d+(?:\.\d+)?|px|auto|\[[^\]]+\]|\(--[^)]+\))$/u;
const INSET_VALUE_RE = /^(?:\d+(?:\.\d+)?|px|auto|full|\d+\/\d+|\[[^\]]+\]|\(--[^)]+\))$/u;
const SIZE_VALUE_RE = /^(?:\d+(?:\.\d+)?|px|auto|full|min|max|fit|\d+\/\d+|\[[^\]]+\]|\(--[^)]+\))$/u;
const OVERFLOW_VALUE_RE = /^(?:auto|hidden|clip|visible|scroll)$/u;
const OVERSCROLL_VALUE_RE = /^(?:auto|contain|none)$/u;
const SCALE_VALUE_RE = /^(?:\d+(?:\.\d+)?|\[[^\]]+\]|\(--[^)]+\))$/u;

const TOKEN_RE = /\S+/gu;

interface ShorthandSpec {
  readonly firstPrefix: string;
  readonly secondPrefix: string;
  readonly targetPrefix: string;
  readonly allowNegative: boolean;
  readonly valueRe: RegExp;
  readonly isBlocker: (stem: string) => boolean;
}

interface ParsedToken {
  readonly raw: string;
  readonly variant: string;
  readonly preImportant: string;
  readonly postImportant: string;
  readonly neg: string;
  readonly stem: string;
  readonly locked: boolean;
  readonly sources: readonly string[];
}

interface CollapseResult {
  readonly updated: string;
  readonly replacements: readonly string[];
  readonly originals: readonly string[];
}

interface CollapseStep {
  readonly firstIndex: number;
  readonly secondIndex: number;
  readonly replacement: string;
}

const isSizeBlocker = (stem: string): boolean => hasPrefixValue(stem, ["w-", "h-", "size-"]);

const isPaddingBlockBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["pt-", "pb-", "py-", "p-"], SPACING_VALUE_RE);

const isPaddingInlineBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["ps-", "pe-", "pl-", "pr-", "px-", "p-"], SPACING_VALUE_RE);

const isPaddingAllBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["p-", "px-", "py-", "pt-", "pb-", "pl-", "pr-", "ps-", "pe-"], SPACING_VALUE_RE);

const isMarginBlockBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["mt-", "mb-", "my-", "m-"], MARGIN_VALUE_RE);

const isMarginInlineBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["ms-", "me-", "ml-", "mr-", "mx-", "m-"], MARGIN_VALUE_RE);

const isMarginAllBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["m-", "mx-", "my-", "mt-", "mb-", "ml-", "mr-", "ms-", "me-"], MARGIN_VALUE_RE);

const isInsetInlineBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["start-", "end-", "left-", "right-", "inset-x-", "inset-"], INSET_VALUE_RE);

const isInsetBlockBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["top-", "bottom-", "inset-y-", "inset-"], INSET_VALUE_RE);

const isInsetAllBlocker = (stem: string): boolean =>
  hasPrefixValue(
    stem,
    ["inset-", "inset-x-", "inset-y-", "top-", "bottom-", "left-", "right-", "start-", "end-"],
    INSET_VALUE_RE,
  );

const isGapBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["gap-", "gap-x-", "gap-y-"], SPACING_VALUE_RE);

const isOverflowBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["overflow-", "overflow-x-", "overflow-y-"], OVERFLOW_VALUE_RE);

const isOverscrollBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["overscroll-", "overscroll-x-", "overscroll-y-"], OVERSCROLL_VALUE_RE);

const isScaleBlocker = (stem: string): boolean =>
  stem === "scale-3d" ||
  stem === "scale-none" ||
  hasPrefixValue(stem, ["scale-", "scale-x-", "scale-y-", "scale-z-"], SCALE_VALUE_RE);

const isScrollPaddingBlockBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["scroll-pt-", "scroll-pb-", "scroll-py-", "scroll-p-"], SPACING_VALUE_RE);

const isScrollPaddingInlineBlocker = (stem: string): boolean =>
  hasPrefixValue(
    stem,
    ["scroll-ps-", "scroll-pe-", "scroll-pl-", "scroll-pr-", "scroll-px-", "scroll-p-"],
    SPACING_VALUE_RE,
  );

const isScrollPaddingAllBlocker = (stem: string): boolean =>
  hasPrefixValue(
    stem,
    [
      "scroll-p-",
      "scroll-px-",
      "scroll-py-",
      "scroll-pt-",
      "scroll-pb-",
      "scroll-pl-",
      "scroll-pr-",
      "scroll-ps-",
      "scroll-pe-",
    ],
    SPACING_VALUE_RE,
  );

const isScrollMarginBlockBlocker = (stem: string): boolean =>
  hasPrefixValue(stem, ["scroll-mt-", "scroll-mb-", "scroll-my-", "scroll-m-"], MARGIN_VALUE_RE);

const isScrollMarginInlineBlocker = (stem: string): boolean =>
  hasPrefixValue(
    stem,
    ["scroll-ms-", "scroll-me-", "scroll-ml-", "scroll-mr-", "scroll-mx-", "scroll-m-"],
    MARGIN_VALUE_RE,
  );

const isScrollMarginAllBlocker = (stem: string): boolean =>
  hasPrefixValue(
    stem,
    [
      "scroll-m-",
      "scroll-mx-",
      "scroll-my-",
      "scroll-mt-",
      "scroll-mb-",
      "scroll-ml-",
      "scroll-mr-",
      "scroll-ms-",
      "scroll-me-",
    ],
    MARGIN_VALUE_RE,
  );

const SHORTHAND_SPECS: readonly ShorthandSpec[] = [
  { firstPrefix: "w-", secondPrefix: "h-", targetPrefix: "size-", allowNegative: false, valueRe: SIZE_VALUE_RE, isBlocker: isSizeBlocker },
  { firstPrefix: "pt-", secondPrefix: "pb-", targetPrefix: "py-", allowNegative: false, valueRe: SPACING_VALUE_RE, isBlocker: isPaddingBlockBlocker },
  { firstPrefix: "ps-", secondPrefix: "pe-", targetPrefix: "px-", allowNegative: false, valueRe: SPACING_VALUE_RE, isBlocker: isPaddingInlineBlocker },
  { firstPrefix: "pl-", secondPrefix: "pr-", targetPrefix: "px-", allowNegative: false, valueRe: SPACING_VALUE_RE, isBlocker: isPaddingInlineBlocker },
  { firstPrefix: "px-", secondPrefix: "py-", targetPrefix: "p-", allowNegative: false, valueRe: SPACING_VALUE_RE, isBlocker: isPaddingAllBlocker },
  { firstPrefix: "mt-", secondPrefix: "mb-", targetPrefix: "my-", allowNegative: true, valueRe: MARGIN_VALUE_RE, isBlocker: isMarginBlockBlocker },
  { firstPrefix: "ms-", secondPrefix: "me-", targetPrefix: "mx-", allowNegative: true, valueRe: MARGIN_VALUE_RE, isBlocker: isMarginInlineBlocker },
  { firstPrefix: "ml-", secondPrefix: "mr-", targetPrefix: "mx-", allowNegative: true, valueRe: MARGIN_VALUE_RE, isBlocker: isMarginInlineBlocker },
  { firstPrefix: "mx-", secondPrefix: "my-", targetPrefix: "m-", allowNegative: true, valueRe: MARGIN_VALUE_RE, isBlocker: isMarginAllBlocker },
  { firstPrefix: "start-", secondPrefix: "end-", targetPrefix: "inset-x-", allowNegative: true, valueRe: INSET_VALUE_RE, isBlocker: isInsetInlineBlocker },
  { firstPrefix: "left-", secondPrefix: "right-", targetPrefix: "inset-x-", allowNegative: true, valueRe: INSET_VALUE_RE, isBlocker: isInsetInlineBlocker },
  { firstPrefix: "top-", secondPrefix: "bottom-", targetPrefix: "inset-y-", allowNegative: true, valueRe: INSET_VALUE_RE, isBlocker: isInsetBlockBlocker },
  { firstPrefix: "inset-x-", secondPrefix: "inset-y-", targetPrefix: "inset-", allowNegative: true, valueRe: INSET_VALUE_RE, isBlocker: isInsetAllBlocker },
  { firstPrefix: "gap-x-", secondPrefix: "gap-y-", targetPrefix: "gap-", allowNegative: false, valueRe: SPACING_VALUE_RE, isBlocker: isGapBlocker },
  { firstPrefix: "overflow-x-", secondPrefix: "overflow-y-", targetPrefix: "overflow-", allowNegative: false, valueRe: OVERFLOW_VALUE_RE, isBlocker: isOverflowBlocker },
  { firstPrefix: "overscroll-x-", secondPrefix: "overscroll-y-", targetPrefix: "overscroll-", allowNegative: false, valueRe: OVERSCROLL_VALUE_RE, isBlocker: isOverscrollBlocker },
  { firstPrefix: "scale-x-", secondPrefix: "scale-y-", targetPrefix: "scale-", allowNegative: true, valueRe: SCALE_VALUE_RE, isBlocker: isScaleBlocker },
  { firstPrefix: "scroll-pt-", secondPrefix: "scroll-pb-", targetPrefix: "scroll-py-", allowNegative: false, valueRe: SPACING_VALUE_RE, isBlocker: isScrollPaddingBlockBlocker },
  { firstPrefix: "scroll-ps-", secondPrefix: "scroll-pe-", targetPrefix: "scroll-px-", allowNegative: false, valueRe: SPACING_VALUE_RE, isBlocker: isScrollPaddingInlineBlocker },
  { firstPrefix: "scroll-pl-", secondPrefix: "scroll-pr-", targetPrefix: "scroll-px-", allowNegative: false, valueRe: SPACING_VALUE_RE, isBlocker: isScrollPaddingInlineBlocker },
  { firstPrefix: "scroll-px-", secondPrefix: "scroll-py-", targetPrefix: "scroll-p-", allowNegative: false, valueRe: SPACING_VALUE_RE, isBlocker: isScrollPaddingAllBlocker },
  { firstPrefix: "scroll-mt-", secondPrefix: "scroll-mb-", targetPrefix: "scroll-my-", allowNegative: true, valueRe: MARGIN_VALUE_RE, isBlocker: isScrollMarginBlockBlocker },
  { firstPrefix: "scroll-ms-", secondPrefix: "scroll-me-", targetPrefix: "scroll-mx-", allowNegative: true, valueRe: MARGIN_VALUE_RE, isBlocker: isScrollMarginInlineBlocker },
  { firstPrefix: "scroll-ml-", secondPrefix: "scroll-mr-", targetPrefix: "scroll-mx-", allowNegative: true, valueRe: MARGIN_VALUE_RE, isBlocker: isScrollMarginInlineBlocker },
  { firstPrefix: "scroll-mx-", secondPrefix: "scroll-my-", targetPrefix: "scroll-m-", allowNegative: true, valueRe: MARGIN_VALUE_RE, isBlocker: isScrollMarginAllBlocker },
];

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Prefer Tailwind shorthand utilities over equivalent same-axis class pairs.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferShorthand: "Use '{{shorthand}}' instead of '{{classes}}'.",
    },
  },
  createOnce(context) {
    const seen = new Set<string>();

    function checkFragment(fragment: ClassFragment): void {
      const key = `${fragment.node.range[0]}:${fragment.node.range[1]}`;
      if (seen.has(key)) return;
      seen.add(key);

      const collapsed = collapseFragment(fragment.value, fragment.node);
      if (collapsed === null) return;

      const fixedSource = replacementSourceFor(
        fragment.node,
        fragment.value,
        collapsed.updated,
        context.sourceCode,
      );
      const report = {
        node: fragment.node,
        messageId: "preferShorthand",
        data: {
          shorthand: collapsed.replacements.join(" "),
          classes: collapsed.originals.join(" "),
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

function hasPrefixValue(stem: string, prefixes: readonly string[], valueRe?: RegExp): boolean {
  for (const prefix of prefixes) {
    if (!stem.startsWith(prefix)) continue;
    const value = stem.slice(prefix.length);
    if (value.length > 0 && (valueRe === undefined || valueRe.test(value))) return true;
  }
  return false;
}

function collapseFragment(value: string, node: Node): CollapseResult | null {
  const tokenized = tokenizeFragment(value, node);
  if (tokenized === null) return null;

  const { tokens, gaps } = tokenized;
  let changed = false;
  let step = findNextCollapse(tokens);
  while (step !== null) {
    const first = tokens[step.firstIndex];
    const second = tokens[step.secondIndex];
    if (first === undefined || second === undefined) break;
    tokens[step.firstIndex] = parseToken(step.replacement, false, [...first.sources, ...second.sources]);
    tokens.splice(step.secondIndex, 1);
    gaps.splice(step.secondIndex, 1);
    changed = true;
    step = findNextCollapse(tokens);
  }

  return changed ? formatCollapseResult(tokens, gaps) : null;
}

function tokenizeFragment(
  value: string,
  node: Node,
): { readonly tokens: ParsedToken[]; readonly gaps: string[] } | null {
  const matches = [...value.matchAll(TOKEN_RE)];
  if (matches.length < 2) return null;

  const { lockFirst, lockLast } = boundaryLocks(node, value);
  const tokens: ParsedToken[] = [];
  const gaps: string[] = [];
  let cursor = 0;
  for (let index = 0; index < matches.length; index += 1) {
    const match = matches[index];
    if (match === undefined || match.index === undefined) continue;
    gaps.push(value.slice(cursor, match.index));
    const raw = match[0];
    const locked = (index === 0 && lockFirst) || (index === matches.length - 1 && lockLast);
    tokens.push(parseToken(raw, locked, [raw]));
    cursor = match.index + raw.length;
  }
  gaps.push(value.slice(cursor));
  return { tokens, gaps };
}

function findNextCollapse(tokens: readonly ParsedToken[]): CollapseStep | null {
  for (let firstIndex = 0; firstIndex < tokens.length; firstIndex += 1) {
    const first = tokens[firstIndex];
    if (first === undefined || first.locked) continue;
    const step = findCollapseForFirst(tokens, firstIndex, first);
    if (step !== null) return step;
  }
  return null;
}

function findCollapseForFirst(
  tokens: readonly ParsedToken[],
  firstIndex: number,
  first: ParsedToken,
): CollapseStep | null {
  for (let secondIndex = firstIndex + 1; secondIndex < tokens.length; secondIndex += 1) {
    const second = tokens[secondIndex];
    if (second === undefined || second.locked) continue;
    const replacement = matchUnblockedSpec(tokens, firstIndex, secondIndex, first, second);
    if (replacement !== null) return { firstIndex, secondIndex, replacement };
  }
  return null;
}

function matchUnblockedSpec(
  tokens: readonly ParsedToken[],
  firstIndex: number,
  secondIndex: number,
  first: ParsedToken,
  second: ParsedToken,
): string | null {
  for (const spec of SHORTHAND_SPECS) {
    const replacement = matchSpecPair(first, second, spec);
    if (replacement === null) continue;
    const blocked = tokens.some(
      (other, index) =>
        index !== firstIndex &&
        index !== secondIndex &&
        other.variant === first.variant &&
        spec.isBlocker(other.stem),
    );
    if (!blocked) return replacement;
  }
  return null;
}

function formatCollapseResult(tokens: readonly ParsedToken[], gaps: readonly string[]): CollapseResult {
  let updated = gaps[0] ?? "";
  const replacements: string[] = [];
  const originals: string[] = [];
  for (let index = 0; index < tokens.length; index += 1) {
    const token = tokens[index];
    if (token === undefined) continue;
    updated += token.raw + (gaps[index + 1] ?? "");
    if (token.sources.length > 1) {
      replacements.push(token.raw);
      originals.push(...token.sources);
    }
  }
  return { updated, replacements, originals };
}

function boundaryLocks(node: Node, value: string): { readonly lockFirst: boolean; readonly lockLast: boolean } {
  if (node.type !== "TemplateElement" || node.parent.type !== "TemplateLiteral") {
    return { lockFirst: false, lockLast: false };
  }
  const index = node.parent.quasis.indexOf(node);
  return {
    lockFirst: index > 0 && !/^\s/u.test(value),
    lockLast: !node.tail && !/\s$/u.test(value),
  };
}

function parseToken(raw: string, locked: boolean, sources: readonly string[]): ParsedToken {
  const variant = tailwindVariantPrefix(raw);
  let rest = raw.slice(variant.length);
  const preImportant = rest.startsWith("!") && rest.length > 1 ? "!" : "";
  if (preImportant !== "") rest = rest.slice(1);
  const postImportant = rest.endsWith("!") && rest.length > 1 ? "!" : "";
  if (postImportant !== "") rest = rest.slice(0, -1);
  const neg = rest.startsWith("-") && rest.length > 1 ? "-" : "";
  const stem = neg !== "" ? rest.slice(1) : rest;
  return { raw, variant, preImportant, postImportant, neg, stem, locked, sources };
}

function matchSpecPair(
  first: ParsedToken,
  second: ParsedToken,
  spec: ShorthandSpec,
): string | null {
  if (
    first.locked ||
    second.locked ||
    first.variant !== second.variant ||
    first.preImportant !== second.preImportant ||
    first.postImportant !== second.postImportant ||
    first.neg !== second.neg ||
    (first.neg !== "" && !spec.allowNegative)
  ) {
    return null;
  }
  const value = matchedValue(first.stem, second.stem, spec.firstPrefix, spec.secondPrefix);
  if (value === null || !spec.valueRe.test(value) || (first.neg !== "" && value === "auto")) {
    return null;
  }
  return `${first.variant}${first.preImportant}${first.neg}${spec.targetPrefix}${value}${first.postImportant}`;
}

function matchedValue(firstStem: string, secondStem: string, firstPrefix: string, secondPrefix: string): string | null {
  if (firstStem.startsWith(firstPrefix) && secondStem.startsWith(secondPrefix)) {
    const firstVal = firstStem.slice(firstPrefix.length);
    return firstVal === secondStem.slice(secondPrefix.length) ? firstVal : null;
  }
  if (firstStem.startsWith(secondPrefix) && secondStem.startsWith(firstPrefix)) {
    const firstVal = firstStem.slice(secondPrefix.length);
    return firstVal === secondStem.slice(firstPrefix.length) ? firstVal : null;
  }
  return null;
}

function replacementSourceFor(node: Node, value: string, updated: string, sourceCode: SourceCode): string | null {
  if (isDirectlyReplaceableString(node, value, sourceCode)) {
    const raw = sourceCode.getText(node);
    return `${raw.slice(0, 1)}${updated}${raw.slice(-1)}`;
  }
  if (node.type === "TemplateElement" && node.value.raw === node.value.cooked) {
    const raw = sourceCode.getText(node);
    const open = raw.slice(0, 1);
    const close = node.tail ? raw.slice(-1) : raw.slice(-2);
    if ((open === "`" || open === "}") && (close === "`" || close === "${") && raw.slice(1, raw.length - close.length) === value) {
      return `${open}${updated}${close}`;
    }
  }
  return null;
}
