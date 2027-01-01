/**
 * @fileoverview require-maximum-fraction-digits — `minimumFractionDigits: 2` alone does not stop at two digits.
 *
 * Without a maximum, `Intl` uses the larger of the minimum and three. An amount that was divided or multiplied
 * then shows a third digit beside amounts with two. Currency and percent styles have a lower default.
 */

import { defineRule, type ESTree, type Node, type ObjectPropertyNode, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isIntl } from "../utils/intl.js";
import { isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { behindConstants, isChangedLater, stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName, staticString, staticValue } from "../utils/static-string.js";

const NAME = "require-maximum-fraction-digits";
const MINIMUM = "minimumFractionDigits";
/** What `Intl` uses as the maximum when nobody names one. */
const DEFAULT_MAXIMUM = 3;
/** Any of these sets another limit. */
const LIMITS: readonly string[] = ["maximumFractionDigits", "maximumSignificantDigits", "minimumSignificantDigits"];
const PLAIN_STYLES: ReadonlySet<string | null> = new Set(["decimal", "unit"]);

type Format = ESTree.CallExpression | ESTree.NewExpression;

// The options of `value.toLocaleString(locale, options)` and `Intl.NumberFormat(locale, options)`.
function numberOptions(node: Format, source: SourceCode): Node | null {
  const callee = unwrapExpression(node.callee);
  const name = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  const options = node.arguments[1];
  if (callee.type !== "MemberExpression" || options === undefined) return null;
  const formats = name === "toLocaleString" ? node.type === "CallExpression" : name === "NumberFormat" && isIntl(source, callee.object);
  return formats && !isChangedLater(source, options) ? options : null;
}

// The minimum in options that leave the maximum to `Intl`, or `null`.
function openMinimum(options: Node, source: SourceCode): { readonly property: Node; readonly digits: number } | null {
  const value = behindConstants(options, source);
  const initial = options.type === "Identifier" ? stableConstInitializer(source, options)?.value : undefined;
  // Another name for the same object can change it out of sight.
  if (value.type !== "ObjectExpression" || (initial !== undefined && unwrapExpression(initial).type === "Identifier")) return null;
  const given = new Map<string, ObjectPropertyNode>();
  for (const property of value.properties) {
    const name = property.type === "Property" ? getPropertyName(property) : null;
    if (property.type !== "Property" || name === null) return null;
    given.set(name, property);
  }
  const property = given.get(MINIMUM);
  const style = given.get("style");
  if (property === undefined || LIMITS.some((limit) => given.has(limit)) ||
    (style !== undefined && !PLAIN_STYLES.has(staticString(behindConstants(style.value, source))))) return null;
  const digits = staticValue(behindConstants(property.value, source))?.value;
  return typeof digits === "number" && digits > 0 && digits < DEFAULT_MAXIMUM ? { property, digits } : null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Name `maximumFractionDigits` beside a smaller `minimumFractionDigits`.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      openMaximum: "`minimumFractionDigits: {{digits}}` alone shows up to three digits: 33.333333 becomes 33.333. Add `maximumFractionDigits: {{digits}}`, or the largest number of digits that you want to show.",
    },
  },
  createOnce(context) {
    const reported = new Set<Node>();

    function check(node: Format): void {
      const options = numberOptions(node, context.sourceCode);
      const minimum = options === null ? null : openMinimum(options, context.sourceCode);
      // Two calls can share one options object.
      if (minimum === null || reported.has(minimum.property)) return;
      reported.add(minimum.property);
      context.report({ node: minimum.property, messageId: "openMaximum", data: { digits: String(minimum.digits) } });
    }

    return {
      before() {
        reported.clear();
        const { text } = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return text.includes(MINIMUM) && !isTestFile(file) && !isStoryFile(file) && !isScriptFile(file) && !isGeneratedFile(file, text);
      },
      CallExpression: check,
      NewExpression: check,
    };
  },
});
