/**
 * @fileoverview prefer-cn-class-composition — report JSX class names built from template literals or string concatenation, and dead class ternaries.
 */

import { twMerge } from "tailwind-merge";

import { defineRule, type ESTree, type Node, type Scope, type SourceCode, type TsReference, tsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, staticString } from "../utils/static-string.js";
import {
  allowsStringVariableInit,
  classCompositionFix,
  type ClassCompositionFix,
  type ClassPart,
  htmlClassTokens,
  type SharedClassLeaf,
  type SharedClassSplit,
  sharedClassTernaryFix,
  staticClassString,
} from "./_class-composition-fix.js";

const NAME = "prefer-cn-class-composition";
const MIN_SHARED_CLASSES = 5;
const MERGE_CALLEES: ReadonlySet<string> = new Set(["cn", "cx", "twMerge"]);
const CLASS_MERGE_CALLEES: ReadonlySet<string> = new Set([...MERGE_CALLEES, "clsx", "classnames", "classNames"]);
const DEFAULT_CLASS_HELPER_SOURCES: ReadonlySet<string> = new Set(["clsx", "classnames"]);
const TRIM_METHODS: ReadonlySet<string> = new Set(["trim", "trimStart", "trimEnd"]);
const NON_CLASS_HELPER_SOURCE_RE = /(?:\/bind|\.(?:css|less|sass|scss))$/u;
const SUPPRESSING_DIRECTIVE_TARGETS: ReadonlySet<string> = new Set([NAME, `@sarj/${NAME}`, "@sarj"]);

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
  readonly allowFix: boolean;
}

type FilterKind = "none" | "partial" | "truthy";

interface UnwrappedFilterCall {
  readonly target: Node;
  readonly kind: FilterKind;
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
  const { target, kind } = unwrapFilterBooleanCall(receiver, sourceCode);
  if (target.type !== "ArrayExpression") return null;
  const items: Node[] = [];
  for (const element of target.elements) {
    if (element !== null && element.type !== "SpreadElement") items.push(element);
  }
  return {
    elements: items,
    hasSpread: target.elements.some((element) => element?.type === "SpreadElement"),
    filtered: kind !== "none",
    allowFix: kind !== "partial",
  };
}

function unwrapFilterBooleanCall(unwrapped: Node, sourceCode: Readonly<SourceCode>): UnwrappedFilterCall {
  if (unwrapped.type !== "CallExpression" || unwrapped.arguments.length !== 1) return { target: unwrapped, kind: "none" };
  const callee = unwrapExpression(unwrapped.callee);
  if (
    callee.type !== "MemberExpression" ||
    callee.computed ||
    callee.property.type !== "Identifier" ||
    callee.property.name !== "filter"
  ) {
    return { target: unwrapped, kind: "none" };
  }
  const [predicate] = unwrapped.arguments;
  if (predicate === undefined) return { target: unwrapped, kind: "none" };
  const unwrappedPred = unwrapExpression(predicate);
  if (unwrappedPred.type === "Identifier") {
    return isUnshadowedGlobalValue(unwrappedPred, "Boolean", sourceCode)
      ? { target: unwrapExpression(callee.object), kind: "truthy" }
      : { target: unwrapped, kind: "none" };
  }
  const kind = classifyFilterPredicate(unwrappedPred, sourceCode);
  return kind === "none" ? { target: unwrapped, kind: "none" } : { target: unwrapExpression(callee.object), kind };
}

// Classify a single-parameter pure arrow/function `.filter(...)` predicate as truthy, partial empty/nullish, or none.
function classifyFilterPredicate(predicate: Node, sourceCode: Readonly<SourceCode>): FilterKind {
  if (
    (predicate.type !== "ArrowFunctionExpression" && predicate.type !== "FunctionExpression") ||
    predicate.async ||
    (predicate.type === "FunctionExpression" && predicate.generator) ||
    predicate.params.length !== 1
  ) {
    return "none";
  }
  const [param] = predicate.params;
  if (param?.type !== "Identifier") return "none";
  const body = filterPredicateBody(predicate);
  if (body === null) return "none";
  if (isTruthyFilterExpr(body, param.name, sourceCode)) return "truthy";
  return isEmptyFilterExpr(body, param.name, sourceCode) ? "partial" : "none";
}

