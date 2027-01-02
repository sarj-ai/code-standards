/** @fileoverview _cn-ternary — shared helpers for boolean-guarded empty-branch ternaries in `cn(...)` calls. */

import type { ESTree, Node, SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { findVariable, isUnshadowedGlobal } from "../utils/static-string.js";

export const NEEDS_LOGICAL_PARENS: ReadonlySet<string> = new Set([
  "AssignmentExpression",
  "ConditionalExpression",
  "LogicalExpression",
  "SequenceExpression",
  "YieldExpression",
]);

export const NEEDS_UNARY_PARENS: ReadonlySet<string> = new Set([
  "ArrowFunctionExpression",
  "AssignmentExpression",
  "AwaitExpression",
  "BinaryExpression",
  "ConditionalExpression",
  "LogicalExpression",
  "SequenceExpression",
  "TSAsExpression",
  "TSSatisfiesExpression",
  "YieldExpression",
]);

const INVERTED_EQUALITY: ReadonlyMap<string, string> = new Map([
  ["===", "!=="],
  ["!==", "==="],
  ["==", "!="],
  ["!=", "=="],
]);

const COMPARISON_RE = /^(?:[!=]==?|[<>]=?|in|instanceof)$/u;

/** `optional` also covers null and undefined, which a class list drops but a prop does not. */
export type BooleanProof = "boolean" | "optional" | null;

export function formatWithParens(node: Node, sourceCode: Readonly<SourceCode>, wrapTypes: ReadonlySet<string>): string {
  const text = sourceCode.getText(node);
  return wrapTypes.has(node.type) ? `(${text})` : text;
}

export function negateConditionText(node: Node, sourceCode: Readonly<SourceCode>): string | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "UnaryExpression" && unwrapped.operator === "!") {
    return null;
  }
  if (unwrapped.type === "BinaryExpression") {
    const inverted = INVERTED_EQUALITY.get(unwrapped.operator);
    if (inverted !== undefined) {
      const left = formatWithParens(unwrapped.left, sourceCode, NEEDS_UNARY_PARENS);
      const right = formatWithParens(unwrapped.right, sourceCode, NEEDS_UNARY_PARENS);
      return `${left} ${inverted} ${right}`;
    }
  }
  return `!${formatWithParens(node, sourceCode, NEEDS_UNARY_PARENS)}`;
}

export function isEmptyClassAlternate(node: Node): boolean {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Literal") {
    return unwrapped.value === "" || unwrapped.value === null || unwrapped.value === false;
  }
  if (unwrapped.type === "Identifier") return unwrapped.name === "undefined";
  return unwrapped.type === "TemplateLiteral" && unwrapped.expressions.length === 0 && unwrapped.quasis[0]?.value.cooked === "";
}

export function booleanProof(
  value: Node,
  sourceCode: Readonly<SourceCode>,
  proofs: Map<Node, BooleanProof> = new Map(),
): BooleanProof {
  const known = proofs.get(value);
  if (known !== undefined) return known;
  // A value that refers to itself proves nothing.
  proofs.set(value, null);
  const proof = expressionProof(value, sourceCode, proofs);
  proofs.set(value, proof);
  return proof;
}

function expressionProof(
  value: Node,
  sourceCode: Readonly<SourceCode>,
  proofs: Map<Node, BooleanProof>,
): BooleanProof {
  switch (value.type) {
    case "Literal":
      return typeof value.value === "boolean" ? "boolean" : null;
    case "BinaryExpression":
      return COMPARISON_RE.test(value.operator) ? "boolean" : null;
    case "UnaryExpression":
      return value.operator === "!" ? "boolean" : null;
    case "CallExpression":
      return value.callee.type === "Identifier" && value.callee.name === "Boolean" && isUnshadowedGlobal(sourceCode, value.callee)
        ? "boolean"
        : null;
    case "LogicalExpression": {
      const left = booleanProof(value.left, sourceCode, proofs);
      const right = booleanProof(value.right, sourceCode, proofs);
      if (left === null || right === null) return null;
      if (left === "boolean" && right === "boolean") return "boolean";
      return value.operator === "??" ? right : "optional";
    }
    case "Identifier":
      return declaredBoolean(value, sourceCode, proofs);
    default:
      return null;
  }
}

