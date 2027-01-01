/** @fileoverview _monetary-zero — recognize names that hold money and the literal zero that hides a missing amount. */

import type { Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";

const WORD_RE = /[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+/gu;

const MONEY_TOKENS: ReadonlySet<string> = new Set([
  "cost",
  "costs",
  "price",
  "prices",
  "amount",
  "amounts",
  "balance",
  "balances",
  "fee",
  "fees",
  "cents",
  "cent",
  "revenue",
  "spend",
  "spending",
  "budget",
  "subtotal",
  "tax",
  "taxes",
  "vat",
  "discount",
  "discounts",
  "credit",
  "credits",
  "usd",
  "sar",
  "eur",
  "gbp",
  "payout",
  "invoice",
  "salary",
  "wage",
  "surcharge",
  "commission",
  "refund",
]);

const AGGREGATE_CHILD_TOKENS: ReadonlySet<string> = new Set([
  "total",
  "value",
  "net",
  "gross",
  "sum",
  "min",
  "max",
  "delta",
  "used",
  "remaining",
]);

const NON_MONEY_TOKENS: ReadonlySet<string> = new Set([
  "count",
  "counts",
  "index",
  "idx",
  "len",
  "length",
  "size",
  "retry",
  "retries",
  "attempt",
  "attempts",
  "token",
  "tokens",
  "char",
  "chars",
  "byte",
  "bytes",
  "ms",
  "sec",
  "second",
  "seconds",
  "minute",
  "minutes",
  "hour",
  "hours",
  "day",
  "days",
  "percent",
  "pct",
  "ratio",
  "rate",
  "weight",
  "score",
  "point",
  "points",
  "star",
  "stars",
  "rank",
  "level",
  "step",
  "page",
  "offset",
  "width",
  "height",
  "opacity",
  "delay",
  "timeout",
  "duration",
  "id",
  "ids",
  "num",
  "number",
  "scroll",
  "blur",
  "zoom",
  "indent",
  "shift",
  "padding",
  "border",
  "pixel",
  "pixels",
  "px",
  "rem",
  "em",
  "deg",
  "rad",
  "alpha",
  "scale",
  "rotate",
  "translate",
]);

export function isZeroLiteral(node: Node): boolean {
  const expr = unwrapExpression(node);
  if (expr.type !== "Literal") return false;
  if (expr.value === 0 || expr.value === 0n) return true;
  const bigintText = (expr as { readonly bigint?: string }).bigint;
  if (bigintText === undefined) return false;
  try {
    return BigInt(bigintText.replaceAll("_", "")) === 0n;
  } catch {
    return false;
  }
}

/** Whether `a.b.c`, given as its names, reads money. */
export function isMonetaryAccess(segments: readonly string[]): boolean {
  const terminal = segments.at(-1);
  if (terminal === undefined) return false;
  const terminalWords = splitWords(terminal);
  if (terminalWords.length === 0 || terminalWords.some((word) => NON_MONEY_TOKENS.has(word))) return false;
  if (terminalWords.some((word) => MONEY_TOKENS.has(word))) return true;

  // Allow `usage?.cost?.total ?? 0` where a monetary parent owns an aggregate child (`total`, `value`, `net`, ...).
  if (terminalWords.every((word) => AGGREGATE_CHILD_TOKENS.has(word)) && segments.length >= 2) {
    for (let index = segments.length - 2; index >= 0; index -= 1) {
      const parentSegment = segments[index];
      if (parentSegment === undefined) continue;
      const parentWords = splitWords(parentSegment);
      if (parentWords.some((word) => NON_MONEY_TOKENS.has(word))) return false;
      if (parentWords.some((word) => MONEY_TOKENS.has(word))) return true;
    }
  }
  return false;
}

function splitWords(name: string): string[] {
  const matches = name.match(WORD_RE);
  return matches === null ? [] : matches.map((word) => word.toLowerCase());
}