function filterPredicateBody(predicate: ESTree.ArrowFunctionExpression | ESTree.Function): Node | null {
  if (predicate.body === null) return null;
  if (predicate.body.type !== "BlockStatement") return unwrapExpression(predicate.body);
  if (predicate.body.body.length !== 1) return null;
  const [statement] = predicate.body.body;
  return statement?.type === "ReturnStatement" && statement.argument !== null ? unwrapExpression(statement.argument) : null;
}

function isEmptyFilterExpr(node: Node, paramName: string, sourceCode: Readonly<SourceCode>): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "LogicalExpression" && expr.operator === "&&") {
    return isEmptyFilterExpr(expr.left, paramName, sourceCode) && isEmptyFilterExpr(expr.right, paramName, sourceCode);
  }
  return isEmptyFilterAtom(expr, paramName, sourceCode);
}

function isEmptyFilterAtom(expr: Node, paramName: string, sourceCode: Readonly<SourceCode>): boolean {
  if (isTruthyFilterExpr(expr, paramName, sourceCode)) return true;
  if (expr.type !== "BinaryExpression") return false;
  const left = unwrapExpression(expr.left);
  const right = unwrapExpression(expr.right);
  if (
    (expr.operator === "!==" || expr.operator === "!=") &&
    ((isParamIdentifier(left, paramName) && isEmptyOrNullishLiteral(right, sourceCode)) ||
      (isParamIdentifier(right, paramName) && isEmptyOrNullishLiteral(left, sourceCode)))
  ) {
    return true;
  }
  return isParamLengthCheck(left, right, expr.operator, paramName) || isTypeofStringCheck(left, right, expr.operator, paramName);
}

function isTruthyFilterExpr(node: Node, paramName: string, sourceCode: Readonly<SourceCode>): boolean {
  const expr = unwrapExpression(node);
  if (isParamIdentifier(expr, paramName)) return true;
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    const inner = unwrapExpression(expr.argument);
    return inner.type === "UnaryExpression" && inner.operator === "!" && isParamIdentifier(unwrapExpression(inner.argument), paramName);
  }
  if (expr.type !== "CallExpression" || expr.arguments.length !== 1) return false;
  const callee = unwrapExpression(expr.callee);
  const [arg] = expr.arguments;
  return (
    callee.type === "Identifier" &&
    isUnshadowedGlobalValue(callee, "Boolean", sourceCode) &&
    arg !== undefined &&
    arg.type !== "SpreadElement" &&
    isParamIdentifier(unwrapExpression(arg), paramName)
  );
}

function isEmptyOrNullishLiteral(node: Node, sourceCode: Readonly<SourceCode>): boolean {
  if (staticString(node) === "") return true;
  if (node.type === "Literal") return node.value === null || node.value === false || node.value === 0;
  if (node.type === "Identifier") return isUnshadowedGlobalValue(node, "undefined", sourceCode);
  return node.type === "UnaryExpression" && node.operator === "void" && unwrapExpression(node.argument).type === "Literal";
}

function isParamLengthCheck(
  left: Node,
  right: Node,
  operator: ESTree.BinaryExpression["operator"],
  paramName: string,
): boolean {
  const leftIsLen = isParamLength(left, paramName);
  const rightIsLen = isParamLength(right, paramName);
  if (leftIsLen && right.type === "Literal" && typeof right.value === "number") {
    return ((operator === ">" || operator === "!==" || operator === "!=") && right.value === 0) ||
      (operator === ">=" && right.value === 1);
  }
  if (rightIsLen && left.type === "Literal" && typeof left.value === "number") {
    return ((operator === "<" || operator === "!==" || operator === "!=") && left.value === 0) ||
      (operator === "<=" && left.value === 1);
  }
  return false;
}

function isParamLength(node: Node, paramName: string): boolean {
  return (
    node.type === "MemberExpression" &&
    !node.computed &&
    isParamIdentifier(unwrapExpression(node.object), paramName) &&
    node.property.type === "Identifier" &&
    node.property.name === "length"
  );
}

function isTypeofStringCheck(
  left: Node,
  right: Node,
  operator: ESTree.BinaryExpression["operator"],
  paramName: string,
): boolean {
  if (operator !== "===" && operator !== "==") return false;
  const isTypeofParam = (candidate: Node): boolean =>
    candidate.type === "UnaryExpression" && candidate.operator === "typeof" && isParamIdentifier(unwrapExpression(candidate.argument), paramName);
  return (isTypeofParam(left) && staticString(right) === "string") || (isTypeofParam(right) && staticString(left) === "string");
}

