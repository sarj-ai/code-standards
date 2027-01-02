/**
 * @fileoverview prefer-logical-tailwind-utilities — statically proven UI policy violations receive actionable diagnostics.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { attributeText } from "../utils/jsx-accessibility.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  classTokens,
  collectClassFragments,
  effectiveClassNameAttribute,
  isClassFnCall,
  isDirectlyReplaceableString,
  isNestedInsideClassContext,
  tailwindVariantPrefix,
  type ClassFragment,
} from "../utils/tailwind-fragments.js";
import { getPropertyName, staticString } from "../utils/static-string.js";

interface Options {
  readonly enabled?: boolean;
  readonly checkInsets?: boolean;
  readonly allowUtilities?: readonly string[];
}

const NAME = "prefer-logical-tailwind-utilities";

const PREFIXES: Readonly<Record<string, string>> = {
  ml: "ms",
  mr: "me",
  pl: "ps",
  pr: "pe",
  "scroll-ml": "scroll-ms",
  "scroll-mr": "scroll-me",
  "scroll-pl": "scroll-ps",
  "scroll-pr": "scroll-pe",
  "border-l": "border-s",
  "border-r": "border-e",
  "rounded-l": "rounded-s",
  "rounded-r": "rounded-e",
  "rounded-tl": "rounded-ss",
  "rounded-tr": "rounded-se",
  "rounded-bl": "rounded-es",
  "rounded-br": "rounded-ee",
};
const EXACT: Readonly<Record<string, string>> = {
  "text-left": "text-start",
  "text-right": "text-end",
  "float-left": "float-start",
  "float-right": "float-end",
  "clear-left": "clear-start",
  "clear-right": "clear-end",
};

const PREFIX_ENTRIES: readonly (readonly [string, string])[] = Object.entries(PREFIXES);
const INSET_PREFIX_ENTRIES: readonly (readonly [string, string])[] = [
  ...PREFIX_ENTRIES,
  ["left", "start"],
  ["right", "end"],
];
const DIRECTION_VARIANT_RE = /(?:^|:)(?:rtl|ltr):/u;
const DIRECTION_TRANSLATE_RE = /(?:^|:)(?:rtl|ltr):(?:.*:)?!?-?translate-/u;

// `translate` is always physical, so only the physical half offset stays centered in RTL.
const CENTERING_TRANSLATES: ReadonlyMap<string, RegExp> = new Map(
  ["1/2", "[50%]"].flatMap((half) => [
    [`left-${half}`, /^(?:-translate-(?:x-)?(?:1\/2|\[50%\])|translate-(?:x-)?\[-50%\])$|translate(?:X|3d)?\(\s*-50%|translate:\s*["'`]?-50%/u],
    [`right-${half}`, /^translate-(?:x-)?(?:1\/2|\[50%\])$|translate(?:X|3d)?\(\s*50%|translate:\s*["'`]?50%/u],
  ]),
);

// A popper side and a coordinate in a custom property are physical, so they must not mirror in RTL.
const SIDE_VARIANT_RE = /data-(?:\[side=|side=)(?:left|right)\]/u;
const CUSTOM_PROPERTY_INSET_RE = /^(?:left|right)-(?:\(--[\w-]+\)|\[(?:var\(--[\w-]+\)|--[\w-]+)\])$/u;
const MEASURED_TRANSLATES = (["left", "right"] as const).map((side) => ({
  side,
  translate: new RegExp(String.raw`^translate-x-(?:\(--(?:[\w-]+-)?${side}\)|\[var\(--(?:[\w-]+-)?${side}\)\])$`, "u"),
}));

// `pr-title` is an application class, not padding.
const NAMED_SPACING_RE = /^(?:scroll-)?[mp][lr](?:$|-(?!$|[\d[(]|px$|auto$))/u;
const SIDE_RE = /^(!?-?(?:(?:text|float|clear)-|(?:scroll-)?[mp]|border-|rounded-[tb]?)?)(l|r|left|right)(?=-|!?$)/u;
const OPPOSITE_SIDE: Readonly<Record<string, string>> = { l: "r", r: "l", left: "right", right: "left" };

const RTL_FLAG_RE = /^(?:is_?)?(?:ar|arabic|rtl)$/iu;
const ENGLISH_FLAG_RE = /^(?:is_?)?(?:en|english)$/iu;
const DIRECTION_SOURCE_RE = /(?:lang|language|locale|dir|direction)$/iu;
const RTL_VALUE_RE = /^(?:rtl|ar(?:-\w+)?)$/iu;
const ENGLISH_VALUE_RE = /^en(?:-\w+)?$/iu;

const ARBITRARY_PHYSICAL_PROP_RE = /^\[([a-z-]+):([^\]]+)\]$/iu;
const ARBITRARY_PROP_LOGICAL: Readonly<Record<string, string>> = {
  "margin-left": "margin-inline-start",
  "margin-right": "margin-inline-end",
  "padding-left": "padding-inline-start",
  "padding-right": "padding-inline-end",
  "border-left": "border-inline-start",
  "border-right": "border-inline-end",
  "border-left-width": "border-inline-start-width",
  "border-right-width": "border-inline-end-width",
  "border-left-color": "border-inline-start-color",
  "border-right-color": "border-inline-end-color",
  "border-left-style": "border-inline-start-style",
  "border-right-style": "border-inline-end-style",
  "border-top-left-radius": "border-start-start-radius",
  "border-top-right-radius": "border-start-end-radius",
  "border-bottom-left-radius": "border-end-start-radius",
  "border-bottom-right-radius": "border-end-end-radius",
  "scroll-margin-left": "scroll-margin-inline-start",
  "scroll-margin-right": "scroll-margin-inline-end",
  "scroll-padding-left": "scroll-padding-inline-start",
  "scroll-padding-right": "scroll-padding-inline-end",
};
const ARBITRARY_DIRECTION_VALUE_PROPS: Readonly<Record<string, Readonly<Record<string, string>>>> = {
  "text-align": { left: "start", right: "end" },
  float: { left: "inline-start", right: "inline-end" },
  clear: { left: "inline-start", right: "inline-end" },
};

function replacementFor(token: string, checkInsets: boolean): string | null {
  const variant = tailwindVariantPrefix(token);
  if (DIRECTION_VARIANT_RE.test(variant)) return null;
  const raw = token.slice(variant.length);
  const prefix = raw.startsWith("!") ? "!" : "";
  const suffix = raw.endsWith("!") ? "!" : "";
  const signed = raw.slice(prefix.length, suffix === "" ? undefined : -1);
  const sign = signed.startsWith("-") ? "-" : "";
  const base = signed.slice(sign.length);
  if (NAMED_SPACING_RE.test(base)) return null;
  let logical = Object.hasOwn(EXACT, base) ? EXACT[base] : undefined;
  for (const [physical, replacement] of checkInsets ? INSET_PREFIX_ENTRIES : PREFIX_ENTRIES) {
    if (base === physical || base.startsWith(`${physical}-`)) {
      logical = replacement + base.slice(physical.length);
      break;
    }
  }
  logical ??= arbitraryPropReplacement(base, checkInsets);
  return logical === undefined ? null : variant + prefix + sign + logical + suffix;
}

function isCenteringOffset(utility: string, tokens: readonly string[], inlineStyle: string): boolean {
  const variant = tailwindVariantPrefix(utility);
  const translate = CENTERING_TRANSLATES.get(utility.slice(variant.length));
  return (
    translate !== undefined &&
    (translate.test(inlineStyle) || tokens.some((token) => tailwindVariantPrefix(token) === variant && translate.test(token.slice(variant.length)))) &&
    !tokens.some((token) => DIRECTION_TRANSLATE_RE.test(token))
  );
}

function isPhysicalInset(variant: string, base: string, tokens: readonly string[]): boolean {
  const inset = base.replace(/^!?-?|!$/gu, "");
  if (CUSTOM_PROPERTY_INSET_RE.test(inset)) return true;
  const measured = MEASURED_TRANSLATES.find(({ side }) => inset.startsWith(`${side}-`));
  if (measured === undefined) return false;
  return (
    tokens.some((token) => SIDE_VARIANT_RE.test(tailwindVariantPrefix(token))) ||
    (tokens.some((token) => token.startsWith(variant) && measured.translate.test(token.slice(variant.length))) &&
      !tokens.some((token) => DIRECTION_TRANSLATE_RE.test(token)))
  );
}

/** `left-0 right-0` looks the same in both directions. */
function hasMirror(utility: string, base: string, tokens: readonly string[]): boolean {
  const mirror = mirrorOf(utility);
  return mirror !== utility && !Object.hasOwn(EXACT, base) && tokens.includes(mirror);
}

