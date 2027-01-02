/**
 * @fileoverview prefer-tailwind-shorthand — Prefer Tailwind shorthand utilities over equivalent same-axis class pairs.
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

const NAME = "prefer-tailwind-shorthand";

const SPACING_VALUE_RE = /^(?:\d+(?:\.\d+)?|px|\[[^\]]+\]|\(--[^)]+\))$/u;
const MARGIN_VALUE_RE = /^(?:\d+(?:\.\d+)?|px|auto|\[[^\]]+\]|\(--[^)]+\))$/u;
const INSET_VALUE_RE = /^(?:\d+(?:\.\d+)?|px|auto|full|\d+\/\d+|\[[^\]]+\]|\(--[^)]+\))$/u;
const SIZE_VALUE_RE = /^(?:\d+(?:\.\d+)?|px|auto|full|min|max|fit|\d+\/\d+|\[[^\]]+\]|\(--[^)]+\))$/u;
const OVERFLOW_VALUE_RE = /^(?:auto|hidden|clip|visible|scroll)$/u;
const OVERSCROLL_VALUE_RE = /^(?:auto|contain|none)$/u;
const SCALE_VALUE_RE = /^(?:\d+(?:\.\d+)?|\[[^\]]+\]|\(--[^)]+\))$/u;
const TRANSLATE_VALUE_RE = /^(?:\d+(?:\.\d+)?|px|full|\d+\/\d+|\[[^\]]+\]|\(--[^)]+\))$/u;
const BORDER_WIDTH_VALUE_RE = /^(?:0|2|4|8|\[length:[^\]]+\]|\(length:--[^)]+\))$/u;
const BORDER_WIDTH_BLOCKER_VALUE_RE =
  /^(?:\d+(?:\.\d+)?|\[(?:length:|\d)[^\]]*\]|\(length:--[^)]+\))$/u;
const RADIUS_VALUE_RE =
  /^(?:none|xs|sm|md|lg|xl|[2-9]xl|full|\[[^\]]+\]|\(--[^)]+\))$/u;

const ROUNDED_SIDE_PREFIXES: ReadonlySet<string> = new Set([
  "t",
  "b",
  "l",
  "r",
  "s",
  "e",
  "tl",
  "tr",
  "bl",
  "br",
  "ss",
  "se",
  "es",
  "ee",
]);
const ROUNDED_TOP_BLOCKERS: ReadonlySet<string> = new Set([
  "all",
  "t",
  "l",
  "r",
  "s",
  "e",
  "tl",
  "tr",
  "ss",
  "se",
]);
const ROUNDED_BOTTOM_BLOCKERS: ReadonlySet<string> = new Set([
  "all",
  "b",
  "l",
  "r",
  "s",
  "e",
  "bl",
  "br",
  "es",
  "ee",
]);
const ROUNDED_LEFT_BLOCKERS: ReadonlySet<string> = new Set([
  "all",
  "t",
  "b",
  "l",
  "s",
  "e",
  "tl",
  "bl",
  "ss",
  "se",
  "es",
  "ee",
]);
const ROUNDED_RIGHT_BLOCKERS: ReadonlySet<string> = new Set([
  "all",
  "t",
  "b",
  "r",
  "s",
  "e",
  "tr",
  "br",
  "ss",
  "se",
  "es",
  "ee",
]);
const ROUNDED_START_BLOCKERS: ReadonlySet<string> = new Set([
  "all",
  "t",
  "b",
  "l",
  "r",
  "s",
  "ss",
  "es",
  "tl",
  "tr",
  "bl",
  "br",
]);
const ROUNDED_END_BLOCKERS: ReadonlySet<string> = new Set([
  "all",
  "t",
  "b",
  "l",
  "r",
  "e",
  "se",
  "ee",
  "tl",
  "tr",
  "bl",
  "br",
]);

const TOKEN_RE = /\S+/gu;

interface ShorthandSpec {
  readonly firstPrefix: string;
  readonly secondPrefix: string;
  readonly targetPrefix: string;
  readonly allowNegative: boolean;
  readonly allowBare?: true;
  readonly minTailwindMajor?: number;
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

const isTranslateBlocker = (stem: string): boolean =>
  stem === "translate-3d" ||
  stem === "translate-none" ||
  hasPrefixValue(stem, ["translate-", "translate-x-", "translate-y-", "translate-z-"], TRANSLATE_VALUE_RE);

const isBorderBlockBlocker = (stem: string): boolean =>
  hasBorderWidthStem(stem, ["border-t", "border-b", "border-y", "border"]);

const isBorderInlineBlocker = (stem: string): boolean =>
  hasBorderWidthStem(stem, ["border-s", "border-e", "border-l", "border-r", "border-x", "border"]);

const isBorderAllBlocker = (stem: string): boolean =>
  hasBorderWidthStem(stem, [
    "border",
    "border-x",
    "border-y",
    "border-t",
    "border-b",
    "border-s",
    "border-e",
    "border-l",
    "border-r",
  ]);

const isRoundedTopBlocker = (stem: string): boolean => {
  const region = roundedRegion(stem);
  return region !== null && ROUNDED_TOP_BLOCKERS.has(region);
};

const isRoundedBottomBlocker = (stem: string): boolean => {
  const region = roundedRegion(stem);
  return region !== null && ROUNDED_BOTTOM_BLOCKERS.has(region);
};

const isRoundedLeftBlocker = (stem: string): boolean => {
  const region = roundedRegion(stem);
  return region !== null && ROUNDED_LEFT_BLOCKERS.has(region);
};

const isRoundedRightBlocker = (stem: string): boolean => {
  const region = roundedRegion(stem);
  return region !== null && ROUNDED_RIGHT_BLOCKERS.has(region);
};

const isRoundedStartBlocker = (stem: string): boolean => {
  const region = roundedRegion(stem);
  return region !== null && ROUNDED_START_BLOCKERS.has(region);
};

const isRoundedEndBlocker = (stem: string): boolean => {
  const region = roundedRegion(stem);
  return region !== null && ROUNDED_END_BLOCKERS.has(region);
};

const isRoundedAllBlocker = (stem: string): boolean => roundedRegion(stem) !== null;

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
  { firstPrefix: "border-t", secondPrefix: "border-b", targetPrefix: "border-y", allowNegative: false, allowBare: true, valueRe: BORDER_WIDTH_VALUE_RE, isBlocker: isBorderBlockBlocker },
  { firstPrefix: "border-s", secondPrefix: "border-e", targetPrefix: "border-x", allowNegative: false, allowBare: true, valueRe: BORDER_WIDTH_VALUE_RE, isBlocker: isBorderInlineBlocker },
  { firstPrefix: "border-l", secondPrefix: "border-r", targetPrefix: "border-x", allowNegative: false, allowBare: true, valueRe: BORDER_WIDTH_VALUE_RE, isBlocker: isBorderInlineBlocker },
  { firstPrefix: "border-x", secondPrefix: "border-y", targetPrefix: "border", allowNegative: false, allowBare: true, valueRe: BORDER_WIDTH_VALUE_RE, isBlocker: isBorderAllBlocker },
  { firstPrefix: "rounded-tl", secondPrefix: "rounded-tr", targetPrefix: "rounded-t", allowNegative: false, allowBare: true, valueRe: RADIUS_VALUE_RE, isBlocker: isRoundedTopBlocker },
  { firstPrefix: "rounded-bl", secondPrefix: "rounded-br", targetPrefix: "rounded-b", allowNegative: false, allowBare: true, valueRe: RADIUS_VALUE_RE, isBlocker: isRoundedBottomBlocker },
  { firstPrefix: "rounded-tl", secondPrefix: "rounded-bl", targetPrefix: "rounded-l", allowNegative: false, allowBare: true, valueRe: RADIUS_VALUE_RE, isBlocker: isRoundedLeftBlocker },
  { firstPrefix: "rounded-tr", secondPrefix: "rounded-br", targetPrefix: "rounded-r", allowNegative: false, allowBare: true, valueRe: RADIUS_VALUE_RE, isBlocker: isRoundedRightBlocker },
  { firstPrefix: "rounded-ss", secondPrefix: "rounded-es", targetPrefix: "rounded-s", allowNegative: false, allowBare: true, valueRe: RADIUS_VALUE_RE, isBlocker: isRoundedStartBlocker },
  { firstPrefix: "rounded-se", secondPrefix: "rounded-ee", targetPrefix: "rounded-e", allowNegative: false, allowBare: true, valueRe: RADIUS_VALUE_RE, isBlocker: isRoundedEndBlocker },
  { firstPrefix: "rounded-t", secondPrefix: "rounded-b", targetPrefix: "rounded", allowNegative: false, allowBare: true, valueRe: RADIUS_VALUE_RE, isBlocker: isRoundedAllBlocker },
  { firstPrefix: "rounded-s", secondPrefix: "rounded-e", targetPrefix: "rounded", allowNegative: false, allowBare: true, valueRe: RADIUS_VALUE_RE, isBlocker: isRoundedAllBlocker },
  { firstPrefix: "rounded-l", secondPrefix: "rounded-r", targetPrefix: "rounded", allowNegative: false, allowBare: true, valueRe: RADIUS_VALUE_RE, isBlocker: isRoundedAllBlocker },
  { firstPrefix: "translate-x-", secondPrefix: "translate-y-", targetPrefix: "translate-", allowNegative: true, minTailwindMajor: 4, valueRe: TRANSLATE_VALUE_RE, isBlocker: isTranslateBlocker },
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
    let version: TailwindVersion | null = null;

    function checkFragment(fragment: ClassFragment): void {
      const key = `${fragment.node.range[0]}:${fragment.node.range[1]}`;
      if (seen.has(key)) return;
      seen.add(key);

      const collapsed = collapseFragment(fragment.value, fragment.node, version);
      if (collapsed === null) return;

      const fixedSource = replaceClassFragmentSource(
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

function hasPrefixValue(stem: string, prefixes: readonly string[], valueRe?: RegExp): boolean {
  for (const prefix of prefixes) {
    if (!stem.startsWith(prefix)) continue;
    const value = stem.slice(prefix.length);
    if (value.length > 0 && (valueRe === undefined || valueRe.test(value))) return true;
  }
  return false;
}

function hasBorderWidthStem(stem: string, bases: readonly string[]): boolean {
  for (const base of bases) {
    if (stem === base) return true;
    if (!stem.startsWith(`${base}-`)) continue;
    const value = stem.slice(base.length + 1);
    if (BORDER_WIDTH_BLOCKER_VALUE_RE.test(value)) return true;
  }
  return false;
}

function roundedRegion(stem: string): string | null {
  if (stem === "rounded") return "all";
  if (!stem.startsWith("rounded-")) return null;
  const rest = stem.slice("rounded-".length);
  if (rest.length === 0) return null;
  const dash = rest.indexOf("-");
  const first = dash === -1 ? rest : rest.slice(0, dash);
  return ROUNDED_SIDE_PREFIXES.has(first) ? first : "all";
}

function collapseFragment(
  value: string,
  node: Node,
  version: TailwindVersion | null,
): CollapseResult | null {
  const tokenized = tokenizeFragment(value, node);
  if (tokenized === null) return null;

  const { tokens, gaps } = tokenized;
  let changed = false;
  let step = findNextCollapse(tokens, version);
  while (step !== null) {
    const first = tokens[step.firstIndex];
    const second = tokens[step.secondIndex];
    if (first === undefined || second === undefined) break;
    tokens[step.firstIndex] = parseToken(step.replacement, false, [...first.sources, ...second.sources]);
    tokens.splice(step.secondIndex, 1);
    gaps.splice(step.secondIndex, 1);
    changed = true;
    step = findNextCollapse(tokens, version);
  }

  return changed ? formatCollapseResult(tokens, gaps) : null;
}

function tokenizeFragment(
  value: string,
  node: Node,
): { readonly tokens: ParsedToken[]; readonly gaps: string[] } | null {
  const matches = [...value.matchAll(TOKEN_RE)];
  if (matches.length < 2) return null;

  const { lockFirst, lockLast } = templateQuasiBoundaryLocks(node, value);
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

function findNextCollapse(
  tokens: readonly ParsedToken[],
  version: TailwindVersion | null,
): CollapseStep | null {
  for (let firstIndex = 0; firstIndex < tokens.length; firstIndex += 1) {
    const first = tokens[firstIndex];
    if (first === undefined || first.locked) continue;
    const step = findCollapseForFirst(tokens, firstIndex, first, version);
    if (step !== null) return step;
  }
  return null;
}

function findCollapseForFirst(
  tokens: readonly ParsedToken[],
  firstIndex: number,
  first: ParsedToken,
  version: TailwindVersion | null,
): CollapseStep | null {
  for (let secondIndex = firstIndex + 1; secondIndex < tokens.length; secondIndex += 1) {
    const second = tokens[secondIndex];
    if (second === undefined || second.locked) continue;
    const replacement = matchUnblockedSpec(tokens, firstIndex, secondIndex, first, second, version);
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
  version: TailwindVersion | null,
): string | null {
  for (const spec of SHORTHAND_SPECS) {
    if (spec.minTailwindMajor !== undefined && (version === null || version.major < spec.minTailwindMajor)) {
      continue;
    }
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
  const value = matchedValue(first.stem, second.stem, spec);
  if (
    value === null ||
    (value !== "" && !spec.valueRe.test(value)) ||
    (first.neg !== "" && value === "auto")
  ) {
    return null;
  }
  const stem =
    value === ""
      ? spec.targetPrefix
      : spec.allowBare === true
        ? `${spec.targetPrefix}-${value}`
        : `${spec.targetPrefix}${value}`;
  return `${first.variant}${first.preImportant}${first.neg}${stem}${first.postImportant}`;
}

function matchedValue(firstStem: string, secondStem: string, spec: ShorthandSpec): string | null {
  const forward = extractPairedValue(firstStem, secondStem, spec.firstPrefix, spec.secondPrefix, spec.allowBare === true);
  if (forward !== null) return forward;
  return extractPairedValue(firstStem, secondStem, spec.secondPrefix, spec.firstPrefix, spec.allowBare === true);
}

function extractPairedValue(
  firstStem: string,
  secondStem: string,
  firstPrefix: string,
  secondPrefix: string,
  allowBare: boolean,
): string | null {
  if (allowBare) {
    if (firstStem === firstPrefix && secondStem === secondPrefix) return "";
    if (firstStem.startsWith(`${firstPrefix}-`) && secondStem.startsWith(`${secondPrefix}-`)) {
      const firstVal = firstStem.slice(firstPrefix.length + 1);
      return firstVal.length > 0 && firstVal === secondStem.slice(secondPrefix.length + 1) ? firstVal : null;
    }
    return null;
  }
  if (firstStem.startsWith(firstPrefix) && secondStem.startsWith(secondPrefix)) {
    const firstVal = firstStem.slice(firstPrefix.length);
    return firstVal === secondStem.slice(secondPrefix.length) ? firstVal : null;
  }
  return null;
}
