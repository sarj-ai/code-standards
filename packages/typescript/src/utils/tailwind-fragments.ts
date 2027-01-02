/**
 * @fileoverview tailwind-fragments — AST class-fragment extraction helpers for Tailwind rules inspecting JSX className and class compositors.
 */

import type { ESTree, Node, ObjectPropertyNode, SourceCode } from "../types.js";
import { unwrapExpression } from "./ast.js";
import { enclosingFunction } from "./stable-value-binding.js";
import { TAILWIND_CLASS_FUNCTIONS } from "./tailwind.js";

export { classTokens, tailwindBase, tailwindVariantPrefix } from "./tailwind.js";

const VARIANT_FACTORY_FNS: ReadonlySet<string> = new Set(["cva", "tv"]);
const VARIANT_SKIP_KEYS: ReadonlySet<string> = new Set(["defaultVariants"]);
const JSX_ENTITY_RE = /&(?:#(?:[xX][\dA-Fa-f]+|\d+)|[A-Za-z][\dA-Za-z]*);/u;
const CLASS_TOKEN_RE = /\S+/gu;

export interface ClassFragment {
  readonly node: Node;
  readonly value: string;
}

export function collectClassFragments(
  node: Node | null | undefined,
  objectKeys = false,
): readonly ClassFragment[] {
  const out: ClassFragment[] = [];
  collectInto(node, objectKeys, out);
  return out;
}

export function isClassFnCall(node: ESTree.CallExpression): boolean {
  return node.callee.type === "Identifier" && TAILWIND_CLASS_FUNCTIONS.has(node.callee.name);
}

export function isNestedInsideClassContext(node: ESTree.CallExpression): boolean {
  let current: Node | null | undefined = node.parent;
  while (current != null) {
    const inClassNameAttr =
      current.type === "JSXAttribute" &&
      current.name.type === "JSXIdentifier" &&
      current.name.name === "className";
    if (inClassNameAttr || (current.type === "CallExpression" && isClassFnCall(current)))
      return true;
    current = current.parent;
  }
  return false;
}

export function effectiveClassNameAttribute(
  node: ESTree.JSXOpeningElement,
): ESTree.JSXAttribute | null {
  const attribute = node.attributes.findLast(
    (entry) =>
      (entry.type === "JSXSpreadAttribute" && !isRestWithoutClassName(entry.argument)) ||
      (entry.type === "JSXAttribute" &&
        entry.name.type === "JSXIdentifier" &&
        entry.name.name === "className"),
  );
  return attribute?.type === "JSXAttribute" ? attribute : null;
}

/** `function C({ className, ...props })`: spreading `props` cannot override className. */
function isRestWithoutClassName(argument: Node): boolean {
  if (argument.type !== "Identifier") return false;
  const [parameter] = enclosingFunction(argument)?.params ?? [];
  return (
    parameter?.type === "ObjectPattern" &&
    parameter.properties.some(
      (property) =>
        property.type === "RestElement" &&
        property.argument.type === "Identifier" &&
        property.argument.name === argument.name,
    ) &&
    parameter.properties.some(
      (property) =>
        property.type === "Property" &&
        !property.computed &&
        property.key.type === "Identifier" &&
        property.key.name === "className",
    )
  );
}

export function isDirectlyReplaceableString(
  node: Node,
  value: string,
  source: SourceCode,
): boolean {
  if (
    (node.type !== "Literal" && node.type !== "TemplateLiteral") ||
    (node.type === "Literal" && node.parent?.type === "JSXAttribute" && JSX_ENTITY_RE.test(value))
  )
    return false;
  const raw = source.getText(node);
  return ["'", '"', "`"].includes(raw[0] ?? "") && raw.slice(1, -1) === value;
}

/** Whether the first or last class token of a template quasi is glued directly to an adjacent `${...}` expression. */
export function templateQuasiBoundaryLocks(
  node: Node,
  value: string,
): { readonly lockFirst: boolean; readonly lockLast: boolean } {
  if (node.type !== "TemplateElement" || node.parent.type !== "TemplateLiteral") {
    return { lockFirst: false, lockLast: false };
  }
  const index = node.parent.quasis.indexOf(node);
  return {
    lockFirst: index > 0 && !/^\s/u.test(value),
    lockLast: !node.tail && !/\s$/u.test(value),
  };
}

/** Build the replacement source text for a static string literal, no-expression template literal, or unescaped template quasi. */
export function replaceClassFragmentSource(
  node: Node,
  value: string,
  updated: string,
  source: SourceCode,
): string | null {
  if (isDirectlyReplaceableString(node, value, source)) {
    const raw = source.getText(node);
    return `${raw.slice(0, 1)}${updated}${raw.slice(-1)}`;
  }
  if (node.type === "TemplateElement" && node.value.raw === node.value.cooked) {
    const raw = source.getText(node);
    const open = raw.slice(0, 1);
    const close = node.tail ? raw.slice(-1) : raw.slice(-2);
    if (
      (open === "`" || open === "}") &&
      (close === "`" || close === "${") &&
      raw.slice(1, raw.length - close.length) === value
    ) {
      return `${open}${updated}${close}`;
    }
  }
  return null;
}

/** Split class text into tokens while preserving exact whitespace gaps between them. */
export function tokenizeClassTextWithGaps(
  value: string,
): { readonly rawTokens: readonly string[]; readonly gaps: readonly string[] } | null {
  const rawTokens: string[] = [];
  const gaps: string[] = [];
  let cursor = 0;
  for (const match of value.matchAll(CLASS_TOKEN_RE)) {
    const start = match.index;
    const raw = match[0];
    gaps.push(value.slice(cursor, start));
    rawTokens.push(raw);
    cursor = start + raw.length;
  }
  gaps.push(value.slice(cursor));
  return rawTokens.length === 0 ? null : { rawTokens, gaps };
}

/** Rebuild class text from tokens and their preserved whitespace gaps. */
export function rebuildClassText(tokens: readonly string[], gaps: readonly string[]): string {
  let out = gaps[0] ?? "";
  for (let index = 0; index < tokens.length; index += 1) {
    out += (tokens[index] ?? "") + (gaps[index + 1] ?? "");
  }
  return out;
}

function collectInto(
  rawNode: Node | null | undefined,
  objectKeys: boolean,
  out: ClassFragment[],
): void {
  if (rawNode == null) return;
  const node = unwrapExpression(rawNode);
  switch (node.type) {
    case "JSXExpressionContainer":
      if (node.expression.type !== "JSXEmptyExpression")
        collectInto(node.expression, objectKeys, out);
      break;
    case "Literal":
      if (typeof node.value === "string") out.push({ node, value: node.value });
      break;
    case "TemplateLiteral":
      collectTemplateFragments(node, objectKeys, out);
      break;
    case "ArrayExpression":
      collectArrayFragments(node, objectKeys, out);
      break;
    case "ObjectExpression":
      collectObjectFragments(node, objectKeys, out);
      break;
    case "ConditionalExpression":
      collectInto(node.consequent, objectKeys, out);
      collectInto(node.alternate, objectKeys, out);
      break;
    case "LogicalExpression":
      if (node.operator === "||" || node.operator === "??") collectInto(node.left, objectKeys, out);
      collectInto(node.right, objectKeys, out);
      break;
    case "CallExpression":
      collectCallFragments(node, out);
      break;
    default:
      break;
  }
}

function collectArrayFragments(
  node: ESTree.ArrayExpression,
  objectKeys: boolean,
  out: ClassFragment[],
): void {
  for (const element of node.elements) {
    if (element !== null && element.type !== "SpreadElement") collectInto(element, objectKeys, out);
  }
}

function collectCallFragments(node: ESTree.CallExpression, out: ClassFragment[]): void {
  if (!isClassFnCall(node) || node.callee.type !== "Identifier") return;
  const argObjectKeys = !VARIANT_FACTORY_FNS.has(node.callee.name);
  for (const arg of node.arguments) {
    if (arg.type !== "SpreadElement") collectInto(arg, argObjectKeys, out);
  }
}

function collectTemplateFragments(
  node: ESTree.TemplateLiteral,
  objectKeys: boolean,
  out: ClassFragment[],
): void {
  if (node.expressions.length === 0) {
    const cooked = node.quasis[0]?.value.cooked;
    if (cooked != null) out.push({ node, value: cooked });
    return;
  }
  for (const quasi of node.quasis) {
    if (quasi.value.cooked !== undefined && quasi.value.cooked !== null)
      out.push({ node: quasi, value: quasi.value.cooked });
  }
  node.expressions.forEach((expression, index) => {
    const before = node.quasis[index]?.value.cooked ?? "";
    const after = node.quasis[index + 1]?.value.cooked ?? "";
    const boundedBefore = /\s$/u.test(before) || (index === 0 && before === "");
    const boundedAfter =
      /^\s/u.test(after) || (index + 1 === node.quasis.length - 1 && after === "");
    if (
      boundedBefore &&
      boundedAfter &&
      (expression.type === "ConditionalExpression" ||
        expression.type === "LogicalExpression" ||
        expression.type === "CallExpression")
    )
      collectInto(expression, objectKeys, out);
  });
}

function collectObjectFragments(
  node: ESTree.ObjectExpression,
  objectKeys: boolean,
  out: ClassFragment[],
): void {
  for (const property of node.properties) {
    if (property.type !== "Property") continue;
    if (objectKeys) {
      if (property.value.type === "Literal" && !property.value.value && !("regex" in property.value))
        continue;
      if (
        !property.computed &&
        property.key.type === "Literal" &&
        typeof property.key.value === "string"
      )
        out.push({ node: property.key, value: property.key.value });
    } else {
      const name = propertyKeyName(property.key);
      if (name !== null && VARIANT_SKIP_KEYS.has(name)) continue;
      collectInto(property.value, false, out);
    }
  }
}

function propertyKeyName(key: ObjectPropertyNode["key"]): string | null {
  if (key.type === "Identifier") return key.name;
  if (key.type === "Literal" && typeof key.value === "string") return key.value;
  return null;
}
