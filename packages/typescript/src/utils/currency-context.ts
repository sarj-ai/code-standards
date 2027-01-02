/**
 * @fileoverview currency-context — recognise a currency sign, ISO code, Arabic word or currency expression directly beside a displayed expression.
 */

import type { ESTree, Identifier, Node, SourceCode, TsVariable } from "../types.js";
import { isWrittenOrDeleted, outerExpression, parentOf, unwrapChain, unwrapExpression } from "./ast.js";
import { isFrontendSource } from "./is-frontend-source.js";
import { hasNodeRuntimeProof, isGeneratedFile, isScriptFile, isStoryFile, isTestFile } from "./paths.js";
import { enclosingFunction, stableValueBinding, typeOnlyReference } from "./stable-value-binding.js";
import { findVariable, getPropertyName, leadingText, staticString } from "./static-string.js";

const CODE = "(?:SAR|USD|EUR|GBP|AED|KWD|BHD|QAR|OMR|EGP|JOD)";
const CURRENCY_BEFORE = new RegExp(String.raw`(?:[$€£¥₹﷼⃁]|(?<![\p{L}\p{N}_/])${CODE})\s*$`, "u");
// A trailing `$` usually starts the next amount, as in `${low}–$${high}`.
const CURRENCY_AFTER = new RegExp(String.raw`^\s*(?:[€﷼⃁]|(?:${CODE}|ريال|ر\.س|دولار)(?![\p{L}\p{N}_]))`, "u");
// Currency text inside a dynamic expression placed before an amount.
const EXPR_CURRENCY_BEFORE = new RegExp(String.raw`(?:[$€£¥₹﷼⃁]|(?<![\p{L}\p{N}_/])(?:${CODE}|ريال|ر\.س|دولار)(?![\p{L}\p{N}_]))\s*$`, "u");
const CURRENCY_NAME = /^(?:currency|currencyCode|currencySymbol)$/u;
// `$1.2M` is scaled for a reader already.
const SCALE_AFTER = /^\s*(?:[KMBT]|bn|mn|mm|million|billion|trillion|thousand|ألف|مليون|مليار)(?![\p{L}\p{N}_])/iu;
// `1 USD = 3.7500 SAR`, `1 ر.س = SAR 3.7500` and `EUR/USD 1.08` state rates; `Total = SAR 3.75` is an amount.
const RATE_BEFORE_NUMBER = /=\s*$/u;
const RATE_BEFORE_CURRENCY = /(?:^|(?<![\p{N}.,])1(?:\.0+)?\s*[\p{L}.$€£¥₹﷼⃁]*)\s*=\s*\S+\s*$/u;
const RATE_BEFORE_EXPR = /(?:^|(?<![\p{N}.,])1(?:\.0+)?\s*[\p{L}.$€£¥₹﷼⃁]*)\s*=\s*$|\/$/u;
const MAX_EXPR_DEPTH = 6;

export const MENTIONS_CURRENCY = new RegExp(String.raw`[$€£¥₹﷼⃁]|${CODE}|ريال|ر\.س|دولار|\bcurrency(?:Code|Symbol)?\b`, "u");

export type CurrencyPosition = "before" | "after";

type ExpressionMatchMode = CurrencyPosition | "scale";

export interface Surroundings {
  readonly before: string;
  readonly after: string;
  readonly beforeExpr?: Node | null;
  readonly afterExpr?: Node | null;
  readonly beforeExprContext?: string;
}

interface AdjacentEdge {
  readonly text: string;
  readonly expr: Node | null;
  readonly context: string;
}

interface LeftEdge extends AdjacentEdge {
  readonly openLeft: boolean;
}

interface RightEdge {
  readonly text: string;
  readonly expr: Node | null;
}

type LocalBinding =
  | { readonly kind: "value"; readonly node: Node }
  | { readonly kind: "mutable"; readonly init: Node | null }
  | { readonly kind: "external" };

const EMPTY_LEFT: LeftEdge = { text: "", expr: null, context: "", openLeft: false };
const EMPTY_RIGHT: RightEdge = { text: "", expr: null };