function mirrorOf(utility: string): string {
  const variant = tailwindVariantPrefix(utility);
  return variant + utility.slice(variant.length).replace(SIDE_RE, (_, prefix: string, side: string) => `${prefix}${OPPOSITE_SIDE[side]}`);
}

/** `side === "left" && "left-0 border-r"` and `isRTL ? "right-0" : ""`: the author chose the physical side for this case. */
function isPhysicalBranch(fragment: Node): boolean {
  let child = fragment;
  let parent = child.parent;
  while (parent && parent.type !== "JSXAttribute" && parent.type !== "CallExpression") {
    if (parent.type === "ConditionalExpression") {
      if (comparesToSide(parent.test) || provesRtl({ test: parent.test, outcome: parent.consequent === child, isMirrored: hasMirroredBranches(parent) })) return true;
    } else if (parent.type === "LogicalExpression" && parent.right === child) {
      if (comparesToSide(parent.left) || provesRtl({ test: parent.left, outcome: parent.operator === "&&" })) return true;
    }
    child = parent;
    parent = child.parent;
  }
  return false;
}

/** `isEn ? "left-0" : "right-0"`: with mirrored branches, "not English" means right-to-left. */
function hasMirroredBranches(node: ESTree.ConditionalExpression): boolean {
  const [consequent, alternate] = [staticString(node.consequent), staticString(node.alternate)];
  return consequent !== null && alternate !== null &&
    classTokens(consequent).map(mirrorOf).sort().join(" ") === classTokens(alternate).toSorted().join(" ");
}

