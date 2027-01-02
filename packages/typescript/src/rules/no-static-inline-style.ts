/**
 * @fileoverview no-static-inline-style — disallow static inline JSX style objects whose values can be expressed with CSS classes or tokens.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { localValue, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable } from "../utils/static-string.js";
import { staticPropertyKey } from "../utils/tailwind.js";

const NAME = "no-static-inline-style";

const STYLE_TYPE_RE = /^(?:const|(?:React\.)?CSSProperties)$/u;
const STYLE_VALUE_PATH_RE = /^(?:ConditionalExpression|LogicalExpression|TS(?:As|Satisfies|NonNull)Expression|JSXExpressionContainer)$/u;
const ARITHMETIC_OPS: ReadonlySet<string> = new Set(["+", "-", "*", "/", "%", "**"]);

function isStaticStyleExpression(node: Node, sourceCode: SourceCode): boolean {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "ObjectExpression") return isStaticStyleObject(expr, sourceCode);
  if (expr.type === "Identifier") {
    const style = styleConstant(expr, sourceCode);
    return style !== null && isStaticStyleObject(style, sourceCode);
  }
  if (expr.type === "LogicalExpression" && expr.operator === "&&") {
    return isStaticStyleExpression(expr.right, sourceCode);
  }
  if (expr.type === "ConditionalExpression") {
    const leftStatic = isStaticStyleExpression(expr.consequent, sourceCode);
    const rightStatic = isStaticStyleExpression(expr.alternate, sourceCode);
    return (
      (leftStatic && (rightStatic || isNullishOrFalsyStyle(expr.alternate))) ||
      (rightStatic && isNullishOrFalsyStyle(expr.consequent))
    );
  }
  return false;
}

/** The object of a private constant that is only used as a `style`. */
function styleConstant(identifier: Identifier, sourceCode: SourceCode): ESTree.ObjectExpression | null {
  let value = localValue(sourceCode, identifier);
  const declaration = value === null ? null : parentOf(value);
  if (value === null || declaration?.type !== "VariableDeclarator" || declaration.parent.parent?.type === "ExportNamedDeclaration") return null;
  const types = [declaration.id.typeAnnotation?.typeAnnotation];
  for (; value.type === "TSAsExpression" || value.type === "TSSatisfiesExpression"; value = value.expression) types.push(value.typeAnnotation);
  if (value.type !== "ObjectExpression" || types.some((type) => type != null && !STYLE_TYPE_RE.test(sourceCode.getText(type)))) return null;
  const references = findVariable(sourceCode.getScope(identifier), identifier.name)?.references ?? [];
  return references.every((reference) => reference.isWrite() || typeOnlyReference(reference) || isStyleValue(reference.identifier)) ? value : null;
}

function isStyleValue(identifier: Node): boolean {
  let node = parentOf(identifier);
  while (node !== null && STYLE_VALUE_PATH_RE.test(node.type)) node = parentOf(node);
  return node?.type === "JSXAttribute" && node.name.name === "style";
}

function isStaticStyleObject(node: ESTree.ObjectExpression, sourceCode: SourceCode): boolean {
  if (node.properties.length === 0) return false;
  let checkedProperties = 0;
  for (const entry of node.properties) {
    if (entry.type !== "Property") return false;
    const key = staticPropertyKey(entry.key, entry.computed);
    if (key === null) return false;
    if (key.startsWith("--")) continue;
    checkedProperties += 1;
    if (!isStaticStyleValue(entry.value, sourceCode, new Set())) return false;
  }
  return checkedProperties > 0;
}

function isStaticStyleValue(node: Node, sourceCode: SourceCode, seen: ReadonlySet<Node>): boolean {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "Literal") return typeof expr.value === "string" || typeof expr.value === "number";
  if (expr.type === "Identifier") return isStaticStyleIdentifier(expr, sourceCode, seen);
  if (expr.type === "TemplateLiteral") {
    return expr.expressions.every((item) => isStaticStyleValue(item, sourceCode, seen));
  }
  if (expr.type === "UnaryExpression") {
    return (expr.operator === "-" || expr.operator === "+") && isStaticNumericValue(expr.argument, sourceCode, seen);
  }
  if (expr.type === "BinaryExpression") return isStaticBinaryStyleValue(expr, sourceCode, seen);
  if (expr.type === "LogicalExpression" && expr.operator === "&&") {
    return isStaticStyleValue(expr.right, sourceCode, seen);
  }
  if (expr.type === "ConditionalExpression") return isStaticConditionalStyleValue(expr, sourceCode, seen);
  return false;
}

