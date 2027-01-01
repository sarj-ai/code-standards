/**
 * @fileoverview prefer-cn-class-composition — report JSX class names built from template literals or string concatenation, and dead class ternaries.
 */

import { twMerge } from "tailwind-merge";

import { defineRule, type ESTree, type Node, type Scope, type SourceCode, tsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { staticString } from "../utils/static-string.js";
import { classCompositionFix, type ClassCompositionFix, type ClassPart } from "./_class-composition-fix.js";

const NAME = "prefer-cn-class-composition";
const MERGE_CALLEES: ReadonlySet<string> = new Set(["cn", "cx", "twMerge"]);
const CLASS_MERGE_CALLEES: ReadonlySet<string> = new Set([...MERGE_CALLEES, "clsx", "classnames", "classNames"]);

function isClassAttributeName(name: string): boolean {
  return name === "className" || name.endsWith("ClassName");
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
  if (typeof part === "string") return part === "" || (edge === "start" ? /^[\t\n\f\r ]/u : /[\t\n\f\r ]$/u).test(part);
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
  readonly filtered: boolean;
}

function arrayJoinElements(node: ESTree.CallExpression, sourceCode: Readonly<SourceCode>): JoinedArray | null {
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
  const receiver = unwrapExpression(callee.object);
  const target = unwrapFilterBooleanCall(receiver, sourceCode);
  if (target.type !== "ArrayExpression") return null;
  const items: Node[] = [];
  for (const element of target.elements) {
    if (element !== null && element.type !== "SpreadElement") items.push(element);
  }
  return { elements: items, hasSpread: target.elements.some((element) => element?.type === "SpreadElement"), filtered: receiver !== target };
}

function unwrapFilterBooleanCall(unwrapped: Node, sourceCode: Readonly<SourceCode>): Node {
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
  if (unwrappedPred.type !== "Identifier" || unwrappedPred.name !== "Boolean") return unwrapped;
  for (let scope: Scope | null = sourceCode.getScope(unwrappedPred); scope !== null; scope = scope.upper) {
    const binding = scope.set.get("Boolean");
    if (binding !== undefined && tsVariable(binding).defs.some((definition) => definition.isVariableDefinition)) return unwrapped;
  }
  return unwrapExpression(callee.object);
}

function isIdenticalClassTernary(node: Node): boolean {
  const expression = unwrapExpression(node);
  if (expression.type !== "ConditionalExpression") return false;
  const left = staticString(expression.consequent);
  const right = staticString(expression.alternate);
  if (left === null || right === null) return false;
  if (left === right) return true;
  return sameClassValue(expression, left, right);
}

/** Follow the value through nested class helpers. Later arguments can change which utilities survive. */
function sameClassValue(expression: ESTree.ConditionalExpression, left: string, right: string): boolean {
  const suffix: (string | null)[] = [];
  let value = outerExpression(expression);
  for (let parent = parentOf(value); parent !== null; parent = parentOf(value)) {
    if (parent.type === "TemplateLiteral") {
      return classTokens(left) === classTokens(right) && sameTokenEdges(parent, value, left, right);
    }
    if (parent.type === "CallExpression") {
      const callee = unwrapExpression(parent.callee);
      if (callee.type !== "Identifier" || !CLASS_MERGE_CALLEES.has(callee.name)) break;
      suffix.push(...followingClasses(parent.arguments, value));
      if (MERGE_CALLEES.has(callee.name)) return sameMergedClasses(left, right, suffix);
    } else if (parent.type === "ArrayExpression") {
      suffix.push(...followingClasses(parent.elements, value));
    } else if (parent.type !== "ConditionalExpression" && parent.type !== "LogicalExpression") {
      break;
    }
    if (parent.type === "LogicalExpression" && parent.operator !== "??" && value === parent.left && Boolean(left) !== Boolean(right)) return false;
    value = outerExpression(parent);
  }
  return classTokens(left) === classTokens(right);
}

/** Array holes contribute no class. A dynamic argument makes the suffix unknown. */
function followingClasses(items: readonly (Node | null)[], value: Node): readonly (string | null)[] {
  return items.slice(items.indexOf(value) + 1).flatMap(argumentClasses);
}

function argumentClasses(item: Node | null): (string | null)[] {
  if (item === null) return [];
  const value = unwrapExpression(item);
  if (value.type === "ArrayExpression") return value.elements.flatMap(argumentClasses);
  if (value.type === "Literal" && (value.value === null || typeof value.value === "boolean")) return [];
  return [staticString(value)];
}

function sameMergedClasses(left: string, right: string, suffix: readonly (string | null)[]): boolean {
  const first = lastOccurrences(left);
  const second = lastOccurrences(right);
  if (first === second) return true;
  const classes = classTokens(first);
  if (classes !== classTokens(second)) return false;
  if (suffix.every((text) => text !== null)) return classTokens(twMerge(first, ...suffix)) === classTokens(twMerge(second, ...suffix));
  // An unknown suffix could override the utility hiding a difference between the branches.
  return classTokens(twMerge(first)) === classes && classTokens(twMerge(second)) === classes;
}

/** Tailwind resolves classes from right to left. Earlier copies cannot change which utility wins. */
function lastOccurrences(value: string): string {
  return [...new Set(value.trim().split(/\s+/u).reverse())].reverse().join(" ");
}

/** Only the first and last tokens can join text outside this interpolation. */
function sameTokenEdges(template: ESTree.TemplateLiteral, value: Node, left: string, right: string): boolean {
  const parts = templateParts(template);
  const index = parts.indexOf(value);
  const before = hasBoundary(parts, index, -1);
  const after = hasBoundary(parts, index, 1);
  const first = left.split(/[\t\n\f\r ]+/u);
  const second = right.split(/[\t\n\f\r ]+/u);
  if ((!before && first.shift() !== second.shift()) || (!after && first.pop() !== second.pop())) return false;
  return classTokens(first.join(" ")) === classTokens(second.join(" "));
}

function hasBoundary(parts: readonly ClassPart[], index: number, step: -1 | 1): boolean {
  for (let i = index + step; i >= 0 && i < parts.length; i += step) {
    const part = parts[i];
    if (part === undefined) break;
    // A short-circuited guard can interpolate the word "false" beside the ternary.
    if ((typeof part !== "string" && unwrapExpression(part).type === "LogicalExpression") ||
      !hasSpaceAtEdge(part, step === 1 ? "start" : "end")) return false;
    if (!canBeEmpty(part)) break;
  }
  return true;
}

function classTokens(value: string): string {
  return [...new Set(value.split(/[\t\n\f\r ]+/u).filter(Boolean))].sort().join(" ");
}

type CompositionMessage = "concatClassName" | "templateClassName";

interface PendingComposition {
  readonly report: { readonly node: Node; readonly messageId: CompositionMessage; readonly data: { readonly attribute: string } };
  readonly composition: ClassCompositionFix;
}

function maySuppressRule(sourceCode: Readonly<SourceCode>): boolean {
  return sourceCode.getDisableDirectives().directives.some((directive) => directive.type !== "enable");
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
    let withoutImport: PendingComposition[] = [];
    let hasRuleDisable = false;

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
        const joined = arrayJoinElements(expression, context.sourceCode);
        if (joined !== null) {
          reportComposition(expression, "concatClassName", attribute, joined.hasSpread ? null : joined.elements, joined.filtered);
          reportDeadTernaries(joined.elements);
          return;
        }
      }
      reportDeadTernaries([expression]);
    }

    function reportComposition(
      node: Node,
      messageId: CompositionMessage,
      attribute: string,
      parts: readonly ClassPart[] | null,
      filtered = false,
    ): void {
      const composition = parts === null ? null : classCompositionFix(context.sourceCode, context.filename, node, parts, filtered);
      const report = { node, messageId, data: { attribute } };
      if (composition !== null && composition.importFix !== null) {
        if (!hasRuleDisable) {
          withoutImport.push({ report, composition });
          return;
        }
        const addImport = composition.importFix;
        context.report({ ...report, fix: (fixer) => [addImport(fixer), composition.fix(fixer)] });
        return;
      }
      context.report({
        ...report,
        ...(composition?.keepsClasses === true && { fix: composition.fix }),
        ...(composition?.keepsClasses === false && { suggest: [{ messageId: "composeWithCn", fix: composition.fix }] }),
      });
    }

    return {
      before() {
        withoutImport = [];
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        hasRuleDisable = maySuppressRule(context.sourceCode);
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
      // Oxlint drops overlapping fixes, and each of these needs the same import. One edit for the whole file adds it once.
      "Program:exit"() {
        for (const { report } of withoutImport) {
          context.report({
            ...report,
            fix: (fixer) => [
              withoutImport[0]?.composition.importFix?.(fixer) ?? null,
              ...withoutImport.map(({ composition }) => composition.fix(fixer)),
            ],
          });
        }
      },
    };
  },
});
