/**
 * @fileoverview no-bloated-classname — disallow overly complex inline className strings outside design-system primitives and variant definitions.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { classTokens, isClassCompositorCall, isDesignSystemFile, isVariantBuilderCall } from "../utils/tailwind.js";

const NAME = "no-bloated-classname";
const DEFAULT_MAX_CLASSES = 14;
const DEFAULT_MAX_LENGTH = 180;

interface Options {
  readonly maxClasses?: number;
  readonly maxLength?: number;
}

function staticFragmentText(node: Node): string | null {
  if (node.type === "Literal" && typeof node.value === "string") {
    return normalizedStaticText(node.value);
  }
  if (node.type === "TemplateLiteral") {
    return normalizedStaticText(node.quasis.map((quasi) => quasi.value.cooked ?? "").join(" "));
  }
  return null;
}

function normalizedStaticText(value: string): string {
  return value.trim().replace(/\s+/gu, " ");
}

function extractCheckedNodes(node: ESTree.JSXAttribute): readonly Node[] {
  const value = node.value;
  if (value === null) return [];
  if (value.type === "Literal") return [value];
  if (value.type !== "JSXExpressionContainer" || value.expression.type === "JSXEmptyExpression") {
    return [];
  }
  const nodes: Node[] = [];
  collectCheckedNodes(value.expression, nodes, false);
  return nodes;
}

function collectCheckedNodes(expression: Node, target: Node[], inCompositor: boolean): void {
  switch (expression.type) {
    case "Literal":
      if (typeof expression.value === "string") target.push(expression);
      break;
    case "TemplateLiteral":
      target.push(expression);
      collectTemplateBranchNodes(expression, target);
      break;
    case "ConditionalExpression":
      collectCheckedNodes(expression.consequent, target, inCompositor);
      collectCheckedNodes(expression.alternate, target, inCompositor);
      break;
    case "LogicalExpression":
      if (expression.operator !== "&&") collectCheckedNodes(expression.left, target, inCompositor);
      collectCheckedNodes(expression.right, target, inCompositor);
      break;
    case "ArrayExpression":
      if (inCompositor) collectArrayNodes(expression, target);
      break;
    case "ObjectExpression":
      if (inCompositor) collectObjectKeyNodes(expression, target);
      break;
    case "CallExpression":
      if (isClassCompositorCall(expression) && !isVariantBuilderCall(expression)) {
        collectCompositorArgs(expression, target);
      }
      break;
    case "TSAsExpression":
    case "TSSatisfiesExpression":
    case "TSNonNullExpression":
    case "ChainExpression":
      collectCheckedNodes(expression.expression, target, inCompositor);
      break;
    default:
      break;
  }
}

function collectTemplateBranchNodes(node: ESTree.TemplateLiteral, target: Node[]): void {
  for (const nested of node.expressions) {
    if (nested.type === "ConditionalExpression" || nested.type === "LogicalExpression") {
      collectCheckedNodes(nested, target, false);
    }
  }
}

function collectCompositorArgs(node: ESTree.CallExpression, target: Node[]): void {
  for (const arg of node.arguments) {
    if (arg.type !== "SpreadElement") {
      collectCheckedNodes(arg, target, true);
    }
  }
}

function collectArrayNodes(node: ESTree.ArrayExpression, target: Node[]): void {
  for (const element of node.elements) {
    if (element !== null && element.type !== "SpreadElement") {
      collectCheckedNodes(element, target, true);
    }
  }
}

function collectObjectKeyNodes(node: ESTree.ObjectExpression, target: Node[]): void {
  for (const property of node.properties) {
    if (
      property.type !== "Property" ||
      property.computed ||
      property.key.type !== "Literal" ||
      (property.value.type === "Literal" &&
        !("regex" in property.value) &&
        isFalsyLiteralValue(property.value.value))
    ) {
      continue;
    }
    if (typeof property.key.value === "string") {
      target.push(property.key);
    }
  }
}

function isFalsyLiteralValue(
  value: string | number | bigint | boolean | RegExp | null | undefined,
): boolean {
  return (
    value === false ||
    value === null ||
    value === undefined ||
    value === "" ||
    value === 0 ||
    value === 0n
  );
}

export default defineRule({
  meta: {
    defaultOptions: [{ maxClasses: DEFAULT_MAX_CLASSES, maxLength: DEFAULT_MAX_LENGTH }],
    type: "suggestion",
    docs: {
      description:
        "Disallow overly complex inline className strings outside design-system primitives and variant definitions.",
      url: docsUrl(NAME),
    },
    schema: [
      {
        type: "object",
        additionalProperties: false,
        properties: {
          maxClasses: {
            description: "Maximum number of utility tokens permitted in a single inline JSX className string.",
            type: "integer",
            minimum: 1,
          },
          maxLength: {
            description: "Maximum normalized character length permitted in a single inline JSX className string.",
            type: "integer",
            minimum: 1,
          },
        },
      },
    ],
    messages: {
      bloatedClassName:
        "Inline `className` has {{classCount}} classes ({{length}} chars), exceeding the {{maxClasses}}-class / {{maxLength}}-char limit; extract a semantic `cva` variant or reusable component.",
    },
  },
  createOnce(context) {
    let maxClasses = DEFAULT_MAX_CLASSES;
    let maxLength = DEFAULT_MAX_LENGTH;

    return {
      before() {
        const options = context.options[0] as Options | undefined;
        maxClasses = options?.maxClasses ?? DEFAULT_MAX_CLASSES;
        maxLength = options?.maxLength ?? DEFAULT_MAX_LENGTH;
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          isDesignSystemFile(context.filename) ||
          isTestFile(file) ||
          isStoryFile(file) ||
          isGeneratedFile(file, context.sourceCode.text)
        ) {
          return false;
        }
        return undefined;
      },
      "JSXAttribute[name.name='className']"(node: ESTree.JSXAttribute): void {
        for (const candidate of extractCheckedNodes(node)) {
          const text = staticFragmentText(candidate);
          if (text === null || text === "") continue;
          const classCount = classTokens(text).length;
          if (classCount > maxClasses || text.length > maxLength) {
            context.report({
              node: candidate,
              messageId: "bloatedClassName",
              data: {
                classCount: String(classCount),
                length: String(text.length),
                maxClasses: String(maxClasses),
                maxLength: String(maxLength),
              },
            });
          }
        }
      },
    };
  },
});