/** Whether the test having this outcome proves right-to-left; an unclear test proves nothing. */
function provesRtl({ test, outcome, isMirrored = false }: { test: Node; outcome: boolean; isMirrored?: boolean | undefined }): boolean {
  if (test.type === "UnaryExpression") return test.operator === "!" && provesRtl({ test: test.argument, outcome: !outcome, isMirrored });
  if (test.type === "LogicalExpression") {
    return test.operator === (outcome ? "&&" : "||") && [test.left, test.right].some((side) => provesRtl({ test: side, outcome, isMirrored }));
  }
  if (test.type === "BinaryExpression") {
    if (!/^[!=]==?$/u.test(test.operator) || !DIRECTION_SOURCE_RE.test(referenceName(test.left))) return false;
    const isEqual = test.operator.startsWith("=") === outcome;
    const value = staticString(test.right) ?? "";
    return isEqual ? RTL_VALUE_RE.test(value) : isMirrored && ENGLISH_VALUE_RE.test(value);
  }
  return outcome ? RTL_FLAG_RE.test(referenceName(test)) : isMirrored && ENGLISH_FLAG_RE.test(referenceName(test));
}

function referenceName(node: Node): string {
  return node.type === "Identifier" ? node.name : (getPropertyName(node) ?? "");
}

