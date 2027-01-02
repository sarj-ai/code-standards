/**
 * @fileoverview no-arbitrary-tailwind-values — disallow unscaled arbitrary bracket Tailwind utility values outside design tokens.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  ARBITRARY_COLOR_RE,
  classTokens,
  COLOR_PREFIXES,
  CSS_CUSTOM_PROP_RE,
  isDesignSystemFile,
  resolveLocalClassConst,
  tailwindBase,
  tailwindVariantPrefix,
  visitClassCompositorArgs,
  visitClassExpression,
} from "../utils/tailwind.js";
import {
  rebuildClassText,
  replaceClassFragmentSource,
  templateQuasiBoundaryLocks,
  tokenizeClassTextWithGaps,
} from "../utils/tailwind-fragments.js";

const NAME = "no-arbitrary-tailwind-values";
const DEFAULT_ALLOWED_PREFIXES: readonly string[] = ["grid-cols-", "grid-rows-"];
const ARBITRARY_UTILITY_RE = /^([a-z][a-z0-9-]*-)\[([^\]]+)\](?:\/[^\s]+)?$/u;
const EXACT_BRACKET_UTILITY_RE = /^([a-z][a-z0-9-]*-)\[([^\]]+)\]$/u;
const SLASH_MODIFIER_PREFIXES = `inset-(?:ring|shadow)|(?:drop|text)-shadow|${COLOR_PREFIXES}`;
const ARBITRARY_SLASH_MODIFIER_RE = new RegExp(
  `^(((?:${SLASH_MODIFIER_PREFIXES})-)[a-zA-Z0-9][a-zA-Z0-9.-]*)\\/\\[([^\\]]+)\\]$`,
  "u",
);
const ARBITRARY_SCALE_PROP_RE =
  /^\[(padding(?:-(?:top|right|bottom|left|inline(?:-(?:start|end))?|block(?:-(?:start|end))?))?|margin(?:-(?:top|right|bottom|left|inline(?:-(?:start|end))?|block(?:-(?:start|end))?))?|(?:row-|column-)?gap|(?:min-|max-)?(?:width|height|inline-size|block-size)|font-(?:family|size)|line-height|letter-spacing|border-radius|opacity|inset(?:-(?:inline|block)(?:-(?:start|end))?)?|top|right|bottom|left|transition-(?:duration|delay|timing-function)):([^\]]+)\]$/iu;
const ARBITRARY_BACKGROUND_PROP_RE = /^\[(background(?:-image)?):([^\]]+)\]$/iu;
const GRADIENT_VALUE_RE = /(?<![a-z-])(?:repeating-)?(?:linear|radial|conic)-gradient\(/iu;
const URL_VALUE_RE = /^(?:url|image):|^url\(/iu;
const UNSCALED_PREFIX_RE = /^(?:transform|origin|content|align|object|col|row|bg-size|bg-position)-$/u;
const NAMED_VALUE_RE = /^-*[a-z][\w-]*$/iu;
const SIZE_PREFIX_RE = /^(?:(?:min-|max-)?(?:[wh]|width|height|(?:inline|block)-size)|size|basis)[-:]$/u;
const GAP_OR_PADDING_PREFIX_RE = /^(?:(?:row-|column-)?gap(?:-[xy])?|p[a-z]{0,2}|padding[a-z-]*)[-:]$/u;
const MARGIN_OR_INSET_PREFIX_RE = /^(?:m[a-z]{0,2}|margin[a-z-]*|space-[xy]|inset[a-z-]*|top|right|bottom|left|start|end)[-:]$/u;
const VIEWPORT_UNIT_RE = /\d(?:[sdl]?v(?:[hwib]|min|max)|cq(?:[hwib]|min|max))(?![a-z])/iu;
const FULL_VIEWPORT_RE = /^100[sdl]?v[hw]$/iu;
const FONT_UNIT_RE = /\d(?:em|ch|lh|ex)(?![a-z])/iu;
const PERCENTAGE_RE = /^-?([\d.]+)%$/u;

const PX_ONE_PREFIX_RE =
  /^(?:p|px|py|pt|pb|pl|pr|ps|pe|m|mx|my|mt|mb|ml|mr|ms|me|gap|gap-x|gap-y|inset|inset-x|inset-y|top|right|bottom|left|start|end|w|h|size|min-w|min-h|max-w|max-h|basis|scroll-p[a-z]{0,2}|scroll-m[a-z]{0,2}|space-[xy]|translate-[xy])-$/u;
const NEGATABLE_PREFIX_RE =
  /^(?:m|mx|my|mt|mb|ml|mr|ms|me|inset|inset-x|inset-y|top|right|bottom|left|start|end|scroll-m[a-z]{0,2}|space-[xy]|translate-[xy])-$/u;
const ZERO_PX_BORDER_PREFIX_RE = /^(?:border|border-[tblrsexy]|outline|ring|stroke)-$/u;
const ROUNDED_PREFIX_RE = /^rounded(?:-(?:t|b|l|r|s|e|tl|tr|bl|br|ss|se|es|ee))?-$/u;
const INTRINSIC_SIZE_PREFIX_RE = /^(?:w|h|size|min-w|min-h|max-w|max-h)-$/u;
const AUTO_PREFIX_RE =
  /^(?:w|h|size|m|mx|my|mt|mb|ml|mr|ms|me|inset|inset-x|inset-y|top|right|bottom|left|start|end|basis|aspect)-$/u;
const FULL_PERCENT_PREFIX_RE =
  /^(?:w|h|size|min-w|min-h|max-w|max-h|basis|inset|inset-x|inset-y|top|right|bottom|left|start|end|translate-[xy])-$/u;
const HALF_PERCENT_PREFIX_RE =
  /^(?:w|h|size|basis|inset|inset-x|inset-y|top|right|bottom|left|start|end|translate-[xy])-$/u;
const HEIGHT_VIEWPORT_PREFIX_RE = /^(?:h|min-h|max-h)-$/u;
const WIDTH_VIEWPORT_PREFIX_RE = /^(?:w|min-w|max-w)-$/u;
const OPACITY_DECIMAL_RE = /^(?:0|1(?:\.0+)?|0?\.\d+)$/u;
const OPACITY_PERCENT_RE = /^(\d+(?:\.\d+)?)%$/u;
const LEADING_ONE_RE = /^1(?:\.0+)?$/u;

const INTRINSIC_KEYWORDS: Readonly<Record<string, string>> = {
  "fit-content": "fit",
  "min-content": "min",
  "max-content": "max",
};

const DYNAMIC_VIEWPORT_HEIGHTS: Readonly<Record<string, string>> = {
  "100dvh": "dvh",
  "100svh": "svh",
  "100lvh": "lvh",
};

const ASPECT_RATIOS: Readonly<Record<string, string>> = {
  "1/1": "square",
  "16/9": "video",
};

interface ArbitraryTokenMatch {
  readonly prefix: string;
  readonly inner: string;
  readonly isSlashModifier: boolean;
}

interface Options {
  readonly allowedPrefixes?: readonly string[];
  readonly allow?: readonly string[];
}

export default defineRule({
  meta: {
    defaultOptions: [{ allowedPrefixes: ["grid-cols-", "grid-rows-"], allow: [] }],
    type: "suggestion",
    fixable: "code",
    docs: {
      description:
        "Disallow unscaled arbitrary bracket Tailwind utility values outside design tokens.",
      url: docsUrl(NAME),
    },
    schema: [
      {
        type: "object",
        additionalProperties: false,
        properties: {
          allowedPrefixes: {
            description: "Utility prefixes permitted to use arbitrary bracket values (for example structural grid tracks).",
            type: "array",
            items: { type: "string" },
            uniqueItems: true,
          },
          allow: {
            description: "Exact utility tokens or trailing-wildcard prefixes exempt from the arbitrary value check.",
            type: "array",
            items: { type: "string" },
            uniqueItems: true,
          },
        },
      },
    ],
    messages: {
      arbitraryValue:
        "Avoid unscaled arbitrary Tailwind value '{{utility}}'; use a theme scale utility or a CSS custom property token.",
    },
  },
  createOnce(context) {
    const reported = new Set<string>();
    const fixedNodes = new Set<string>();
    let allowedPrefixes: readonly string[] = DEFAULT_ALLOWED_PREFIXES;
    let allow: readonly string[] = [];

    const checkFragment = (value: string, node: Node): void => {
      const nodeKey = `${node.range[0]}:${node.range[1]}`;
      let fragmentFixSource: string | null | undefined;

      for (const token of classTokens(value)) {
        const base = tailwindBase(token).replace(/^-/u, "");
        const match = matchArbitraryToken(base);
        if (
          match === null ||
          isAllowedArbitrary(token, base, match, allowedPrefixes, allow)
        ) {
          continue;
        }
        const key = `${nodeKey}:${token}`;
        if (reported.has(key)) continue;
        reported.add(key);

        let attachedFix: string | null = null;
        if (!fixedNodes.has(nodeKey) && exactBuiltinReplacement(token) !== null) {
          if (fragmentFixSource === undefined) {
            fragmentFixSource = computeFragmentFixSource(
              value,
              node,
              allowedPrefixes,
              allow,
              context.sourceCode,
            );
          }
          if (fragmentFixSource !== null) {
            fixedNodes.add(nodeKey);
            attachedFix = fragmentFixSource;
          }
        }

        const report = {
          node,
          messageId: "arbitraryValue",
          data: { utility: token },
        };
        context.report(
          attachedFix === null
            ? report
            : { ...report, fix: (fixer) => fixer.replaceText(node, attachedFix) },
        );
      }
    };

    return {
      before() {
        reported.clear();
        fixedNodes.clear();
        const options = context.options[0] as Options | undefined;
        allowedPrefixes = options?.allowedPrefixes ?? DEFAULT_ALLOWED_PREFIXES;
        allow = options?.allow ?? [];
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          isDesignSystemFile(context.filename) ||
          isTestFile(file) ||
          isStoryFile(file) ||
          isGeneratedFile(file, context.sourceCode.text)
        ) {
          return false;
        }
        return undefined;
      },
      "JSXAttribute[name.name='className']"(node: ESTree.JSXAttribute): void {
        visitClassExpression(node.value, checkFragment, false, (id) =>
          resolveLocalClassConst(id, context.sourceCode),
        );
      },
      CallExpression(node: ESTree.CallExpression): void {
        visitClassCompositorArgs(node, checkFragment, (id) =>
          resolveLocalClassConst(id, context.sourceCode),
        );
      },
    };
  },
});

function computeFragmentFixSource(
  value: string,
  node: Node,
  allowedPrefixes: readonly string[],
  allow: readonly string[],
  sourceCode: Parameters<typeof replaceClassFragmentSource>[3],
): string | null {
  if (node.parent?.type === "Property" && node.parent.key === node) return null;
  const tokenized = tokenizeClassTextWithGaps(value);
  if (tokenized === null) return null;

  const { rawTokens, gaps } = tokenized;
  const { lockFirst, lockLast } = templateQuasiBoundaryLocks(node, value);
  const existing = new Set(rawTokens);
  const updatedTokens: string[] = [];
  let changed = false;

  for (let index = 0; index < rawTokens.length; index += 1) {
    const raw = rawTokens[index];
    if (raw === undefined) continue;
    const locked = (index === 0 && lockFirst) || (index === rawTokens.length - 1 && lockLast);
    const base = tailwindBase(raw).replace(/^-/u, "");
    const match = locked ? null : matchArbitraryToken(base);
    const isFlagged =
      match !== null && !isAllowedArbitrary(raw, base, match, allowedPrefixes, allow);
    const replacement = isFlagged ? exactBuiltinReplacement(raw) : null;
    if (replacement !== null && !existing.has(replacement)) {
      existing.add(replacement);
      updatedTokens.push(replacement);
      changed = true;
    } else {
      updatedTokens.push(raw);
    }
  }

  if (!changed) return null;
  return replaceClassFragmentSource(node, value, rebuildClassText(updatedTokens, gaps), sourceCode);
}

function exactBuiltinReplacement(token: string): string | null {
  const variant = tailwindVariantPrefix(token);
  let body = token.slice(variant.length);
  const preImportant = body.startsWith("!") ? "!" : "";
  if (preImportant !== "") body = body.slice(1);
  const postImportant = body.endsWith("!") ? "!" : "";
  if (postImportant !== "") body = body.slice(0, -1);
  const outerNeg = body.startsWith("-") ? "-" : "";
  if (outerNeg !== "") body = body.slice(1);

  const replacementBody =
    exactBracketBody(body, outerNeg) ?? (outerNeg === "" ? exactSlashModifierBody(body) : null);
  return replacementBody === null ? null : `${variant}${preImportant}${replacementBody}${postImportant}`;
}

function exactBracketBody(body: string, outerNeg: string): string | null {
  const match = EXACT_BRACKET_UTILITY_RE.exec(body);
  if (match === null) return null;
  const [, prefix, rawInner] = match;
  if (prefix === undefined || rawInner === undefined) return null;

  const innerNeg = rawInner.startsWith("-");
  if (outerNeg !== "" && innerNeg) return null;
  const isNegative = outerNeg !== "" || innerNeg;
  const inner = innerNeg ? rawInner.slice(1) : rawInner;
  if (isNegative && !NEGATABLE_PREFIX_RE.test(prefix)) return null;

  const scale = exactScaleSuffix(prefix, inner, isNegative);
  return scale === null ? null : `${isNegative ? "-" : ""}${prefix}${scale}`;
}

function exactSlashModifierBody(body: string): string | null {
  const match = ARBITRARY_SLASH_MODIFIER_RE.exec(body);
  if (match === null) return null;
  const [, utilityBase, prefix, inner] = match;
  if (utilityBase === undefined || prefix === undefined || inner === undefined || prefix === "text-") {
    return null;
  }
  const percent = exactOpacityPercent(inner);
  return percent === null ? null : `${utilityBase}/${percent}`;
}

function exactScaleSuffix(prefix: string, inner: string, isNegative: boolean): string | null {
  const signed = exactSignedLengthSuffix(prefix, inner);
  if (signed !== null || isNegative) return signed;
  return exactUnsignedKeywordOrRatioSuffix(prefix, inner);
}

function exactSignedLengthSuffix(prefix: string, inner: string): string | null {
  switch (inner) {
    case "1px":
      return PX_ONE_PREFIX_RE.test(prefix) ? "px" : null;
    case "100%":
      return FULL_PERCENT_PREFIX_RE.test(prefix) ? "full" : null;
    case "50%":
      return HALF_PERCENT_PREFIX_RE.test(prefix) ? "1/2" : null;
    default:
      return null;
  }
}

function exactUnsignedKeywordOrRatioSuffix(prefix: string, inner: string): string | null {
  if (inner === "0" || inner === "0px") {
    if (ROUNDED_PREFIX_RE.test(prefix)) return "none";
    if (PX_ONE_PREFIX_RE.test(prefix) || (inner === "0px" && ZERO_PX_BORDER_PREFIX_RE.test(prefix))) {
      return "0";
    }
  }
  if (INTRINSIC_SIZE_PREFIX_RE.test(prefix) && Object.hasOwn(INTRINSIC_KEYWORDS, inner)) {
    return INTRINSIC_KEYWORDS[inner] ?? null;
  }
  if (inner === "auto" && AUTO_PREFIX_RE.test(prefix)) return "auto";
  if (inner === "9999px" && ROUNDED_PREFIX_RE.test(prefix)) return "full";
  if (HEIGHT_VIEWPORT_PREFIX_RE.test(prefix) && Object.hasOwn(DYNAMIC_VIEWPORT_HEIGHTS, inner)) {
    return DYNAMIC_VIEWPORT_HEIGHTS[inner] ?? null;
  }
  if (inner === "100vw" && WIDTH_VIEWPORT_PREFIX_RE.test(prefix)) return "screen";
  return exactOpacityAspectOrLeadingSuffix(prefix, inner);
}

function exactOpacityAspectOrLeadingSuffix(prefix: string, inner: string): string | null {
  if (prefix === "opacity-") return exactOpacityPercent(inner);
  if (prefix === "aspect-" && Object.hasOwn(ASPECT_RATIOS, inner)) {
    return ASPECT_RATIOS[inner] ?? null;
  }
  if (prefix === "leading-" && LEADING_ONE_RE.test(inner)) return "none";
  return null;
}

function exactOpacityPercent(inner: string): string | null {
  let percent: number;
  if (OPACITY_DECIMAL_RE.test(inner)) {
    percent = Number((Number(inner) * 100).toFixed(6));
  } else {
    const percentMatch = OPACITY_PERCENT_RE.exec(inner);
    if (percentMatch?.[1] === undefined) return null;
    percent = Number(percentMatch[1]);
  }
  return percent <= 100 && percent % 5 === 0 ? String(percent) : null;
}

function matchArbitraryToken(base: string): ArbitraryTokenMatch | null {
  const utilityMatch = ARBITRARY_UTILITY_RE.exec(base);
  if (utilityMatch !== null) {
    const [, prefix, inner] = utilityMatch;
    if (prefix !== undefined && inner !== undefined) {
      return { prefix, inner, isSlashModifier: false };
    }
  }
  const slashMatch = ARBITRARY_SLASH_MODIFIER_RE.exec(base);
  if (slashMatch !== null) {
    const [, , prefix, inner] = slashMatch;
    if (prefix !== undefined && inner !== undefined) {
      return { prefix, inner, isSlashModifier: true };
    }
  }
  const propMatch = ARBITRARY_SCALE_PROP_RE.exec(base);
  if (propMatch !== null) {
    const [, prop, inner] = propMatch;
    if (prop !== undefined && inner !== undefined) {
      return { prefix: `${prop.toLowerCase()}:`, inner, isSlashModifier: false };
    }
  }
  const backgroundMatch = ARBITRARY_BACKGROUND_PROP_RE.exec(base);
  if (backgroundMatch !== null) {
    const [, prop, inner] = backgroundMatch;
    if (prop !== undefined && inner !== undefined && GRADIENT_VALUE_RE.test(inner)) {
      return { prefix: `${prop.toLowerCase()}:`, inner, isSlashModifier: false };
    }
  }
  return null;
}

function isAllowedArbitrary(
  token: string,
  base: string,
  { prefix, inner, isSlashModifier }: ArbitraryTokenMatch,
  allowedPrefixes: readonly string[],
  allow: readonly string[],
): boolean {
  return (
    prefix === "transition-" ||
    prefix === "z-" ||
    ARBITRARY_COLOR_RE.test(base) ||
    CSS_CUSTOM_PROP_RE.test(inner) ||
    URL_VALUE_RE.test(inner) ||
    hasNoScaleEquivalent(prefix, inner, isSlashModifier) ||
    allowedPrefixes.includes(prefix) ||
    matchesAllowEntry(token, base, allow)
  );
}

/** Whether a value depends on its surroundings or its utility has no scale, unlike a full viewport (`h-dvh`) or `w-1/2`. */
function hasNoScaleEquivalent(prefix: string, inner: string, isSlashModifier: boolean): boolean {
  if (inner === "inherit") return true;
  if (isSlashModifier) {
    return prefix === "text-" && inner.includes("(") && VIEWPORT_UNIT_RE.test(inner);
  }
  if (prefix === "aspect-") return inner.includes(".");
  if (
    (prefix === "bg-" && inner.startsWith("length:") && inner.length > 7 && !NAMED_VALUE_RE.test(inner.slice(7))) ||
    ((prefix === "text-" || prefix === "font-size:") && inner.includes("(") && VIEWPORT_UNIT_RE.test(inner))
  ) {
    return true;
  }
  if (UNSCALED_PREFIX_RE.test(prefix)) return !NAMED_VALUE_RE.test(inner);
  const isSize = SIZE_PREFIX_RE.test(prefix);
  const isGapOrPadding = GAP_OR_PADDING_PREFIX_RE.test(prefix);
  if ((isSize || isGapOrPadding) && FONT_UNIT_RE.test(inner)) return true;
  if (isSize && VIEWPORT_UNIT_RE.test(inner)) return !FULL_VIEWPORT_RE.test(inner);
  if (!isSize && !isGapOrPadding && !MARGIN_OR_INSET_PREFIX_RE.test(prefix)) return false;
  const percentage = PERCENTAGE_RE.exec(inner)?.[1];
  if (percentage !== undefined) return !isNamedFraction(Number(percentage) / 100);
  return inner.includes("(") && (inner.includes("%") || VIEWPORT_UNIT_RE.test(inner));
}

/** Tailwind names fifths and twelfths, which include halves, thirds, quarters, and sixths. */
function isNamedFraction(share: number): boolean {
  return share <= 1 && [5, 12].some((parts) => Math.abs(share * parts - Math.round(share * parts)) < 0.01);
}

function matchesAllowEntry(token: string, base: string, allow: readonly string[]): boolean {
  for (const pattern of allow) {
    if (pattern.endsWith("*")) {
      const prefix = pattern.slice(0, -1);
      if (token.startsWith(prefix) || base.startsWith(prefix)) return true;
    } else if (token === pattern || base === pattern) {
      return true;
    }
  }
  return false;
}
