/** @fileoverview _held-clock-start — find a React ref or #private field that only holds the start of an elapsed-time measurement. */

import type { ESTree, Node, SourceCode } from "../types.js";
import { forEachAstChild, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { isConstDeclaration, stableValueBinding, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

type Clock = (input: Node, source: SourceCode) => boolean;
type HeldUse = { readonly kind: "start"; readonly clock: Node } | { readonly kind: "elapsed" | "empty" | "other" };

const ARITHMETIC: ReadonlySet<string> = new Set(["+", "-", "*", "/"]);
const EQUALITY: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);

export function refClockStart(
  declaration: ESTree.VariableDeclarator,
  source: SourceCode,
  wallClock: Clock,
): Node | null {
  if (declaration.id.type !== "Identifier" || declaration.init === null || !isConstDeclaration(parentOf(declaration)) ||
    parentOf(parentOf(declaration) ?? declaration)?.type === "ExportNamedDeclaration") return null;
  const call = unwrapExpression(declaration.init);
  if (call.type !== "CallExpression" || call.optional || !reactHook(source, call.callee, "useRef")) return null;
  const binding = findVariable(source.getScope(declaration.id), declaration.id.name);
  if (binding === null || binding.defs.length !== 1 || !stableValueBinding(binding)) return null;
  const members: Node[] = [];
  for (const reference of binding.references) {
    if (!reference.isRead() || typeOnlyReference(reference)) continue;
    const object = outerExpression(reference.identifier);
    const member = parentOf(object);
    if (member?.type !== "MemberExpression" || member.object !== object || member.optional ||
      getPropertyName(member) !== "current") return null;
    members.push(member);
  }
  return heldStart(call.arguments[0], members, source, wallClock);
}

export function fieldClockStart(
  field: ESTree.PropertyDefinition,
  source: SourceCode,
  wallClock: Clock,
): Node | null {
  const owner = parentOf(field);
  if (field.key.type !== "PrivateIdentifier" || field.static || owner?.type !== "ClassBody") return null;
  const members = privateMembers(owner, field, field.key.name, source);
  return members === null ? null : heldStart(field.value, members, source, wallClock);
}

function privateMembers(
  owner: ESTree.ClassBody,
  field: ESTree.PropertyDefinition,
  name: string,
  source: SourceCode,
): readonly Node[] | null {
  const members: Node[] = [];
  const visit = (node: Node): boolean => {
    if (node.type === "PrivateIdentifier" && node.name === name) {
      const member = parentOf(node);
      if (member === field) return false;
      if (member?.type !== "MemberExpression" || member.optional ||
        unwrapExpression(member.object).type !== "ThisExpression") return true;
      members.push(member);
    }
    return forEachAstChild(node, source.visitorKeys, visit);
  };
  return visit(owner) ? null : members;
}

function heldStart(
  initial: Node | null | undefined,
  members: readonly Node[],
  source: SourceCode,
  wallClock: Clock,
): Node | null {
  const startsFilled = initial != null && wallClock(initial, source);
  if (!startsFilled && !isEmpty(initial)) return null;
  let start = startsFilled ? initial : null;
  let measures = false;
  for (const member of members) {
    const use = heldUse(member, source, wallClock);
    if (use.kind === "other") return null;
    if (use.kind === "elapsed") measures = true;
    if (use.kind === "start") start ??= use.clock;
  }
  return measures ? start : null;
}

function heldUse(member: Node, source: SourceCode, wallClock: Clock): HeldUse {
  const value = outerExpression(member);
  const parent = parentOf(value);
  if (parent?.type === "AssignmentExpression" && parent.left === value && parent.operator === "=" &&
    parentOf(parent)?.type === "ExpressionStatement") {
    if (wallClock(parent.right, source)) return { kind: "start", clock: parent.right };
    return { kind: isEmpty(parent.right) ? "empty" : "other" };
  }
  if (parent?.type !== "BinaryExpression") return { kind: "other" };
  if (EQUALITY.has(parent.operator)) {
    return { kind: isEmpty(parent.left === value ? parent.right : parent.left) ? "empty" : "other" };
  }
  const measured = parent.operator === "-" && parent.right === value && wallClock(parent.left, source) &&
    !limitsAge(parent, source);
  return { kind: measured ? "elapsed" : "other" };
}

function limitsAge(elapsed: Node, source: SourceCode): boolean {
  let value = outerExpression(elapsed);
  let parent = parentOf(value);
  while (parent !== null && carriesNumber(parent, value)) {
    if (parent.type === "BinaryExpression" && parent.operator === "-" && parent.right === value) return true;
    value = outerExpression(parent);
    parent = parentOf(value);
  }
  if (parent?.type === "VariableDeclarator") {
    if (parent.id.type !== "Identifier" || !isConstDeclaration(parentOf(parent))) return true;
    const binding = findVariable(source.getScope(parent.id), parent.id.name);
    return binding === null || binding.references.some((reference) =>
      reference.isRead() && !typeOnlyReference(reference) && limitsAge(reference.identifier, source));
  }
  return !(parent?.type === "CallExpression" && parent.callee !== value || parent?.type === "TemplateLiteral" ||
    parent?.type === "JSXExpressionContainer" || parent?.type === "MemberExpression" && formatsNumber(parent));
}

function carriesNumber(parent: Node, value: Node): boolean {
  if (parent.type === "BinaryExpression") return ARITHMETIC.has(parent.operator);
  if (parent.type === "ConditionalExpression") return parent.test !== value;
  if (parent.type !== "CallExpression" || parent.callee === value) return false;
  const callee = unwrapExpression(parent.callee);
  return callee.type === "MemberExpression" && callee.object.type === "Identifier" && callee.object.name === "Math";
}

function formatsNumber(member: ESTree.MemberExpression): boolean {
  return ["toFixed", "toLocaleString", "toString"].includes(getPropertyName(member) ?? "");
}

function isEmpty(input: Node | null | undefined): boolean {
  if (input == null) return true;
  const node = unwrapExpression(input);
  return node.type === "Identifier" ? node.name === "undefined" : node.type === "Literal" && (node.value === null || node.value === 0);
}
