/**
 * @fileoverview no-space-between-utilities — disallow legacy space-y and space-x margin child-combinator utilities in favor of flex or grid gap.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  classTokens,
  tailwindBase,
  tailwindVariantPrefix,
  visitClassCompositorArgs,
  visitClassExpression,
} from "../utils/tailwind.js";

const NAME = "no-space-between-utilities";
// `gap` takes no negative value, so `-space-*` overlap and the `reverse` modifier have no replacement.
const SPACE_UTILITY_RE = /^space-([xy])-(?!reverse$)(.+)$/u;
const OTHER_DISPLAY_RE = /^(?:(?:inline-)?block|inline|contents|flow-root|list-item|(?:inline-)?table(?:-.+)?)$/u;
const FLEX_OR_GRID_RE = /^(?:inline-)?(?:flex|grid)$/u;

function replacementForSpace(tokens: readonly string[], token: string): string | null {
  const variant = tailwindVariantPrefix(token);
  const base = tailwindBase(token);
  const match = SPACE_UTILITY_RE.exec(base);
  if (match === null) return null;
  const [, axis, scale] = match;
  if (axis === undefined || scale === undefined) return null;
  // A gap does nothing in another display.
  if (tokens.some((entry) => OTHER_DISPLAY_RE.test(tailwindBase(entry)))) return null;
  const hasLayout = tokens.some((entry) => FLEX_OR_GRID_RE.test(tailwindBase(entry)));
  if (hasLayout) return `${variant}gap-${axis}-${scale}`;
  return axis === "y"
    ? `${variant}flex ${variant}flex-col ${variant}gap-${scale}`
    : `${variant}flex ${variant}gap-${scale}`;
}

function plainStringNode(node: Node, value: string, sourceCode: SourceCode): Node | null {
  if (node.type !== "Literal") return null;
  const raw = sourceCode.getText(node);
  return (raw.startsWith('"') || raw.startsWith("'")) && raw.slice(1, -1) === value ? node : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    hasSuggestions: true,
    docs: {
      description:
        "Disallow legacy `space-y-*` and `space-x-*` margin child-combinator utilities in favor of flex or grid `gap-*`.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      spaceBetween:
        "Avoid legacy '{{utility}}'; use flex or grid `gap-*` instead so wrapped layouts, inline children, and hidden children stay predictable. A flex column stretches its children, so add `self-start` to buttons that should keep their width.",
      replaceWithGap: "Replace '{{utility}}' with '{{replacement}}' after verifying container layout.",
    },
  },
  createOnce(context) {
    const reported = new Set<string>();

    const checkFragment = (value: string, node: Node): void => {
      const tokens = classTokens(value);
      for (const token of tokens) {
        if (!SPACE_UTILITY_RE.test(tailwindBase(token))) continue;
        const key = `${node.range[0]}:${node.range[1]}:${token}`;
        if (reported.has(key)) continue;
        reported.add(key);

        const replacement = replacementForSpace(tokens, token);
        const literal = replacement === null ? null : plainStringNode(node, value, context.sourceCode);
        context.report({
          node,
          messageId: "spaceBetween",
          data: { utility: token },
          suggest:
            literal === null || replacement === null
              ? []
              : [
                  {
                    messageId: "replaceWithGap",
                    data: { utility: token, replacement },
                    fix(fixer) {
                      const raw = context.sourceCode.getText(literal);
                      const updated = value.replace(/\S+/gu, (entry) => (entry === token ? replacement : entry));
                      return fixer.replaceText(literal, `${raw.slice(0, 1)}${updated}${raw.slice(-1)}`);
                    },
                  },
                ],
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
      CallExpression(node: ESTree.CallExpression): void {
        visitClassCompositorArgs(node, checkFragment);
      },
    };
  },
});
