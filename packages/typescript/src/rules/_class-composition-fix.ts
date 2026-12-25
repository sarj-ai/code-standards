/** @fileoverview _class-composition-fix — rewrite a string-built class name as arguments of an imported `cn(...)`. */

import type { FixFn } from "@oxlint/plugins";

import type { Node, SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { findVariable } from "../utils/static-string.js";
import { classTokens } from "../utils/tailwind.js";

const HELPER = "cn";
const STYLESHEET_RE = /\.(?:css|less|sass|scss)$/u;
// Next.js builds a class name from the file name (`text-module__hash__root`), or from the folder name for `index`.
// `cn` reads the text before the first dash as a Tailwind utility, and these utilities accept any value after it.
const CSS_MODULE_RE =
  /(?:^|\/)(?!(?:accent|bg|border|caret|decoration|divide|fill|font|from|index|outline|placeholder|ring|shadow|stroke|text|to|via)\.)\w+\.module\.(?:css|less|sass|scss)$/u;
const COMPARISON_RE = /^(?:[!=]==?|[<>]=?|in|instanceof)$/u;

/** One static run of class names, or one expression that yields whole class names. */
export type ClassPart = string | Node;

export interface ClassCompositionFix {
  /** Whether `cn` keeps every class: false when it could merge conflicting Tailwind utilities. */
  readonly keepsClasses: boolean;
  readonly fix: FixFn;
}

/** Build the fix when the file already imports `cn` and the expression has no comment to lose. */
export function classCompositionFix(
  sourceCode: Readonly<SourceCode>,
  expression: Node,
  parts: readonly ClassPart[],
): ClassCompositionFix | null {
  if (!importsHelper(expression, sourceCode) || sourceCode.getCommentsInside(expression).length > 0) return null;
  const texts = parts.filter((part) => typeof part === "string");
  const nodes = parts.filter((part) => typeof part !== "string");
  const values = nodes.map((node) => moduleClassCount(node, sourceCode));
  const plainClasses = texts.reduce((count, text) => count + classTokens(text).length, 0);
  const args = parts.map((part) => argumentText(part, sourceCode)).filter((text) => text !== "");
  return {
    // One plain class beside CSS-module classes has nothing to conflict with.
    keepsClasses: values.every((value) => value !== null) && plainClasses + values.reduce((sum, value) => sum + value, 0) <= 1,
    fix: (fixer) => fixer.replaceText(expression, `${HELPER}(${args.join(", ")})`),
  };
}

function importsHelper(expression: Node, sourceCode: Readonly<SourceCode>): boolean {
  const helper = findVariable(sourceCode.getScope(expression), HELPER)?.defs[0];
  return helper?.type === "ImportBinding" && helper.node.type === "ImportSpecifier" && helper.node.importKind !== "type" &&
    helper.parent?.type === "ImportDeclaration" && helper.parent.importKind !== "type" &&
    !STYLESHEET_RE.test(helper.parent.source.value);
}

function argumentText(part: ClassPart, sourceCode: Readonly<SourceCode>): string {
  if (typeof part === "string") {
    const classes = classTokens(part).join(" ");
    return classes === "" ? "" : JSON.stringify(classes);
  }
  const text = sourceCode.getText(part);
  return part.type === "SequenceExpression" ? `(${text})` : text;
}

/** Count the plain class names an expression can yield beside CSS-module classes; null when its value is unknown. */
function moduleClassCount(node: Node, sourceCode: Readonly<SourceCode>): number | null {
  const value = unwrapExpression(node);
  if (value.type === "Literal") return typeof value.value === "string" ? classTokens(value.value).length : null;
  if (value.type === "ConditionalExpression") {
    return sum(moduleClassCount(value.consequent, sourceCode), moduleClassCount(value.alternate, sourceCode));
  }
  if (value.type === "LogicalExpression") {
    const right = moduleClassCount(value.right, sourceCode);
    if (value.operator !== "&&") return sum(moduleClassCount(value.left, sourceCode), right);
    return isBoolean(value.left) ? right : null;
  }
  if (value.type !== "MemberExpression" || value.object.type !== "Identifier") return null;
  const definition = findVariable(sourceCode.getScope(value.object), value.object.name)?.defs[0];
  const source = definition?.type === "ImportBinding" ? definition.parent : null;
  return source?.type === "ImportDeclaration" && CSS_MODULE_RE.test(source.source.value) ? 0 : null;
}

/** Whether the value is a boolean: `cn` may not accept the type of any other `&&` operand. */
function isBoolean(node: Node): boolean {
  const value = unwrapExpression(node);
  return (value.type === "UnaryExpression" && value.operator === "!") ||
    (value.type === "BinaryExpression" && COMPARISON_RE.test(value.operator));
}

function sum(left: number | null, right: number | null): number | null {
  return left === null || right === null ? null : left + right;
}
