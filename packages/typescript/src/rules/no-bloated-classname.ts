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
  const expression = value.expression;
  if (expression.type === "Literal" || expression.type === "TemplateLiteral") {
    return [expression];
  }
  if (
    expression.type === "CallExpression" &&
    isClassCompositorCall(expression) &&
    !isVariantBuilderCall(expression)
  ) {
    return expression.arguments.filter(
      (arg) => arg.type === "Literal" || arg.type === "TemplateLiteral",
    );
  }
  return [];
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
