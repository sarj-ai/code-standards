/** @fileoverview _zod-refinement — shared AST helpers for Zod object refinement rules. */

import type { ESTree, Node, SourceCode } from "../types.js";
import { forEachOwnAstChild, isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { zodExtensionShape, zodFactory, zodObjectFields, zodObjectShape } from "./_zod-schema.js";

const EQUALITY: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
const SHAPE_KEEPING: ReadonlySet<string> = new Set([
  "strict", "strip", "passthrough", "loose", "catchall", "refine", "superRefine", "check", "describe", "meta", "readonly",
]);
export const ABSENT_MARKERS: ReadonlySet<string> = new Set(["optional", "nullable", "nullish"]);
export const PRESENT_MARKERS: ReadonlySet<string> = new Set(["default", "prefault", "catch", "nonoptional"]);
const PASSTHROUGH_WRAPPERS: ReadonlySet<string> = new Set([
  "describe", "meta", "readonly", "refine", "superRefine", "check", "brand", "overwrite", "register",
  "strict", "strip", "passthrough", "loose", "catchall",
  "min", "max", "length", "nonempty", "trim", "toLowerCase", "toUpperCase",
  "regex", "startsWith", "endsWith", "includes",
  "int", "positive", "negative", "nonnegative", "nonpositive", "finite", "safe", "multipleOf", "gt", "gte", "lt", "lte",
]);
const MAX_SCHEMA_DEPTH = 4;

export interface AbsenceState {
  readonly nullable: boolean | null;
  readonly optional: boolean | null;
}

export interface SchemaFieldAdapter<T> {
  readonly classify: (value: Node, source: SourceCode) => T;
  readonly setOptional: (field: T, optional: boolean) => T;
}

export function isAllowedFieldWrapper(method: string): boolean {
  return ABSENT_MARKERS.has(method) || PRESENT_MARKERS.has(method) || PASSTHROUGH_WRAPPERS.has(method);
}

export function unwrapSchemaAlias(value: Node, source: SourceCode, maxDepth: number): Node {
  let node = unwrapExpression(value);
  for (let depth = 0; depth < maxDepth && node.type === "Identifier"; depth += 1) {
    const init = stableConstInitializer(source, node)?.value;
    if (init === undefined) break;
    node = unwrapExpression(init);
  }
  return node;
}

export function isNullLiteral(node: Node): boolean {
  const value = unwrapExpression(node);
  return value.type === "Literal" && value.value === null && !("regex" in value && value.regex !== undefined);
}

export function isUndefinedLiteral(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Identifier") return value.name === "undefined";
  return value.type === "UnaryExpression" && value.operator === "void";
}

export function isAbsentLiteral(node: Node): boolean {
  return isNullLiteral(node) || isUndefinedLiteral(node);
}

/** Update outer-to-inner absence flags for a Zod wrapper (`optional`, `nullable`, `nullish`, `nonoptional`, `default`, `prefault`, `catch`). */
export function updateAbsenceState(
  state: AbsenceState,
  marker: string,
  call: ESTree.CallExpression,
  isStandaloneFactory: boolean,
): AbsenceState {
  let { nullable, optional } = state;
  switch (marker) {
    case "nullable":
      nullable ??= true;
      break;
    case "optional":
      optional ??= true;
      break;
    case "nullish":
      nullable ??= true;
      optional ??= true;
      break;
    case "nonoptional":
      optional ??= false;
      break;
    case "default":
    case "prefault": {
      const fallback = unwrapDefaultFallback(call.arguments[isStandaloneFactory ? 1 : 0]);
      if (fallback !== null && isUndefinedLiteral(fallback)) {
        optional ??= true;
      } else if (fallback !== null && isNullLiteral(fallback)) {
        optional ??= false;
        nullable ??= true;
      } else {
        optional ??= false;
      }
      break;
    }
    case "catch": {
      const fallback = unwrapDefaultFallback(call.arguments[isStandaloneFactory ? 1 : 0]);
      if (fallback !== null && isNullLiteral(fallback)) nullable ??= true;
      if (fallback !== null && isUndefinedLiteral(fallback)) optional ??= true;
      break;
    }
    default:
      break;
  }
  return { nullable, optional };
}

function unwrapDefaultFallback(node: Node | undefined): Node | null {
  if (node === undefined || node.type === "SpreadElement") return null;
  const expr = unwrapExpression(node);
  if (expr.type === "ArrowFunctionExpression") {
    const inner = expr.body.type === "BlockStatement" ? soleReturn(expr.body) : expr.body;
    return inner === undefined ? null : unwrapExpression(inner);
  }
  return expr;
}

/** Walk a same-file Zod object schema chain (including `.extend`, `.partial`, `.required` and shape-keeping wrappers). */
export function resolveSchemaFields<T>(
  receiver: Node,
  source: SourceCode,
  adapter: SchemaFieldAdapter<T>,
  depth = 0,
): Map<string, T> | null {
  if (depth > MAX_SCHEMA_DEPTH) return null;
  const node = unwrapExpression(receiver);
  if (node.type === "Identifier") {
    const initializer = stableConstInitializer(source, node)?.value;
    return initializer === undefined ? null : resolveSchemaFields(initializer, source, adapter, depth + 1);
  }
  if (node.type !== "CallExpression" || node.optional) return null;
  const chained = resolveChainedSchema(node, source, adapter, depth);
  if (chained !== undefined) return chained;
  const shape = zodObjectShape(node, source);
  return shape === null ? null : applyShapeFields(new Map(), shape, source, adapter);
}

function resolveChainedSchema<T>(
  node: ESTree.CallExpression,
  source: SourceCode,
  adapter: SchemaFieldAdapter<T>,
  depth: number,
): Map<string, T> | null | undefined {
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return undefined;
  const method = getPropertyName(callee);
  if (method !== null && SHAPE_KEEPING.has(method)) return resolveSchemaFields(callee.object, source, adapter, depth + 1);
  if (method === "partial" || method === "required") {
    const mask = parseFieldMask(node);
    if (mask === null) return null;
    const base = resolveSchemaFields(callee.object, source, adapter, depth + 1);
    return base === null ? null : applyOptionalMask(base, mask, method === "partial", adapter);
  }
  const extensionShape = zodExtensionShape(node);
  if (extensionShape === null) return undefined;
  const base = resolveSchemaFields(callee.object, source, adapter, depth + 1);
  return base === null ? null : applyShapeFields(base, extensionShape, source, adapter);
}

function applyShapeFields<T>(
  base: Map<string, T>,
  shape: ESTree.ObjectExpression,
  source: SourceCode,
  adapter: SchemaFieldAdapter<T>,
): Map<string, T> | null {
  if (shape.properties.some((property) => property.type !== "Property" || property.computed)) return null;
  const fields = new Map(base);
  for (const field of zodObjectFields(shape)) {
    fields.set(field.name, adapter.classify(field.property.value, source));
  }
  return fields;
}

function applyOptionalMask<T>(
  base: Map<string, T>,
  mask: "all" | ReadonlySet<string>,
  makeOptional: boolean,
  adapter: SchemaFieldAdapter<T>,
): Map<string, T> {
  return new Map(
    [...base].map(([name, field]) => [name, mask === "all" || mask.has(name) ? adapter.setOptional(field, makeOptional) : field]),
  );
}

function parseFieldMask(call: ESTree.CallExpression): "all" | ReadonlySet<string> | null {
  if (call.arguments.length === 0) return "all";
  if (call.arguments.length > 1) return null;
  const [arg] = call.arguments;
  if (arg === undefined || arg.type === "SpreadElement") return null;
  const mask = unwrapExpression(arg);
  if (mask.type !== "ObjectExpression") return null;
  const keys = new Set<string>();
  for (const prop of mask.properties) {
    if (prop.type !== "Property" || prop.computed) return null;
    const name = getPropertyName(prop);
    const val = unwrapExpression(prop.value);
    if (name === null || val.type !== "Literal" || typeof val.value !== "boolean") return null;
    if (val.value) keys.add(name);
    else keys.delete(name);
  }
  return keys;
}

/** Field reads through the callback's value parameter, or its destructured names. */
export function fieldReader(
  parameter: Node | undefined,
  fields: { readonly has: (key: string) => boolean },
): ((node: Node) => string | null) | null {
  if (parameter?.type === "Identifier") {
    const name = parameter.name;
    return (node) => {
      if (node.type !== "MemberExpression" || node.optional) return null;
      const object = unwrapExpression(node.object);
      const key = getPropertyName(node);
      return object.type === "Identifier" && object.name === name && key !== null && fields.has(key) ? key : null;
    };
  }
  if (parameter?.type !== "ObjectPattern") return null;
  const locals = new Map<string, string>();
  for (const property of parameter.properties) {
    if (property.type !== "Property" || property.computed || property.value.type !== "Identifier") continue;
    const key = getPropertyName(property);
    if (key !== null && fields.has(key)) locals.set(property.value.name, key);
  }
  return (node) => (node.type === "Identifier" ? (locals.get(node.name) ?? null) : null);
}

/** Whether a branch only reports issues through the refinement context (and may return). */
export function onlyAddsIssues(statement: Node, context: string): boolean {
  const statements = statement.type === "BlockStatement" ? statement.body : [statement];
  let reports = false;
  for (const entry of statements) {
    if (entry.type === "ReturnStatement" && entry.argument === null) continue;
    if (entry.type !== "ExpressionStatement" || entry.expression.type !== "CallExpression") return false;
    const callee = unwrapExpression(entry.expression.callee);
    if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "addIssue") return false;
    const object = unwrapExpression(callee.object);
    if (object.type !== "Identifier" || object.name !== context) return false;
    reports = true;
  }
  return reports;
}

