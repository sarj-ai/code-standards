/**
 * @fileoverview no-tailwind-important — disallow Tailwind important modifiers that override design-system primitives.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import {
  classTokens,
  hasTailwindImportant,
  visitClassCompositorArgs,
  visitClassExpression,
} from "../utils/tailwind.js";

const NAME = "no-tailwind-important";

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
        if (!hasTailwindImportant(token)) continue;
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