function isStaticStyleIdentifier(node: Identifier, sourceCode: SourceCode, seen: ReadonlySet<Node>): boolean {
  const init = localValue(sourceCode, node);
  if (init === null || seen.has(init)) return false;
  const next = new Set(seen);
  next.add(init);
  return isStaticStyleValue(init, sourceCode, next);
}

function isStaticBinaryStyleValue(
  expr: Extract<Node, { type: "BinaryExpression" }>,
  sourceCode: SourceCode,
  seen: ReadonlySet<Node>,
): boolean {
  if (!ARITHMETIC_OPS.has(expr.operator)) return false;
  if (expr.operator === "+") {
    return isStaticStyleValue(expr.left, sourceCode, seen) && isStaticStyleValue(expr.right, sourceCode, seen);
  }
  return isStaticNumericValue(expr.left, sourceCode, seen) && isStaticNumericValue(expr.right, sourceCode, seen);
}

function isStaticNumericValue(node: Node, sourceCode: SourceCode, seen: ReadonlySet<Node>): boolean {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "Literal") return typeof expr.value === "number";
  if (expr.type === "Identifier") {
    const init = localValue(sourceCode, expr);
    if (init === null || seen.has(init)) return false;
    const next = new Set(seen);
    next.add(init);
    return isStaticNumericValue(init, sourceCode, next);
  }
  if (expr.type === "UnaryExpression") {
    return (expr.operator === "-" || expr.operator === "+") && isStaticNumericValue(expr.argument, sourceCode, seen);
  }
  return expr.type === "BinaryExpression" && ARITHMETIC_OPS.has(expr.operator) &&
    isStaticNumericValue(expr.left, sourceCode, seen) && isStaticNumericValue(expr.right, sourceCode, seen);
}

function isStaticConditionalStyleValue(
  expr: ESTree.ConditionalExpression,
  sourceCode: SourceCode,
  seen: ReadonlySet<Node>,
): boolean {
  const leftStatic = isStaticStyleValue(expr.consequent, sourceCode, seen);
  const rightStatic = isStaticStyleValue(expr.alternate, sourceCode, seen);
  return (
    (leftStatic && (rightStatic || isNullishOrFalsyStyle(expr.alternate))) ||
    (rightStatic && isNullishOrFalsyStyle(expr.consequent))
  );
}

function isNullishOrFalsyStyle(node: Node): boolean {
  const expr = unwrapTypeAssertion(node);
  if (expr.type === "Identifier") return expr.name === "undefined";
  if (expr.type === "Literal") return expr.value === null || expr.value === false;
  return expr.type === "UnaryExpression" && expr.operator === "void";
}

function unwrapTypeAssertion(node: Node): Node {
  let expression: Node = node;
  while (expression.type === "TSAsExpression" || expression.type === "TSSatisfiesExpression") {
    expression = expression.expression;
  }
  return expression;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description:
        "Disallow static inline JSX style objects whose values can be expressed with CSS classes or tokens.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      staticInlineStyle:
        "Avoid static inline `style` object; use Tailwind utilities or CSS classes instead. Name an off-scale value such as `calc(85dvh - 180px)` as a theme token and use its utility. Inline styles are reserved for CSS custom properties and runtime-computed geometry.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) {
          return false;
        }
        return undefined;
      },
      "JSXAttribute[name.name='style']"(node: ESTree.JSXAttribute): void {
        if (node.value?.type !== "JSXExpressionContainer") return;
        if (isStaticStyleExpression(node.value.expression, context.sourceCode)) {
          context.report({ node, messageId: "staticInlineStyle" });
        }
      },
    };
  },
});