// What the declaration proves about the value, or null when it proves nothing.
function declaredBoolean(
  identifier: Node & { type: "Identifier" },
  sourceCode: Readonly<SourceCode>,
  proofs: Map<Node, BooleanProof>,
): BooleanProof {
  const definition = findVariable(sourceCode.getScope(identifier), identifier.name)?.defs[0];
  const name = definition?.name;
  if (name?.type !== "Identifier") return null;
  const annotation = "typeAnnotation" in name ? name.typeAnnotation : null;
  if (annotation != null) return typeProof(annotation.typeAnnotation, "optional" in name && name.optional);
  if (definition?.node.type === "VariableDeclarator") {
    if (isBooleanState(definition.node, name)) return "boolean";
    if (definition.node.id === name) return constantProof(definition.node, sourceCode, proofs);
  }
  const target = parentOf(name);
  const withDefault = target?.type === "AssignmentPattern" && target.left === name ? target : null;
  const hasDefault = withDefault !== null && booleanProof(withDefault.right, sourceCode, proofs) === "boolean";
  const property = withDefault === null ? target : parentOf(withDefault);
  const pattern = property === null ? null : parentOf(property);
  if (property?.type !== "Property" || property.computed || property.key.type !== "Identifier" || pattern?.type !== "ObjectPattern") {
    return null;
  }
  const { key } = property;
  const member = typeMembers(pattern.typeAnnotation?.typeAnnotation, sourceCode)?.find((candidate) =>
    candidate.type === "TSPropertySignature" && candidate.key.type === "Identifier" && candidate.key.name === key.name);
  if (member?.type !== "TSPropertySignature") return null;
  return typeProof(member.typeAnnotation?.typeAnnotation, member.optional && !hasDefault);
}

function constantProof(
  declarator: ESTree.VariableDeclarator,
  sourceCode: Readonly<SourceCode>,
  proofs: Map<Node, BooleanProof>,
): BooleanProof {
  const declaration = parentOf(declarator);
  if (declarator.init === null || declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return null;
  return booleanProof(declarator.init, sourceCode, proofs);
}

function typeProof(type: Node | undefined, optional: boolean): BooleanProof {
  const parts = type?.type === "TSUnionType" ? type.types : [type];
  const kept = parts.filter((part) => part?.type !== "TSNullKeyword" && part?.type !== "TSUndefinedKeyword");
  if (kept.length !== 1 || kept[0]?.type !== "TSBooleanKeyword") return null;
  return optional || kept.length < parts.length ? "optional" : "boolean";
}

// `const [open, setOpen] = useState(false)`
function isBooleanState(declarator: ESTree.VariableDeclarator, name: Node): boolean {
  const init = declarator.init === null ? null : unwrapExpression(declarator.init);
  return declarator.id.type === "ArrayPattern" && declarator.id.elements[0] === name && init?.type === "CallExpression" &&
    init.callee.type === "Identifier" && init.callee.name === "useState" && init.typeArguments == null &&
    init.arguments[0]?.type === "Literal" && typeof init.arguments[0].value === "boolean";
}

function typeMembers(
  shape: Node | null | undefined,
  sourceCode: Readonly<SourceCode>,
  seen: Set<Node> = new Set(),
): readonly Node[] | null {
  if (shape == null || seen.has(shape)) return null;
  seen.add(shape);
  if (shape.type === "TSTypeLiteral") return shape.members;
  if (shape.type !== "TSTypeReference" || shape.typeName.type !== "Identifier") return null;
  const declaration = findVariable(sourceCode.getScope(shape), shape.typeName.name)?.defs[0]?.node;
  if (declaration === undefined && shape.typeName.name === "Readonly" && shape.typeArguments?.params.length === 1) {
    return typeMembers(shape.typeArguments.params[0], sourceCode, seen);
  }
  if (declaration?.type === "TSInterfaceDeclaration") return declaration.body.body;
  return declaration?.type === "TSTypeAliasDeclaration"
    ? typeMembers(declaration.typeAnnotation, sourceCode, seen)
    : null;
}
