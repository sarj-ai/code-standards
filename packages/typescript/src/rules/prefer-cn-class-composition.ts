/**
 * @fileoverview prefer-cn-class-composition — report JSX class names built from template literals or string concatenation, and dead class ternaries.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "prefer-cn-class-composition";
const CLASS_MERGE_CALLEES: ReadonlySet<string> = new Set([
  "cn",
  "clsx",
  "cx",
  "twMerge",
  "classnames",
  "classNames",
]);

function isClassAttributeName(name: string): boolean {
  return name === "className" || name.endsWith("ClassName");
}

function staticString(node: Node): string | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Literal") return typeof unwrapped.value === "string" ? unwrapped.value : null;
  if (unwrapped.type === "TemplateLiteral" && unwrapped.expressions.length === 0) {
    return unwrapped.quasis[0]?.value.cooked ?? null;
  }
  return null;
}

/** Each interpolation is a whole class token: the text around it is empty or ends/starts with whitespace. */
function joinsWholeTokens(template: ESTree.TemplateLiteral): boolean {
  return template.expressions.every((_, index) => {
    const before = template.quasis[index]?.value.cooked ?? "";
    const after = template.quasis[index + 1]?.value.cooked ?? "";
    return (before === "" || /\s$/u.test(before)) && (after === "" || /^\s/u.test(after));
  });
}

/** A string concatenation whose literal parts separate the dynamic parts with whitespace. */
function isWholeTokenConcat(node: Node): boolean {
  const operands = concatOperands(node);
  if (operands.length < 2) return false;
  const literals = operands.map(staticString);
  if (literals.every((value) => value === null) || literals.every((value) => value !== null)) return false;
  return literals.every((current, index) => {
    if (current === null) return true;
    const previousDynamic = index > 0 && literals[index - 1] === null;
    const nextDynamic = index < operands.length - 1 && literals[index + 1] === null;
    return (!previousDynamic || current === "" || /^\s/u.test(current)) && (!nextDynamic || current === "" || /\s$/u.test(current));
  });
}

function concatOperands(node: Node): Node[] {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "BinaryExpression" && unwrapped.operator === "+") {
    return [...concatOperands(unwrapped.left), ...concatOperands(unwrapped.right)];
  }
  return [unwrapped];
}

function arrayJoinElements(node: ESTree.CallExpression): readonly Node[] | null {
  const callee = unwrapExpression(node.callee);
  if (
    callee.type !== "MemberExpression" ||
    callee.computed ||
    callee.property.type !== "Identifier" ||
    callee.property.name !== "join" ||
    node.arguments.length !== 1
  ) {
    return null;
  }
  const [separatorArg] = node.arguments;
  if (separatorArg === undefined || staticString(separatorArg) !== " ") return null;
  const target = unwrapFilterBooleanCall(callee.object);
  if (target.type !== "ArrayExpression") return null;
  const items: Node[] = [];
  for (const element of target.elements) {
    if (element !== null && element.type !== "SpreadElement") items.push(element);
  }
  return items;
}

function unwrapFilterBooleanCall(node: Node): Node {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type !== "CallExpression" || unwrapped.arguments.length !== 1) return unwrapped;
  const callee = unwrapExpression(unwrapped.callee);
  if (
    callee.type !== "MemberExpression" ||
    callee.computed ||
    callee.property.type !== "Identifier" ||
    callee.property.name !== "filter"
  ) {
    return unwrapped;
  }
  const [predicate] = unwrapped.arguments;
  if (predicate === undefined) return unwrapped;
  const unwrappedPred = unwrapExpression(predicate);
  if (unwrappedPred.type === "Identifier" && unwrappedPred.name === "Boolean") {
    return unwrapExpression(callee.object);
  }
  return unwrapped;
}

function isIdenticalClassTernary(node: Node): boolean {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type !== "ConditionalExpression") return false;
  const consequent = staticString(unwrapped.consequent);
  const alternate = staticString(unwrapped.alternate);
  return consequent !== null && alternate !== null && classTokens(consequent) === classTokens(alternate);
}

function classTokens(value: string): string {
  return [...new Set(value.split(/\s+/u).filter(Boolean))].sort().join(" ");
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Compose JSX class names with cn() instead of template literals or string concatenation.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      templateClassName:
        "Compose `{{attribute}}` with `cn(...)` instead of a template literal; pass each class group or condition as its own argument.",
      concatClassName:
        "Compose `{{attribute}}` with `cn(...)` instead of string concatenation; pass each class group or condition as its own argument.",
      identicalClassTernary:
        "Both branches of this class ternary yield the same classes; drop the condition and keep the classes once.",
    },
  },
  createOnce(context) {
    function reportDeadTernaries(expressions: readonly Node[]): void {
      for (const expression of expressions) {
        inspectDeadTernaryNode(expression);
      }
    }

    function inspectDeadTernaryNode(node: Node): void {
      const unwrapped = unwrapExpression(node);
      if (unwrapped.type === "ConditionalExpression") {
        if (isIdenticalClassTernary(unwrapped)) {
          context.report({ node: unwrapped, messageId: "identicalClassTernary" });
          return;
        }
        inspectDeadTernaryNode(unwrapped.consequent);
        inspectDeadTernaryNode(unwrapped.alternate);
        return;
      }
      if (unwrapped.type === "LogicalExpression") {
        inspectDeadTernaryNode(unwrapped.left);
        inspectDeadTernaryNode(unwrapped.right);
        return;
      }
      if (unwrapped.type === "ArrayExpression") {
        for (const element of unwrapped.elements) {
          if (element !== null && element.type !== "SpreadElement") {
            inspectDeadTernaryNode(element);
          }
        }
      }
    }

    /** Reports string-built class names in the value or in any branch that yields it. */
    function inspectClassValue(node: Node, attribute: string): void {
      const expression = unwrapExpression(node);
      if (expression.type === "ConditionalExpression" && !isIdenticalClassTernary(expression)) {
        inspectClassValue(expression.consequent, attribute);
        inspectClassValue(expression.alternate, attribute);
        return;
      }
      if (expression.type === "LogicalExpression") {
        inspectClassValue(expression.left, attribute);
        inspectClassValue(expression.right, attribute);
        return;
      }
      const data = { attribute };
      if (expression.type === "TemplateLiteral") {
        if (expression.expressions.length > 0 && joinsWholeTokens(expression)) {
          context.report({ node: expression, messageId: "templateClassName", data });
        }
        reportDeadTernaries(expression.expressions);
        return;
      }
      if (expression.type === "BinaryExpression" && isWholeTokenConcat(expression)) {
        context.report({ node: expression, messageId: "concatClassName", data });
        return;
      }
      if (expression.type === "CallExpression") {
        const joinedElements = arrayJoinElements(expression);
        if (joinedElements !== null) {
          context.report({ node: expression, messageId: "concatClassName", data });
          reportDeadTernaries(joinedElements);
          return;
        }
      }
      reportDeadTernaries([expression]);
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      JSXAttribute(node: ESTree.JSXAttribute) {
        if (node.name.type !== "JSXIdentifier" || !isClassAttributeName(node.name.name)) return;
        const value = node.value;
        if (value?.type !== "JSXExpressionContainer" || value.expression.type === "JSXEmptyExpression") return;
        inspectClassValue(value.expression, node.name.name);
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "Identifier" || !CLASS_MERGE_CALLEES.has(callee.name)) return;
        reportDeadTernaries(node.arguments);
      },
    };
  },
});