/** The nearest `dir` around the class; `auto` counts only on the element itself. */
function literalDirection(fragment: Node): string | null {
  let isOwn = true;
  for (let node: Node | null | undefined = fragment; node != null; node = node.parent) {
    if (node.type !== "JSXElement") continue;
    const direction = attributeText(node.openingElement, "dir");
    if (direction !== "") return direction === "auto" && !isOwn ? null : direction;
    isOwn = false;
  }
  return null;
}

function comparesToSide(test: Node): boolean {
  return (
    test.type === "BinaryExpression" &&
    test.left.type === "Identifier" &&
    test.left.name === "side" &&
    test.right.type === "Literal" &&
    (test.right.value === "left" || test.right.value === "right")
  );
}

function arbitraryPropReplacement(base: string, checkInsets: boolean): string | undefined {
  const match = ARBITRARY_PHYSICAL_PROP_RE.exec(base);
  if (match === null) return undefined;
  const [, rawProp, value] = match;
  if (rawProp === undefined || value === undefined) return undefined;
  const prop = rawProp.toLowerCase();
  if (Object.hasOwn(ARBITRARY_PROP_LOGICAL, prop)) {
    const logicalProp = ARBITRARY_PROP_LOGICAL[prop];
    return logicalProp === undefined ? undefined : `[${logicalProp}:${value}]`;
  }
  if (checkInsets && (prop === "left" || prop === "right")) {
    return `[${prop === "left" ? "inset-inline-start" : "inset-inline-end"}:${value}]`;
  }
  if (Object.hasOwn(ARBITRARY_DIRECTION_VALUE_PROPS, prop)) {
    const valueMap = ARBITRARY_DIRECTION_VALUE_PROPS[prop];
    const normalized = value.toLowerCase();
    const logicalValue = valueMap !== undefined && Object.hasOwn(valueMap, normalized) ? valueMap[normalized] : undefined;
    return logicalValue === undefined ? undefined : `[${prop}:${logicalValue}]`;
  }
  return undefined;
}

