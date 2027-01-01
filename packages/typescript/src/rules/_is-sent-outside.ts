/**
 * @fileoverview _is-sent-outside — whether a file sends values of a declared type to a server outside the app.
 *
 * The receiver decides such a shape, as with the parts of a model request: the file cannot add a field to it.
 */

import type { ESTree, Node, SourceCode } from "../types.js";
import { contains, forEachOwnAstChild, isFunction, unwrapExpression } from "../utils/ast.js";
import { isPresent } from "../utils/is-present.js";
import { stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { typeBinding } from "../utils/type-binding.js";
import { objectContract } from "./_discriminated-union-returns.js";

const MAX_DEPTH = 8;

/** Every request of a file is looked up once, however many unions the file declares. */
const BODIES = new WeakMap<ESTree.Program, readonly Node[]>();

export function isSentOutside(alias: ESTree.TSTypeAliasDeclaration, source: SourceCode): boolean {
  const bodies = BODIES.get(source.ast) ?? outsideBodies(source);
  BODIES.set(source.ast, bodies);
  const search: Search = { alias, source, seen: new Set() };
  return bodies.some((body) => carries(body, search, 0));
}

interface Search {
  readonly alias: ESTree.TSTypeAliasDeclaration;
  readonly source: SourceCode;
  readonly seen: Set<Node>;
}

function outsideBodies(source: SourceCode): Node[] {
  const bodies: Node[] = [];
  const visit = (node: Node): void => {
    const body = node.type === "CallExpression" ? outsideBody(node, source) : null;
    if (body !== null) bodies.push(body);
    forEachOwnAstChild(node, visit);
  };
  if (source.text.includes("JSON.stringify")) visit(source.ast);
  return bodies;
}

/** The value in `send(url, { body: JSON.stringify(value) })`, unless the address is a route of the app itself. */
function outsideBody(call: ESTree.CallExpression, source: SourceCode): Node | null {
  const [address] = call.arguments;
  if (address === undefined || address.type === "ObjectExpression" || address.type === "Literal" && typeof address.value !== "string" ||
    call.arguments.some((argument) => isOwnRoute(argument, source))) return null;
  for (const argument of call.arguments) {
    const field = argument.type === "ObjectExpression" ? argument.properties.find((property) => property.type === "Property" && getPropertyName(property) === "body") : undefined;
    const value = field?.type === "Property" ? unwrapExpression(field.value) : null;
    const text = value?.type === "Identifier" ? initializerOf(value, source) : value;
    if (text?.type === "CallExpression" && source.getText(text.callee) === "JSON.stringify") return text.arguments[0] ?? null;
  }
  return null;
}

/** `"/api/chat"`, a constant that holds it, `withBase("/api/chat")` or `new URL("/api/chat", origin)`. */
function isOwnRoute(input: Node, source: SourceCode): boolean {
  let node: Node | null | undefined = unwrapExpression(input);
  for (let step = 0; node != null && step < MAX_DEPTH; step++) {
    if (node.type === "CallExpression" || node.type === "NewExpression") node = node.arguments[0];
    else if (node.type === "Identifier") node = initializerOf(node, source);
    else return /^["'`]\//u.test(source.getText(node));
  }
  return false;
}

/** Some part of the value has a type that is built from the alias. */
function carries(input: Node, search: Search, depth: number): boolean {
  const node = unwrapExpression(input);
  if (depth > MAX_DEPTH || search.seen.has(node)) return false;
  search.seen.add(node);
  const inside = (part: Node | null | undefined): boolean => part != null && carries(part, search, depth + 1);
  switch (node.type) {
    case "ObjectExpression":
      return node.properties.some((property) => inside(property.type === "Property" ? property.value : property.argument));
    case "ArrayExpression":
      return node.elements.some((element) => inside(element?.type === "SpreadElement" ? element.argument : element));
    case "ConditionalExpression":
      return inside(node.consequent) || inside(node.alternate);
    case "LogicalExpression":
      return inside(node.left) || inside(node.right);
    case "CallExpression": {
      const called = node.callee.type === "Identifier" ? stableFunctionDeclaration(search.source, node.callee) : null;
      if (called?.body == null) return false;
      return isPresent(called.returnType) ? mentions(called.returnType.typeAnnotation, search) : returned(called.body).some(inside);
    }
    default: {
      const type = typeOf(node, search.source, depth);
      return type !== null && mentions(type, search) || node.type === "Identifier" && inside(initializerOf(node, search.source));
    }
  }
}

function returned(body: Node): Node[] {
  const values: Node[] = [];
  const visit = (node: Node): false => {
    if (node.type === "ReturnStatement" && node.argument !== null) values.push(node.argument);
    if (!isFunction(node)) forEachOwnAstChild(node, visit);
    return false;
  };
  visit(body);
  return values;
}

function initializerOf(node: Node & { readonly name: string }, source: SourceCode): Node | null {
  const definition = findVariable(source.getScope(node), node.name)?.defs[0];
  if (definition?.type !== "Variable") return null;
  const { id, init } = definition.node as ESTree.VariableDeclarator;
  return id.type === "Identifier" ? init : null;
}

/** The declared type of a name, of a field of a typed value, or of a name taken out of a typed object. */
function typeOf(node: Node, source: SourceCode, depth: number): ESTree.TSType | null {
  if (depth > MAX_DEPTH) return null;
  if (node.type === "MemberExpression") {
    const name = getPropertyName(node);
    const owner = name === null ? null : typeOf(unwrapExpression(node.object), source, depth + 1);
    return owner === null || name === null ? null : fieldType(owner, name, source);
  }
  if (node.type !== "Identifier") return null;
  const definition = findVariable(source.getScope(node), node.name)?.defs[0];
  if (definition === undefined) return null;
  const init = definition.type === "Variable" ? (definition.node as ESTree.VariableDeclarator).init : null;
  const target = patternOf(definition.node, definition.name);
  if (target?.type === "Identifier") return target.typeAnnotation?.typeAnnotation ?? null;
  if (target?.type !== "ObjectPattern") return null;
  const key = fieldHolding(target, definition.name);
  const owner = target.typeAnnotation?.typeAnnotation ?? (init === null ? null : typeOf(unwrapExpression(init), source, depth + 1));
  return key === null || owner === null ? null : fieldType(owner, key, source);
}

/** The pattern of the variable or parameter that declares `name`. */
function patternOf(declaration: Node, name: Node): Node | undefined {
  if (declaration.type === "VariableDeclarator") return declaration.id;
  const pattern = isFunction(declaration) ? declaration.params.find((parameter) => contains(parameter, name)) : undefined;
  return pattern?.type === "AssignmentPattern" ? pattern.left : pattern;
}

/** `contents` for the name `list` in `{ contents: list }`. */
function fieldHolding(pattern: Extract<Node, { type: "ObjectPattern" }>, name: Node): string | null {
  const field = pattern.properties.find((property) => property.type === "Property" && contains(property.value, name));
  return field === undefined ? null : getPropertyName(field);
}

function fieldType(owner: ESTree.TSType, name: string, source: SourceCode): ESTree.TSType | null {
  const declared = owner.type === "TSTypeReference" ? declarationOf(owner, source) : owner;
  const members = declared?.type === "TSInterfaceDeclaration" ? declared.body.body
    : declared?.type === "TSTypeAliasDeclaration" && declared.typeAnnotation.type === "TSTypeLiteral" ? declared.typeAnnotation.members
      : declared?.type === "TSTypeLiteral" ? declared.members : [];
  return objectContract(members)?.members.get(name)?.typeAnnotation?.typeAnnotation ?? null;
}

function declarationOf(type: ESTree.TSTypeReference, source: SourceCode): Node | null {
  const binding = type.typeName.type === "Identifier" ? typeBinding(source, type.typeName) : null;
  return binding?.defs.length === 1 ? binding.defs[0]?.node ?? null : null;
}

function mentions(root: Node, { alias, source }: Search): boolean {
  const seen = new Set<Node>();
  const visit = (node: Node): boolean => {
    if (node === alias) return true;
    if (seen.has(node) || node.type === "TSFunctionType") return false;
    seen.add(node);
    if (node.type === "TSIndexedAccessType") {
      const { indexType, objectType } = node;
      const name = indexType.type === "TSLiteralType" && indexType.literal.type === "Literal" ? indexType.literal.value : null;
      const field = typeof name === "string" ? fieldType(objectType, name, source) : null;
      return field !== null && visit(field);
    }
    const declared = node.type === "TSTypeReference" ? declarationOf(node, source) : null;
    const isShape = declared?.type === "TSInterfaceDeclaration" || declared?.type === "TSTypeAliasDeclaration";
    return isShape && visit(declared) || forEachOwnAstChild(node, visit);
  };
  return visit(root);
}