/** Whether `root` contains a `return` or `throw` outside nested functions or classes. */
export function mayReturnEarly(root: Node): boolean {
  let found = false;
  const visit = (node: Node): void => {
    if (found) return;
    if (node.type === "ReturnStatement" || node.type === "ThrowStatement") {
      found = true;
      return;
    }
    if (isFunction(node) || node.type === "ClassDeclaration" || node.type === "ClassExpression") return;
    forEachOwnAstChild(node, visit);
  };
  visit(root);
  return found;
}

export function soleReturn(block: ESTree.BlockStatement): Node | undefined {
  if (block.body.length !== 1) return undefined;
  const [stmt] = block.body;
  return stmt?.type === "ReturnStatement" && stmt.argument !== null ? stmt.argument : undefined;
}

export function returnedValue(statement: Node): Node | undefined {
  const sole = statement.type === "BlockStatement" ? soleReturn(statement) : statement;
  return sole?.type === "ReturnStatement" && sole.argument !== null ? sole.argument : undefined;
}

/** Whether every reference to `declId` inside `body` is a `.some(...)` or `.every(...)` call receiver. */
export function isReadOnlyArrayUsage(body: ESTree.BlockStatement, declId: Extract<Node, { type: "Identifier" }>): boolean {
  let safe = true;
  const visit = (node: Node, parent: Node | null, grandParent: Node | null): void => {
    if (!safe || node === declId) return;
    if (node.type === "Identifier" && node.name === declId.name) {
      if (isPropertyKeyOnly(node, parent)) return;
      if (!isArrayQueryTarget(node, parent, grandParent)) safe = false;
      return;
    }
    forEachOwnAstChild(node, (child) => visit(child, node, parent));
  };
  visit(body, null, null);
  return safe;
}