export default defineRule({
  meta: {
    defaultOptions: [{ enabled: true, checkInsets: false, allowUtilities: [] }],
    type: "suggestion",
    hasSuggestions: true,
    docs: {
      description: "Prefer logical Tailwind utilities over physical left/right utilities for RTL-safe layouts.",
      url: docsUrl(NAME),
    },
    schema: [
      {
        type: "object",
        properties: {
          enabled: {
            description: "Enable replacement of physical direction utilities with logical equivalents.",
            type: "boolean",
          },
          checkInsets: {
            description: "Include physical inset utilities in direction checks.",
            type: "boolean",
          },
          allowUtilities: {
            description: "Physical utility names allowed without a logical replacement.",
            type: "array",
            items: { type: "string" },
            uniqueItems: true,
          },
        },
        additionalProperties: false,
      },
    ],
    messages: {
      physicalUtility:
        "Use '{{replacement}}' instead of '{{utility}}' in this bidirectional UI, or explicitly allow intentional physical placement.",
      replaceWithLogical:
        "Replace these physical utilities with logical utilities after reviewing the intended layout.",
    },
  },
  createOnce(context) {
    let options: Options | undefined;

    function reportFragment(
      fragment: ClassFragment,
      reportNode: Node,
      siblings: readonly ClassFragment[],
      container: Node,
    ): void {
      if (isPhysicalBranch(fragment.node)) return;
      const direction = literalDirection(fragment.node);
      if (direction === "ltr" || direction === "rtl") return;
      const inlineStyle = inlineStyleText(fragment.node);
      const utilities: string[] = [];
      const replacements: string[] = [];
      const checkInsets = options?.checkInsets ?? false;
      const allowed = options?.allowUtilities ? new Set(options.allowUtilities) : null;
      const tokens = classTokens(fragment.value);
      const centeringTokens = siblings.length <= 1
        ? tokens
        : siblings
            .filter((other) => other === fragment || !areOppositeBranches(fragment.node, other.node, container))
            .flatMap((other) => classTokens(other.value));
      for (const utility of new Set(tokens)) {
        const variant = tailwindVariantPrefix(utility);
        const base = utility.slice(variant.length);
        if (
          allowed?.has(base) ||
          SIDE_VARIANT_RE.test(variant) ||
          (direction === "auto" && /^!?text-(?:left|right)!?$/u.test(base)) ||
          hasMirror(utility, base, tokens) ||
          isCenteringOffset(utility, centeringTokens, inlineStyle) ||
          isPhysicalInset(variant, base, tokens)
        )
          continue;
        const replacement = replacementFor(utility, checkInsets);
        if (replacement !== null) {
          utilities.push(utility);
          replacements.push(replacement);
        }
      }
      if (utilities.length === 0) return;
      const replaceable = isDirectlyReplaceableString(fragment.node, fragment.value, context.sourceCode);
      const changes = new Map(utilities.map((utility, index) => [utility, replacements[index]]));
      context.report({
        node: reportNode,
        messageId: "physicalUtility",
        data: {
          utility: utilities.join(" "),
          replacement: replacements.join(" "),
        },
        suggest: replaceable
          ? [
              {
                messageId: "replaceWithLogical",
                fix(fixer) {
                  const raw = context.sourceCode.getText(fragment.node);
                  const logical = fragment.value.replace(
                    /\S+/gu,
                    (utility) => changes.get(utility) ?? utility,
                  );
                  return fixer.replaceText(
                    fragment.node,
                    `${raw.slice(0, 1)}${logical}${raw.slice(-1)}`,
                  );
                },
              },
            ]
          : [],
      });
    }

    function inlineStyleText(fragment: Node): string {
      let node: Node | null | undefined = fragment;
      while (node != null && node.type !== "JSXOpeningElement") node = node.parent;
      const style = node?.attributes.find((entry) =>
        entry.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && entry.name.name === "style");
      return style === undefined ? "" : context.sourceCode.getText(style);
    }

    return {
      before() {
        options = context.options[0] as Options | undefined;
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          options?.enabled === false ||
          isGeneratedFile(file, context.sourceCode.text) ||
          isTestFile(file) ||
          isStoryFile(file)
        )
          return false;
        return undefined;
      },
      JSXOpeningElement(node) {
        const attribute = effectiveClassNameAttribute(node);
        if (attribute === null) return;
        const fragments = collectClassFragments(attribute.value);
        for (const fragment of fragments) {
          reportFragment(fragment, fragments.length === 1 ? attribute : fragment.node, fragments, attribute);
        }
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isClassFnCall(node) || isNestedInsideClassContext(node)) return;
        const fragments = collectClassFragments(node);
        const isVariant = node.callee.type === "Identifier" && (node.callee.name === "cva" || node.callee.name === "tv");
        for (const fragment of fragments) {
          reportFragment(fragment, fragment.node, isVariant ? [fragment] : fragments, node);
        }
      },
    };
  },
});

// Two fragments cannot coexist when their lowest common ancestor inside `container` is a ternary or fallback (`||`/`??`) with opposite branches.
function areOppositeBranches(left: Node, right: Node, container: Node): boolean {
  const leftAncestors = new Map<Node, Node>();
  for (let child = left, parent = parentOf(left); parent !== null && child !== container; child = parent, parent = parentOf(parent)) {
    leftAncestors.set(parent, child);
  }
  for (let child = right, parent = parentOf(right); parent !== null && child !== container; child = parent, parent = parentOf(parent)) {
    const leftChild = leftAncestors.get(parent);
    if (leftChild !== undefined) {
      if (parent.type === "ConditionalExpression") {
        return leftChild !== child &&
          (leftChild === parent.consequent || leftChild === parent.alternate) &&
          (child === parent.consequent || child === parent.alternate);
      }
      return parent.type === "LogicalExpression" &&
        (parent.operator === "||" || parent.operator === "??") &&
        leftChild !== child;
    }
  }
  return false;
}
