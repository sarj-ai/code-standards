/**
 * @fileoverview ast — visit AST children through the parser's visitor keys or
 * a node's own keys, and erase TypeScript-only expression wrappers.
 */

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";

export type VisitorKeys = Readonly<Record<string, readonly string[]>>;

export function forEachAstChild(
  node: Node,
  visitorKeys: VisitorKeys,
  visit: (child: Node) => boolean | void,
): boolean {
  for (const key of visitorKeys[node.type] ?? []) {
    if (forEachAstChildKey(node, key, visit)) return true;
  }
  return false;
}

function forEachAstChildKey(
  node: Node,
  key: string,
  visit: (child: Node) => boolean | void,
): boolean {
  const value: unknown = (node as unknown as Record<string, unknown>)[key];
  if (Array.isArray(value)) {
    const children: readonly unknown[] = value;
    for (const child of children) if (isNode(child) && visit(child) === true) return true;
  } else if (isNode(value)) {
    if (visit(value) === true) return true;
  }
  return false;
}

export function forEachOwnAstChild(
  node: Node,
  visit: (child: Node) => boolean | void,
  includeKey: (key: string) => boolean = () => true,
): boolean {
  for (const key of Object.keys(node)) {
    if (key === "parent" || !includeKey(key)) continue;
    if (forEachAstChildKey(node, key, visit)) return true;
  }
  return false;
}

// eslint-disable-next-line @sarj/no-explicit-type-predicate -- Only parser-declared child keys of an existing ESTree node cross this native reflection boundary; this is not a general payload validator.
export function isNode(value: unknown): value is Node {
  return typeof value === "object" && value !== null && "type" in value && typeof value.type === "string";
}

export function isErasedExpression(node: Node) {
  return node.type === "TSAsExpression" || node.type === "TSSatisfiesExpression" ||
    node.type === "TSNonNullExpression" || node.type === "TSTypeAssertion";
}

/** `value as const` or `<const>value`. */
export function isConstAssertion(node: Node): boolean {
  return (node.type === "TSAsExpression" || node.type === "TSTypeAssertion") && node.typeAnnotation.type === "TSTypeReference" &&
    node.typeAnnotation.typeName.type === "Identifier" && node.typeAnnotation.typeName.name === "const";
}

/** Remove TypeScript expression wrappers that have no runtime effect. */
export function unwrapExpression(node: Node): Node {
  while (isErasedExpression(node)) node = node.expression;
  return node;
}

/** Whether direct exits and transparent control flow prevent normal completion. */
export function unconditionallyTerminates(node: Node): boolean {
  switch (node.type) {
    case "ReturnStatement":
    case "ThrowStatement":
    case "ContinueStatement":
    case "BreakStatement":
      return true;
    case "BlockStatement":
      return node.body.some(unconditionallyTerminates);
    case "IfStatement":
      return (
        node.alternate !== null &&
        unconditionallyTerminates(node.consequent) &&
        unconditionallyTerminates(node.alternate)
      );
    default:
      return false;
  }
}

/** `null` or `undefined`, as written. */
export function isNullish(node: Node): boolean {
  const value = unwrapExpression(node);
  return (value.type === "Literal" && value.raw === "null") || (value.type === "Identifier" && value.name === "undefined");
}

/** Return the outermost erased wrapper that still denotes this expression. */
export function outerExpression(node: Node): Node {
  let parent = parentOf(node);
  while (parent !== null && isErasedExpression(parent) && parent.expression === node) {
    node = parent;
    parent = parentOf(node);
  }
  return node;
}

/** Resolve only a direct call argument, including erased wrappers around it. */
export function directArgumentCall(node: Node): ESTree.CallExpression | null {
  const argument = outerExpression(node);
  const call = parentOf(argument);
  return call?.type === "CallExpression" && call.arguments.some((item) => item === argument) ? call : null;
}

/** Whether a member access is assigned, updated, deleted, or used as a loop or destructuring target. */
export function isWrittenOrDeleted(member: ESTree.MemberExpression): boolean {
  let current: Node = outerExpression(member);
  for (let parent = parentOf(current); parent !== null; parent = parentOf(current)) {
    const target = enclosingWriteTarget(current, parent);
    if (target === null) return isDirectWriteOrDelete(parent, current);
    current = target;
  }
  return false;
}