function isParamIdentifier(node: Node, paramName: string): boolean {
  return node.type === "Identifier" && node.name === paramName;
}

function isUnshadowedGlobalValue(
  identifier: Node & { type: "Identifier" },
  name: string,
  sourceCode: Readonly<SourceCode>,
): boolean {
  if (identifier.name !== name) return false;
  for (let scope: Scope | null = sourceCode.getScope(identifier); scope !== null; scope = scope.upper) {
    const binding = scope.set.get(name);
    if (binding !== undefined && tsVariable(binding).defs.some((definition) => definition.isVariableDefinition)) return false;
  }
  return true;
}

function isIdenticalClassTernary(node: Node): boolean {
  const expression = unwrapExpression(node);
  if (expression.type !== "ConditionalExpression") return false;
  const left = staticClassString(expression.consequent);
  const right = staticClassString(expression.alternate);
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
  return [...new Set(htmlClassTokens(value))].sort().join(" ");
}

function isClassMergeCallee(callee: Node & { type: "Identifier" }, sourceCode: Readonly<SourceCode>): boolean {
  const definition = findVariable(sourceCode.getScope(callee), callee.name)?.defs[0];
  if (definition === undefined) return true;
  if (
    definition.type !== "ImportBinding" ||
    definition.parent?.type !== "ImportDeclaration" ||
    NON_CLASS_HELPER_SOURCE_RE.test(definition.parent.source.value)
  ) {
    return false;
  }
  if (definition.node.type === "ImportSpecifier") {
    return CLASS_MERGE_CALLEES.has(importSpecifierName(definition.node));
  }
  return definition.node.type === "ImportDefaultSpecifier" && DEFAULT_CLASS_HELPER_SOURCES.has(definition.parent.source.value);
}

interface ResolvedSharedClassSplit {
  readonly split: SharedClassSplit;
  readonly hasConstLeaf: boolean;
}

function sharedClassSplit(
  node: ESTree.ConditionalExpression,
  inMergeCallee: boolean,
  sourceCode: Readonly<SourceCode>,
): ResolvedSharedClassSplit | null {
  const rawLeaves = collectStaticLeaves(node, sourceCode);
  if (rawLeaves === null || rawLeaves.length < 2) return null;
  const tokenLists = rawLeaves.map((leaf) =>
    [...new Set(htmlClassTokens(inMergeCallee ? twMerge(leaf.raw) : leaf.raw))],
  );
  const [firstTokens = [], ...restTokens] = tokenLists;
  const restSets = restTokens.map((tokens) => new Set(tokens));
  const shared = firstTokens.filter((token) => restSets.every((set) => set.has(token)));
  if (shared.length < MIN_SHARED_CLASSES) return null;
  const sharedSet = new Set(shared);
  const leaves: SharedClassLeaf[] = rawLeaves.map((leaf, index) => ({
    node: leaf.node,
    raw: leaf.raw,
    only: (tokenLists[index] ?? []).filter((token) => !sharedSet.has(token)),
  }));
  return leaves.every((leaf) => leaf.only.length === 0)
    ? null
    : { split: { shared, leaves }, hasConstLeaf: rawLeaves.some((leaf) => leaf.fromConst) };
}

function isInsideMergeCallee(
  node: Node,
  sourceCode: Readonly<SourceCode>,
  seen: Set<Node> = new Set(),
): boolean {
  let value: Node = outerExpression(node);
  for (let parent = parentOf(value); parent !== null; value = outerExpression(parent), parent = parentOf(value)) {
    if (parent.type === "CallExpression") {
      const callee = unwrapExpression(parent.callee);
      if (callee.type !== "Identifier" || !CLASS_MERGE_CALLEES.has(callee.name) || !isClassMergeCallee(callee, sourceCode)) break;
      if (MERGE_CALLEES.has(callee.name)) return true;
    } else if (parent.type === "VariableDeclarator" && parent.init === value) {
      return followLocalConstRefs(parent, sourceCode, seen, "every", (ref) => isInsideMergeCallee(ref, sourceCode, seen));
    } else if (parent.type !== "ArrayExpression" && parent.type !== "ConditionalExpression" && parent.type !== "LogicalExpression") {
      break;
    }
  }
  return false;
}

interface RawStaticLeaf {
  readonly node: Node;
  readonly raw: string;
  readonly fromConst: boolean;
}

