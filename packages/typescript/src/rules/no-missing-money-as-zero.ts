/**
 * @fileoverview no-missing-money-as-zero — branch on a missing monetary value instead of coalescing it to zero.
 */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "no-missing-money-as-zero";
const MAX_SOURCE_LENGTH = 200_000;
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

interface Candidate {
  readonly node: ESTree.LogicalExpression;
  readonly leftText: string;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Branch on a missing monetary value instead of coalescing it to zero.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noMissingMoneyAsZero:
        "`{{expr}}` may be missing or unreported; coalescing it to `0` turns an unknown monetary value into a measured zero. Handle the missing case explicitly before computing with it.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: Candidate[] = [];

    return {
      before() {
        tsrs = null;
        candidates = [];
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          source.text.length > MAX_SOURCE_LENGTH ||
          isTestFile(file) ||
          isGeneratedFile(file, source.text) ||
          (!source.text.includes("??") && !source.text.includes("||"))
        ) {
          return false;
        }
        tsrs = tsrsServices(context);
        return true;
      },
      LogicalExpression(node: ESTree.LogicalExpression) {
        if ((node.operator !== "??" && node.operator !== "||") || !isZeroLiteral(node.right)) return;
        const segments = extractAccessSegments(node.left);
        if (segments.length === 0 || !isMonetaryAccess(segments)) return;
        candidates.push({ node, leftText: context.sourceCode.getText(node.left) });
      },
      "Program:exit"() {
        if (candidates.length === 0) return;
        let allowed: boolean[] | null = null;
        if (tsrs !== null) {
          allowed = tsrs.run((file) => {
            const native = nativeTypes(file);
            const types = native.file.typesOf(candidates.map((item) => item.node.left)) as (Type | undefined)[];
            return types.map((type) => isNumericOrUnknownType(native, type));
          });
        }
        for (const [index, candidate] of candidates.entries()) {
          if (allowed !== null && allowed[index] !== true) continue;
          context.report({
            node: candidate.node,
            messageId: "noMissingMoneyAsZero",
            data: { expr: candidate.leftText },
          });
        }
      },
    };
  },
});

function isZeroLiteral(node: Node): boolean {
  const expr = unwrapExpression(node);
  return expr.type === "Literal" && expr.value === 0;
}

function extractAccessSegments(node: Node): string[] {
  let expr = unwrapExpression(node);
  if (expr.type === "ChainExpression") expr = unwrapExpression(expr.expression);
  if (expr.type === "Identifier") return [expr.name];
  if (expr.type === "MemberExpression") {
    const prop = getPropertyName(expr);
    if (prop === null) return [];
    const parent = extractAccessSegments(expr.object);
    return [...parent, prop];
  }
  return [];
}

function isMonetaryAccess(segments: readonly string[]): boolean {
  const terminal = segments.at(-1);
  if (terminal === undefined) return false;
  const terminalWords = splitWords(terminal);
  if (terminalWords.length === 0 || terminalWords.some((word) => NON_MONEY_TOKENS.has(word))) return false;
  if (terminalWords.some((word) => MONEY_TOKENS.has(word))) return true;

  // Allow `usage?.cost?.total ?? 0` where a monetary parent owns an aggregate child (`total`, `value`, `net`, ...).
  if (terminalWords.some((word) => AGGREGATE_CHILD_TOKENS.has(word)) && segments.length >= 2) {
    for (const parentSegment of segments.slice(0, -1)) {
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

function isNumericOrUnknownType(native: NativeTypes, type: Type | undefined): boolean {
  if (type === undefined) return true;
  const flags = native.sync.TypeFlags;
  const nonNullable = type.getNonNullableType();
  if ((nonNullable.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return true;
  return unionMembers(nonNullable).some((member) => (member.flags & (flags.NumberLike | flags.BigIntLike)) !== 0);
}
