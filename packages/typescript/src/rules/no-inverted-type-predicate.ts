/** @fileoverview no-inverted-type-predicate — a type predicate must not return true after its own schema parse failed. */

import { type Context, defineRule, type ESTree, type Node } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { enclosingFunction, stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "no-inverted-type-predicate";

/** `!parsed.success` or `!Schema.safeParse(value).success`: true exactly when the parse failed. */
function isFailedParse(test: Node, context: Context): boolean {
  const node = unwrapExpression(test);
  const operand = node.type === "UnaryExpression" && node.operator === "!" ? unwrapExpression(node.argument) : null;
  return operand?.type === "MemberExpression" && getPropertyName(operand) === "success" && isSafeParse(operand.object, context);
}

/** `x.safeParse(…)`, directly or through a const bound to it. */
function isSafeParse(node: Node, context: Context): boolean {
  let value = unwrapExpression(node);
  if (value.type === "Identifier") value = stableConstInitializer(context.sourceCode, value)?.value ?? value;
  value = unwrapExpression(value);
  return value.type === "CallExpression" && value.callee.type === "MemberExpression" && getPropertyName(value.callee) === "safeParse";
}

/** The `if` whose consequent is exactly this `return true`. */
function guardingIf(statement: ESTree.ReturnStatement): ESTree.IfStatement | null {
  let node: Node = statement;
  let parent = parentOf(node);
  if (parent?.type === "BlockStatement" && parent.body.length === 1) {
    node = parent;
    parent = parentOf(node);
  }
  return parent?.type === "IfStatement" && parent.consequent === node ? parent : null;
}

function enclosingPredicate(node: Node): boolean {
  const predicate = enclosingFunction(node)?.returnType?.typeAnnotation;
  return predicate?.type === "TSTypePredicate" && !predicate.asserts && predicate.typeAnnotation !== null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not return true from a type predicate on the path where its own schema parse failed.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      invertedPredicate: "This type predicate returns true after its check failed, so values outside the claimed type are narrowed into it. Return false there, or return `Schema.safeParse(value).success` directly.",
    },
  },
  createOnce(context) {
    return {
      before() {
        return !isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text);
      },
      ReturnStatement(node) {
        const argument = node.argument === null ? null : unwrapExpression(node.argument);
        if (argument?.type !== "Literal" || argument.value !== true) return;
        const guard = guardingIf(node);
        if (guard !== null && isFailedParse(guard.test, context) && enclosingPredicate(guard)) context.report({ node, messageId: "invertedPredicate" });
      },
    };
  },
});
