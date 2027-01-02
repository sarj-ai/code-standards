/**
 * @fileoverview currency-context — recognise a currency sign, ISO code or Arabic word directly beside a displayed expression.
 */

import type { Node, SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "./ast.js";
import { isFrontendSource } from "./is-frontend-source.js";
import { hasNodeRuntimeProof, isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "./paths.js";
import { leadingText, staticString } from "./static-string.js";

const CODE = "(?:SAR|USD|EUR|GBP|AED|KWD|BHD|QAR|OMR|EGP|JOD)";
const CURRENCY_BEFORE = new RegExp(String.raw`(?:[$€£¥₹﷼⃁]|(?<![\p{L}\p{N}_/])${CODE})\s*$`, "u");
// A trailing `$` usually starts the next amount, as in `${low}–$${high}`.
const CURRENCY_AFTER = new RegExp(String.raw`^\s*(?:[€﷼⃁]|(?:${CODE}|ريال|ر\.س|دولار)(?![\p{L}\p{N}_]))`, "u");
// `$1.2M` is scaled for a reader already.
const SCALE_AFTER = /^\s*(?:[KMBT]|bn|mn|mm|million|billion|trillion|thousand|ألف|مليون|مليار)(?![\p{L}\p{N}_])/iu;
// `1 USD = 3.7500 SAR` and `1 USD = SAR 3.7500` state a rate; `Total = SAR 3.75` is an amount.
const RATE_BEFORE_NUMBER = /=\s*$/u;
const RATE_BEFORE_CURRENCY = /(?:^|(?<![\p{N}.,])1(?:\.0+)?\s*\p{L}*)\s*=\s*\S+\s*$/u;

export const MENTIONS_CURRENCY = new RegExp(String.raw`[$€£¥₹﷼⃁]|${CODE}|ريال|ر\.س|دولار`, "u");

export type CurrencyPosition = "before" | "after";

export interface Surroundings {
  readonly before: string;
  readonly after: string;
}

export function isCurrencyFrontendFile(
  context: { readonly filename: string; readonly cwd: string; readonly sourceCode: SourceCode },
): boolean {
  const source = context.sourceCode;
  const file = { filename: context.filename, cwd: context.cwd };
  return !isTestFile(file) && !isStoryFile(file) && !isScriptFile(file) && !isGeneratedFile(file, source.text) &&
    !hasNodeRuntimeProof(source) && isFrontendSource(context);
}

/** The outermost expression whose shown value can be this node's own text. */
export function shownExpression(target: Node): Node {
  let node = outerExpression(target);
  for (;;) {
    const parent = parentOf(node);
    const passesThrough = parent?.type === "ChainExpression" || parent?.type === "LogicalExpression" ||
      (parent?.type === "ConditionalExpression" && parent.test !== node);
    if (parent === null || !passesThrough) return node;
    node = outerExpression(parent);
  }
}

/** The fixed text on both sides of an expression in a template, a concatenation or JSX children. */
export function surroundings(node: Node): Surroundings | null {
  const parent = parentOf(node);
  if (parent?.type === "TemplateLiteral") {
    const index = parent.expressions.findIndex((expression) => expression === node);
    return { before: parent.quasis[index]?.value.cooked ?? "", after: parent.quasis[index + 1]?.value.cooked ?? "" };
  }
  if (parent?.type === "BinaryExpression" && parent.operator === "+") {
    return concatSurroundings(node, parent);
  }
  if (parent?.type !== "JSXExpressionContainer") return null;
  const element = parentOf(parent);
  if (element?.type !== "JSXElement" && element?.type !== "JSXFragment") return null;
  const index = element.children.findIndex((child) => child === parent);
  return { before: nearestText(element.children.slice(0, index).reverse()), after: nearestText(element.children.slice(index + 1)) };
}

export function currencyPosition({ before, after }: Surroundings): CurrencyPosition | null {
  if (CURRENCY_BEFORE.test(before)) return !SCALE_AFTER.test(after) && !RATE_BEFORE_CURRENCY.test(before) ? "before" : null;
  return CURRENCY_AFTER.test(after) && !RATE_BEFORE_NUMBER.test(before) ? "after" : null;
}

export function showsMoney(text: Surroundings): boolean {
  return currencyPosition(text) !== null;
}

function concatSurroundings(node: Node, parent: Node & { readonly left: Node; readonly right: Node }): Surroundings {
  if (parent.left === node) {
    const outer = parentOf(outerExpression(parent));
    const before = outer?.type === "BinaryExpression" && outer.operator === "+" && outer.right === parent
      ? trailingText(outer.left)
      : "";
    return { before, after: leadingText(parent.right) };
  }
  const next = parentOf(outerExpression(parent));
  const continues = next?.type === "BinaryExpression" && next.operator === "+" && next.right !== parent;
  return { before: trailingText(parent.left), after: continues ? leadingText(next.right) : "" };
}

function trailingText(node: Node): string {
  const value = unwrapExpression(node);
  if (value.type === "TemplateLiteral") return value.quasis.at(-1)?.value.cooked ?? "";
  return staticString(value.type === "BinaryExpression" && value.operator === "+" ? value.right : value) ?? "";
}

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