export function isCurrencyFrontendFile(
  context: { readonly filename: string; readonly cwd: string; readonly sourceCode: SourceCode },
): boolean {
  const source = context.sourceCode;
  const file = { filename: context.filename, cwd: context.cwd };
  return !isTestFile(file) && !isStoryFile(file) && !isScriptFile(file) && !isGeneratedFile(file, source.text) &&
    !hasNodeRuntimeProof(source) && isFrontendSource(context);
}

/** The outermost expression whose shown value can be this node's own text. */
export function shownExpression(target: Node): Node {
  let node = outerExpression(target);
  for (;;) {
    const parent = parentOf(node);
    const passesThrough = parent?.type === "ChainExpression" || parent?.type === "LogicalExpression" ||
      (parent?.type === "ConditionalExpression" && parent.test !== node);
    if (parent === null || !passesThrough) return node;
    node = outerExpression(parent);
  }
}

/** The fixed text and adjacent expressions on both sides of an expression in a template, concatenation or JSX children. */
export function surroundings(node: Node): Surroundings | null {
  const parent = parentOf(node);
  if (parent?.type === "TemplateLiteral") {
    return templateSurroundings(node, parent);
  }
  if (parent?.type === "BinaryExpression" && parent.operator === "+") {
    return concatSurroundings(node, parent);
  }
  if (parent?.type !== "JSXExpressionContainer") return null;
  const element = parentOf(parent);
  if (element?.type !== "JSXElement" && element?.type !== "JSXFragment") return null;
  const index = element.children.findIndex((child) => child === parent);
  const left = nearestJsxSibling(element.children.slice(0, index).reverse(), true);
  const right = nearestJsxSibling(element.children.slice(index + 1), false);
  return {
    before: left.text,
    after: right.text,
    beforeExpr: left.expr,
    afterExpr: right.expr,
    beforeExprContext: left.context,
  };
}

export function currencyPosition(text: Surroundings, source?: SourceCode): CurrencyPosition | null {
  const { before, after, beforeExpr, afterExpr, beforeExprContext } = text;
  const scaled = SCALE_AFTER.test(after) ||
    (source !== undefined && afterExpr != null && after.trim() === "" &&
      expressionMatches(source, afterExpr, "scale", new Set(), 0));
  if (CURRENCY_BEFORE.test(before)) return !scaled && !RATE_BEFORE_CURRENCY.test(before) ? "before" : null;
  if (CURRENCY_AFTER.test(after) && !RATE_BEFORE_NUMBER.test(before)) return "after";
  if (source === undefined) return null;
  if (beforeExpr != null && before.trim() === "" && !scaled &&
    !RATE_BEFORE_EXPR.test(beforeExprContext ?? "") &&
    expressionMatches(source, beforeExpr, "before", new Set(), 0)) {
    return "before";
  }
  if (afterExpr != null && after.trim() === "" && !RATE_BEFORE_NUMBER.test(before) &&
    expressionMatches(source, afterExpr, "after", new Set(), 0)) {
    return "after";
  }
  return null;
}

export function showsMoney(text: Surroundings, source?: SourceCode): boolean {
  return currencyPosition(text, source) !== null;
}

function templateSurroundings(node: Node, parent: ESTree.TemplateLiteral): Surroundings {
  const index = parent.expressions.findIndex((expression) => expression === node);
  const before = parent.quasis[index]?.value.cooked ?? "";
  const after = parent.quasis[index + 1]?.value.cooked ?? "";
  const beforeExpr = before.trim() === "" && index > 0 ? (parent.expressions[index - 1] ?? null) : null;
  const afterExpr = after.trim() === "" && index + 1 < parent.expressions.length ? (parent.expressions[index + 1] ?? null) : null;
  const beforeExprContext = beforeExpr !== null ? (parent.quasis[index - 1]?.value.cooked ?? "") : "";
  return { before, after, beforeExpr, afterExpr, beforeExprContext };
}

