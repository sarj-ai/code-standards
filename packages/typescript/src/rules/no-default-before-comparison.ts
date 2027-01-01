/** @fileoverview no-default-before-comparison — a default that cannot change the comparison around it is dead code. */

import { defineRule, type Node, type SourceCode } from "../types.js";
import { isErasedExpression, isFunction, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { textWithoutSpaces } from "../utils/same-tokens.js";
import { isUnshadowedGlobal, staticValue } from "../utils/static-string.js";

const NAME = "no-default-before-comparison";
const MAX_SHOWN_LENGTH = 100;
const SIMPLE_VALUES: ReadonlySet<string> = new Set(["AwaitExpression", "CallExpression", "ChainExpression", "Identifier", "MemberExpression", "TSNonNullExpression"]);

function fixedValue(node: Node, source: SourceCode): { readonly value: unknown } | null {
  const inner = unwrapExpression(node);
  if (inner.type === "Identifier") return inner.name === "undefined" && isUnshadowedGlobal(source, inner) ? { value: undefined } : null;
  const isLiteral = inner.type === "Literal" && !("regex" in inner) || inner.type === "TemplateLiteral" && inner.expressions.length === 0 ||
    inner.type === "UnaryExpression" && inner.operator === "-" && inner.argument.type === "Literal";
  return isLiteral ? staticValue(inner) : null;
}

function valueText(value: Node, source: SourceCode): string {
  const text = source.getText(value);
  return SIMPLE_VALUES.has(value.type) && !/^(?:\{|(?:async|class|function|let)\b)/u.test(text) ? text : `(${text})`;
}

function narrowsOtherCode(comparison: Node, value: Node, source: SourceCode): boolean {
  let scope = comparison;
  let parent = parentOf(scope);
  for (; parent !== null && !isFunction(parent); parent = parentOf(parent)) scope = parent;
  let owner = unwrapChain(value);
  // `(v) => v != null` is a type predicate, so `filter` would return a narrower array.
  if (owner.type === "Identifier" && parent !== null && parent.returnType == null) return true;
  const later = source.text.slice(comparison.range[1], scope.range[1]).replaceAll(/\s+/gu, "");
  if (later.includes(textWithoutSpaces(owner, source))) return true;
  while (owner.type === "MemberExpression") {
    owner = unwrapChain(owner.object);
    const text = textWithoutSpaces(owner, source);
    if (["?.", "??", "!", "="].some((next) => later.includes(text + next))) return true;
  }
  return false;
}

function shown(text: string): string {
  const line = text.trim().replaceAll(/\s+/gu, " ");
  return line.length > MAX_SHOWN_LENGTH ? `${line.slice(0, MAX_SHOWN_LENGTH)}…` : line;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: "Do not add a default that cannot change a comparison.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      nullishDefault: "This turns a missing value into `{{fallback}}` only to compare it with `{{compared}}`. `{{operator}} null` already covers both null and undefined. Write `{{replacement}}`.",
      deadDefault: "The default `{{fallback}}` cannot change this comparison with `{{compared}}`, so readers look for a case that does not exist. Write `{{replacement}}`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        return /[!=]==/u.test(text) && text.includes("??") && !isGeneratedFile(context, text);
      },
      BinaryExpression(node) {
        if (node.operator !== "===" && node.operator !== "!==") return;
        const source = context.sourceCode;
        const [operand, compared] = unwrapExpression(node.left).type === "LogicalExpression" ? [node.left, node.right] : [node.right, node.left];
        const logical = unwrapExpression(operand);
        if (logical.type !== "LogicalExpression" || logical.operator !== "??") return;
        const fallback = fixedValue(logical.right, source);
        const other = fixedValue(compared, source);
        const open = source.getTokenBefore(logical);
        const close = source.getTokenAfter(logical);
        if (fallback === null || Boolean(fallback.value) || other === null || open === null || close === null) return;

        const isNullish = other.value == null;
        if (isNullish !== (fallback.value === other.value)) return;

        const operator = node.operator === "===" ? "==" : "!=";
        const [before, after] = [source.text.slice(node.range[0], open.range[0]), source.text.slice(close.range[1], node.range[1])]
          .map((part) => isNullish ? part.replace(node.operator, operator).replace(/\(*(?:null|undefined)\)*/u, "null") : part);
        const space = /[\w$]/u.test(source.text.charAt(node.range[0] - 1)) ? " " : "";
        const replacement = `${space}${before}${valueText(logical.left, source)}${after}`;
        const canFix = ![operand, logical.right, compared].some(isErasedExpression) &&
          source.getCommentsInside(node).length === 0 && !narrowsOtherCode(node, logical.left, source);
        context.report({
          node,
          messageId: isNullish ? "nullishDefault" : "deadDefault",
          data: { fallback: shown(source.getText(logical.right)), compared: shown(source.getText(compared)), operator, replacement: shown(replacement) },
          fix: (fixer) => canFix ? fixer.replaceText(node, replacement) : null,
        });
      },
    };
  },
});
