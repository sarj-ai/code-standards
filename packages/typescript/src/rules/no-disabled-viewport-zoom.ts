/**
 * @fileoverview no-disabled-viewport-zoom — Do not disable viewport zoom via userScalable: false, maximumScale below 2, or viewport meta directives.
 */

import { defineRule, type ESTree, type Node, type ObjectPropertyNode } from "../types.js";
import { isErasedExpression, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { attributeText } from "../utils/jsx-accessibility.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "no-disabled-viewport-zoom";
const PREFILTER_RE = /(?:userScalable|maximumScale|user-scalable|maximum-scale)/iu;
const MINIMUM_ALLOWED_MAXIMUM_SCALE = 2;
const VIEWPORT_NAME_RE = /viewport$/iu;
const VIEWPORT_TYPE_RE = /Viewport$/u;
const VIEWPORT_SIBLING_KEYS: ReadonlySet<string> = new Set([
  "width",
  "height",
  "initialScale",
  "minimumScale",
  "maximumScale",
  "userScalable",
  "viewportFit",
  "themeColor",
  "colorScheme",
  "interactiveWidget",
]);
const DISABLING_USER_SCALABLE_VALUES: ReadonlySet<string> = new Set(["no", "0", "false"]);

type ViewportMessageId =
  | "userScalableDisabled"
  | "maximumScaleTooLow"
  | "metaUserScalableDisabled"
  | "metaMaximumScaleTooLow";

interface ViewportReporter {
  report: (descriptor: {
    node: Node;
    messageId: ViewportMessageId;
    data?: Record<string, string>;
  }) => void;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Do not disable viewport zoom via userScalable: false, maximumScale below 2, or viewport meta directives.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      userScalableDisabled:
        "Do not set `userScalable: false` on a viewport configuration; blocking pinch-to-zoom fails WCAG 1.4.4 (Resize Text) for low-vision users.",
      maximumScaleTooLow:
        "Do not cap viewport zoom with `maximumScale: {{value}}` (below 2); allow at least 200% zoom or omit `maximumScale` to meet WCAG 1.4.4.",
      metaUserScalableDisabled:
        "Do not disable pinch-to-zoom with `user-scalable={{value}}` in viewport metadata; remove it so users can zoom freely (WCAG 1.4.4).",
      metaMaximumScaleTooLow:
        "Do not cap viewport zoom with `maximum-scale={{value}}` (below 2) in viewport metadata; allow at least 200% zoom or omit `maximum-scale` (WCAG 1.4.4).",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        if (
          isTestFile(file) ||
          isStoryFile(file) ||
          isGeneratedFile(file, text) ||
          !PREFILTER_RE.test(text)
        ) {
          return false;
        }
        return undefined;
      },
      ObjectExpression(node: ESTree.ObjectExpression): void {
        inspectViewportObject(node, context);
      },
      Property(node: ObjectPropertyNode): void {
        if (getPropertyName(node) !== "viewport") return;
        const text = staticString(node.value);
        if (text !== null) {
          reportViewportDirectiveIssues(text, node, context);
        }
      },
      JSXOpeningElement(node: ESTree.JSXOpeningElement): void {
        if (node.name.type !== "JSXIdentifier" || node.name.name !== "meta") return;
        const metaName = attributeText(node, "name");
        if (metaName === null || metaName.trim().toLowerCase() !== "viewport") return;
        const contentAttr = findJsxAttribute(node, "content");
        const content = contentAttr === null ? null : attributeText(node, "content");
        if (contentAttr === null || content === null || content.trim() === "") return;
        reportViewportDirectiveIssues(content, contentAttr, context);
      },
    };
  },
});

function inspectViewportObject(node: ESTree.ObjectExpression, context: ViewportReporter): void {
  const properties = node.properties.filter((entry) => entry.type === "Property");
  let hasTargetKey = false;
  let viewportKeyCount = 0;

  for (const prop of properties) {
    const key = getPropertyName(prop);
    if (key === null) continue;
    if (VIEWPORT_SIBLING_KEYS.has(key)) viewportKeyCount++;
    if (key === "userScalable" || key === "maximumScale") hasTargetKey = true;
  }

  if (!hasTargetKey || (viewportKeyCount < 2 && !isViewportObjectContext(node))) return;

  for (const prop of properties) {
    reportViewportProperty(prop, context);
  }
}

function reportViewportProperty(prop: ObjectPropertyNode, context: ViewportReporter): void {
  const key = getPropertyName(prop);
  if (key === "userScalable") {
    const value = unwrapExpression(prop.value);
    if (value.type === "Literal" && value.value === false) {
      context.report({ node: prop, messageId: "userScalableDisabled" });
    }
    return;
  }
  if (key === "maximumScale") {
    const scale = staticNumericValue(prop.value);
    if (scale !== null && scale < MINIMUM_ALLOWED_MAXIMUM_SCALE) {
      context.report({
        node: prop,
        messageId: "maximumScaleTooLow",
        data: { value: String(scale) },
      });
    }
  }
}

