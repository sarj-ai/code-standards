/**
 * @fileoverview prefer-cn-class-composition — report JSX class names built from template literals or string concatenation, and dead class ternaries.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { classCompositionFix, type ClassPart } from "./_class-composition-fix.js";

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

/**
 * Split a template literal or string concatenation into static class text and dynamic parts. Null when nothing is dynamic
 * or whitespace does not separate a dynamic part from its neighbours: such a part may be half of a class name.
 */
function wholeClassParts(node: ESTree.BinaryExpression | ESTree.TemplateLiteral): readonly ClassPart[] | null {
  const parts: ClassPart[] = [];
  for (const part of node.type === "TemplateLiteral" ? templateParts(node) : concatOperands(node)) {
    const value = typeof part === "string" ? part : staticString(part) ?? part;
    const previous = parts.at(-1);
    if (typeof value === "string" && typeof previous === "string") parts[parts.length - 1] = previous + value;
    else if (value !== "") parts.push(value);
  }
  const separated = parts.every((part, index) => {
    for (const next of parts.slice(index + 1)) {
      if (!hasSpaceAtEdge(part, "end") && !hasSpaceAtEdge(next, "start")) return false;
      if (!canBeEmpty(next)) break;
    }
    return true;
  });
  return separated && parts.some((part) => typeof part !== "string") ? parts : null;
}

/** Whether the text starts or ends with whitespace whenever it is not empty. */
function hasSpaceAtEdge(part: ClassPart, edge: "end" | "start"): boolean {
  if (typeof part === "string") return part === "" || (edge === "start" ? /^\s/u : /\s$/u).test(part);
  const value = unwrapExpression(part);
  if (value.type === "ConditionalExpression") return hasSpaceAtEdge(value.consequent, edge) && hasSpaceAtEdge(value.alternate, edge);
  if (value.type === "LogicalExpression") return value.operator === "&&" && hasSpaceAtEdge(value.right, edge);
  if (value.type === "TemplateLiteral") {
    const text = value.quasis.at(edge === "start" ? 0 : -1)?.value.cooked ?? "";
    return (text !== "" || value.expressions.length === 0) && hasSpaceAtEdge(text, edge);
  }
  const text = staticString(value);
  if (text !== null) return hasSpaceAtEdge(text, edge);
  const operand = concatOperands(value).at(edge === "start" ? 0 : -1);
  return operand !== undefined && operand !== value && staticString(operand) !== "" && hasSpaceAtEdge(operand, edge);
}

function canBeEmpty(part: ClassPart): boolean {
  if (typeof part === "string") return part === "";
  const value = unwrapExpression(part);
  if (value.type === "ConditionalExpression") return canBeEmpty(value.consequent) || canBeEmpty(value.alternate);
  return (value.type === "LogicalExpression" && value.operator === "&&") || staticString(value) === "";
}

function templateParts(template: ESTree.TemplateLiteral): readonly ClassPart[] {
  return template.quasis.flatMap((quasi, index) => {
    const expression = template.expressions[index];
    return expression === undefined ? [quasi.value.cooked ?? ""] : [quasi.value.cooked ?? "", expression];
  });
}

function concatOperands(node: Node): Node[] {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "BinaryExpression" && unwrapped.operator === "+") {
    return [...concatOperands(unwrapped.left), ...concatOperands(unwrapped.right)];
  }
  return [unwrapped];
}

interface JoinedArray {
  readonly elements: readonly Node[];
  readonly hasSpread: boolean;
}

function arrayJoinElements(node: ESTree.CallExpression): JoinedArray | null {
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
  return { elements: items, hasSpread: target.elements.some((element) => element?.type === "SpreadElement") };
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
    fixable: "code",
    hasSuggestions: true,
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
      composeWithCn: "Pass each part to `cn(...)`; a later Tailwind class then replaces an earlier one that conflicts with it.",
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
      if (expression.type === "TemplateLiteral") {
        const parts = wholeClassParts(expression);
        if (parts !== null) reportComposition(expression, "templateClassName", attribute, parts);
        reportDeadTernaries(expression.expressions);
        return;
      }
      if (expression.type === "BinaryExpression" && expression.operator === "+") {
        const parts = wholeClassParts(expression);
        if (parts !== null) {
          reportComposition(expression, "concatClassName", attribute, parts);
          return;
        }
      }
      if (expression.type === "CallExpression") {
        const joined = arrayJoinElements(expression);
        if (joined !== null) {
          reportComposition(expression, "concatClassName", attribute, joined.hasSpread ? null : joined.elements);
          reportDeadTernaries(joined.elements);
          return;
        }
      }
      reportDeadTernaries([expression]);
    }

    function reportComposition(
      node: Node,
      messageId: "concatClassName" | "templateClassName",
      attribute: string,
      parts: readonly ClassPart[] | null,
    ): void {
      const composition = parts === null ? null : classCompositionFix(context.sourceCode, node, parts);
      context.report({
        node,
        messageId,
        data: { attribute },
        ...(composition?.keepsClasses === true && { fix: composition.fix }),
        ...(composition?.keepsClasses === false && { suggest: [{ messageId: "composeWithCn", fix: composition.fix }] }),
      });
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
