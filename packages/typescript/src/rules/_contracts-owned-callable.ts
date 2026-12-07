/** @fileoverview _contracts-owned-callable — identify implementations that own their calling convention. */

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { isPresent } from "../utils/is-present.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

/** Implementation declarations, standalone const functions and unconstrained instance/static methods. */
export function ownsCallingConvention(node: ESTree.Function | ESTree.ArrowFunctionExpression, source: SourceCode): boolean {
  if (node.returnType?.typeAnnotation.type === "TSTypePredicate" || isPresent(node.typeParameters)) return false;
  if (node.type === "FunctionDeclaration") return node.id !== null && directInvocations(node.id, source);
  const parent = parentOf(node);
  if (parent?.type === "MethodDefinition") return ownedMethod(parent);
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier" || parent.init !== node ||
    isPresent(parent.id.typeAnnotation)) return false;
  const declaration = parentOf(parent);
  return declaration?.type === "VariableDeclaration" && declaration.kind === "const" &&
    directInvocations(parent.id, source);
}

function directInvocations(identifier: Identifier, source: SourceCode): boolean {
  const binding = findVariable(source.getScope(identifier), identifier.name);
  return binding?.defs.length === 1 && binding.references.every(reference => {
    if (reference.init === true) return true;
    const value = outerExpression(reference.identifier);
    const parent = parentOf(value);
    return (parent?.type === "CallExpression" || parent?.type === "NewExpression") && parent.callee === value;
  });
}

function ownedMethod(method: ESTree.MethodDefinition): boolean {
  const body = parentOf(method);
  const owner = body === null ? null : parentOf(body);
  if (body?.type !== "ClassBody" || (owner?.type !== "ClassDeclaration" && owner?.type !== "ClassExpression")) return false;
  const name = getPropertyName(method);
  if (name === null || method.computed || method.override || method.decorators.length !== 0 ||
    method.kind === "get" || method.kind === "set" || owner.superClass !== null ||
    (owner.implements?.length ?? 0) !== 0 || owner.decorators.length !== 0) return false;
  return !body.body.some(member => member !== method && member.type === "MethodDefinition" &&
    member.kind === method.kind && member.static === method.static && getPropertyName(member) === name);
}

export function positionalIdentifier(parameter: Node): Identifier | undefined {
  if (parameter.type === "Identifier" && parameter.name !== "this") return parameter;
  if (parameter.type === "AssignmentPattern") return positionalIdentifier(parameter.left);
  return parameter.type === "TSParameterProperty" ? positionalIdentifier(parameter.parameter) : undefined;
}
