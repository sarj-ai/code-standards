/** @fileoverview prefer-shadcn-composites — use installed UI components for recognizable JSX patterns. */

import { resolve } from "node:path";

import { defineRule, type ESTree } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { jsxClassName, unconditionalClasses } from "../utils/jsx-class-names.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

import { componentModuleCandidates, findShadcnProject, isWithin, moduleExports, realpathOrOriginal } from "./_shadcn-project.js";

const NAME = "prefer-shadcn-composites";
const INLINE_PARENTS: ReadonlySet<string> = new Set(["a", "button", "Button", "label", "p", "span", "strong", "em", "small"]);

function hasComponent(uiRoot: string, moduleName: string, exportName: string): boolean {
  return componentModuleCandidates(uiRoot, moduleName).some((path) =>
    isWithin(uiRoot, realpathOrOriginal(path)) && moduleExports(path, exportName));
}

function isSkeleton(classes: ReadonlySet<string>): boolean {
  return classes.has("animate-pulse") && [...classes].some((token) =>
    token === "bg-muted" || token === "bg-accent" || /^bg-muted\/\d+$/u.test(token));
}

function requiresInlineContent(node: ESTree.JSXElement): boolean {
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    if (parent.type === "JSXElement") {
      const { name } = parent.openingElement;
      return name.type === "JSXIdentifier" && INLINE_PARENTS.has(name.name);
    }
    if (parent.type === "ArrowFunctionExpression" || parent.type === "FunctionExpression" || parent.type === "FunctionDeclaration") break;
  }
  return false;
}

function isSeparator(node: ESTree.JSXElement, tag: string, classes: ReadonlySet<string>): boolean {
  if (tag === "hr") return true;
  if ((tag !== "div" && tag !== "span") || classes.has("absolute") || classes.has("fixed") ||
    !classes.has("bg-border") || !(classes.has("h-px") || classes.has("w-px"))) return false;
  return node.children.every((child) =>
    child.type === "JSXText" ? child.value.trim() === "" :
      child.type === "JSXExpressionContainer" && child.expression.type === "JSXEmptyExpression"
  ) && !node.openingElement.attributes.some((attribute) => attribute.type === "JSXSpreadAttribute" ||
    attribute.name.type === "JSXIdentifier" && (attribute.name.name === "children" || attribute.name.name === "dangerouslySetInnerHTML"));
}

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
    },
  },
  createOnce(context) {
    let uiRoot: string | null = null;
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        const filename = resolve(context.cwd, context.filename);
        uiRoot = findShadcnProject(filename)?.uiRoot ?? null;
        if (uiRoot === null || isWithin(uiRoot, realpathOrOriginal(filename))) return false;
        return undefined;
      },
      JSXElement(node) {
        const opening = node.openingElement;
        const { name } = opening;
        if (uiRoot === null || name.type !== "JSXIdentifier" || !/^[a-z]/u.test(name.name)) return;
        const classes = new Set(unconditionalClasses(jsxClassName(opening)));
        if (isSkeleton(classes) && !requiresInlineContent(node) && hasComponent(uiRoot, "skeleton", "Skeleton")) {
          context.report({ node: opening, messageId: "skeleton" });
        } else if (isSeparator(node, name.name, classes) && hasComponent(uiRoot, "separator", "Separator")) {
          context.report({ node: opening, messageId: "separator" });
        }
      },
    };
  },
});
