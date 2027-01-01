/**
 * @fileoverview no-static-motion-click-handler — require keyboard access or semantic controls on clickable static motion elements.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { attributeText, hasHiddenAncestor, isHidden } from "../utils/jsx-accessibility.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";
import { effectiveAttribute } from "./_web-jsx.js";

const NAME = "no-static-motion-click-handler";
const MOTION_NAMESPACE = /^(?:motion|m)$/u;
const MOTION_MODULE = /^(?:framer-motion|motion)(?:\/|$)/u;
const PRESENTATIONAL_ROLES: ReadonlySet<string> = new Set(["presentation", "none"]);
const INTERACTIVE_TAGS: ReadonlySet<string> = new Set([
  "a",
  "area",
  "audio",
  "button",
  "details",
  "dialog",
  "input",
  "label",
  "option",
  "select",
  "summary",
  "textarea",
  "video",
]);

type ClickHandlerFn = ESTree.ArrowFunctionExpression | ESTree.Function;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Require keyboard access or semantic controls on clickable static motion elements.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      clickableStatic:
        'Clickable `<{{tag}}>` is unreachable by keyboard and lacks interactive semantics. Use a native element such as `<motion.button type="button">`, or add a keyboard handler (`onKeyDown`) with an appropriate role and focusability.',
      emptyBackdrop:
        'Clickable `<{{tag}} />` has no keyboard handler. If it is a visual click-outside backdrop alongside Escape or close controls, add `aria-hidden="true"` (or `role="presentation"`); otherwise use a native interactive element such as `<motion.button type="button">`.',
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        const { text } = context.sourceCode;
        if (
          !/\bonClick\b/u.test(text) ||
          !/\b(?:motion|m)\s*\./u.test(text) ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)
        ) {
          return false;
        }
      },
      JSXElement(node: ESTree.JSXElement): void {
        const opening = node.openingElement;
        const tag = motionTagName(opening, context.sourceCode);
        if (tag === null || opening.attributes.some((attribute) => attribute.type === "JSXSpreadAttribute")) {
          return;
        }
        const clickExpr = handlerExpression(opening, ["onClick"]);
        if (
          clickExpr === null ||
          handlerExpression(opening, ["onKeyDown", "onKeyUp", "onKeyPress"]) !== null ||
          isHidden(opening, context.sourceCode) ||
          hasHiddenAncestor(node, context.sourceCode)
        ) {
          return;
        }
        const role = attributeText(opening, "role")?.trim().toLowerCase();
        if (
          (role !== undefined && PRESENTATIONAL_ROLES.has(role)) ||
          isStopPropagationOnly(clickExpr) ||
          isSelfTargetBackdropHandler(clickExpr) ||
          node.children.some((child) => containsStopPropagationChild(child))
        ) {
          return;
        }

        context.report({
          node: opening,
          messageId: isEmptyElement(node) ? "emptyBackdrop" : "clickableStatic",
          data: { tag },
        });
      },
    };
  },
});

function motionTagName(opening: ESTree.JSXOpeningElement, source: SourceCode): string | null {
  const { name } = opening;
  if (
    name.type !== "JSXMemberExpression" ||
    name.object.type !== "JSXIdentifier" ||
    !MOTION_NAMESPACE.test(name.object.name) ||
    !/^[a-z]/u.test(name.property.name) ||
    INTERACTIVE_TAGS.has(name.property.name)
  ) {
    return null;
  }
  const variable = findVariable(source.getScope(name.object), name.object.name);
  if (variable !== null && variable.defs.length > 0) {
    const importedFromMotion = variable.defs.every((definition) => {
      if (definition.type !== "ImportBinding") return false;
      const declaration = parentOf(definition.node);
      return (
        declaration?.type === "ImportDeclaration" &&
        typeof declaration.source.value === "string" &&
        MOTION_MODULE.test(declaration.source.value)
      );
    });
    if (!importedFromMotion) return null;
  }
  return `${name.object.name}.${name.property.name}`;
}

function handlerExpression(opening: ESTree.JSXOpeningElement, names: readonly string[]): Node | null {
  const attribute = effectiveAttribute(opening, names);
  if (attribute?.type !== "JSXAttribute" || attribute.value?.type !== "JSXExpressionContainer") {
    return null;
  }
  const expression = unwrapExpression(attribute.value.expression);
  return isNullishOrFalse(expression) ? null : expression;
}

function isNullishOrFalse(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "JSXEmptyExpression") return true;
  if (value.type === "Literal") return value.value === null || value.value === false;
  if (value.type === "Identifier") return value.name === "undefined";
  return (
    value.type === "UnaryExpression" &&
    value.operator === "void" &&
    value.argument.type === "Literal" &&
    value.argument.value === 0
  );
}

function isStopPropagationOnly(expr: Node): boolean {
  const fn = unwrapExpression(expr);
  if (fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") return false;
  const param = firstParamName(fn);
  if (param === null) return false;
  let bodyExpr = singleStatementExpression(fn);
  if (bodyExpr?.type === "ChainExpression") bodyExpr = bodyExpr.expression;
  if (bodyExpr?.type !== "CallExpression" || bodyExpr.arguments.length !== 0) return false;
  return isMemberProperty(bodyExpr.callee, param, "stopPropagation");
}

function isSelfTargetBackdropHandler(expr: Node): boolean {
  const fn = unwrapExpression(expr);
  if (fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") return false;
  const param = firstParamName(fn);
  if (param === null) return false;
  const single = singleStatementExpression(fn);
  if (single?.type === "LogicalExpression" && single.operator === "&&") {
    return isTargetComparison(single.left, param, true);
  }
  if (fn.body === null || fn.body.type !== "BlockStatement") return false;
  const [first, second] = fn.body.body;
  if (first?.type !== "IfStatement" || first.alternate !== null) return false;
  if (second === undefined) return isTargetComparison(first.test, param, true);
  return isReturnOnly(first.consequent) && isTargetComparison(first.test, param, false);
}

function isTargetComparison(node: Node, param: string, equal: boolean): boolean {
  const expr = unwrapExpression(node);
  if (expr.type !== "BinaryExpression") return false;
  const matchesOp = equal
    ? expr.operator === "===" || expr.operator === "=="
    : expr.operator === "!==" || expr.operator === "!=";
  if (!matchesOp) return false;
  return (
    (isMemberProperty(expr.left, param, "target") &&
      isMemberProperty(expr.right, param, "currentTarget")) ||
    (isMemberProperty(expr.left, param, "currentTarget") &&
      isMemberProperty(expr.right, param, "target"))
  );
}

function isReturnOnly(statement: ESTree.Statement): boolean {
  if (statement.type === "ReturnStatement") return true;
  if (statement.type !== "BlockStatement") return false;
  const [only, extra] = statement.body;
  return only?.type === "ReturnStatement" && extra === undefined;
}

function firstParamName(fn: ClickHandlerFn): string | null {
  const [first] = fn.params;
  return first?.type === "Identifier" ? first.name : null;
}

function singleStatementExpression(fn: ClickHandlerFn): Node | null {
  if (fn.body === null) return null;
  if (fn.body.type !== "BlockStatement") return unwrapExpression(fn.body);
  const [only, extra] = fn.body.body;
  return only?.type === "ExpressionStatement" && extra === undefined
    ? unwrapExpression(only.expression)
    : null;
}

function isMemberProperty(node: Node, objectName: string, propertyName: string): boolean {
  const expr = unwrapExpression(node);
  return (
    expr.type === "MemberExpression" &&
    !expr.computed &&
    expr.object.type === "Identifier" &&
    expr.object.name === objectName &&
    expr.property.type === "Identifier" &&
    expr.property.name === propertyName
  );
}

function containsStopPropagationChild(node: Node): boolean {
  const current = unwrapExpression(node);
  if (current.type === "JSXElement") {
    const clickExpr = handlerExpression(current.openingElement, ["onClick"]);
    if (clickExpr !== null && isStopPropagationOnly(clickExpr)) return true;
    return current.children.some((child) => containsStopPropagationChild(child));
  }
  if (current.type === "JSXFragment") {
    return current.children.some((child) => containsStopPropagationChild(child));
  }
  if (current.type === "JSXExpressionContainer") {
    return containsStopPropagationChild(current.expression);
  }
  if (current.type === "LogicalExpression") {
    return containsStopPropagationChild(current.left) || containsStopPropagationChild(current.right);
  }
  if (current.type === "ConditionalExpression") {
    return (
      containsStopPropagationChild(current.consequent) ||
      containsStopPropagationChild(current.alternate)
    );
  }
  return false;
}

function isEmptyElement(node: ESTree.JSXElement): boolean {
  if (node.openingElement.selfClosing) return true;
  return node.children.every(
    (child) =>
      (child.type === "JSXText" && child.value.trim() === "") ||
      (child.type === "JSXExpressionContainer" && child.expression.type === "JSXEmptyExpression"),
  );
}