function concatSurroundings(node: Node, parent: Node & { readonly left: Node; readonly right: Node }): Surroundings {
  const leftEdge = parent.left === node
    ? extractEnclosingLeft(parent)
    : extractLeftConcat(parent.left, 0);
  const rightEdge = parent.left === node
    ? extractRightConcat(parent.right, 0)
    : extractEnclosingRight(parent);
  return {
    before: leftEdge.text,
    after: rightEdge.text,
    beforeExpr: leftEdge.expr,
    afterExpr: rightEdge.expr,
    beforeExprContext: leftEdge.context,
  };
}

function extractEnclosingLeft(parent: Node): LeftEdge {
  const enclosingLeft = enclosingRightBranchLeftOperand(parent);
  return enclosingLeft === null ? EMPTY_LEFT : extractLeftConcat(enclosingLeft, 0);
}

function extractEnclosingRight(parent: Node): RightEdge {
  const enclosingRight = enclosingLeftBranchRightOperand(parent);
  return enclosingRight === null ? EMPTY_RIGHT : extractRightConcat(enclosingRight, 0);
}

function enclosingRightBranchLeftOperand(start: Node): Node | null {
  let current = outerExpression(start);
  let outer = parentOf(current);
  while (outer?.type === "BinaryExpression" && outer.operator === "+" && outer.left === current) {
    current = outerExpression(outer);
    outer = parentOf(current);
  }
  return outer?.type === "BinaryExpression" && outer.operator === "+" && outer.right === current ? outer.left : null;
}

function enclosingLeftBranchRightOperand(start: Node): Node | null {
  let current = outerExpression(start);
  let outer = parentOf(current);
  while (outer?.type === "BinaryExpression" && outer.operator === "+" && outer.right === current) {
    current = outerExpression(outer);
    outer = parentOf(current);
  }
  return outer?.type === "BinaryExpression" && outer.operator === "+" && outer.left === current ? outer.right : null;
}

function extractLeftConcat(node: Node, depth: number): LeftEdge {
  if (depth > MAX_EXPR_DEPTH) return EMPTY_LEFT;
  const edge = extractLeftOperand(node, depth);
  if (!edge.openLeft) return edge;
  const outer = parentOf(outerExpression(node));
  const prevLeft = outer === null ? null : enclosingRightBranchLeftOperand(outer);
  if (prevLeft === null) return edge;
  if (edge.expr === null && edge.text.trim() === "") {
    const prev = extractLeftConcat(prevLeft, depth + 1);
    return { text: prev.text + edge.text, expr: prev.expr, context: prev.context, openLeft: prev.openLeft };
  }
  const prefix = trailingTextWithEnclosing(prevLeft, depth + 1);
  if (edge.expr === null) return { text: prefix + edge.text, expr: null, context: "", openLeft: false };
  return { text: edge.text, expr: edge.expr, context: prefix + edge.context, openLeft: false };
}

function extractLeftOperand(node: Node, depth: number): LeftEdge {
  if (depth > MAX_EXPR_DEPTH) return EMPTY_LEFT;
  const value = unwrapExpression(node);
  const literal = staticString(value);
  if (literal !== null) return { text: literal, expr: null, context: "", openLeft: true };
  if (value.type === "TemplateLiteral") {
    const tail = value.quasis.at(-1)?.value.cooked ?? "";
    if (tail.trim() === "" && value.expressions.length > 0) {
      const expr = value.expressions.at(-1) ?? null;
      const context = value.quasis.at(-2)?.value.cooked ?? "";
      return { text: tail, expr, context, openLeft: value.expressions.length === 1 };
    }
    return { text: tail, expr: null, context: "", openLeft: value.expressions.length === 0 };
  }
  if (value.type === "BinaryExpression" && value.operator === "+") return extractLeftConcatBinary(value, depth);
  return { text: "", expr: value, context: "", openLeft: true };
}

function extractLeftConcatBinary(value: Node & { readonly left: Node; readonly right: Node }, depth: number): LeftEdge {
  const right = extractLeftOperand(value.right, depth + 1);
  if (right.expr === null && right.text.trim() === "") {
    const left = extractLeftOperand(value.left, depth + 1);
    return { text: left.text + right.text, expr: left.expr, context: left.context, openLeft: left.openLeft };
  }
  if (!right.openLeft) return right;
  const leftStatic = pureStaticText(value.left, depth + 1);
  const prefix = leftStatic ?? trailingText(value.left, depth + 1);
  if (right.expr === null) return { text: prefix + right.text, expr: null, context: "", openLeft: leftStatic !== null };
  return { text: right.text, expr: right.expr, context: prefix + right.context, openLeft: leftStatic !== null };
}