function isPropertyKeyOnly(node: Extract<Node, { type: "Identifier" }>, parent: Node | null): boolean {
  return (
    (parent?.type === "Property" && !parent.computed && parent.key === node && !parent.shorthand) ||
    (parent?.type === "MemberExpression" && !parent.computed && parent.property === node)
  );
}

function isArrayQueryTarget(node: Extract<Node, { type: "Identifier" }>, parent: Node | null, grandParent: Node | null): boolean {
  return (
    parent?.type === "MemberExpression" &&
    !parent.optional &&
    parent.object === node &&
    (getPropertyName(parent) === "some" || getPropertyName(parent) === "every") &&
    grandParent?.type === "CallExpression" &&
    grandParent.callee === parent
  );
}

export function itemPresenceCheck(node: Node, paramName: string): { readonly present: boolean; readonly explicit: boolean } | null {
  const expr = unwrapExpression(node);
  if (expr.type === "Identifier" && expr.name === paramName) return { present: true, explicit: false };
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    const inner = unwrapExpression(expr.argument);
    return inner.type === "Identifier" && inner.name === paramName ? { present: false, explicit: false } : null;
  }
  if (expr.type === "BinaryExpression" && EQUALITY.has(expr.operator)) {
    const equal = expr.operator === "===" || expr.operator === "==";
    const left = unwrapExpression(expr.left);
    const right = unwrapExpression(expr.right);
    const matchesLeft = left.type === "Identifier" && left.name === paramName && isAbsentLiteral(right);
    const matchesRight = right.type === "Identifier" && right.name === paramName && isAbsentLiteral(left);
    if (matchesLeft || matchesRight) return { present: !equal, explicit: true };
  }
  return null;
}

/** Whether the chain around `refinement`, or the `const` it initializes, is an option of a `z.discriminatedUnion`. */
export function isDiscriminatedOption(refinement: Node, source: SourceCode): boolean {
  let schema = outerExpression(refinement);
  let parent = parentOf(schema);
  while ((parent?.type === "MemberExpression" && parent.object === schema) || (parent?.type === "CallExpression" && parent.callee === schema)) {
    schema = outerExpression(parent);
    parent = parentOf(schema);
  }
  if (isOptionSlot(schema, source)) return true;
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(parent), parent.id.name);
  return variable?.references.some(({ identifier }) => isOptionSlot(outerExpression(identifier), source)) ?? false;
}

function isOptionSlot(node: Node, source: SourceCode): boolean {
  const options = parentOf(node);
  if (options?.type !== "ArrayExpression") return false;
  const list = outerExpression(options);
  const call = parentOf(list);
  return call?.type === "CallExpression" && call.arguments[1] === list && zodFactory(call.callee, source) === "discriminatedUnion";
}
