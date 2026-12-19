/** @fileoverview prefer-shadcn-composites — use installed UI components for exact JSX matches. */

import { defineRule } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { jsxClassName, unconditionalClasses } from "../utils/jsx-class-names.js";

import { matchShadcnComposite, shadcnConsumerUiRoot } from "./_shadcn-composite-matches.js";

const NAME = "prefer-shadcn-composites";

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Use installed shadcn components for recognizable hand-built UI.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      skeleton: "Use the shared Skeleton component instead of an element styled with `animate-pulse` and a muted background.",
      separator: "Use the shared Separator component instead of a raw or one-pixel line element.",
      baseClassCopy: "This element repeats the {{component}} component classes ({{classes}}). Render {{component}} instead.",
    },
  },
  createOnce(context) {
    let uiRoot: string | null = null;
    return {
      before() {
        uiRoot = null;
        if (!/<[a-z]/u.test(context.sourceCode.text)) return false;
        uiRoot = shadcnConsumerUiRoot(context);
        if (uiRoot === null) return false;
        return undefined;
      },
      JSXElement(node) {
        const opening = node.openingElement;
        const { name } = opening;
        if (uiRoot === null || name.type !== "JSXIdentifier" || !/^[a-z]/u.test(name.name)) return;
        const classes = new Set(unconditionalClasses(jsxClassName(opening)));
        const match = matchShadcnComposite(uiRoot, node, name.name, classes, context.sourceCode.ast);
        if (match !== null) context.report({ node: opening, ...match });
      },
    };
  },
});
