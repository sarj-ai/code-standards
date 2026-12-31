/**
 * @fileoverview stable-value-binding — prove one value initializer site and no later assignments.
 */

import { type ESTree, type Identifier, type Node, type SourceCode, type TsReference, type TsVariable, tsVariable } from "../types.js";
import { outerExpression, parentOf } from "./ast.js";
import { findVariable } from "./static-string.js";

export function typeOnlyReference(reference: TsReference): boolean {
  if (reference.isTypeReference && !reference.isValueReference) return true;
  let current = outerExpression(reference.identifier);
  let parent = parentOf(current);
  while (parent?.type === "TSQualifiedName" && parent.left === current) {
    current = parent;
    parent = parentOf(current);
  }
  return parent?.type === "TSTypeQuery" && parent.exprName === current;
}

const VALUE_STABILITY = new WeakMap<Node, WeakMap<TsVariable, boolean>>();

export function stableValueBinding(
  variable: TsVariable,
  acceptRead?: (reference: TsReference) => boolean,
): boolean {
  if (acceptRead !== undefined) return inspectValueBinding(variable, acceptRead);
  let stability = VALUE_STABILITY.get(variable.scope.block);
  if (stability === undefined) {
    stability = new WeakMap();
    VALUE_STABILITY.set(variable.scope.block, stability);
  }
  const known = stability.get(variable);
  if (known !== undefined) return known;
  const result = inspectValueBinding(variable);
  stability.set(variable, result);
  return result;
}

function inspectValueBinding(variable: TsVariable, acceptRead?: (reference: TsReference) => boolean): boolean {
  let initializer: Node | undefined;
  return variable.references.every((reference) => {
    if (!reference.isWrite()) return acceptRead?.(reference) ?? true;
    if (reference.init !== true || (initializer !== undefined && initializer !== reference.identifier)) return false;
    initializer = reference.identifier;
    return true;
  });
}

export interface StableConstInitializer {
  readonly variable: TsVariable;
  readonly declaration: ESTree.VariableDeclarator;
  readonly value: ESTree.Expression;
}

const CONST_INITIALIZERS = new WeakMap<ESTree.Program, WeakMap<TsVariable, StableConstInitializer | null>>();
const FUNCTION_DECLARATIONS = new WeakMap<ESTree.Program, WeakMap<TsVariable, ESTree.Function | null>>();

export function stableFunctionDeclaration(source: Readonly<SourceCode>, identifier: Identifier): ESTree.Function | null {
  const variable = namedVariable(source, identifier);
  if (variable === null) return null;
  let declarations = FUNCTION_DECLARATIONS.get(source.ast);
  if (declarations === undefined) {
    declarations = new WeakMap();
    FUNCTION_DECLARATIONS.set(source.ast, declarations);
  }
  const cached = declarations.get(variable);
  if (cached !== undefined) return cached;
  const [found] = variable.defs;
  const definition = found?.type === "FunctionName" ? found.node : undefined; // A parameter's node is its function too.
  const result = variable.defs.length === 1 && definition?.type === "FunctionDeclaration" && stableValueBinding(variable) ? definition : null;
  declarations.set(variable, result);
  return result;
}

/** The scope of a declaration's own name is its body, where a parameter can hide the function. */
function namedVariable(source: Readonly<SourceCode>, identifier: Identifier): TsVariable | null {
  const owner = parentOf(identifier);
  if (owner?.type !== "FunctionDeclaration" || owner.id !== identifier) return findVariable(source.getScope(identifier), identifier.name);
  const declared = source.getDeclaredVariables(owner).find(({ defs }) => defs.some(({ type }) => type === "FunctionName"));
  return declared === undefined ? null : tsVariable(declared);
}

/** Resolve an earlier local const initializer without treating property writes as binding writes. */
export function stableConstInitializer(
  source: Readonly<SourceCode>,
  identifier: Identifier,
): StableConstInitializer | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null) return null;
  let initializers = CONST_INITIALIZERS.get(source.ast);
  if (initializers === undefined) {
    initializers = new WeakMap();
    CONST_INITIALIZERS.set(source.ast, initializers);
  }
  const cached = initializers.get(variable);
  if (cached !== undefined) {
    return cached !== null && cached.declaration.range[1] < identifier.range[0] ? cached : null;
  }
  const declaration = variable?.defs[0]?.node;
  if (variable.defs.length !== 1 ||
    declaration?.type !== "VariableDeclarator" ||
    declaration.id.type !== "Identifier" ||
    !isConstDeclaration(parentOf(declaration)) || declaration.init === null ||
    !stableValueBinding(variable)) {
    initializers.set(variable, null);
    return null;
  }
  const result = { variable, declaration, value: declaration.init };
  initializers.set(variable, result);
  return declaration.range[1] < identifier.range[0] ? result : null;
}

export function isConstDeclaration(node: Node | null): boolean {
  return node?.type === "VariableDeclaration" && node.kind === "const";
}

/** Find the execution boundary owning a source expression. */
export function enclosingFunction(node: Node): ESTree.Function | ESTree.ArrowFunctionExpression | null {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (current.type === "ArrowFunctionExpression" ||
      current.type === "FunctionExpression" ||
      current.type === "FunctionDeclaration") return current;
  }
  return null;
}

/** Whether a member or one of its member descendants is an assignment target. */
export function writtenMember(node: ESTree.MemberExpression): boolean {
  let current: Node = outerExpression(node);
  for (let parent = parentOf(current); parent !== null; parent = parentOf(current)) {
    const target = enclosingTarget(current, parent);
    if (target === null) return writes(parent, current);
    current = target;
  }
  return false;
}

/** The member or pattern that writing `current` also writes, or null when `current` is the whole target. */
function enclosingTarget(current: Node, parent: Node): Node | null {
  if (parent.type === "MemberExpression" && parent.object === current ||
    parent.type === "ChainExpression" && parent.expression === current ||
    parent.type === "ArrayPattern" || parent.type === "RestElement" ||
    parent.type === "AssignmentPattern" && parent.left === current) return outerExpression(parent);
  const pattern = parent.type === "Property" && parent.value === current ? parentOf(parent) : null;
  return pattern?.type === "ObjectPattern" ? pattern : null;
}

function writes(parent: Node, target: Node): boolean {
  return parent.type === "AssignmentExpression" && parent.left === target ||
    (parent.type === "ForOfStatement" || parent.type === "ForInStatement") && parent.left === target ||
    parent.type === "UpdateExpression" && parent.argument === target ||
    parent.type === "UnaryExpression" && parent.operator === "delete";
}

/** The function declaration or initializer behind a name that is never reassigned. */
export function localValue(source: SourceCode, identifier: Identifier): Node | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  // A parameter's definition node is its function, so the definition kind decides.
  const [definition] = variable.defs;
  if (definition?.type === "FunctionName") return definition.node;
  const declarator = definition?.type === "Variable" ? definition.node : null;
  return declarator?.type === "VariableDeclarator" && declarator.id.type === "Identifier" ? declarator.init : null;
}
