/**
 * @fileoverview no-placeholder-analytics-id — an analytics id property must not carry a placeholder string.
 *
 * `"new"`, `"none"`, `"unknown"` and `""` in an `*_id` property look like real entity ids in
 * reporting, so joins and per-entity counts silently include a fake entity. Omit the property
 * or send null when no entity exists.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { staticString } from "../utils/static-string.js";
import { analyticsProps, compileAnalyticsCallees, DEFAULT_ANALYTICS_CALLEES, namedProps } from "./_analytics-props.js";

const NAME = "no-placeholder-analytics-id";
const DEFAULT_PLACEHOLDERS = ["new", "none", "unknown", ""] as const;
const ID_KEY = /(?:^|_)id$|[a-z](?:Id|ID)$|^ID$/u;

type Options = readonly [{ callees?: string; placeholders?: readonly string[] }];

/** The placeholder a value can evaluate to: the literal itself, or a fallback or branch of it. */
function placeholderIn(input: Node, placeholders: ReadonlySet<string>, depth = 0): Node | null {
  if (depth > 8) return null;
  const node = unwrapExpression(input);
  const text = staticString(node);
  if (text !== null) return placeholders.has(text.trim().toLowerCase()) ? node : null;
  if (node.type === "LogicalExpression") {
    return placeholderIn(node.right, placeholders, depth + 1) ?? (node.operator === "??" ? null : placeholderIn(node.left, placeholders, depth + 1));
  }
  if (node.type === "ConditionalExpression") {
    return placeholderIn(node.consequent, placeholders, depth + 1) ?? placeholderIn(node.alternate, placeholders, depth + 1);
  }
  return null;
}

export default defineRule({
  meta: {
    defaultOptions: [{ callees: DEFAULT_ANALYTICS_CALLEES, placeholders: [...DEFAULT_PLACEHOLDERS] }],
    type: "problem",
    docs: { description: "Do not send a placeholder string as an analytics entity id.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        callees: {
          description: "Regular expression matched against the callee name of an analytics call (a function name, or the property of a member call).",
          type: "string",
          minLength: 1,
        },
        placeholders: {
          description: "Placeholder strings, compared case-insensitively after trimming.",
          type: "array",
          items: { type: "string" },
          uniqueItems: true,
        },
      },
    }],
    messages: {
      noPlaceholderId: "`{{key}}` is sent as the placeholder {{value}}, which reporting treats as a real id. Omit the property or send null when there is no entity.",
    },
  },
  createOnce(context) {
    let callees = compileAnalyticsCallees(undefined);
    let placeholders: ReadonlySet<string> = new Set(DEFAULT_PLACEHOLDERS);

    return {
      before() {
        const [options] = context.options as unknown as Options;
        callees = compileAnalyticsCallees(options.callees);
        placeholders = new Set((options.placeholders ?? DEFAULT_PLACEHOLDERS).map((value) => value.trim().toLowerCase()));
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, context.sourceCode.text));
      },
      CallExpression(node: ESTree.CallExpression) {
        for (const props of analyticsProps(node, callees)) {
          for (const { property, key } of namedProps(props)) {
            if (!ID_KEY.test(key)) continue;
            const placeholder = placeholderIn(property.value, placeholders);
            if (placeholder === null) continue;
            context.report({ node: placeholder, messageId: "noPlaceholderId", data: { key, value: context.sourceCode.getText(placeholder) } });
          }
        }
      },
    };
  },
});