function collectStaticLeaves(
  node: Node,
  sourceCode: Readonly<SourceCode>,
  seen: Set<Node> = new Set(),
): readonly RawStaticLeaf[] | null {
  const raw = staticClassString(node);
  if (raw !== null) return [{ node, raw, fromConst: false }];
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Identifier") {
    const resolved = resolveLocalStaticClassConst(unwrapped, sourceCode, seen);
    return resolved === null ? null : [{ node, raw: resolved, fromConst: true }];
  }
  if (unwrapped.type !== "ConditionalExpression") return null;
  const left = collectStaticLeaves(unwrapped.consequent, sourceCode, seen);
  if (left === null) return null;
  const right = collectStaticLeaves(unwrapped.alternate, sourceCode, seen);
  return right === null ? null : [...left, ...right];
}

// Resolve a non-exported, single-definition, non-reassigned local const initialized to a static class string.
function resolveLocalStaticClassConst(
  identifier: Node & { type: "Identifier" },
  sourceCode: Readonly<SourceCode>,
  seen: Set<Node>,
): string | null {
  const binding = findVariable(sourceCode.getScope(identifier), identifier.name);
  if (binding === null || binding.defs.length !== 1) return null;
  const [definition] = binding.defs;
  if (definition?.type !== "Variable") return null;
  const declarator = definition.node as ESTree.VariableDeclarator;
  if (declarator.id.type !== "Identifier" || declarator.init === null || seen.has(declarator)) return null;
  const declaration = parentOf(declarator);
  if (
    declaration?.type !== "VariableDeclaration" ||
    declaration.kind !== "const" ||
    parentOf(declaration)?.type === "ExportNamedDeclaration" ||
    isExportedOrReassigned(declarator, binding.references)
  ) {
    return null;
  }
  const direct = staticClassString(declarator.init);
  if (direct !== null) return direct;
  const init = unwrapExpression(declarator.init);
  if (init.type !== "Identifier") return null;
  seen.add(declarator);
  const nested = resolveLocalStaticClassConst(init, sourceCode, seen);
  seen.delete(declarator);
  return nested;
}

function isExportedOrReassigned(
  declarator: ESTree.VariableDeclarator,
  references: readonly TsReference[],
): boolean {
  return references.some((ref) => {
    if (ref.identifier !== declarator.id && ref.isWrite()) return true;
    const parent = parentOf(ref.identifier);
    if (parent?.type === "ExportSpecifier" && parent.local === ref.identifier) return true;
    const outer = outerExpression(ref.identifier);
    const outerParent = parentOf(outer);
    return outerParent?.type === "ExportDefaultDeclaration" && outerParent.declaration === outer;
  });
}

interface ResolvedLocalClassBinding {
  readonly declarator: ESTree.VariableDeclarator;
  readonly init: Node;
  readonly insideMerge: boolean;
  readonly allowFix: boolean;
}

interface ResolvedLocalClassTernary {
  readonly expression: ESTree.ConditionalExpression;
  readonly insideMerge: boolean;
  readonly allowFix: boolean;
}

function resolveLocalClassTernary(
  node: Node,
  sourceCode: Readonly<SourceCode>,
): ResolvedLocalClassTernary | null {
  const resolved = resolveLocalClassBinding(node, sourceCode);
  if (resolved === null || resolved.init.type !== "ConditionalExpression") return null;
  return {
    expression: resolved.init,
    insideMerge: resolved.insideMerge,
    allowFix: resolved.allowFix,
  };
}

// Resolve a local non-exported const whose read references all flow into JSX class attributes.
function resolveLocalClassBinding(
  node: Node,
  sourceCode: Readonly<SourceCode>,
): ResolvedLocalClassBinding | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type !== "Identifier") return null;
  const binding = findVariable(sourceCode.getScope(unwrapped), unwrapped.name);
  if (binding === null || binding.defs.length !== 1) return null;
  const [definition] = binding.defs;
  if (definition?.type !== "Variable") return null;
  const declarator = definition.node as ESTree.VariableDeclarator;
  if (declarator.init === null) return null;
  const refs = localConstRefs(declarator, sourceCode);
  if (refs === null || refs.some((ref) => !isClassAttributeReference(ref.identifier, sourceCode))) return null;
  const init = unwrapExpression(declarator.init);
  return {
    declarator,
    init,
    insideMerge: refs.every((ref) => isInsideMergeCallee(ref.identifier, sourceCode)),
    allowFix:
      declarator.init === init &&
      allowsStringVariableInit(declarator) &&
      refs.every(
        (ref) => !isInsideNonCnClassCallee(ref.identifier, sourceCode) && allowsStringClassReference(ref.identifier, sourceCode),
      ),
  };
}