function enclosingWriteTarget(current: Node, parent: Node): Node | null {
  if (parent.type === "ChainExpression" && parent.expression === current) return outerExpression(parent);
  if (
    parent.type === "ArrayPattern" ||
    parent.type === "RestElement" ||
    (parent.type === "AssignmentPattern" && parent.left === current)
  ) {
    return parent;
  }
  const pattern = parent.type === "Property" && parent.value === current ? parentOf(parent) : null;
  return pattern?.type === "ObjectPattern" ? pattern : null;
}

function isDirectWriteOrDelete(parent: Node, target: Node): boolean {
  return (
    (parent.type === "AssignmentExpression" && parent.left === target) ||
    ((parent.type === "ForOfStatement" || parent.type === "ForInStatement") && parent.left === target) ||
    (parent.type === "UpdateExpression" && parent.argument === target) ||
    (parent.type === "UnaryExpression" && parent.operator === "delete" && parent.argument === target)
  );
}

/** Every node but Program has a parent; Program's is null. */
export function parentOf(node: Node): Node | null {
  return node.parent;
}

// eslint-disable-next-line @sarj/no-explicit-type-predicate -- Oxlint's ESTree `Function` node types FunctionDeclaration, FunctionExpression and TSDeclareFunction as one interface, so TypeScript cannot infer this `type`-discriminator narrowing as it does for TSESTree's split node types.
export function isFunction(node: Node): node is ESTree.Function | ESTree.ArrowFunctionExpression {
  return node.type === "ArrowFunctionExpression" || node.type === "FunctionDeclaration" ||
    node.type === "FunctionExpression";
}

export function contains(outer: Node, inner: Node): boolean {
  return outer.range[0] <= inner.range[0] && inner.range[1] <= outer.range[1];
}

export function unwrapChain(node: Node): Node {
  let current = unwrapExpression(node);
  while (current.type === "ChainExpression") {
    current = unwrapExpression(current.expression);
  }
  return current;
}

export function rootIdentifier(callee: Node): ESTree.IdentifierReference | null {
  callee = unwrapExpression(callee);
  if (callee.type === "Identifier") return callee as ESTree.IdentifierReference;
  if (callee.type === "MemberExpression") return rootIdentifier(callee.object);
  if (callee.type === "CallExpression") return rootIdentifier(callee.callee);
  if (callee.type === "TaggedTemplateExpression") return rootIdentifier(callee.tag);
  return null;
}

export function collectReferencedIdentifiers(node: Node, source: SourceCode, names: Set<string>): void {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Identifier") {
    names.add(unwrapped.name);
    return;
  }
  if (unwrapped.type === "MemberExpression") {
    collectReferencedIdentifiers(unwrapped.object, source, names);
    if (unwrapped.computed) collectReferencedIdentifiers(unwrapped.property, source, names);
    return;
  }
  forEachAstChild(unwrapped, source.visitorKeys, (child) => {
    collectReferencedIdentifiers(child, source, names);
  });
}

/** The identifiers in `root` that name a variable, without types and names of members and fields. */
export function variablesIn(root: Node, source: SourceCode): readonly Identifier[] {
  const found: Identifier[] = [];
  const visit = (node: Node): void => {
    if (node.type.startsWith("TS") && !isErasedExpression(node)) return;
    if (node.type === "Identifier") found.push(node);
    else if (node.type === "MemberExpression" && !node.computed) visit(node.object);
    else if (node.type === "Property" && !node.computed) visit(node.value);
    else forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(root);
  return found;
}

export function declarationBindsAny(statement: ESTree.Statement, names: ReadonlySet<string>): boolean {
  if (statement.type === "VariableDeclaration") {
    return statement.declarations.some((declarator) => patternBindsAny(declarator.id, names));
  }
  if (statement.type === "FunctionDeclaration" || statement.type === "ClassDeclaration") {
    return statement.id !== null && names.has(statement.id.name);
  }
  return false;
}

export function patternBindsAny(pattern: Node | null | undefined, names: ReadonlySet<string>): boolean {
  if (pattern == null) return false;
  switch (pattern.type) {
    case "Identifier":
      return names.has(pattern.name);
    case "ObjectPattern":
      return pattern.properties.some((prop) =>
        prop.type === "RestElement" ? patternBindsAny(prop.argument, names) : patternBindsAny(prop.value, names),
      );
    case "ArrayPattern":
      return pattern.elements.some((element) => patternBindsAny(element, names));
    case "AssignmentPattern":
      return patternBindsAny(pattern.left, names);
    case "RestElement":
      return patternBindsAny(pattern.argument, names);
    default:
      return false;
  }
}