function extractRightConcat(node: Node, depth: number): RightEdge {
  if (depth > MAX_EXPR_DEPTH) return EMPTY_RIGHT;
  const edge = extractRightOperand(node, depth);
  if (edge.expr !== null || edge.text.trim() !== "") return edge;
  const outer = parentOf(outerExpression(node));
  const nextRight = outer === null ? null : enclosingLeftBranchRightOperand(outer);
  if (nextRight === null) return edge;
  const continuation = extractRightConcat(nextRight, depth + 1);
  return { text: edge.text + continuation.text, expr: continuation.expr };
}

function extractRightOperand(node: Node, depth: number): RightEdge {
  if (depth > MAX_EXPR_DEPTH) return EMPTY_RIGHT;
  const value = unwrapExpression(node);
  const literal = staticString(value);
  if (literal !== null) return { text: literal, expr: null };
  if (value.type === "TemplateLiteral") {
    const lead = leadingText(value);
    return lead.trim() !== "" ? { text: lead, expr: null } : { text: lead, expr: value.expressions[0] ?? null };
  }
  if (value.type === "BinaryExpression" && value.operator === "+") {
    const left = extractRightOperand(value.left, depth + 1);
    if (left.expr !== null || left.text.trim() !== "") return left;
    const right = extractRightOperand(value.right, depth + 1);
    return { text: left.text + right.text, expr: right.expr };
  }
  return { text: "", expr: value };
}

function pureStaticText(node: Node, depth: number): string | null {
  if (depth > MAX_EXPR_DEPTH) return null;
  const value = unwrapExpression(node);
  const literal = staticString(value);
  if (literal !== null) return literal;
  if (value.type === "BinaryExpression" && value.operator === "+") {
    const left = pureStaticText(value.left, depth + 1);
    const right = pureStaticText(value.right, depth + 1);
    return left !== null && right !== null ? left + right : null;
  }
  return null;
}

function trailingText(node: Node, depth: number): string {
  if (depth > MAX_EXPR_DEPTH) return "";
  const value = unwrapExpression(node);
  if (value.type === "TemplateLiteral") return value.quasis.at(-1)?.value.cooked ?? "";
  if (value.type === "BinaryExpression" && value.operator === "+") {
    const right = pureStaticText(value.right, depth + 1);
    return right === null ? trailingText(value.right, depth + 1) : trailingText(value.left, depth + 1) + right;
  }
  return staticString(value) ?? "";
}

function trailingTextWithEnclosing(node: Node, depth: number): string {
  if (depth > MAX_EXPR_DEPTH) return "";
  const pure = pureStaticText(node, depth);
  if (pure === null) return trailingText(node, depth);
  const outer = parentOf(outerExpression(node));
  const prevLeft = outer === null ? null : enclosingRightBranchLeftOperand(outer);
  return prevLeft === null ? pure : trailingTextWithEnclosing(prevLeft, depth + 1) + pure;
}

function nearestJsxSibling(siblings: readonly Node[], prepend: boolean): AdjacentEdge {
  let whitespace = "";
  for (let index = 0; index < siblings.length; index += 1) {
    const sibling = siblings[index];
    if (sibling === undefined || isJsxEmptyContainer(sibling)) continue;
    const chunk = jsxStaticChunk(sibling);
    if (chunk !== null) {
      if (chunk.trim() === "") {
        whitespace = prepend ? chunk + whitespace : whitespace + chunk;
        continue;
      }
      const restText = collectJsxStaticText(siblings.slice(index + 1), prepend);
      const text = prepend ? restText + chunk + whitespace : whitespace + chunk + restText;
      return { text, expr: null, context: "" };
    }
    if (sibling.type !== "JSXExpressionContainer" || sibling.expression.type === "JSXEmptyExpression") {
      return { text: whitespace, expr: null, context: "" };
    }
    return { text: whitespace, expr: sibling.expression, context: collectJsxStaticText(siblings.slice(index + 1), prepend) };
  }
  return { text: whitespace, expr: null, context: "" };
}