// Whether widening a local class binding to `string` keeps downstream aliases and `satisfies` checks valid.
function allowsStringClassReference(
  identifier: Node,
  sourceCode: Readonly<SourceCode>,
  seen: Set<Node> = new Set(),
): boolean {
  let current: Node = identifier;
  for (let parent = parentOf(current); parent !== null; current = parent, parent = parentOf(current)) {
    if (parent.type === "TSSatisfiesExpression") return false;
    if (parent.type === "JSXExpressionContainer") return true;
    if (parent.type === "VariableDeclarator" && parent.init === current) {
      if (parent.init !== unwrapExpression(parent.init) || !allowsStringVariableInit(parent)) return false;
      return followLocalConstRefs(parent, sourceCode, seen, "every", (ref) => allowsStringClassReference(ref, sourceCode, seen));
    }
  }
  return true;
}

function isInsideNonCnClassCallee(
  identifier: Node,
  sourceCode: Readonly<SourceCode>,
  seen: Set<Node> = new Set(),
): boolean {
  let current: Node = outerExpression(identifier);
  for (let parent = parentOf(current); parent !== null; current = outerExpression(parent), parent = parentOf(current)) {
    if (parent.type === "CallExpression") {
      const callee = unwrapExpression(parent.callee);
      if (callee.type === "Identifier" && CLASS_MERGE_CALLEES.has(callee.name) && callee.name !== "cn") return true;
    }
    if (parent.type === "VariableDeclarator" && parent.init === current) {
      return followLocalConstRefs(parent, sourceCode, seen, "some", (ref) => isInsideNonCnClassCallee(ref, sourceCode, seen));
    }
    if (parent.type === "JSXExpressionContainer") return false;
  }
  return false;
}

function isClassAttributeReference(
  identifier: Node,
  sourceCode: Readonly<SourceCode>,
  seen: Set<Node> = new Set(),
): boolean {
  let current: Node = outerExpression(identifier);
  for (let parent = parentOf(current); parent !== null; current = outerExpression(parent), parent = parentOf(current)) {
    if (parent.type === "JSXExpressionContainer") {
      const attr = parentOf(parent);
      return attr?.type === "JSXAttribute" && attr.name.type === "JSXIdentifier" && isClassAttributeName(attr.name.name);
    }
    if (parent.type === "VariableDeclarator" && parent.init === current) {
      return followLocalConstRefs(parent, sourceCode, seen, "every", (ref) => isClassAttributeReference(ref, sourceCode, seen));
    }
    if (!isTransparentClassParent(parent, current, sourceCode)) return false;
  }
  return false;
}

// Follow a non-exported local const declarator's read references with cycle protection.
function followLocalConstRefs(
  declarator: ESTree.VariableDeclarator,
  sourceCode: Readonly<SourceCode>,
  seen: Set<Node>,
  mode: "every" | "some",
  predicate: (identifier: Node) => boolean,
): boolean {
  if (seen.has(declarator)) return false;
  const refs = localConstRefs(declarator, sourceCode);
  if (refs === null) return false;
  seen.add(declarator);
  const result = mode === "every"
    ? refs.every((ref) => predicate(ref.identifier))
    : refs.some((ref) => predicate(ref.identifier));
  seen.delete(declarator);
  return result;
}

// Non-exported, single-definition local const read references, or null if reassigned/unused.
function localConstRefs(
  declarator: ESTree.VariableDeclarator,
  sourceCode: Readonly<SourceCode>,
): readonly TsReference[] | null {
  if (declarator.id.type !== "Identifier") return null;
  const declaration = parentOf(declarator);
  if (
    declaration?.type !== "VariableDeclaration" ||
    declaration.kind !== "const" ||
    parentOf(declaration)?.type === "ExportNamedDeclaration"
  ) {
    return null;
  }
  const declared = sourceCode.getDeclaredVariables(declarator)[0];
  const binding = declared === undefined ? null : tsVariable(declared);
  if (binding === null || binding.defs.length !== 1) return null;
  const refs = binding.references.filter((ref) => ref.identifier !== declarator.id);
  return refs.length > 0 && !refs.some((ref) => ref.isWrite()) ? refs : null;
}

