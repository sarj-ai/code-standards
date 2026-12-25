/** @fileoverview prefer-shadcn-surfaces — suggest installed surfaces for hand-styled bordered containers. */

import { defineRule, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { jsxClassName, unconditionalClasses } from "../utils/jsx-class-names.js";
import { classTokens } from "../utils/tailwind.js";

import { hasShadcnComponent, matchShadcnComposite, shadcnConsumerUiRoot } from "./_shadcn-composite-matches.js";

const NAME = "prefer-shadcn-surfaces";
const SURFACE_TAGS: ReadonlySet<string> = new Set(["div", "section", "article", "li", "aside"]);

function surfaceComponents(uiRoot: string, classes: ReadonlySet<string>): readonly string[] {
  if (!classes.has("border") ||
    ![...classes].some((token) => /^rounded(?:-|$)/u.test(token)) ||
    ![...classes].some((token) => /^p[xytrblse]?-/u.test(token))) return [];

  const candidates = surfaceCandidates(classes);
  return candidates.filter((component) => hasShadcnComponent(uiRoot, component === "InputGroup" ? "input-group" : component.toLowerCase(), component));
}

function surfaceCandidates(classes: ReadonlySet<string>): readonly string[] {
  if ([...classes].some((token) => /^focus-within:(?:border|ring)(?:-|$)/u.test(token))) return ["InputGroup"];
  if (classes.has("rounded-full")) return ["Badge"];
  if (classes.has("inline-flex") || classes.has("inline-block")) return [];
  if (classes.has("border-dashed") || classes.has("text-center")) return ["Empty"];
  if ([...classes].some((token) => /^border-(?:destructive|warning)\//u.test(token))) return ["Alert"];
  return ["Card", "Item"];
}

function surfaceClasses(className: Node | null): readonly string[] {
  const value = className === null ? null : unwrapExpression(className);
  if (value?.type !== "TemplateLiteral" || value.expressions.length === 0) return unconditionalClasses(className);
  // A placeholder stands in for each expression, so a class that touches one is never read as complete.
  return classTokens(value.quasis.map((quasi) => quasi.value.cooked ?? "").join("\0")).filter((token) => !token.includes("\0"));
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Prefer installed shadcn surfaces for hand-styled bordered containers.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      surface: "This bordered container rebuilds a design-system surface. Use {{candidates}} instead.",
    },
  },
  createOnce(context) {
    let uiRoot: string | null = null;
    return {
      before() {
        uiRoot = null;
        const text = context.sourceCode.text;
        if (!text.includes("border") || !/<[a-z]/u.test(text)) return false;
        uiRoot = shadcnConsumerUiRoot(context);
        if (uiRoot === null) return false;
        return undefined;
      },
      JSXElement(node) {
        const opening = node.openingElement;
        const { name } = opening;
        if (uiRoot === null || name.type !== "JSXIdentifier" || !SURFACE_TAGS.has(name.name)) return;
        const classes = new Set(surfaceClasses(jsxClassName(opening)));
        const candidates = surfaceComponents(uiRoot, classes);
        if (candidates.length === 0 || matchShadcnComposite(uiRoot, node, name.name, classes, context.sourceCode.ast) !== null) return;
        context.report({ node: opening, messageId: "surface", data: { candidates: candidates.join(" or ") } });
      },
    };
  },
});
