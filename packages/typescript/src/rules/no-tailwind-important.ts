/**
 * @fileoverview no-tailwind-important — disallow Tailwind important modifiers that override design-system primitives.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  classTokens,
  hasTailwindImportant,
  staticPropertyKey,
  tailwindVariantPrefix,
  visitClassCompositorArgs,
  visitClassExpression,
} from "../utils/tailwind.js";

const NAME = "no-tailwind-important";
const ARBITRARY_PROP_IMPORTANT_RE = /^\[[a-z][a-z0-9-]*:[^'"\]]*!important\]$/iu;
const INLINE_IMPORTANT_RE = /!\s*important\b/iu;

function hasImportantToken(token: string): boolean {
  if (hasTailwindImportant(token)) return true;
  const utility = token.slice(tailwindVariantPrefix(token).length);
  return ARBITRARY_PROP_IMPORTANT_RE.test(utility);
}

function visitStaticStyleStrings(node: Node, visit: (raw: string) => void): void {
  const value = unwrapExpression(node);
  if (value.type === "Literal" && typeof value.value === "string") {
    visit(value.value);
    return;
  }
  if (value.type === "TemplateLiteral" && value.expressions.length === 0) {
    const cooked = value.quasis[0]?.value.cooked;
    if (typeof cooked === "string") visit(cooked);
    return;
  }
  if (value.type === "ConditionalExpression") {
    visitStaticStyleStrings(value.consequent, visit);
    visitStaticStyleStrings(value.alternate, visit);
    return;
  }
  if (value.type === "LogicalExpression") {
    visitStaticStyleStrings(value.left, visit);
    visitStaticStyleStrings(value.right, visit);
  }
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Disallow Tailwind important modifiers (`!utility` and `utility!`) that override design-system primitives.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      importantModifier:
        "Avoid Tailwind important override '{{utility}}'; add a typed variant or prop on the underlying component instead.",
    },
  },
  createOnce(context) {
    const reported = new Set<string>();

    const checkFragment = (value: string, node: Node): void => {
      for (const token of classTokens(value)) {
        if (!hasImportantToken(token)) continue;
        const key = `${node.range[0]}:${node.range[1]}:${token}`;
        if (reported.has(key)) continue;
        reported.add(key);
        context.report({
          node,
          messageId: "importantModifier",
          data: { utility: token },
        });
      }
    };

    const checkInlineStyle = (node: ESTree.JSXAttribute): void => {
      if (node.value?.type !== "JSXExpressionContainer") return;
      const expr = unwrapExpression(node.value.expression);
      if (expr.type !== "ObjectExpression") return;
      for (const prop of expr.properties) {
        if (prop.type !== "Property") continue;
        const propName = staticPropertyKey(prop.key, prop.computed);
        if (propName === null || propName.startsWith("--")) continue;
        visitStaticStyleStrings(prop.value, (raw) => {
          if (!INLINE_IMPORTANT_RE.test(raw)) return;
          context.report({
            node: prop,
            messageId: "importantModifier",
            data: { utility: `${propName}: ${raw.trim()}` },
          });
        });
      }
    };

    return {
      before() {
        reported.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) {
          return false;
        }
        return undefined;
      },
      "JSXAttribute[name.name='className']"(node: ESTree.JSXAttribute): void {
        visitClassExpression(node.value, checkFragment);
      },
      "JSXAttribute[name.name='style']"(node: ESTree.JSXAttribute): void {
        checkInlineStyle(node);
      },
      CallExpression(node: ESTree.CallExpression): void {
        visitClassCompositorArgs(node, checkFragment);
      },
    };
  },
});