function isTransparentClassParent(parent: Node, current: Node, sourceCode: Readonly<SourceCode>): boolean {
  if (parent.type === "TemplateLiteral") {
    const parts = templateParts(parent);
    const index = parts.indexOf(current);
    return hasBoundary(parts, index, -1) && hasBoundary(parts, index, 1);
  }
  if (parent.type === "CallExpression") {
    const callee = unwrapExpression(parent.callee);
    return (
      callee.type === "Identifier" &&
      CLASS_MERGE_CALLEES.has(callee.name) &&
      isClassMergeCallee(callee, sourceCode) &&
      parent.arguments.some((arg) => arg === current)
    );
  }
  return (
    parent.type === "ArrayExpression" ||
    (parent.type === "ConditionalExpression" && current !== parent.test) ||
    (parent.type === "LogicalExpression" && (parent.operator === "??" || current === parent.right))
  );
}

function isPartialTemplateInterpolation(expression: ESTree.ConditionalExpression): boolean {
  let value: Node = outerExpression(expression);
  for (let parent = parentOf(value); parent !== null; parent = parentOf(value)) {
    if (parent.type === "TemplateLiteral") {
      const parts = templateParts(parent);
      const index = parts.indexOf(value);
      return !hasBoundary(parts, index, -1) || !hasBoundary(parts, index, 1);
    }
    if (parent.type !== "ConditionalExpression" && parent.type !== "LogicalExpression") break;
    value = outerExpression(parent);
  }
  return false;
}

type CompositionMessage = "concatClassName" | "templateClassName";

type PendingReportDescriptor =
  | { readonly node: Node; readonly messageId: CompositionMessage; readonly data: { readonly attribute: string } }
  | { readonly node: Node; readonly messageId: "sharedClassTernary"; readonly data: { readonly count: string } };

interface PendingComposition {
  readonly report: PendingReportDescriptor;
  readonly composition: ClassCompositionFix;
}