function isViewportObjectContext(node: ESTree.ObjectExpression): boolean {
  let current: Node = node;
  for (let parent = current.parent ?? null; parent !== null; parent = current.parent ?? null) {
    if (!isErasedExpression(parent)) {
      return matchesViewportBinding(parent, current);
    }
    if (parent.type !== "TSNonNullExpression" && typeAnnotationMatchesViewport(parent.typeAnnotation)) {
      return true;
    }
    current = parent;
  }
  return false;
}

function matchesViewportBinding(parent: Node, child: Node): boolean {
  if (parent.type === "VariableDeclarator" && parent.init === child) {
    return isViewportIdentifier(parent.id);
  }
  if (parent.type === "Property" && parent.value === child) {
    const key = getPropertyName(parent);
    return key !== null && VIEWPORT_NAME_RE.test(key);
  }
  if (parent.type === "ReturnStatement" || parent.type === "ArrowFunctionExpression") {
    return isInsideGenerateViewport(parent);
  }
  return false;
}

function isViewportIdentifier(id: Node): boolean {
  if (id.type !== "Identifier") return false;
  if (VIEWPORT_NAME_RE.test(id.name)) return true;
  const annotation = (id as { typeAnnotation?: { typeAnnotation?: Node } }).typeAnnotation
    ?.typeAnnotation;
  return annotation !== undefined && typeAnnotationMatchesViewport(annotation);
}

function typeAnnotationMatchesViewport(typeNode: Node): boolean {
  if (typeNode.type !== "TSTypeReference") return false;
  const name = typeNode.typeName;
  switch (name.type) {
    case "Identifier":
      return VIEWPORT_TYPE_RE.test(name.name);
    case "TSQualifiedName":
      return VIEWPORT_TYPE_RE.test(name.right.name);
    case "ThisExpression":
      return false;
  }
}

function isInsideGenerateViewport(start: Node): boolean {
  for (let current: Node | null = start; current !== null; current = current.parent ?? null) {
    if (current.type === "FunctionDeclaration") {
      return current.id !== null && VIEWPORT_NAME_RE.test(current.id.name);
    }
    if (current.type === "FunctionExpression" || current.type === "ArrowFunctionExpression") {
      if (current.type === "FunctionExpression" && current.id !== null) {
        return VIEWPORT_NAME_RE.test(current.id.name);
      }
      const parent: Node | null = current.parent ?? null;
      return (
        parent?.type === "VariableDeclarator" &&
        parent.init === current &&
        isViewportIdentifier(parent.id)
      );
    }
  }
  return false;
}

function staticNumericValue(node: Node): number | null {
  const value = unwrapExpression(node);
  if (value.type === "Literal" && typeof value.value === "number" && Number.isFinite(value.value)) {
    return value.value;
  }
  if (value.type === "UnaryExpression" && (value.operator === "-" || value.operator === "+")) {
    const inner = unwrapExpression(value.argument);
    if (inner.type === "Literal" && typeof inner.value === "number" && Number.isFinite(inner.value)) {
      return value.operator === "-" ? -inner.value : inner.value;
    }
  }
  return null;
}

function findJsxAttribute(
  opening: ESTree.JSXOpeningElement,
  name: string,
): ESTree.JSXAttribute | null {
  const match = opening.attributes.find(
    (attr) =>
      attr.type === "JSXAttribute" && attr.name.type === "JSXIdentifier" && attr.name.name === name,
  );
  return match?.type === "JSXAttribute" ? match : null;
}

function reportViewportDirectiveIssues(
  content: string,
  reportNode: Node,
  context: ViewportReporter,
): void {
  for (const rawPart of content.split(/[,;]/u)) {
    const eqIndex = rawPart.indexOf("=");
    if (eqIndex < 0) continue;
    const key = rawPart.slice(0, eqIndex).trim().toLowerCase();
    const rawValue = rawPart.slice(eqIndex + 1).trim();
    const value = rawValue.toLowerCase();
    if (key === "user-scalable" && DISABLING_USER_SCALABLE_VALUES.has(value)) {
      context.report({
        node: reportNode,
        messageId: "metaUserScalableDisabled",
        data: { value: rawValue },
      });
    } else if (key === "maximum-scale" && value !== "") {
      const parsed = Number(value);
      if (Number.isFinite(parsed) && parsed < MINIMUM_ALLOWED_MAXIMUM_SCALE) {
        context.report({
          node: reportNode,
          messageId: "metaMaximumScaleTooLow",
          data: { value: rawValue },
        });
      }
    }
  }
}
