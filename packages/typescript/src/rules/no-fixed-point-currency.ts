/**
 * @fileoverview no-fixed-point-currency — an amount of money on screen must not be a currency sign glued to `toFixed()`.
 *
 * `toFixed()` writes no thousands separators and keeps the minus sign on the number, so `$${total.toFixed(2)}` shows
 * $1234567.50 for a large amount and $-3.20 for a credit.
 */

import { defineRule, type Node } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isFrontendSource } from "../utils/is-frontend-source.js";
import { hasNodeRuntimeProof, isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, leadingText, staticString } from "../utils/static-string.js";

const NAME = "no-fixed-point-currency";
const CODE = "(?:SAR|USD|EUR|GBP|AED|KWD|BHD|QAR|OMR|EGP|JOD)";
const CURRENCY_BEFORE = new RegExp(String.raw`(?:[$€£¥₹﷼]|(?<![\p{L}\p{N}_/])${CODE})\s*$`, "u");
// A trailing `$` usually starts the next amount, as in `${low}–$${high}`.
const CURRENCY_AFTER = new RegExp(String.raw`^\s*(?:[€﷼]|(?:${CODE}|ريال|ر\.س|دولار)(?![\p{L}\p{N}_]))`, "u");
// `$1.2M` is scaled for a reader already.
const SCALE_AFTER = /^\s*(?:[KMBT]|bn|mn|mm|million|billion|trillion|thousand|ألف|مليون|مليار)(?![\p{L}\p{N}_])/iu;
// `1 USD = 3.7500 SAR` and `1 USD = SAR 3.7500` state a rate; `Total = SAR 3.75` is an amount.
const RATE_BEFORE_NUMBER = /=\s*$/u;
const RATE_BEFORE_CURRENCY = /(?:^|(?<![\p{N}.,])1(?:\.0+)?\s*\p{L}*)\s*=\s*\S+\s*$/u;

interface Surroundings {
  readonly before: string;
  readonly after: string;
}

/** The outermost expression whose shown value can be this call's own text. */
function shownExpression(call: Node): Node {
  let node = outerExpression(call);
  for (;;) {
    const parent = parentOf(node);
    const passesThrough = parent?.type === "ChainExpression" || parent?.type === "LogicalExpression" ||
      (parent?.type === "ConditionalExpression" && parent.test !== node);
    if (parent === null || !passesThrough) return node;
    node = outerExpression(parent);
  }
}

/** The fixed text on both sides of an expression in a template, a concatenation or JSX children. */
function surroundings(node: Node): Surroundings | null {
  const parent = parentOf(node);
  if (parent?.type === "TemplateLiteral") {
    const index = parent.expressions.findIndex((expression) => expression === node);
    return { before: parent.quasis[index]?.value.cooked ?? "", after: parent.quasis[index + 1]?.value.cooked ?? "" };
  }
  if (parent?.type === "BinaryExpression" && parent.operator === "+") {
    if (parent.left === node) return { before: "", after: leadingText(parent.right) };
    const next = parentOf(outerExpression(parent));
    const continues = next?.type === "BinaryExpression" && next.operator === "+" && next.right !== parent;
    return { before: trailingText(parent.left), after: continues ? leadingText(next.right) : "" };
  }
  if (parent?.type !== "JSXExpressionContainer") return null;
  const element = parentOf(parent);
  if (element?.type !== "JSXElement" && element?.type !== "JSXFragment") return null;
  const index = element.children.findIndex((child) => child === parent);
  return { before: nearestText(element.children.slice(0, index).reverse()), after: nearestText(element.children.slice(index + 1)) };
}

/** The fixed text a `+` operand ends with. */
function trailingText(node: Node): string {
  const value = unwrapExpression(node);
  if (value.type === "TemplateLiteral") return value.quasis.at(-1)?.value.cooked ?? "";
  return staticString(value.type === "BinaryExpression" && value.operator === "+" ? value.right : value) ?? "";
}

/** The nearest text among ordered siblings, past the `{" "}` a formatter adds at a line break. */
function nearestText(siblings: readonly Node[]): string {
  for (const sibling of siblings) {
    const text = jsxText(sibling);
    if (text === "" || text.trim() !== "") return text;
  }
  return "";
}

function jsxText(node: Node): string {
  if (node.type === "JSXText") return node.value;
  return node.type === "JSXExpressionContainer" ? staticString(node.expression) ?? "" : "";
}

function showsMoney({ before, after }: Surroundings): boolean {
  if (CURRENCY_BEFORE.test(before)) return !SCALE_AFTER.test(after) && !RATE_BEFORE_CURRENCY.test(before);
  return CURRENCY_AFTER.test(after) && !RATE_BEFORE_NUMBER.test(before);
}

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
        const source = context.sourceCode;
        if (!source.text.includes("toFixed")) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isStoryFile(file) && !isScriptFile(file) && !isGeneratedFile(file, source.text) &&
          !hasNodeRuntimeProof(source) && isFrontendSource(context);
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "toFixed") return;
        const text = surroundings(shownExpression(node));
        if (text !== null && showsMoney(text)) context.report({ node, messageId: "noFixedPointCurrency" });
      },
    };
  },
});
