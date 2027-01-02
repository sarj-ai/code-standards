/**
 * @fileoverview no-fixed-point-currency — an amount of money on screen must not be a currency sign glued to `toFixed()`.
 *
 * `toFixed()` writes no thousands separators and keeps the minus sign on the number, so a large total is hard to read
 * and a credit shows its minus sign after the currency.
 */

import { defineRule } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { isCurrencyFrontendFile, shownExpression, showsMoney, surroundings } from "../utils/currency-context.js";
import { docsUrl } from "../utils/docs-url.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-fixed-point-currency";

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Format money with `Intl.NumberFormat`, not a currency sign beside `toFixed()`.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noFixedPointCurrency: "A currency beside `toFixed()` shows large amounts without separators ($1234567.50) and credits as $-3.20. Use the app's shared money formatter, or `Intl.NumberFormat` with `style: \"currency\"`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        return context.sourceCode.text.includes("toFixed") && isCurrencyFrontendFile(context);
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "toFixed") return;
        const text = surroundings(shownExpression(node));
        if (text !== null && showsMoney(text, context.sourceCode)) context.report({ node, messageId: "noFixedPointCurrency" });
      },
    };
  },
});