function isJsxEmptyContainer(sibling: Node): boolean {
  return sibling.type === "JSXExpressionContainer" && sibling.expression.type === "JSXEmptyExpression";
}

function jsxStaticChunk(sibling: Node): string | null {
  if (sibling.type === "JSXText") return normalizeJsxText(sibling.value);
  if (sibling.type !== "JSXExpressionContainer" || sibling.expression.type === "JSXEmptyExpression") return null;
  return staticString(sibling.expression);
}

function normalizeJsxText(raw: string): string {
  if (!/[\r\n]/u.test(raw)) return raw;
  const lines = raw.split(/\r\n|\n|\r/u);
  const parts: string[] = [];
  for (let index = 0; index < lines.length; index += 1) {
    let line = lines[index] ?? "";
    if (index > 0) line = line.trimStart();
    if (index < lines.length - 1) line = line.trimEnd();
    if (line !== "") parts.push(line);
  }
  return parts.join(" ");
}

function collectJsxStaticText(siblings: readonly Node[], prepend: boolean): string {
  let combined = "";
  for (const sibling of siblings) {
    if (isJsxEmptyContainer(sibling)) continue;
    const chunk = jsxStaticChunk(sibling);
    if (chunk === null) break;
    combined = prepend ? chunk + combined : combined + chunk;
  }
  return combined;
}

function expressionMatches(
  source: SourceCode,
  node: Node,
  mode: ExpressionMatchMode,
  seen: Set<Node>,
  depth: number,
): boolean {
  if (depth > MAX_EXPR_DEPTH) return false;
  const value = unwrapChain(node);
  if (seen.has(value)) return false;
  seen.add(value);
  try {
    return evaluateExpressionMatch(source, value, mode, seen, depth);
  } finally {
    seen.delete(value);
  }
}

function evaluateExpressionMatch(
  source: SourceCode,
  value: Node,
  mode: ExpressionMatchMode,
  seen: Set<Node>,
  depth: number,
): boolean {
  const literal = staticString(value);
  if (literal !== null) return LITERAL_MATCHERS[mode](literal);
  if (value.type === "ConditionalExpression") {
    return branchesMatch(source, [value.consequent, value.alternate], mode, seen, depth + 1);
  }
  if (value.type === "LogicalExpression") {
    if (value.operator === "&&") return mode !== "scale" && expressionMatches(source, value.right, mode, seen, depth + 1);
    return branchesMatch(source, [value.left, value.right], mode, seen, depth + 1);
  }
  if (value.type === "Identifier") {
    const binding = resolveLocalBinding(source, value);
    if (binding.kind === "value") return expressionMatches(source, binding.node, mode, seen, depth + 1);
    return binding.kind === "external" && mode !== "scale" && CURRENCY_NAME.test(value.name);
  }
  if (value.type === "MemberExpression") {
    return memberMatches(source, value, mode, seen, depth + 1);
  }
  return false;
}

const LITERAL_MATCHERS: Readonly<Record<ExpressionMatchMode, (literal: string) => boolean>> = {
  before: (literal) => EXPR_CURRENCY_BEFORE.test(literal) && !RATE_BEFORE_CURRENCY.test(literal),
  after: (literal) => CURRENCY_AFTER.test(literal),
  scale: (literal) => SCALE_AFTER.test(literal),
};

function branchesMatch(
  source: SourceCode,
  branches: readonly Node[],
  mode: ExpressionMatchMode,
  seen: Set<Node>,
  depth: number,
): boolean {
  let matched = false;
  for (const branch of branches) {
    const unwrapped = unwrapChain(branch);
    const literal = staticString(unwrapped);
    if (mode !== "scale" && literal !== null && literal.trim() === "") continue;
    if (!expressionMatches(source, unwrapped, mode, seen, depth)) return false;
    matched = true;
  }
  return matched;
}

