/**
 * @fileoverview no-redundant-cn-wrapper — report single-string `cn`/`clsx` wrappers, empty-alternate ternaries inside them, and redundant boolean JSX prop ternaries.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "no-redundant-cn-wrapper";
const CLASS_MERGE_CALLEES: ReadonlySet<string> = new Set([
  "cn",
  "clsx",
  "cx",
  "twMerge",
  "classnames",
  "classNames",
]);
const NEEDS_LOGICAL_PARENS: ReadonlySet<string> = new Set([
  "AssignmentExpression",
  "ConditionalExpression",
  "LogicalExpression",
  "SequenceExpression",
  "YieldExpression",
]);
const NEEDS_UNARY_PARENS: ReadonlySet<string> = new Set([
  "AssignmentExpression",
  "AwaitExpression",
  "BinaryExpression",
  "ConditionalExpression",
  "LogicalExpression",
  "SequenceExpression",
  "YieldExpression",
]);

function isStaticStringNode(node: Node): boolean {
  if (node.type === "Literal") return typeof node.value === "string";
  return node.type === "TemplateLiteral" && node.expressions.length === 0;
}

function isEmptyClassAlternate(node: Node): boolean {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Literal") {
    return unwrapped.value === "" || unwrapped.value === null || unwrapped.value === false;
  }
  if (unwrapped.type === "Identifier") return unwrapped.name === "undefined";
  return unwrapped.type === "TemplateLiteral" && unwrapped.expressions.length === 0 && unwrapped.quasis[0]?.value.cooked === "";
}

const INVERTED_EQUALITY: Readonly<Record<string, string>> = {
  "===": "!==",
  "!==": "===",
  "==": "!=",
  "!=": "==",
};

function negateConditionText(node: Node, sourceCode: Readonly<SourceCode>): string | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "UnaryExpression" && unwrapped.operator === "!") {
    return null;
  }
  if (unwrapped.type === "BinaryExpression") {
    const inverted = INVERTED_EQUALITY[unwrapped.operator];
    if (inverted !== undefined) {
      return `${sourceCode.getText(unwrapped.left)} ${inverted} ${sourceCode.getText(unwrapped.right)}`;
    }
  }
  return `!${formatWithParens(node, sourceCode, NEEDS_UNARY_PARENS)}`;
}

function booleanLiteralValue(node: Node): boolean | null {
  return node.type === "Literal" && typeof node.value === "boolean" ? node.value : null;
}

function formatWithParens(node: Node, sourceCode: Readonly<SourceCode>, wrapTypes: ReadonlySet<string>): string {
  const text = sourceCode.getText(node);
  return wrapTypes.has(node.type) ? `(${text})` : text;
}

function jsxStringReplacement(call: ESTree.CallExpression, argument: Node, sourceCode: Readonly<SourceCode>): {
  readonly target: Node;
  readonly text: string;
} {
  const literalText = sourceCode.getText(argument);
  const parent = parentOf(call);
  if (
    parent?.type === "JSXExpressionContainer" &&
    parentOf(parent)?.type === "JSXAttribute" &&
    argument.type === "Literal" &&
    typeof argument.value === "string" &&
    !argument.value.includes("\n") &&
    !argument.value.includes("\r") &&
    !argument.value.includes('"') &&
    !argument.value.includes("&")
  ) {
    return { target: parent, text: `"${argument.value}"` };
  }
  return { target: call, text: literalText };
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Avoid redundant class-name wrappers and boolean prop ternaries.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      singleStaticClass:
        "Calling `{{callee}}` with a single static string literal adds unnecessary wrapper noise. Pass the string literal directly.",
      redundantEmptyTernary:
        "Use `&&` instead of a ternary with an empty or falsy branch inside `{{callee}}(...)`.",
      redundantBooleanProp:
        "Remove the redundant `? true : false` / `? false : true` ternary on JSX prop `{{prop}}`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "Identifier" || !CLASS_MERGE_CALLEES.has(callee.name)) return;
        if (node.arguments.length === 1) {
          const [only] = node.arguments;
          if (only !== undefined && only.type !== "SpreadElement" && isStaticStringNode(only)) {
            const replacement = jsxStringReplacement(node, only, context.sourceCode);
            context.report({
              node,
              messageId: "singleStaticClass",
              data: { callee: callee.name },
              fix: (fixer) => fixer.replaceText(replacement.target, replacement.text),
            });
            return;
          }
        }
        for (const arg of node.arguments) {
          if (arg.type !== "ConditionalExpression") continue;
          const emptyConsequent = isEmptyClassAlternate(arg.consequent);
          const emptyAlternate = isEmptyClassAlternate(arg.alternate);
          if (emptyConsequent === emptyAlternate) continue;
          if (emptyAlternate) {
            const testText = formatWithParens(arg.test, context.sourceCode, NEEDS_LOGICAL_PARENS);
            const consequentText = formatWithParens(arg.consequent, context.sourceCode, NEEDS_LOGICAL_PARENS);
            context.report({
              node: arg,
              messageId: "redundantEmptyTernary",
              data: { callee: callee.name },
              fix: (fixer) => fixer.replaceText(arg, `${testText} && ${consequentText}`),
            });
          } else {
            const negatedTest = negateConditionText(arg.test, context.sourceCode);
            const alternateText = formatWithParens(arg.alternate, context.sourceCode, NEEDS_LOGICAL_PARENS);
            if (negatedTest === null) {
              context.report({
                node: arg,
                messageId: "redundantEmptyTernary",
                data: { callee: callee.name },
              });
            } else {
              context.report({
                node: arg,
                messageId: "redundantEmptyTernary",
                data: { callee: callee.name },
                fix: (fixer) => fixer.replaceText(arg, `${negatedTest} && ${alternateText}`),
              });
            }
          }
        }
      },
      JSXAttribute(node: ESTree.JSXAttribute) {
        const value = node.value;
        if (node.name.type !== "JSXIdentifier" || value?.type !== "JSXExpressionContainer") return;
        const containerExpr = value.expression;
        if (containerExpr.type === "JSXEmptyExpression") return;
        const expression = unwrapExpression(containerExpr);
        if (expression.type !== "ConditionalExpression") return;
        const consequent = booleanLiteralValue(unwrapExpression(expression.consequent));
        const alternate = booleanLiteralValue(unwrapExpression(expression.alternate));
        if (consequent === null || alternate === null || consequent === alternate) return;
        const replacement = consequent
          ? context.sourceCode.getText(expression.test)
          : (negateConditionText(expression.test, context.sourceCode) ??
            `!${formatWithParens(expression.test, context.sourceCode, NEEDS_UNARY_PARENS)}`);
        context.report({
          node: expression,
          messageId: "redundantBooleanProp",
          data: { prop: node.name.name },
          fix: (fixer) => fixer.replaceText(containerExpr, replacement),
        });
      },
    };
  },
});