function maySuppressRule(sourceCode: Readonly<SourceCode>): boolean {
  return sourceCode.getDisableDirectives().directives.some((directive) => {
    if (directive.type === "enable") return false;
    const rules = directive.value.split(/[\s,]+/u).filter(Boolean);
    return rules.length === 0 || rules.some((rule) => SUPPRESSING_DIRECTIVE_TARGETS.has(rule));
  });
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
      sharedClassTernary:
        "Both branches of this class ternary repeat {{count}} shared classes; duplicated class lists drift when one branch is edited. Extract the shared classes once with `cn(...)`.",
      composeWithCn: "Pass each part to `cn(...)`; a later Tailwind class then replaces an earlier one that conflicts with it.",
    },
  },
  createOnce(context) {
    let withoutImport: PendingComposition[] = [];
    let hasRuleDisable = false;
    let visitedSharedTernaries = new Set<Node>();
    let visitedLocalClassInits = new Set<Node>();
    let visitedClassMergeCalls = new Set<Node>();

    function reportDeadTernaries(expressions: readonly Node[]): void {
      for (const expression of expressions) {
        inspectDeadTernaryNode(expression);
      }
    }

    function reportSharedClassTernary(
      expression: ESTree.ConditionalExpression,
      options: { readonly insideMerge: boolean; readonly allowFix: boolean } = {
        insideMerge: isInsideMergeCallee(expression, context.sourceCode),
        allowFix: true,
      },
    ): boolean {
      if (visitedSharedTernaries.has(expression)) return true;
      const resolved = sharedClassSplit(expression, options.insideMerge, context.sourceCode);
      if (resolved === null || isPartialTemplateInterpolation(expression)) return false;
      visitedSharedTernaries.add(expression);
      const fix = options.allowFix && !resolved.hasConstLeaf
        ? sharedClassTernaryFix(context.sourceCode, context.filename, expression, resolved.split, MIN_SHARED_CLASSES)
        : null;
      reportWithFix(
        { node: expression, messageId: "sharedClassTernary", data: { count: String(resolved.split.shared.length) } },
        fix,
      );
      return true;
    }

    function inspectDeadTernaryNode(node: Node): void {
      const unwrapped = unwrapExpression(node);
      if (unwrapped.type === "Identifier") {
        const resolved = resolveLocalClassTernary(unwrapped, context.sourceCode);
        if (resolved !== null) inspectLocalSharedTernary(resolved.expression, resolved);
        return;
      }
      if (unwrapped.type === "ConditionalExpression") {
        if (isIdenticalClassTernary(unwrapped)) {
          context.report({ node: unwrapped, messageId: "identicalClassTernary" });
          return;
        }
        if (reportSharedClassTernary(unwrapped)) return;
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

    function inspectLocalSharedTernary(
      node: Node,
      options: { readonly insideMerge: boolean; readonly allowFix: boolean },
    ): void {
      const unwrapped = unwrapExpression(node);
      if (unwrapped.type !== "ConditionalExpression" || isIdenticalClassTernary(unwrapped) || reportSharedClassTernary(unwrapped, options)) return;
      inspectLocalSharedTernary(unwrapped.consequent, options);
      inspectLocalSharedTernary(unwrapped.alternate, options);
    }

    /** Reports string-built class names in the value or in any branch that yields it. */
    function inspectClassValue(node: Node, attribute: string, allowFix = true): void {
      const expression = unwrapExpression(node);
      const directFix = allowFix && node === expression;
      if (expression.type === "Identifier") {
        inspectLocalClassIdentifier(expression, attribute, directFix);
        reportDeadTernaries([expression]);
        return;
      }
      if (expression.type === "ConditionalExpression") {
        if (isIdenticalClassTernary(expression)) {
          context.report({ node: expression, messageId: "identicalClassTernary" });
          return;
        }
        if (
          reportSharedClassTernary(expression, {
            insideMerge: isInsideMergeCallee(expression, context.sourceCode),
            allowFix: directFix,
          })
        ) {
          return;
        }
        inspectClassValue(expression.consequent, attribute, directFix);
        inspectClassValue(expression.alternate, attribute, directFix);
        return;
      }
      if (expression.type === "LogicalExpression") {
        inspectClassValue(expression.left, attribute, directFix);
        inspectClassValue(expression.right, attribute, directFix);
        return;
      }
      if (inspectCompositionExpression(expression, attribute, directFix)) return;
      if (expression.type === "CallExpression") {
        const callee = unwrapExpression(expression.callee);
        if (callee.type === "Identifier" && CLASS_MERGE_CALLEES.has(callee.name) && isClassMergeCallee(callee, context.sourceCode)) {
          inspectClassMergeCall(expression, callee.name, attribute, directFix);
        }
      }
      reportDeadTernaries([expression]);
    }

    // Report template, concatenation, or array-join class composition (including `.trim()` wrappers); returns true when handled.
    function inspectCompositionExpression(expression: Node, attribute: string, allowFix: boolean): boolean {
      const { inner, erased } = unwrapTrimCalls(expression);
      const effectiveAllowFix = allowFix && !erased;
      if (inner.type === "TemplateLiteral") {
        const parts = wholeClassParts(inner);
        if (parts !== null) reportComposition(expression, "templateClassName", attribute, parts, { allowFix: effectiveAllowFix });
        reportDeadTernaries(inner.expressions);
        inspectLocalClassTemplateParts(inner.expressions, attribute, effectiveAllowFix);
        return true;
      }
      if (inner.type === "BinaryExpression" && inner.operator === "+") {
        const parts = wholeClassParts(inner);
        if (parts !== null) {
          reportComposition(expression, "concatClassName", attribute, parts, { allowFix: effectiveAllowFix });
          return true;
        }
      }
      if (inner.type === "CallExpression") {
        const joined = arrayJoinElements(inner, context.sourceCode);
        if (joined !== null) {
          reportComposition(expression, "concatClassName", attribute, joined.hasSpread ? null : joined.elements, {
            filtered: joined.filtered,
            allowFix: effectiveAllowFix && joined.allowFix,
          });
          reportDeadTernaries(joined.elements);
          return true;
        }
      }
      return false;
    }

    // Unwrap zero-arg non-optional `.trim()` / `.trimStart()` / `.trimEnd()` calls around a composition expression.
    function unwrapTrimCalls(node: Node): { readonly inner: Node; readonly erased: boolean } {
      let current = node;
      let erased = false;
      while (current.type === "CallExpression" && !current.optional && current.arguments.length === 0) {
        const callee = unwrapExpression(current.callee);
        if (
          callee.type !== "MemberExpression" ||
          callee.computed ||
          callee.optional ||
          callee.property.type !== "Identifier" ||
          !TRIM_METHODS.has(callee.property.name)
        ) {
          break;
        }
        const next = unwrapExpression(callee.object);
        if (callee !== current.callee || next !== callee.object) erased = true;
        current = next;
      }
      return { inner: current, erased };
    }

    function inspectClassMergeCall(
      call: ESTree.CallExpression,
      calleeName: string,
      attribute: string,
      allowFix: boolean,
    ): void {
      if (visitedClassMergeCalls.has(call)) return;
      visitedClassMergeCalls.add(call);
      inspectClassMergeArgs(call.arguments, attribute, allowFix && calleeName === "cn");
    }

    function inspectClassMergeArgs(nodes: readonly (Node | null)[], attribute: string, allowFix: boolean): void {
      for (const raw of nodes) {
        if (raw === null || raw.type === "SpreadElement") continue;
        const expression = unwrapExpression(raw);
        const directFix = allowFix && raw === expression;
        if (expression.type === "Identifier") {
          inspectLocalClassIdentifier(expression, attribute, directFix);
        } else if (expression.type === "ArrayExpression") {
          inspectClassMergeArgs(expression.elements, attribute, directFix);
        } else if (expression.type === "ConditionalExpression") {
          inspectClassMergeArgs([expression.consequent, expression.alternate], attribute, directFix);
        } else if (expression.type === "LogicalExpression") {
          inspectClassMergeArgs(
            expression.operator === "&&" ? [expression.right] : [expression.left, expression.right],
            attribute,
            directFix,
          );
        } else if (!inspectCompositionExpression(expression, attribute, directFix) && expression.type === "CallExpression") {
          const innerCallee = unwrapExpression(expression.callee);
          if (
            innerCallee.type === "Identifier" &&
            CLASS_MERGE_CALLEES.has(innerCallee.name) &&
            isClassMergeCallee(innerCallee, context.sourceCode)
          ) {
            inspectClassMergeCall(expression, innerCallee.name, attribute, directFix);
          }
        }
      }
    }

    function inspectLocalClassTemplateParts(expressions: readonly Node[], attribute: string, allowFix: boolean): void {
      for (const part of expressions) {
        const unwrapped = unwrapExpression(part);
        if (unwrapped.type === "Identifier") inspectLocalClassIdentifier(unwrapped, attribute, allowFix);
      }
    }

    function inspectLocalClassIdentifier(identifier: Node, attribute: string, allowFix: boolean): void {
      const resolved = resolveLocalClassBinding(identifier, context.sourceCode);
      if (resolved === null || visitedLocalClassInits.has(resolved.declarator)) return;
      visitedLocalClassInits.add(resolved.declarator);
      inspectLocalClassInit(resolved.init, attribute, allowFix && resolved.allowFix);
    }

    function inspectLocalClassInit(node: Node, attribute: string, allowFix: boolean): void {
      const expression = unwrapExpression(node);
      const directFix = allowFix && node === expression;
      if (expression.type === "Identifier") {
        inspectLocalClassIdentifier(expression, attribute, directFix);
        return;
      }
      if (expression.type === "ConditionalExpression") {
        inspectLocalClassInit(expression.consequent, attribute, directFix);
        inspectLocalClassInit(expression.alternate, attribute, directFix);
        return;
      }
      if (expression.type === "LogicalExpression") {
        inspectLocalClassInit(expression.left, attribute, directFix);
        inspectLocalClassInit(expression.right, attribute, directFix);
        return;
      }
      inspectCompositionExpression(expression, attribute, directFix);
    }

    function reportWithFix(report: PendingReportDescriptor, composition: ClassCompositionFix | null): void {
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

    function reportComposition(
      node: Node,
      messageId: CompositionMessage,
      attribute: string,
      parts: readonly ClassPart[] | null,
      { filtered = false, allowFix }: { readonly filtered?: boolean; readonly allowFix: boolean },
    ): void {
      const composition = !allowFix || parts === null
        ? null
        : classCompositionFix(context.sourceCode, context.filename, node, parts, filtered);
      reportWithFix({ node, messageId, data: { attribute } }, composition);
    }

    return {
      before() {
        withoutImport = [];
        visitedSharedTernaries = new Set();
        visitedLocalClassInits = new Set();
        visitedClassMergeCalls = new Set();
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
        if (callee.type !== "Identifier" || !CLASS_MERGE_CALLEES.has(callee.name) || !isClassMergeCallee(callee, context.sourceCode)) return;
        inspectClassMergeCall(node, callee.name, "className", true);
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
