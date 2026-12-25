/** @fileoverview prefer-shadcn-surfaces — suggest installed surfaces for hand-styled bordered containers. */

import { defineRule, type ESTree, type Node } from "../types.js";
import { forEachAstChild, unwrapExpression, type VisitorKeys } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { jsxClassName, unconditionalClasses } from "../utils/jsx-class-names.js";
import { classTokens } from "../utils/tailwind.js";

import { hasShadcnComponent, matchShadcnComposite, shadcnConsumerUiRoot } from "./_shadcn-composite-matches.js";

const NAME = "prefer-shadcn-surfaces";
const SURFACE_TAGS: ReadonlySet<string> = new Set(["div", "section", "article", "li", "aside"]);

const TEXT_INPUT = /^(?:input|textarea|\w*(?:Input|Textarea))$/u;
const NON_TEXT_TYPES: ReadonlySet<string> = new Set(["checkbox", "file", "hidden", "radio"]);

function surfaceComponents(uiRoot: string, node: ESTree.JSXElement, classes: ReadonlySet<string>, visitorKeys: VisitorKeys): readonly string[] {
  if (!classes.has("border") ||
    ![...classes].some((token) => /^rounded(?:-|$)/u.test(token)) ||
    ![...classes].some((token) => /^p[xytrblse]?-/u.test(token))) return [];

  const candidates = surfaceCandidates(node, classes, visitorKeys);
  return candidates.filter((component) =>
    hasShadcnComponent(uiRoot, component === "InputGroup" ? "input-group" : component.toLowerCase(), component));
}

function surfaceCandidates(node: ESTree.JSXElement, classes: ReadonlySet<string>, visitorKeys: VisitorKeys): readonly string[] {
  const tokens = [...classes];
  if (classes.has("border-dashed")) return classes.has("rounded-full") ? ["Badge"] : ["Empty"];
  if (tokens.some((token) => /^focus-within:(?:border|ring)(?:-|$)/u.test(token)) && containsTextInput(node, visitorKeys)) return ["InputGroup"];
  if (classes.has("rounded-full")) return ["Badge"];
  if (classes.has("text-center")) return ["Empty"];
  if (tokens.some((token) => /^border-(?:destructive|warning)\//u.test(token))) return ["Alert"];
  if (classes.has("inline-flex") || classes.has("inline-block")) return [];
  return ["Card", "Item"];
}

function containsTextInput(node: Node, visitorKeys: VisitorKeys): boolean {
  if (node.type === "JSXOpeningElement" && node.name.type === "JSXIdentifier" && TEXT_INPUT.test(node.name.name)) {
    return !node.attributes.some((attribute) => attribute.type === "JSXAttribute" && attribute.name.name === "type" &&
      attribute.value?.type === "Literal" && NON_TEXT_TYPES.has(String(attribute.value.value)));
  }
  return forEachAstChild(node, visitorKeys, (child) => containsTextInput(child, visitorKeys));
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
        const className = jsxClassName(opening);
        const classes = new Set(surfaceClasses(className));
        const candidates = surfaceComponents(uiRoot, node, classes, context.sourceCode.visitorKeys);
        if (candidates.length === 0) return;
        const composite = matchShadcnComposite(uiRoot, node, name.name, classes, context.sourceCode.ast);
        // prefer-shadcn-composites does not read templates, so an exact copy in one is still reported here.
        if (composite !== null && (composite.messageId !== "baseClassCopy" || unconditionalClasses(className).length > 0)) return;
        context.report({ node: opening, messageId: "surface", data: { candidates: candidates.join(" or ") } });
      },
    };
  },
});
