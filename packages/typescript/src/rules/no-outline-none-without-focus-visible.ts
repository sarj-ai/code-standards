/**
 * @fileoverview no-outline-none-without-focus-visible — Pair outline-none or outline-0 with a visible focus-visible indicator.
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
  isNestedInsideClassContext,
  tailwindVariantPrefix,
  type ClassFragment,
} from "../utils/tailwind-fragments.js";

const NAME = "no-outline-none-without-focus-visible";
const OUTLINE_SUBSTRING = "outline";
const FOCUS_SUBSTRING = "focus";
const CLASS_CONTEXT_RE = /\b(?:className|cn|clsx|cva|tv|cx|twMerge|classnames|classNames)\b/u;
const NEGATIVE_INT_RE = /^-[1-9]\d*$/u;

const OUTLINE_SUPPRESSION_BASES: ReadonlySet<string> = new Set([
  "outline-none",
  "outline-0",
  "outline-hidden",
]);
const ARBITRARY_OUTLINE_SUPPRESSION_RE =
  /^(?:outline-\[(?:none|0(?:px|rem|em)?)\]|\[outline:(?:(?:none|0(?:px|rem|em)?)(?:_(?:none|0(?:px|rem|em)?))*)\]|\[outline-style:none\]|\[outline-width:0(?:px|rem|em)?\])$/iu;

const EXEMPT_VARIANT_RE = /(?:^|:)(?:disabled|print):/u;
const DESCENDANT_VARIANT_RE = /(?:^|:)(?:\*\*?|\[\s*&[^[\]]*[\s_>~+][^[\]]*\]):/u;

const FOCUS_VARIANT_RE =
  /(?:^|:)(?:focus-visible|focus|focus-within|data-\[?focus-visible(?:=true)?\]?|data-\[?highlighted(?:=true)?\]?):/u;
const SELECTED_ITEM_VARIANT_RE = /(?:^|:)(?:data-\[?selected(?:=true)?\]?|aria-selected):/u;
const ANCESTOR_FOCUS_VARIANT_RE = /(?:^|:)focus-within:/u;

const VISIBLE_INDICATOR_RE =
  /^(?:ring(?:-|$)|outline(?:-|$)|border(?:-|$)|shadow(?:-|$)|bg-|underline$)/u;
const NON_VISIBLE_INDICATORS: ReadonlySet<string> = new Set([
  "outline-none",
  "outline-0",
  "outline-hidden",
  "outline-transparent",
  "ring-0",
  "ring-none",
  "ring-transparent",
  "ring-inset",
  "border-0",
  "border-none",
  "border-transparent",
  "shadow-none",
  "shadow-transparent",
  "bg-none",
  "bg-transparent",
]);
const NON_VISIBLE_PREFIX_RE =
  /^(?:outline-offset-|ring-offset-|border-(?:collapse|separate|spacing-))/u;
const ARBITRARY_NON_VISIBLE_RE =
  /^(?:(?:outline|ring|border)-\[(?:none|0(?:px|rem|em)?|transparent)\]|shadow-\[(?:none|transparent)\]|bg-\[(?:none|transparent)\])$/iu;

const ZERO_OPACITY_MODIFIER_RE = /\/(?:0|\[(?:0+(?:\.0+)?|\.0+)%?\])$/u;

const OVERLAY_CONTAINER_PRIMITIVES: ReadonlySet<string> = new Set([
  "Popup",
  "Content",
  "Positioner",
  "Panel",
  "List",
]);
const SELECTABLE_ITEM_PRIMITIVES: ReadonlySet<string> = new Set(["Item", "Option"]);
const SELECTABLE_ITEM_ROLES: ReadonlySet<string> = new Set([
  "option",
  "menuitem",
  "menuitemcheckbox",
  "menuitemradio",
  "treeitem",
]);

interface SplitToken {
  readonly variant: string;
  readonly base: string;
}

interface OutlineSuppression {
  readonly node: Node;
  readonly token: string;
}

const INLINE_OUTLINE_ZERO_RE = /^0+(?:\.0+)?(?:[a-z%]+)?$/iu;

function mayContainOutline(text: string): boolean {
  if (
    text.includes("outline-") ||
    text.includes("[outline") ||
    (text.includes("outline") && text.includes("style"))
  ) {
    return true;
  }
  return (
    (text.includes("\\u") || text.includes("\\x") || text.includes("&#")) &&
    CLASS_CONTEXT_RE.test(text)
  );
}

function collectInlineOutlineSuppressions(
  styleAttr: ESTree.JSXAttribute | null,
): readonly OutlineSuppression[] {
  if (styleAttr?.value?.type !== "JSXExpressionContainer") return [];
  const expr = unwrapExpression(styleAttr.value.expression);
  if (expr.type !== "ObjectExpression") return [];
  const suppressions: OutlineSuppression[] = [];
  for (const prop of expr.properties) {
    if (prop.type !== "Property") continue;
    const key = staticPropertyKey(prop.key, prop.computed);
    if (key === null) continue;
    visitInlineOutlineValues(prop.value, (raw) => {
      if (isInlineOutlineSuppressed(key, raw)) {
        suppressions.push({ node: prop, token: `${key}: ${raw}` });
      }
    });
  }
  return suppressions;
}

function visitInlineOutlineValues(node: Node, visit: (raw: string) => void): void {
  const value = unwrapExpression(node);
  if (value.type === "Literal") {
    if (value.value === 0) visit("0");
    else if (typeof value.value === "string") visit(value.value.trim());
    return;
  }
  if (value.type === "TemplateLiteral" && value.expressions.length === 0) {
    const cooked = value.quasis[0]?.value.cooked;
    if (typeof cooked === "string") visit(cooked.trim());
    return;
  }
  if (value.type === "ConditionalExpression") {
    visitInlineOutlineValues(value.consequent, visit);
    visitInlineOutlineValues(value.alternate, visit);
    return;
  }
  if (value.type === "LogicalExpression") {
    visitInlineOutlineValues(value.left, visit);
    visitInlineOutlineValues(value.right, visit);
  }
}

function isInlineOutlineSuppressed(key: string, raw: string): boolean {
  if (key === "outline") return isZeroOrNoneShorthand(raw);
  if (key === "outlineStyle") return raw.toLowerCase() === "none";
  return key === "outlineWidth" && INLINE_OUTLINE_ZERO_RE.test(raw);
}

function isZeroOrNoneShorthand(raw: string): boolean {
  const tokens = raw.toLowerCase().split(/\s+/u).filter(Boolean);
  return tokens.length > 0 && tokens.every((token) => token === "none" || INLINE_OUTLINE_ZERO_RE.test(token));
}

function collectFragmentOutlineSuppressions(
  fragments: readonly ClassFragment[],
  allowSelectedVariant: boolean,
): readonly OutlineSuppression[] | null {
  const suppressions: OutlineSuppression[] = [];
  for (const fragment of fragments) {
    let seen: Set<string> | undefined;
    for (const token of classTokens(fragment.value)) {
      if (isFocusIndicator(token, allowSelectedVariant)) return null;
      if (!isOutlineSuppression(token)) continue;
      if (seen === undefined) seen = new Set<string>();
      else if (seen.has(token)) continue;
      seen.add(token);
      suppressions.push({ node: fragment.node, token });
    }
  }
  return suppressions;
}

function splitToken(token: string): SplitToken {
  const variant = tailwindVariantPrefix(token);
  let start = variant.length;
  let end = token.length;
  if (start < end && token[start] === "!") start += 1;
  if (start < end && token[end - 1] === "!") end -= 1;
  return { variant, base: token.slice(start, end) };
}

function hasFocusInsideHasVariant(variant: string): boolean {
  return variant.includes("has-[") && variant.includes(":focus");
}

function isOutlineSuppression(token: string): boolean {
  if (!token.includes(OUTLINE_SUBSTRING)) return false;
  const { variant, base } = splitToken(token);
  if (EXEMPT_VARIANT_RE.test(variant) || DESCENDANT_VARIANT_RE.test(variant)) return false;
  return OUTLINE_SUPPRESSION_BASES.has(base) || ARBITRARY_OUTLINE_SUPPRESSION_RE.test(base);
}

function isVisibleIndicatorBase(base: string): boolean {
  return (
    VISIBLE_INDICATOR_RE.test(base) &&
    !NON_VISIBLE_INDICATORS.has(base) &&
    !NON_VISIBLE_PREFIX_RE.test(base) &&
    !ARBITRARY_NON_VISIBLE_RE.test(base) &&
    !ZERO_OPACITY_MODIFIER_RE.test(base)
  );
}

function isFocusIndicator(token: string, allowSelectedVariant: boolean): boolean {
  if (!token.includes(":")) return false;
  const { variant, base } = splitToken(token);
  if (
    !FOCUS_VARIANT_RE.test(variant) &&
    !hasFocusInsideHasVariant(variant) &&
    !(allowSelectedVariant && SELECTED_ITEM_VARIANT_RE.test(variant))
  ) {
    return false;
  }
  return isVisibleIndicatorBase(base);
}

function lastAttribute(node: ESTree.JSXOpeningElement, name: string): ESTree.JSXAttribute | null {
  for (let index = node.attributes.length - 1; index >= 0; index -= 1) {
    const attribute = node.attributes[index];
    if (
      attribute?.type === "JSXAttribute" &&
      attribute.name.type === "JSXIdentifier" &&
      attribute.name.name === name
    ) {
      return attribute;
    }
  }
  return null;
}

function jsxMemberPropertyName(node: ESTree.JSXOpeningElement): string | null {
  return node.name.type === "JSXMemberExpression" && node.name.property.type === "JSXIdentifier"
    ? node.name.property.name
    : null;
}

function hasNegativeTabIndex(node: ESTree.JSXOpeningElement): boolean {
  const attribute = lastAttribute(node, "tabIndex");
  if (attribute === null || attribute.value === null) return false;
  if (attribute.value.type === "Literal") {
    return (
      typeof attribute.value.value === "string" &&
      NEGATIVE_INT_RE.test(attribute.value.value.trim())
    );
  }
  if (
    attribute.value.type !== "JSXExpressionContainer" ||
    attribute.value.expression.type === "JSXEmptyExpression"
  ) {
    return false;
  }
  const expression = unwrapExpression(attribute.value.expression);
  if (expression.type === "Literal") {
    return (
      (typeof expression.value === "number" && expression.value < 0) ||
      (typeof expression.value === "string" && NEGATIVE_INT_RE.test(expression.value.trim()))
    );
  }
  return (
    expression.type === "UnaryExpression" &&
    expression.operator === "-" &&
    expression.argument.type === "Literal" &&
    typeof expression.argument.value === "number" &&
    expression.argument.value > 0
  );
}

function isOverlayContainerPrimitive(node: ESTree.JSXOpeningElement): boolean {
  const property = jsxMemberPropertyName(node);
  return property !== null && OVERLAY_CONTAINER_PRIMITIVES.has(property);
}

function isSelectableItemElement(node: ESTree.JSXOpeningElement): boolean {
  const property = jsxMemberPropertyName(node);
  if (property !== null && SELECTABLE_ITEM_PRIMITIVES.has(property)) return true;
  const role = staticAttributeString(node, "role");
  return role !== null && SELECTABLE_ITEM_ROLES.has(role);
}

function staticAttributeString(node: ESTree.JSXOpeningElement, name: string): string | null {
  const attribute = lastAttribute(node, name);
  if (attribute === null || attribute.value === null) return null;
  if (attribute.value.type === "Literal" && typeof attribute.value.value === "string") {
    return attribute.value.value;
  }
  if (
    attribute.value.type === "JSXExpressionContainer" &&
    attribute.value.expression.type !== "JSXEmptyExpression"
  ) {
    const expression = unwrapExpression(attribute.value.expression);
    if (expression.type === "Literal" && typeof expression.value === "string") {
      return expression.value;
    }
  }
  return null;
}

function hasAncestorFocusWithinIndicator(openingElement: ESTree.JSXOpeningElement): boolean {
  let current: Node | null | undefined = openingElement.parent?.parent;
  while (current !== null && current !== undefined) {
    if (
      current.type === "FunctionDeclaration" ||
      current.type === "FunctionExpression" ||
      current.type === "ArrowFunctionExpression" ||
      current.type === "Program"
    ) {
      return false;
    }
    if (current.type === "JSXElement" && hasFocusWithinIndicator(current.openingElement)) {
      return true;
    }
    current = current.parent;
  }
  return false;
}

function hasFocusWithinIndicator(openingElement: ESTree.JSXOpeningElement): boolean {
  const attribute = lastAttribute(openingElement, "className");
  if (attribute === null) return false;
  for (const fragment of collectClassFragments(attribute.value)) {
    if (!fragment.value.includes(FOCUS_SUBSTRING)) continue;
    for (const token of classTokens(fragment.value)) {
      if (!token.includes(":")) continue;
      const { variant, base } = splitToken(token);
      if (
        (ANCESTOR_FOCUS_VARIANT_RE.test(variant) || hasFocusInsideHasVariant(variant)) &&
        isVisibleIndicatorBase(base)
      ) {
        return true;
      }
    }
  }
  return false;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Pair outline-none or outline-0 with a visible focus-visible indicator.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noOutlineNoneWithoutFocusVisible:
        "'{{utility}}' removes the default focus outline without a visible focus indicator (for example, a focus-visible ring or a focus-within indicator on an enclosing element).",
    },
  },
  createOnce(context) {
    function inspectGroup(
      fragments: readonly ClassFragment[],
      openingElement: ESTree.JSXOpeningElement | null,
      inlineSuppressions: readonly OutlineSuppression[] = [],
    ): void {
      if (
        inlineSuppressions.length === 0 &&
        !fragments.some((fragment) => fragment.value.includes(OUTLINE_SUBSTRING))
      ) {
        return;
      }
      const allowSelectedVariant =
        openingElement !== null && isSelectableItemElement(openingElement);
      const fragmentSuppressions = collectFragmentOutlineSuppressions(
        fragments,
        allowSelectedVariant,
      );
      if (fragmentSuppressions === null) return;
      const suppressions = [...inlineSuppressions, ...fragmentSuppressions];
      if (
        suppressions.length === 0 ||
        (openingElement !== null && hasAncestorFocusWithinIndicator(openingElement))
      ) {
        return;
      }
      for (const suppression of suppressions) {
        context.report({
          node: suppression.node,
          messageId: "noOutlineNoneWithoutFocusVisible",
          data: { utility: suppression.token },
        });
      }
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file)) return false;
        const text = context.sourceCode.text;
        if (!mayContainOutline(text) || isGeneratedFile(file, text)) return false;
        return undefined;
      },
      JSXOpeningElement(node) {
        if (hasNegativeTabIndex(node) || isOverlayContainerPrimitive(node)) return;
        const classAttr = lastAttribute(node, "className");
        const styleAttr = lastAttribute(node, "style");
        const inlineSuppressions = collectInlineOutlineSuppressions(styleAttr);
        if (classAttr === null && inlineSuppressions.length === 0) return;
        const fragments = classAttr === null ? [] : collectClassFragments(classAttr.value);
        inspectGroup(fragments, node, inlineSuppressions);
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isClassFnCall(node) || isNestedInsideClassContext(node)) return;
        inspectGroup(collectClassFragments(node), null);
      },
    };
  },
});
