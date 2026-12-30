/**
 * @fileoverview no-busy-label-in-closing-action — warn when an `AlertDialogAction` switches its label or indicator on the same condition that disables it without preventing the default close.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString, staticValue } from "../utils/static-string.js";

const NAME = "no-busy-label-in-closing-action";
const SUMMARY =
  "Prevent default close or use a regular button when an `AlertDialogAction` renders a busy state.";
const ACTION_COMPONENT = "AlertDialogAction";
const PREVENT_CLOSE_METHODS: ReadonlySet<string> = new Set(["preventBaseUIHandler", "preventDefault"]);
const USE_CALLBACK = "useCallback";
const EQUALITY_OPERATORS: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
const IGNORED_IDENTIFIERS: ReadonlySet<string> = new Set(["undefined", "NaN", "Infinity"]);
const IGNORED_PROPERTIES: ReadonlySet<string> = new Set(["length", "size"]);
const EXPANDABLE_CONDITION_TYPES: ReadonlySet<string> = new Set([
  "BinaryExpression",
  "ConditionalExpression",
  "Identifier",
  "Literal",
  "LogicalExpression",
  "MemberExpression",
  "UnaryExpression",
]);

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: SUMMARY,
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      closingBusyAction:
        "`AlertDialogAction` closes the dialog on click, so this busy label or indicator never shows and a failure can be missed. Use a regular `Button`, close the dialog when the work succeeds and keep it open on failure. To keep the action, cancel its close in `onClick`: `event.preventDefault()` for Radix, `event.preventBaseUIHandler()` for Base UI, where `preventDefault()` does not stop it.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        if (!source.text.includes(ACTION_COMPONENT)) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      JSXElement(node) {
        const opening = node.openingElement;
        if (!isAlertDialogAction(opening.name)) return;
        const source = context.sourceCode;
        if (preventsDefaultClose(node, source)) return;
        const disabledExpr = actionDisabledExpression(node);
        if (disabledExpr === null) return;
        const disabledKeys = new Set<string>();
        collectConditionKeys(disabledExpr, disabledKeys, source, new Set());
        if (disabledKeys.size === 0 || !childrenSwitchOnCondition(node, disabledKeys, source)) return;
        context.report({ node: opening, messageId: "closingBusyAction" });
      },
    };
  },
});

function isAlertDialogAction(name: ESTree.JSXElementName): boolean {
  if (name.type === "JSXIdentifier") return name.name === ACTION_COMPONENT;
  return name.type === "JSXMemberExpression" && name.property.name === ACTION_COMPONENT;
}

function preventsDefaultClose(element: ESTree.JSXElement, source: SourceCode): boolean {
  const opening = element.openingElement;
  if (onClickPreventsDefault(opening, source)) return true;
  if (!isAsChildEnabled(opening)) return false;
  const childElement = singleJsxElementChild(element.children);
  return childElement !== null && onClickPreventsDefault(childElement.openingElement, source);
}

function onClickPreventsDefault(opening: ESTree.JSXOpeningElement, source: SourceCode): boolean {
  const attribute = findAttribute(opening, "onClick");
  if (attribute?.value?.type !== "JSXExpressionContainer") return false;
  const expression = attribute.value.expression;
  return expression.type !== "JSXEmptyExpression" && handlerCallsPreventDefault(expression, source, new Set());
}

function handlerCallsPreventDefault(node: Node, source: SourceCode, visited: Set<Node>): boolean {
  const value = unwrapChain(node);
  if (visited.has(value)) return false;
  visited.add(value);
  if (value.type === "Identifier") {
    const target = localValue(source, value);
    return target !== null && handlerCallsPreventDefault(target, source, visited);
  }
  if (value.type === "CallExpression") {
    const [callback] = value.arguments;
    return callback !== undefined && isUseCallback(value.callee) && handlerCallsPreventDefault(callback, source, visited);
  }
  const body = functionBody(value);
  return body !== null && bodyCallsPreventDefault(body, source, visited);
}

function bodyCallsPreventDefault(body: Node, source: SourceCode, visited: Set<Node>): boolean {
  const visit = (current: Node): boolean => {
    if (functionBody(current) !== null) return false;
    if (current.type === "CallExpression") {
      if (isPreventDefaultCall(current)) return true;
      const callee = unwrapChain(current.callee);
      if (callee.type === "Identifier") {
        const target = localValue(source, callee);
        if (target !== null && handlerCallsPreventDefault(target, source, visited)) return true;
      }
    }
    return forEachOwnAstChild(current, visit);
  };
  return visit(body);
}

function isPreventDefaultCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapChain(call.callee);
  return callee.type === "MemberExpression" && PREVENT_CLOSE_METHODS.has(getPropertyName(callee) ?? "");
}

function isUseCallback(callee: Node): boolean {
  const value = unwrapExpression(callee);
  if (value.type === "Identifier") return value.name === USE_CALLBACK;
  return value.type === "MemberExpression" && getPropertyName(value) === USE_CALLBACK;
}

function singleJsxElementChild(children: readonly ESTree.JSXChild[]): ESTree.JSXElement | null {
  let found: ESTree.JSXElement | null = null;
  for (const child of children) {
    if (
      (child.type === "JSXText" && child.value.trim() === "") ||
      (child.type === "JSXExpressionContainer" && child.expression.type === "JSXEmptyExpression")
    ) {
      continue;
    }
    if (child.type !== "JSXElement" || found !== null) return null;
    found = child;
  }
  return found;
}

function actionDisabledExpression(element: ESTree.JSXElement): ESTree.Expression | null {
  const opening = element.openingElement;
  const ownDisabled = disabledExpression(opening);
  if (ownDisabled !== null || !isAsChildEnabled(opening)) return ownDisabled;
  const childElement = singleJsxElementChild(element.children);
  return childElement === null ? null : disabledExpression(childElement.openingElement);
}

function disabledExpression(opening: ESTree.JSXOpeningElement): ESTree.Expression | null {
  const attribute = findAttribute(opening, "disabled");
  if (attribute?.value?.type !== "JSXExpressionContainer") return null;
  const expression = attribute.value.expression;
  if (expression.type === "JSXEmptyExpression" || staticValue(expression) !== null) return null;
  return expression;
}

function childrenSwitchOnCondition(
  element: ESTree.JSXElement,
  disabledKeys: ReadonlySet<string>,
  source: SourceCode,
): boolean {
  const visited = new Set<Node>();
  if (jsxChildrenSwitch(element.children, disabledKeys, source, visited)) return true;
  const childrenProp = findAttribute(element.openingElement, "children");
  if (childrenProp?.value?.type !== "JSXExpressionContainer") return false;
  return childExpressionSwitches(childrenProp.value.expression, disabledKeys, source, visited);
}

function jsxChildrenSwitch(
  children: readonly ESTree.JSXChild[],
  disabledKeys: ReadonlySet<string>,
  source: SourceCode,
  visited: Set<Node>,
): boolean {
  for (const child of children) {
    if (child.type === "JSXExpressionContainer") {
      if (childExpressionSwitches(child.expression, disabledKeys, source, visited)) return true;
    } else if (child.type === "JSXElement" || child.type === "JSXFragment") {
      if (jsxChildrenSwitch(child.children, disabledKeys, source, visited)) return true;
    }
  }
  return false;
}

function childExpressionSwitches(
  node: Node,
  disabledKeys: ReadonlySet<string>,
  source: SourceCode,
  visited: Set<Node>,
): boolean {
  const value = unwrapChain(node);
  if (visited.has(value)) return false;
  visited.add(value);
  switch (value.type) {
    case "ConditionalExpression":
      return (
        conditionMatchesDisabled(value.test, disabledKeys, source) ||
        childExpressionSwitches(value.consequent, disabledKeys, source, visited) ||
        childExpressionSwitches(value.alternate, disabledKeys, source, visited)
      );
    case "LogicalExpression":
      return logicalChildSwitches(value, disabledKeys, source, visited);
    case "JSXElement":
    case "JSXFragment":
      return jsxChildrenSwitch(value.children, disabledKeys, source, visited);
    case "Identifier": {
      const init = localValue(source, value);
      return init !== null && childExpressionSwitches(init, disabledKeys, source, visited);
    }
    case "TemplateLiteral":
      return value.expressions.some((expr) => childExpressionSwitches(expr, disabledKeys, source, visited));
    case "CallExpression":
      return value.arguments.some(
        (arg) => arg.type !== "SpreadElement" && childExpressionSwitches(arg, disabledKeys, source, visited),
      );
    case "BinaryExpression":
      return (
        value.operator === "+" &&
        (childExpressionSwitches(value.left, disabledKeys, source, visited) ||
          childExpressionSwitches(value.right, disabledKeys, source, visited))
      );
    default:
      return false;
  }
}

function logicalChildSwitches(
  node: ESTree.LogicalExpression,
  disabledKeys: ReadonlySet<string>,
  source: SourceCode,
  visited: Set<Node>,
): boolean {
  const leftMatches =
    node.operator === "&&"
      ? conditionMatchesDisabled(node.left, disabledKeys, source)
      : childExpressionSwitches(node.left, disabledKeys, source, visited);
  return leftMatches || childExpressionSwitches(node.right, disabledKeys, source, visited);
}

function conditionMatchesDisabled(
  test: Node,
  disabledKeys: ReadonlySet<string>,
  source: SourceCode,
): boolean {
  const keys = new Set<string>();
  collectConditionKeys(test, keys, source, new Set());
  for (const key of keys) {
    if (disabledKeys.has(key)) return true;
  }
  return false;
}

function collectConditionKeys(
  node: Node,
  out: Set<string>,
  source: SourceCode,
  visited: Set<Node>,
): void {
  const value = unwrapChain(node);
  if (visited.has(value)) return;
  visited.add(value);
  switch (value.type) {
    case "LogicalExpression":
      collectConditionKeys(value.left, out, source, visited);
      collectConditionKeys(value.right, out, source, visited);
      return;
    case "UnaryExpression":
      if (value.operator === "!") collectConditionKeys(value.argument, out, source, visited);
      return;
    case "BinaryExpression":
      collectBinaryConditionKey(value, out);
      return;
    case "ConditionalExpression":
      collectConditionKeys(value.consequent, out, source, visited);
      collectConditionKeys(value.alternate, out, source, visited);
      return;
    case "CallExpression": {
      const arg = booleanCallArgument(value);
      if (arg !== null) collectConditionKeys(arg, out, source, visited);
      return;
    }
    case "Identifier":
      collectIdentifierConditionKey(value, out, source, visited);
      return;
    case "MemberExpression": {
      const path = expressionPath(value);
      if (path !== null) out.add(`flag:${path}`);
      return;
    }
    default:
      return;
  }
}

function collectIdentifierConditionKey(
  node: Identifier,
  out: Set<string>,
  source: SourceCode,
  visited: Set<Node>,
): void {
  if (IGNORED_IDENTIFIERS.has(node.name)) return;
  const init = localValue(source, node);
  if (init !== null && isExpandableConditionInit(init)) {
    collectConditionKeys(init, out, source, visited);
    return;
  }
  out.add(`flag:${node.name}`);
}

function isExpandableConditionInit(node: Node): boolean {
  const value = unwrapChain(node);
  return EXPANDABLE_CONDITION_TYPES.has(value.type) || booleanCallArgument(value) !== null;
}

function booleanCallArgument(node: Node): Node | null {
  if (
    node.type !== "CallExpression" ||
    node.callee.type !== "Identifier" ||
    node.callee.name !== "Boolean" ||
    node.arguments.length !== 1
  ) {
    return null;
  }
  const [argument] = node.arguments;
  return argument === undefined || argument.type === "SpreadElement" ? null : argument;
}

function collectBinaryConditionKey(
  node: ESTree.BinaryExpression | ESTree.PrivateInExpression,
  out: Set<string>,
): void {
  if (!EQUALITY_OPERATORS.has(node.operator)) return;
  const key =
    equalityKey({ subject: node.left, comparison: node.right }) ??
    equalityKey({ subject: node.right, comparison: node.left });
  if (key !== null) out.add(key);
}

function equalityKey({ subject, comparison }: { readonly subject: Node; readonly comparison: Node }): string | null {
  const path = expressionPath(subject);
  if (path === null) return null;
  const literal = unwrapExpression(comparison);
  if (literal.type === "Literal" && typeof literal.value === "boolean") return `flag:${path}`;
  const text = staticString(literal);
  return text !== null && text.length > 0 ? `eq:${path}:${JSON.stringify(text)}` : null;
}

function expressionPath(node: Node): string | null {
  const value = unwrapChain(node);
  if (value.type === "Identifier") return IGNORED_IDENTIFIERS.has(value.name) ? null : value.name;
  if (value.type === "ThisExpression") return "this";
  if (value.type !== "MemberExpression") return null;
  const property = getPropertyName(value);
  if (property === null || IGNORED_PROPERTIES.has(property)) return null;
  const objectPath = expressionPath(value.object);
  return objectPath === null ? null : `${objectPath}.${property}`;
}

function isAsChildEnabled(opening: ESTree.JSXOpeningElement): boolean {
  const attribute = findAttribute(opening, "asChild");
  if (attribute === undefined) return false;
  if (attribute.value === null) return true;
  if (attribute.value.type !== "JSXExpressionContainer") return false;
  const expression = attribute.value.expression;
  return expression.type !== "JSXEmptyExpression" && staticValue(expression)?.value !== false;
}

function findAttribute(opening: ESTree.JSXOpeningElement, name: string): ESTree.JSXAttribute | undefined {
  const attribute = opening.attributes.findLast(
    (entry) => entry.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && entry.name.name === name,
  );
  return attribute?.type === "JSXAttribute" ? attribute : undefined;
}

function localValue(source: SourceCode, identifier: Identifier): Node | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  const [definition] = variable.defs;
  if (definition?.type === "FunctionName") return definition.node;
  const declarator = definition?.type === "Variable" ? definition.node : null;
  return declarator?.type === "VariableDeclarator" && declarator.id.type === "Identifier" ? declarator.init : null;
}

function functionBody(node: Node): Node | null {
  if (
    node.type === "ArrowFunctionExpression" ||
    node.type === "FunctionExpression" ||
    node.type === "FunctionDeclaration"
  ) {
    return node.body;
  }
  return null;
}

function unwrapChain(node: Node): Node {
  let current = unwrapExpression(node);
  while (current.type === "ChainExpression") {
    current = unwrapExpression(current.expression);
  }
  return current;
}
