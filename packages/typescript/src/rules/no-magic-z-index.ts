/**
 * @fileoverview no-magic-z-index — disallow arbitrary z-index utilities and high numeric inline zIndex values outside overlay primitives.
 */

import { defineRule, type ESTree, type Node, type ObjectPropertyNode, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { localValue } from "../utils/stable-value-binding.js";
import {
  classTokens,
  CSS_CUSTOM_PROP_RE,
  isDesignSystemFile,
  staticPropertyKey,
  tailwindBase,
  visitClassCompositorArgs,
  visitClassExpression,
} from "../utils/tailwind.js";

const NAME = "no-magic-z-index";
const DEFAULT_MAX_Z_INDEX = 50;
const ARBITRARY_Z_INDEX_RE = /^-?z-\[([^\]]+)\]$/u;
const ARBITRARY_Z_PROP_RE = /^\[z-index:([^\]]+)\]$/iu;
const NUMERIC_Z_INDEX_RE = /^(?:z-|-?z-\[|\[z-index:)(-?\d+)\]?$/iu;

interface Options {
  readonly maxZIndex?: number;
}

function collectInlineZIndices(node: Node, out: { readonly node: Node; readonly value: number }[]): void {
  if (node.type === "ConditionalExpression") {
    collectInlineZIndices(node.consequent, out);
    collectInlineZIndices(node.alternate, out);
    return;
  }
  if (node.type === "LogicalExpression") {
    collectInlineZIndices(node.right, out);
    return;
  }
  if (
    node.type === "TSAsExpression" ||
    node.type === "TSSatisfiesExpression" ||
    node.type === "TSNonNullExpression"
  ) {
    collectInlineZIndices(node.expression, out);
    return;
  }
  const numeric = parseNumericZIndex(node);
  if (numeric !== null) out.push({ node, value: numeric });
}

function parseNumericZIndex(node: Node): number | null {
  if (node.type === "Literal") {
    if (typeof node.value === "number" && Number.isFinite(node.value)) return node.value;
    if (typeof node.value === "string" && /^-?\d+$/u.test(node.value.trim())) {
      return Number.parseInt(node.value.trim(), 10);
    }
  }
  if (node.type === "TemplateLiteral" && node.expressions.length === 0) {
    const raw = node.quasis[0]?.value.cooked?.trim() ?? "";
    if (/^-?\d+$/u.test(raw)) {
      return Number.parseInt(raw, 10);
    }
  }
  if (
    node.type === "UnaryExpression" &&
    node.operator === "+" &&
    node.argument.type === "Literal" &&
    typeof node.argument.value === "number"
  ) {
    return node.argument.value;
  }
  return null;
}

export default defineRule({
  meta: {
    defaultOptions: [{ maxZIndex: DEFAULT_MAX_Z_INDEX }],
    type: "suggestion",
    docs: {
      description:
        "Disallow arbitrary z-index utilities and high numeric inline zIndex values outside overlay primitives.",
      url: docsUrl(NAME),
    },
    schema: [
      {
        type: "object",
        additionalProperties: false,
        properties: {
          maxZIndex: {
            description: "Highest inline numeric `zIndex` permitted outside design-system primitives.",
            type: "integer",
            minimum: 0,
          },
        },
      },
    ],
    messages: {
      arbitraryZIndex:
        "Avoid arbitrary z-index utility '{{utility}}'; use the standard Tailwind z-index scale or an overlay primitive.",
      highInlineZIndex:
        "Avoid magic inline `zIndex: {{value}}` (above {{maxZIndex}}); layer overlays through design-system overlay primitives or CSS tokens.",
    },
  },
  createOnce(context) {
    const reported = new Set<string>();
    let maxZIndex = DEFAULT_MAX_Z_INDEX;

    const checkFragment = (value: string, node: Node): void => {
      for (const token of classTokens(value)) {
        const base = tailwindBase(token);
        const numeric = NUMERIC_Z_INDEX_RE.exec(base)?.[1];
        const arbitrary = (ARBITRARY_Z_INDEX_RE.exec(base) ?? ARBITRARY_Z_PROP_RE.exec(base))?.[1];
        if (numeric === undefined ? arbitrary === undefined || CSS_CUSTOM_PROP_RE.test(arbitrary) : Number.parseInt(numeric, 10) <= maxZIndex) continue;
        const key = `z:${node.range[0]}:${node.range[1]}:${token}`;
        if (reported.has(key)) continue;
        reported.add(key);
        context.report({
          node,
          messageId: "arbitraryZIndex",
          data: { utility: token },
        });
      }
    };

    return {
      before() {
        reported.clear();
        const options = context.options[0] as Options | undefined;
        maxZIndex = options?.maxZIndex ?? DEFAULT_MAX_Z_INDEX;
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
        const seen = new Set<Node>();
        visitClassExpression(node.value, checkFragment, false, (id) => resolveLocalClassConst(id, context.sourceCode, seen));
      },
      CallExpression(node: ESTree.CallExpression): void {
        const seen = new Set<Node>();
        visitClassCompositorArgs(node, checkFragment, (id) => resolveLocalClassConst(id, context.sourceCode, seen));
      },
      "JSXAttribute[name.name='style'] ObjectExpression > Property"(node: ObjectPropertyNode): void {
        if (staticPropertyKey(node.key, node.computed) !== "zIndex") return;
        const values: { readonly node: Node; readonly value: number }[] = [];
        collectInlineZIndices(node.value, values);
        for (const entry of values) {
          if (entry.value > maxZIndex) {
            context.report({
              node: values.length === 1 ? node : entry.node,
              messageId: "highInlineZIndex",
              data: { value: String(entry.value), maxZIndex: String(maxZIndex) },
            });
          }
        }
      },
    };
  },
});

// Follow stable local bindings passed to className or class compositors without cycling.
function resolveLocalClassConst(
  identifier: ESTree.IdentifierReference,
  sourceCode: Readonly<SourceCode>,
  seen: Set<Node>,
): Node | null {
  const value = localValue(sourceCode, identifier);
  if (value === null || seen.has(value)) return null;
  seen.add(value);
  return value;
}