function memberMatches(
  source: SourceCode,
  member: ESTree.MemberExpression,
  mode: ExpressionMatchMode,
  seen: Set<Node>,
  depth: number,
): boolean {
  const propName = member.computed ? staticPropertyKey(member.property) : (member.property.type === "Identifier" ? member.property.name : null);
  const resolvedObject = resolveImmutableObject(source, member.object, 0);
  if (resolvedObject === "mutated") return false;
  if (resolvedObject !== null) {
    return objectPropertiesMatch(source, resolvedObject, propName, mode, seen, depth);
  }
  return mode !== "scale" && propName !== null && CURRENCY_NAME.test(propName);
}

function staticPropertyKey(property: Node): string | null {
  const str = staticString(property);
  if (str !== null) return str;
  const unwrapped = unwrapExpression(property);
  if (unwrapped.type === "Literal" && typeof unwrapped.value === "number") return String(unwrapped.value);
  return null;
}

function resolveLocalBinding(source: SourceCode, identifier: Identifier): LocalBinding {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1) return { kind: "external" };
  const [definition] = variable.defs;
  if (definition?.type !== "Variable") return { kind: "external" };
  const declarator = definition.node;
  if (declarator.type !== "VariableDeclarator" || declarator.id.type !== "Identifier") return { kind: "external" };
  const declParent = parentOf(parentOf(declarator) ?? declarator);
  if (declParent?.type === "ForOfStatement" || declParent?.type === "ForInStatement") return { kind: "external" };
  const sameFunction = enclosingFunction(declarator) === enclosingFunction(identifier);
  const available = !sameFunction || declarator.range[1] < identifier.range[0];
  if (!available || declarator.init === null || !stableValueBinding(variable)) {
    return { kind: "mutable", init: declarator.init };
  }
  return { kind: "value", node: declarator.init };
}

function resolveImmutableObject(source: SourceCode, node: Node, depth: number): ESTree.ObjectExpression | "mutated" | null {
  if (depth > MAX_EXPR_DEPTH) return null;
  const objNode = unwrapChain(node);
  if (objNode.type === "ObjectExpression") return objNode;
  if (objNode.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(objNode), objNode.name);
  if (variable === null) return null;
  const binding = resolveLocalBinding(source, objNode);
  if (binding.kind === "external") return null;
  if (binding.kind === "mutable") {
    return binding.init !== null && unwrapExpression(binding.init).type === "ObjectExpression" ? "mutated" : null;
  }
  const value = unwrapExpression(binding.node);
  if (value.type === "Identifier") {
    if (!isReadOnlyObjectVariable(source, variable, new Set())) return "mutated";
    return resolveImmutableObject(source, value, depth + 1);
  }
  if (value.type !== "ObjectExpression") return null;
  return isReadOnlyObjectVariable(source, variable, new Set()) ? value : "mutated";
}

function isReadOnlyObjectVariable(source: SourceCode, variable: TsVariable, visited: Set<TsVariable>): boolean {
  if (visited.has(variable)) return true;
  visited.add(variable);
  return variable.references.every((ref) => {
    if (ref.init === true || typeOnlyReference(ref)) return true;
    const use = outerExpression(ref.identifier);
    const parent = parentOf(use);
    if (parent?.type === "MemberExpression" && parent.object === use && !isWrittenOrDeleted(parent)) return true;
    if (parent?.type === "VariableDeclarator" && parent.init === use && parent.id.type === "Identifier") {
      const aliasVar = findVariable(source.getScope(parent.id), parent.id.name);
      return aliasVar !== null && stableValueBinding(aliasVar) && isReadOnlyObjectVariable(source, aliasVar, visited);
    }
    return false;
  });
}

function objectPropertiesMatch(
  source: SourceCode,
  object: ESTree.ObjectExpression,
  propName: string | null,
  mode: ExpressionMatchMode,
  seen: Set<Node>,
  depth: number,
): boolean {
  if (object.properties.length === 0) return false;
  let matched = false;
  for (const prop of object.properties) {
    if (prop.type !== "Property" || prop.kind !== "init") return false;
    const key = getPropertyName(prop);
    if (key === null) return false;
    if (propName !== null && key !== propName) continue;
    if (!expressionMatches(source, prop.value, mode, seen, depth)) return false;
    matched = true;
  }
  return matched;
}
