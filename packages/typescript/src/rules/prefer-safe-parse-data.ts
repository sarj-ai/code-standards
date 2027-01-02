/**
 * @fileoverview prefer-safe-parse-data — read `data` of a Zod `safeParse` result instead of choosing it by `success`.
 *
 * A failed result has no `data`, so `parsed.success ? parsed.data : undefined` is `parsed.data`. Another fallback
 * goes after `??`, which is the same only when a parsed value cannot itself be null or undefined.
 * A field is read through `parsed.data?.field`. Without a fallback that needs no proof about the field; with one,
 * the field must be proven non-nullish (or nullable for a `null` fallback) through a plain local schema, or the
 * success branch must already coalesce with the same pure fallback.
 * `no-missing-money-as-zero` rejects `amount ?? 0`, so a choice between money and zero is left alone.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsReference, type TsVariable } from "../types.js";
import { forEachOwnAstChild, isConstAssertion, isErasedExpression, outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer, type StableConstInitializer, stableValueBinding, typeOnlyReference } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticValue } from "../utils/static-string.js";
import { isMonetaryAccess, isZeroLiteral } from "./_monetary-zero.js";
import { zodOutput } from "./_zod-output.js";
import {
  ZOD_PARSE_METHODS,
  ZOD_STANDALONE_PARSE_FUNCTIONS,
  zodFactory,
  zodObjectFields,
  zodObjectShape,
  zodSchemaChain,
} from "./_zod-schema.js";

const NAME = "prefer-safe-parse-data";
const ASYNC_METHODS: ReadonlySet<string> = new Set(["safeParseAsync", "spa"]);
const LOOSER_THAN_NULLISH: ReadonlySet<string> = new Set([
  "ArrowFunctionExpression", "AssignmentExpression", "ConditionalExpression", "SequenceExpression", "YieldExpression",
]);
const OBJECT_FACTORIES: ReadonlySet<string> = new Set(["object", "looseObject", "strictObject"]);
const STRING_FACTORIES: ReadonlySet<string> = new Set([
  "coerce.string", "email", "iso.date", "iso.datetime", "iso.duration", "iso.time", "string", "url", "uuid",
]);
const OTHER_SCALAR_FACTORIES: ReadonlySet<string> = new Set([
  "bigint", "boolean", "coerce.bigint", "coerce.boolean", "coerce.number", "date", "int", "number",
]);
const ZERO_ARG_FIELD_METHODS: ReadonlySet<string> = new Set([
  "brand", "email", "finite", "int", "loose", "negative", "nonempty", "nonnegative", "nonpositive",
  "passthrough", "positive", "readonly", "safe", "strict", "strip", "toLowerCase", "toUpperCase", "trim", "url", "uuid",
]);
const NUMBER_ARG_FIELD_METHODS: ReadonlySet<string> = new Set([
  "gt", "gte", "length", "lt", "lte", "max", "min", "multipleOf",
]);
const STRING_ARG_FIELD_METHODS: ReadonlySet<string> = new Set([
  "describe", "endsWith", "includes", "startsWith",
]);
const OBJECT_PASSTHROUGH_METHODS: ReadonlySet<string> = new Set([
  "brand", "describe", "loose", "passthrough", "readonly", "strict", "strip",
]);
const TUPLE_PASSTHROUGH_METHODS: ReadonlySet<string> = new Set([
  "brand", "describe", "readonly",
]);
const EMBEDDING_ZERO_ARG_METHODS: ReadonlySet<string> = new Set([
  "array", "exactOptional", "nullable", "nullish", "optional",
]);
const SINGLE_ARG_CONTAINERS: ReadonlySet<string> = new Set([
  "array", "nullable", "nullish", "optional", "readonly", "set",
]);
const TWO_ARG_CONTAINERS: ReadonlySet<string> = new Set(["map", "record"]);
const ARRAY_ARG_COMBINATORS: ReadonlySet<string> = new Set(["tuple", "union", "xor"]);
const UNION_WRAPPER_METHODS: ReadonlySet<string> = new Set([
  "brand", "catch", "check", "default", "describe", "exactOptional", "meta", "nullable", "nullish",
  "optional", "prefault", "readonly", "refine", "superRefine",
]);
const STANDALONE_UNION_WRAPPERS: ReadonlySet<string> = new Set([
  "catch", "nonoptional", "nullable", "nullish", "optional", "prefault", "readonly",
]);
const ARITHMETIC_BINARY_OPS: ReadonlySet<string> = new Set([
  "+", "-", "*", "/", "%", "**", "<<", ">>", ">>>", "&", "|", "^",
]);
const ARITHMETIC_UNARY_OPS: ReadonlySet<string> = new Set(["+", "-", "~"]);
const ARITHMETIC_ASSIGN_OPS: ReadonlySet<string> = new Set([
  "+=", "-=", "*=", "/=", "%=", "**=", "<<=", ">>=", ">>>=", "&=", "|=", "^=",
]);
const NON_NEGATIVE_INT = /^(?:0|[1-9]\d*)$/u;

/** The value a branch gives: `null` stands for a bare `return;`. */
type Value = ESTree.Expression | null;

interface Choice {
  readonly result: Identifier;
  /** The reads after `data`, from the outside in: `parsed.data.meta` and `parsed.data.meta.count`. */
  readonly reads: readonly ESTree.MemberExpression[];
  readonly fallback: Value;
  readonly reusedFallback: boolean;
}

interface ProvenOutput {
  readonly null: boolean;
  readonly kind?: "array" | "string" | "tuple";
}

function bindsLooser(node: Node): boolean {
  return LOOSER_THAN_NULLISH.has(node.type) || node.type === "LogicalExpression" && node.operator !== "??";
}

function choiceOf(test: Node, whenTrue: Value, whenFalse: Value, source: SourceCode): Choice | null {
  const negated = test.type === "UnaryExpression" && test.operator === "!";
  const condition = negated ? test.argument : test;
  const result = resultOf(condition, "success");
  const [rawData, fallback] = negated ? [whenFalse, whenTrue] : [whenTrue, whenFalse];
  if (result === null || rawData === null) return null;
  const reused = reusedCoalesceData(rawData, fallback, source);
  const data = reused ?? rawData;
  const reads: ESTree.MemberExpression[] = [];
  let selected: Node = data.type === "ChainExpression" ? data.expression : data;
  while (resultOf(selected, "data")?.name !== result.name) {
    if (selected.type !== "MemberExpression" || !isAllowedReadProperty(selected)) return null;
    reads.unshift(selected);
    selected = selected.object;
  }
  const [first] = reads;
  if (reused !== null && first === undefined) return null;
  const isPlain = first === undefined ? selected === data : !first.optional && dotAccess(condition) !== null && dotAccess(selected) !== null;
  return isPlain ? { result, reads, fallback, reusedFallback: reused !== null } : null;
}

function reusedCoalesceData(data: ESTree.Expression, fallback: Value, source: SourceCode): ESTree.Expression | null {
  if (data.type !== "LogicalExpression" || data.operator !== "??" ||
    fallback === null || isUndefined(fallback, source) ||
    hasSideEffect(data.right, source) || hasSideEffect(fallback, source) ||
    !sameTokens(data.right, fallback, source)) return null;
  return data.left;
}

function sameTokens(left: Node, right: Node, source: SourceCode): boolean {
  const a = source.getTokens(left);
  const b = source.getTokens(right);
  return a.length === b.length && a.every((token, index) => token.type === b[index]?.type && token.value === b[index]?.value);
}

function isAllowedReadProperty(member: ESTree.MemberExpression): boolean {
  if (!member.computed) return member.property.type === "Identifier";
  return member.property.type === "Literal" || member.property.type === "Identifier";
}

function dotAccess(node: Node): ESTree.MemberExpression | null {
  return node.type === "MemberExpression" && !node.computed && !node.optional ? node : null;
}

function resultOf(node: Node, property: string): Identifier | null {
  if (node.type !== "MemberExpression" || getPropertyName(node) !== property) return null;
  return node.object.type === "Identifier" ? node.object : null;
}

function returnIn(node: Node | null | undefined): ESTree.ReturnStatement | null {
  const statement = node?.type === "BlockStatement" && node.body.length === 1 ? node.body[0] : node;
  return statement?.type === "ReturnStatement" ? statement : null;
}

function nextStatement(statement: Node): Node | undefined {
  const siblings = siblingsOf(statement);
  return siblings[siblings.indexOf(statement) + 1];
}

function siblingsOf(statement: Node): readonly Node[] {
  const parent = parentOf(statement);
  if (parent?.type === "SwitchCase") return parent.consequent;
  return parent?.type === "BlockStatement" || parent?.type === "Program" || parent?.type === "StaticBlock" ? parent.body : [];
}

function parsedSchema(value: ESTree.Expression, source: SourceCode, direct: boolean): Node | null {
  const call = value.type === "AwaitExpression" ? value.argument : value;
  if (call.type !== "CallExpression" || call.callee.type !== "MemberExpression" && call.callee.type !== "Identifier") return null;
  const factory = zodFactory(call.callee, source);
  const standalone = factory !== null && ZOD_STANDALONE_PARSE_FUNCTIONS.has(factory);
  if (direct && (!isDirectCall(call) || !hasOrdinaryArguments(call, standalone ? 2 : 1))) return null;
  const method = standalone ? factory : getPropertyName(call.callee);
  if (value.type === "AwaitExpression" ? !ASYNC_METHODS.has(method ?? "") : method !== "safeParse") return null;
  if (standalone) return call.arguments[0] ?? null;
  return call.callee.type === "MemberExpression" ? call.callee.object : null;
}

function isUndefined(value: Value, source: SourceCode): boolean {
  return value === null ||
    value.type === "Identifier" && value.name === "undefined" && isUnshadowedGlobal(source, value) ||
    value.type === "UnaryExpression" && value.operator === "void" && value.argument.type === "Literal";
}

function isPureNull(value: Value, source: SourceCode): boolean {
  return value !== null && staticValue(value)?.value === null && !hasSideEffect(value, source);
}

type Verdict = "readData" | "useFallback" | "checkFallback" | "checkNull" | "readField" | "useFieldFallback" | "reuseFieldFallback";

function verdictOf(schema: Node, fallback: Value, source: SourceCode): Verdict | null {
  const output = zodOutput(schema, source);
  if (output === null) return null;
  if (isUndefined(fallback, source)) return "readData";
  const isNull = isPureNull(fallback, source);
  if (output.undefined || output.null && !isNull) return null;
  if (!output.assumed) return "useFallback";
  return isNull ? "checkNull" : "checkFallback";
}

function usesNodeToParse(node: Node, source: SourceCode): boolean {
  const parent = parentOf(node);
  if (parent?.type === "CallExpression") {
    return isDirectCall(parent) && hasOrdinaryArguments(parent, 2) && parent.arguments[0] === node &&
      ZOD_STANDALONE_PARSE_FUNCTIONS.has(zodFactory(parent.callee, source) ?? "");
  }
  const method = parent === null ? null : dotAccess(parent);
  if (method === null || method.object !== node ||
    !ZOD_PARSE_METHODS.has(getPropertyName(method) ?? "")) return false;
  const call = parentOf(method);
  return call?.type === "CallExpression" && call.callee === method && !call.optional && hasOrdinaryArguments(call, 1);
}

function isDirectCall(call: ESTree.CallExpression): boolean {
  if (call.optional) return false;
  let callee: Node = call.callee;
  while (callee.type === "MemberExpression") {
    if (dotAccess(callee) === null) return false;
    callee = callee.object;
  }
  return callee.type === "Identifier" || callee.type === "CallExpression";
}

function hasOrdinaryArguments(call: ESTree.CallExpression, count: number): boolean {
  return call.arguments.length === count && call.arguments.every((argument) => argument.type !== "SpreadElement");
}

function isPlainObjectShape(shape: ESTree.ObjectExpression): boolean {
  // Zod copies the shape. Reading a sibling getter during that copy can replace the selected field's schema.
  return shape.properties.every((property) => property.type === "Property" && property.kind === "init" &&
    !property.method && !property.computed && getPropertyName(property) !== "__proto__");
}

function isSafeSchemaReference(
  reference: TsReference,
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): boolean {
  if (reference.isWrite() || typeOnlyReference(reference) || usesNodeToParse(reference.identifier, source)) return true;
  return isEmbeddedInSafeSchema(reference.identifier, source, seen);
}

function isEmbeddedInSafeSchema(node: Node, source: SourceCode, seen: ReadonlySet<TsVariable>): boolean {
  let current: Node = node;
  for (;;) {
    if (usesNodeToParse(current, source)) return true;
    const parent = parentOf(current);
    if (parent === null) return false;
    if (parent.type === "VariableDeclarator" && parent.init === current) {
      return isSafeLocalBinding(parent, source, seen);
    }
    const next = enclosingSafeSchema(current, parent, source);
    if (next === null) return false;
    current = next;
  }
}

function isSafeLocalBinding(
  declarator: ESTree.VariableDeclarator,
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): boolean {
  if (declarator.id.type !== "Identifier" || declarator.id.typeAnnotation != null) return false;
  const statement = parentOf(declarator);
  if (statement?.type !== "VariableDeclaration" || statement.kind !== "const" ||
    statement.declarations.length !== 1 || parentOf(statement)?.type === "ExportNamedDeclaration") return false;
  const variable = findVariable(source.getScope(declarator.id), declarator.id.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return false;
  if (seen.has(variable)) return true;
  const nextSeen = new Set([...seen, variable]);
  return variable.references.every((reference) => isSafeSchemaReference(reference, source, nextSeen));
}

function enclosingSafeSchema(current: Node, parent: Node, source: SourceCode): Node | null {
  return enclosingMethodCall(current, parent, source) ??
    enclosingObjectProperty(current, parent, source) ??
    enclosingContainerCall(current, parent, source) ??
    enclosingCombinatorArray(parent, source);
}

function enclosingMethodCall(current: Node, parent: Node, source: SourceCode): Node | null {
  const member = dotAccess(parent);
  if (member === null || member.object !== current) return null;
  const call = parentOf(member);
  const method = getPropertyName(member);
  return call?.type === "CallExpression" && call.callee === member && isDirectCall(call) &&
    method !== null && isSafeEmbeddingMethod(method, call, source) ? call : null;
}

function enclosingObjectProperty(current: Node, parent: Node, source: SourceCode): Node | null {
  if (parent.type !== "Property" || parent.value !== current || parent.kind !== "init" ||
    parent.method || parent.computed || getPropertyName(parent) === "__proto__") return null;
  const shape = parentOf(parent);
  if (shape?.type !== "ObjectExpression" || !isPlainObjectShape(shape)) return null;
  const call = parentOf(shape);
  return call?.type === "CallExpression" && isDirectCall(call) && hasOrdinaryArguments(call, 1) &&
    call.arguments[0] === shape && OBJECT_FACTORIES.has(zodFactory(call.callee, source) ?? "") ? call : null;
}

function enclosingContainerCall(current: Node, parent: Node, source: SourceCode): Node | null {
  if (parent.type !== "CallExpression" || !isDirectCall(parent)) return null;
  const factory = zodFactory(parent.callee, source);
  if (factory === null) return null;
  const singleArg = (SINGLE_ARG_CONTAINERS.has(factory) || factory === "record") &&
    hasOrdinaryArguments(parent, 1) && parent.arguments[0] === current;
  const twoArg = TWO_ARG_CONTAINERS.has(factory) && hasOrdinaryArguments(parent, 2) &&
    (parent.arguments[0] === current || parent.arguments[1] === current);
  return singleArg || twoArg ? parent : null;
}

function enclosingCombinatorArray(parent: Node, source: SourceCode): Node | null {
  if (parent.type !== "ArrayExpression" || !parent.elements.every((el) => el !== null && el.type !== "SpreadElement")) return null;
  const call = parentOf(parent);
  if (call?.type !== "CallExpression" || !isDirectCall(call)) return null;
  const factory = zodFactory(call.callee, source);
  const unaryCombinator = factory !== null && ARRAY_ARG_COMBINATORS.has(factory) &&
    hasOrdinaryArguments(call, 1) && call.arguments[0] === parent;
  const discriminated = factory === "discriminatedUnion" && hasOrdinaryArguments(call, 2) &&
    call.arguments[1] === parent && call.arguments[0]?.type === "Literal" && typeof call.arguments[0].value === "string";
  return unaryCombinator || discriminated ? call : null;
}

function isSafeEmbeddingMethod(name: string, call: ESTree.CallExpression, source: SourceCode): boolean {
  if (EMBEDDING_ZERO_ARG_METHODS.has(name)) return call.arguments.length === 0;
  if (name === "catch") {
    const [arg] = call.arguments;
    return hasOrdinaryArguments(call, 1) && arg !== undefined && isSafeCatchArgument(arg) !== null;
  }
  if (name === "transform") return pureTransformOutput(call, source) !== null;
  return isSafeFieldMethod(name, call);
}

function resolveLocalSchema(
  schema: Node,
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): { readonly node: Node; readonly seen: ReadonlySet<TsVariable> } | null {
  if (schema.type !== "Identifier") return { node: schema, seen };
  const local = stableConstInitializer(source, schema);
  if (local === null || seen.has(local.variable)) return null;
  const statement = removableStatement(local);
  if (statement === null || parentOf(statement)?.type === "ExportNamedDeclaration") return null;
  const nextSeen = new Set([...seen, local.variable]);
  if (!local.variable.references.every((reference) => isSafeSchemaReference(reference, source, nextSeen))) return null;
  return { node: local.value, seen: nextSeen };
}

function fieldVerdictOf(
  schema: Node,
  choice: Choice,
  source: SourceCode,
): Verdict | null {
  const { reads, fallback, reusedFallback } = choice;
  if (reusedFallback) {
    const data = zodOutput(schema, source);
    return data === null || data.null || data.undefined ? null : "reuseFieldFallback";
  }
  // Replacing a bare return or `void` can hide an unrelated catch from no-sentinel-return-on-catch.
  if (fallback === null || fallback.type === "UnaryExpression" && fallback.operator === "void" && fallback.argument.type === "Literal") return null;
  if (fallback.type === "Identifier" && fallback.name === "undefined") {
    if (!isUnshadowedGlobal(source, fallback)) return null;
    // Reading a field of null throws, and `?.` would hide that.
    const data = zodOutput(schema, source);
    return data === null || data.null || data.undefined ? null : "readField";
  }
  if (reads.some((read) => read.computed && read.property.type === "Identifier")) return null;
  const output = resolveFieldPath(schema, reads, source, new Set());
  if (output === null) return null;
  const isNull = isPureNull(fallback, source);
  return output.null && !isNull ? null : "useFieldFallback";
}

function resolveFieldPath(
  schema: Node,
  reads: readonly ESTree.MemberExpression[],
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): ProvenOutput | null {
  const [read, ...rest] = reads;
  if (read === undefined) return provenSchemaOutput(schema, source, seen);
  if (rest.length === 0 && getPropertyName(read) === "length") {
    const owner = provenSchemaOutput(schema, source, seen);
    if (owner !== null && !owner.null && owner.kind !== undefined) return { null: false };
  }
  return resolveObjectField(schema, read, rest, source, seen) ??
    resolveTupleElement(schema, read, rest, source, seen);
}

function resolveObjectField(
  schema: Node,
  read: ESTree.MemberExpression,
  rest: readonly ESTree.MemberExpression[],
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): ProvenOutput | null {
  const target = peelPassthrough(schema, source, seen, OBJECT_PASSTHROUGH_METHODS);
  if (target === null || !OBJECT_FACTORIES.has(target.factory) || !hasOrdinaryArguments(target.node, 1)) return null;
  const shape = zodObjectShape(target.node, source);
  const field = getPropertyName(read);
  if (shape === null || target.node.arguments[0] !== shape || !isPlainObjectShape(shape) || field === null) return null;
  const fieldNode = zodObjectFields(shape).find(({ name }) => name === field)?.property.value ?? null;
  return fieldNode === null ? null : resolveFieldPath(fieldNode, rest, source, target.seen);
}

function resolveTupleElement(
  schema: Node,
  read: ESTree.MemberExpression,
  rest: readonly ESTree.MemberExpression[],
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): ProvenOutput | null {
  const target = peelPassthrough(schema, source, seen, TUPLE_PASSTHROUGH_METHODS);
  if (target === null || target.factory !== "tuple" || !isSafeTupleCall(target.node) ||
    !read.computed || read.property.type !== "Literal" || "regex" in read.property || "bigint" in read.property) return null;
  const key = getPropertyName(read);
  const items = target.node.arguments[0];
  if (key === null || !NON_NEGATIVE_INT.test(key) || items?.type !== "ArrayExpression") return null;
  const element = items.elements[Number(key)];
  return element == null || element.type === "SpreadElement" ? null : resolveFieldPath(element, rest, source, target.seen);
}

function peelPassthrough(
  input: Node,
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
  allowedMethods: ReadonlySet<string>,
): { readonly node: ESTree.CallExpression; readonly factory: string; readonly seen: ReadonlySet<TsVariable> } | null {
  let current: Node = input;
  let currentSeen = seen;
  for (;;) {
    const resolved = resolveLocalSchema(current, source, currentSeen);
    if (resolved === null || resolved.node.type !== "CallExpression" || !isDirectCall(resolved.node)) return null;
    const call = resolved.node;
    currentSeen = resolved.seen;
    const factory = zodFactory(call.callee, source);
    if (factory !== null) {
      if (factory === "readonly" && hasOrdinaryArguments(call, 1)) {
        const [inner] = call.arguments;
        if (inner === undefined) return null;
        current = inner;
        continue;
      }
      return { node: call, factory, seen: currentSeen };
    }
    const callee = dotAccess(call.callee);
    const method = callee === null ? null : getPropertyName(callee);
    if (callee === null || method === null || !allowedMethods.has(method) || !isSafeFieldMethod(method, call)) return null;
    current = callee.object;
  }
}

function provenSchemaOutput(
  input: Node,
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): ProvenOutput | null {
  const resolved = resolveLocalSchema(input, source, seen);
  if (resolved === null || resolved.node.type !== "CallExpression" || !isDirectCall(resolved.node)) return null;
  const call = resolved.node;
  const factory = zodFactory(call.callee, source);
  if (factory !== null) return provenFactoryOutput(factory, call, source, resolved.seen);
  const callee = dotAccess(call.callee);
  const method = callee === null ? null : getPropertyName(callee);
  if (callee === null || method === null) return null;
  const receiver = provenSchemaOutput(callee.object, source, resolved.seen);
  return receiver === null ? null : provenMethodOutput(method, call, receiver, source);
}

function provenFactoryOutput(
  factory: string,
  call: ESTree.CallExpression,
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): ProvenOutput | null {
  if (STRING_FACTORIES.has(factory)) return call.arguments.length === 0 ? { null: false, kind: "string" } : null;
  if (OTHER_SCALAR_FACTORIES.has(factory)) return call.arguments.length === 0 ? { null: false } : null;
  if (OBJECT_FACTORIES.has(factory)) return provenObjectFactoryOutput(call, source);
  return provenCollectionFactoryOutput(factory, call, source, seen) ??
    provenCompositeFactoryOutput(factory, call, source, seen);
}

function provenObjectFactoryOutput(call: ESTree.CallExpression, source: SourceCode): ProvenOutput | null {
  if (!hasOrdinaryArguments(call, 1)) return null;
  const shape = zodObjectShape(call, source);
  return shape !== null && call.arguments[0] === shape && isPlainObjectShape(shape) ? { null: false } : null;
}

function provenCollectionFactoryOutput(
  factory: string,
  call: ESTree.CallExpression,
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): ProvenOutput | null {
  switch (factory) {
    case "null":
      return call.arguments.length === 0 ? { null: true } : null;
    case "literal":
      return provenLiteralOutput(call);
    case "enum":
      return isProvenEnumCall(call, source) ? { null: false, kind: "string" } : null;
    case "array":
      return hasOrdinaryArguments(call, 1) ? { null: false, kind: "array" } : null;
    case "tuple":
      return isSafeTupleCall(call) ? { null: false, kind: "tuple" } : null;
    case "set":
      return hasOrdinaryArguments(call, 1) ? { null: false } : null;
    case "map":
      return hasOrdinaryArguments(call, 2) ? { null: false } : null;
    case "record":
      return isSafeRecordCall(call, source, seen) ? { null: false } : null;
    default:
      return null;
  }
}

function isSafeRecordCall(call: ESTree.CallExpression, source: SourceCode, seen: ReadonlySet<TsVariable>): boolean {
  if (hasOrdinaryArguments(call, 1)) return true;
  if (!hasOrdinaryArguments(call, 2)) return false;
  const second = call.arguments[1];
  if (second === undefined) return false;
  const resolved = resolveLocalSchema(second, source, seen);
  return resolved !== null && resolved.node.type === "CallExpression" && zodSchemaChain(resolved.node, source) !== null;
}

function provenCompositeFactoryOutput(
  factory: string,
  call: ESTree.CallExpression,
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): ProvenOutput | null {
  const [first, second] = call.arguments;
  switch (factory) {
    case "nullable":
      return hasOrdinaryArguments(call, 1) && first !== undefined && provenSchemaOutput(first, source, seen) !== null
        ? { null: true } : null;
    case "readonly":
      return hasOrdinaryArguments(call, 1) && first !== undefined ? provenSchemaOutput(first, source, seen) : null;
    case "union":
      return hasOrdinaryArguments(call, 1) ? provenUnionOutput(first, source, seen) : null;
    case "discriminatedUnion":
      return hasOrdinaryArguments(call, 2) && first?.type === "Literal" && typeof first.value === "string"
        ? provenUnionOutput(second, source, seen) : null;
    default:
      return null;
  }
}

function unwrapConstAssertion(node: Node): Node {
  return isConstAssertion(node) && (node.type === "TSAsExpression" || node.type === "TSTypeAssertion")
    ? node.expression : node;
}

function provenLiteralOutput(call: ESTree.CallExpression): ProvenOutput | null {
  if (!hasOrdinaryArguments(call, 1)) return null;
  const [values] = call.arguments;
  if (values === undefined) return null;
  if (values.type === "Literal" && !("regex" in values)) {
    const isNull = values.value === null && !("bigint" in values);
    return typeof values.value === "string" ? { null: false, kind: "string" } : { null: isNull };
  }
  const array = unwrapConstAssertion(values);
  if (array.type !== "ArrayExpression" || array.elements.length === 0) return null;
  let hasNull = false;
  let allStrings = true;
  for (const el of array.elements) {
    if (el?.type !== "Literal" || "regex" in el) return null;
    if (el.value === null && !("bigint" in el)) hasNull = true;
    if (typeof el.value !== "string") allStrings = false;
  }
  return allStrings ? { null: false, kind: "string" } : { null: hasNull };
}

function isProvenEnumCall(call: ESTree.CallExpression, source: SourceCode): boolean {
  if (!hasOrdinaryArguments(call, 1)) return false;
  const [values] = call.arguments;
  if (values === undefined) return false;
  if (isStringLiteralArray(unwrapConstAssertion(values))) return true;
  if (values.type !== "Identifier") return false;
  const local = stableConstInitializer(source, values);
  if (local === null) return false;
  const statement = parentOf(local.declaration);
  if (statement?.type !== "VariableDeclaration" || statement.kind !== "const" ||
    parentOf(statement)?.type === "ExportNamedDeclaration" ||
    !isStringLiteralArray(unwrapConstAssertion(local.value))) return false;
  return local.variable.references.every((reference) => {
    if (reference.isWrite() || typeOnlyReference(reference)) return true;
    const parent = parentOf(reference.identifier);
    return parent?.type === "CallExpression" && isDirectCall(parent) &&
      hasOrdinaryArguments(parent, 1) && parent.arguments[0] === reference.identifier &&
      zodFactory(parent.callee, source) === "enum";
  });
}

function isStringLiteralArray(node: Node): boolean {
  return node.type === "ArrayExpression" && node.elements.length > 0 &&
    node.elements.every((el) => el?.type === "Literal" && typeof el.value === "string");
}

function isSafeTupleCall(call: ESTree.CallExpression): boolean {
  if (!hasOrdinaryArguments(call, 1)) return false;
  const items = call.arguments[0];
  return items?.type === "ArrayExpression" &&
    items.elements.every((el) => el !== null && el.type !== "SpreadElement");
}

function provenUnionOutput(
  options: Node | undefined,
  source: SourceCode,
  seen: ReadonlySet<TsVariable>,
): ProvenOutput | null {
  if (options?.type !== "ArrayExpression" || options.elements.length === 0) return null;
  const outputs: ProvenOutput[] = [];
  for (const element of options.elements) {
    if (element === null || element.type === "SpreadElement") return null;
    const output = provenSchemaOutput(element, source, seen);
    if (output === null) return null;
    outputs.push(output);
  }
  const hasNull = outputs.some((output) => output.null);
  const firstKind = outputs[0]?.kind;
  const sameKind = firstKind !== undefined && outputs.every((output) => output.kind === firstKind) ? firstKind : undefined;
  return sameKind !== undefined && !hasNull ? { null: false, kind: sameKind } : { null: hasNull };
}

function provenMethodOutput(
  name: string,
  call: ESTree.CallExpression,
  receiver: ProvenOutput,
  source: SourceCode,
): ProvenOutput | null {
  switch (name) {
    case "nullable":
      return call.arguments.length === 0 ? { null: true } : null;
    case "array":
      return call.arguments.length === 0 ? { null: false, kind: "array" } : null;
    case "transform":
      return pureTransformOutput(call, source);
    case "catch": {
      const [arg] = call.arguments;
      const caught = hasOrdinaryArguments(call, 1) && arg !== undefined ? isSafeCatchArgument(arg) : null;
      if (caught === null) return null;
      const isNull = receiver.null || caught.null;
      const kind = !isNull && receiver.kind !== undefined && receiver.kind === caught.kind ? receiver.kind : undefined;
      return kind !== undefined ? { null: false, kind } : { null: isNull };
    }
    default:
      return isSafeFieldMethod(name, call) ? receiver : null;
  }
}

function pureTransformOutput(call: ESTree.CallExpression, source: SourceCode): ProvenOutput | null {
  if (!hasOrdinaryArguments(call, 1)) return null;
  const [callback] = call.arguments;
  if (callback?.type !== "ArrowFunctionExpression" || callback.async || !callback.expression ||
    !callback.params.every((param) => param.type === "Identifier")) return null;
  const body = callback.body;
  if (hasSideEffect(body, source)) return null;
  if (body.type === "ArrayExpression" && body.elements.every((el) => el !== null && el.type !== "SpreadElement")) {
    return { null: false, kind: "array" };
  }
  if (body.type === "ObjectExpression" && isPlainObjectShape(body)) return { null: false };
  if (body.type === "TemplateLiteral") return { null: false, kind: "string" };
  return null;
}

function isSafeCatchArgument(node: Node): ProvenOutput | null {
  if (node.type === "Literal" && !("regex" in node)) {
    if (node.value === null && !("bigint" in node)) return { null: true };
    return typeof node.value === "string" ? { null: false, kind: "string" } : { null: false };
  }
  if (isSignedNumberLiteral(node)) return { null: false };
  if (node.type === "ArrayExpression" && node.elements.length === 0) return { null: false, kind: "array" };
  if (node.type === "ObjectExpression" && node.properties.length === 0) return { null: false };
  return null;
}

function isSignedNumberLiteral(node: Node | undefined): boolean {
  if (node === undefined) return false;
  if (node.type === "Literal" && typeof node.value === "number") return true;
  return node.type === "UnaryExpression" && (node.operator === "-" || node.operator === "+") &&
    node.argument.type === "Literal" && typeof node.argument.value === "number";
}

function isSafeFieldMethod(name: string, call: ESTree.CallExpression): boolean {
  if (!isDirectCall(call)) return false;
  if (ZERO_ARG_FIELD_METHODS.has(name)) return call.arguments.length === 0;
  if (NUMBER_ARG_FIELD_METHODS.has(name)) {
    return call.arguments.length === 1 && isSignedNumberLiteral(call.arguments[0]);
  }
  if (STRING_ARG_FIELD_METHODS.has(name)) {
    const [text] = call.arguments;
    return call.arguments.length === 1 && text?.type === "Literal" && typeof text.value === "string";
  }
  if (name === "regex") {
    const [pattern] = call.arguments;
    return call.arguments.length === 1 && pattern?.type === "Literal" && "regex" in pattern;
  }
  return false;
}

type VisibleTarget = Node | "dynamic-multi-object";

function isWideningFieldRead(schema: Node, reads: readonly ESTree.MemberExpression[], source: SourceCode): boolean {
  const targets = visibleFieldTargets(schema, reads, source, new Set());
  if (targets.some((target) => target === "dynamic-multi-object" || isUnionSchema(target, source, new Set()))) return true;
  return targets.length > 1 && !targets.every((target) => target !== "dynamic-multi-object" && isPrimitiveLiteralSchema(target, source));
}

function isPrimitiveLiteralSchema(input: Node, source: SourceCode): boolean {
  const node = unwrapConst(input, source, new Set());
  if (node === null || node.type !== "CallExpression") return false;
  return zodFactory(node.callee, source) === "literal" && hasOrdinaryArguments(node, 1) &&
    node.arguments[0]?.type === "Literal" && !("regex" in node.arguments[0]);
}

function isVisibleTupleTarget(schema: Node, reads: readonly ESTree.MemberExpression[], source: SourceCode): boolean {
  const targets = visibleFieldTargets(schema, reads, source, new Set());
  return targets.some((target) => target === "dynamic-multi-object" || isTupleSchema(target, source, new Set()));
}

function visibleFieldTargets(
  input: Node,
  reads: readonly ESTree.MemberExpression[],
  source: SourceCode,
  seen: ReadonlySet<Node>,
): readonly VisibleTarget[] {
  const node = unwrapConst(input, source, seen);
  if (node === null || seen.has(node)) return [];
  if (reads.length === 0) return [node];
  if (node.type !== "CallExpression") return [];
  const [read, ...rest] = reads;
  if (read === undefined) return [node];
  const nextSeen = new Set([...seen, node]);
  const branches = visibleUnionBranches(node, source);
  if (branches !== null) {
    return branches.flatMap((branch) => visibleFieldTargets(branch, reads, source, nextSeen));
  }
  const next = visibleFieldStep(node, read, source);
  if (next === "dynamic-multi-object") return [next];
  if (next === null) return [];
  return visibleFieldTargets(next.node, next.consumed ? rest : reads, source, nextSeen);
}

function visibleUnionBranches(node: ESTree.CallExpression, source: SourceCode): readonly Node[] | null {
  const factory = zodFactory(node.callee, source);
  if (factory === "union" || factory === "xor") return arrayElementsOf(node.arguments[0]);
  if (factory === "discriminatedUnion") return arrayElementsOf(node.arguments[1]);
  if (factory !== null) return null;
  const callee = dotAccess(node.callee);
  const method = callee === null ? null : getPropertyName(callee);
  if (callee === null || method !== "or") return null;
  const [other] = node.arguments;
  return other !== undefined && other.type !== "SpreadElement" ? [callee.object, other] : [callee.object];
}

function arrayElementsOf(node: Node | undefined): readonly Node[] | null {
  if (node?.type !== "ArrayExpression") return null;
  return node.elements.flatMap((el) => el !== null && el.type !== "SpreadElement" ? [el] : []);
}

function visibleFieldStep(
  node: ESTree.CallExpression,
  read: ESTree.MemberExpression,
  source: SourceCode,
): { readonly node: Node; readonly consumed: boolean } | "dynamic-multi-object" | null {
  if (zodFactory(node.callee, source) === null) {
    const methodStep = visibleOuterMethodStep(node, read) ?? visiblePassthroughStep(node);
    if (methodStep !== null) return methodStep;
  }
  const chain = zodSchemaChain(node, source);
  if (chain === null) return null;
  if (STANDALONE_UNION_WRAPPERS.has(chain.factory)) {
    const [inner] = chain.base.arguments;
    return inner !== undefined && inner.type !== "SpreadElement" ? { node: inner, consumed: false } : null;
  }
  const shape = zodObjectShape(chain.base, source);
  if (read.computed && read.property.type === "Identifier") {
    return visibleDynamicField(chain.factory, chain.base, shape);
  }
  return visibleStaticField(chain.factory, chain.base, shape, read);
}

function visibleOuterMethodStep(
  node: ESTree.CallExpression,
  read: ESTree.MemberExpression,
): { readonly node: Node; readonly consumed: boolean } | null {
  const callee = dotAccess(node.callee);
  const method = callee === null ? null : getPropertyName(callee);
  if (callee === null || method !== "array" || node.arguments.length !== 0) return null;
  const key = read.computed && read.property.type === "Identifier" ? "0" : getPropertyName(read);
  return key !== null && NON_NEGATIVE_INT.test(key) ? { node: callee.object, consumed: true } : null;
}

function visiblePassthroughStep(node: ESTree.CallExpression): { readonly node: Node; readonly consumed: boolean } | null {
  const callee = dotAccess(node.callee);
  const method = callee === null ? null : getPropertyName(callee);
  if (callee === null || method === null) return null;
  if (method === "pipe") {
    const [target] = node.arguments;
    return target !== undefined && target.type !== "SpreadElement" ? { node: target, consumed: false } : null;
  }
  return OBJECT_PASSTHROUGH_METHODS.has(method) || UNION_WRAPPER_METHODS.has(method)
    ? { node: callee.object, consumed: false } : null;
}

function visibleDynamicField(
  factory: string,
  base: ESTree.CallExpression,
  shape: ESTree.ObjectExpression | null,
): { readonly node: Node; readonly consumed: boolean } | "dynamic-multi-object" | null {
  if (shape !== null) {
    if (hasMultipleOrSpreadProperties(shape)) return "dynamic-multi-object";
    const [only] = shape.properties;
    return only?.type === "Property" ? { node: only.value, consumed: true } : null;
  }
  if (factory === "tuple") return visibleDynamicTuple(base);
  if (factory === "record") return visibleRecordValue(base);
  if (factory === "array") {
    const [element] = base.arguments;
    return element !== undefined && element.type !== "SpreadElement" ? { node: element, consumed: true } : null;
  }
  return null;
}

function visibleDynamicTuple(
  base: ESTree.CallExpression,
): { readonly node: Node; readonly consumed: boolean } | "dynamic-multi-object" | null {
  const [items] = base.arguments;
  if (items?.type !== "ArrayExpression") return null;
  if (items.elements.length > 1 || base.arguments.length > 1 ||
    items.elements.some((el) => el === null || el.type === "SpreadElement")) return "dynamic-multi-object";
  const [only] = items.elements;
  return only == null || only.type === "SpreadElement" ? null : { node: only, consumed: true };
}

function visibleRecordValue(base: ESTree.CallExpression): { readonly node: Node; readonly consumed: boolean } | null {
  const value = base.arguments.length >= 2 ? base.arguments[1] : base.arguments[0];
  return value !== undefined && value.type !== "SpreadElement" ? { node: value, consumed: true } : null;
}

function hasMultipleOrSpreadProperties(shape: ESTree.ObjectExpression): boolean {
  return shape.properties.length > 1 || shape.properties.some((prop) => prop.type !== "Property");
}

function visibleStaticField(
  factory: string,
  base: ESTree.CallExpression,
  shape: ESTree.ObjectExpression | null,
  read: ESTree.MemberExpression,
): { readonly node: Node; readonly consumed: boolean } | null {
  const key = getPropertyName(read);
  if (key === null) return null;
  if (shape !== null) {
    const field = zodObjectFields(shape).find((entry) => entry.name === key)?.property.value ?? null;
    return field === null ? null : { node: field, consumed: true };
  }
  if (factory === "tuple" && NON_NEGATIVE_INT.test(key)) {
    const items = base.arguments[0];
    const element = items?.type === "ArrayExpression" ? items.elements[Number(key)] : undefined;
    return element == null || element.type === "SpreadElement" ? null : { node: element, consumed: true };
  }
  if (factory === "array" && NON_NEGATIVE_INT.test(key)) {
    const [element] = base.arguments;
    return element !== undefined && element.type !== "SpreadElement" ? { node: element, consumed: true } : null;
  }
  return factory === "record" ? visibleRecordValue(base) : null;
}

function isTupleSchema(input: Node, source: SourceCode, seen: ReadonlySet<Node>): boolean {
  const node = unwrapConst(input, source, seen);
  if (node === null || node.type !== "CallExpression" || seen.has(node)) return false;
  const nextSeen = new Set([...seen, node]);
  const factory = zodFactory(node.callee, source);
  if (factory === "tuple") return true;
  if (factory !== null) return isTupleFactoryWrapper(factory, node, source, nextSeen);
  return isTupleMethodWrapper(node, source, nextSeen);
}

function isTupleFactoryWrapper(
  factory: string,
  node: ESTree.CallExpression,
  source: SourceCode,
  seen: ReadonlySet<Node>,
): boolean {
  if (STANDALONE_UNION_WRAPPERS.has(factory)) {
    const [inner] = node.arguments;
    return inner !== undefined && isTupleSchema(inner, source, seen);
  }
  const branches = factory === "union" || factory === "xor"
    ? arrayElementsOf(node.arguments[0])
    : factory === "discriminatedUnion" ? arrayElementsOf(node.arguments[1]) : null;
  return branches !== null && branches.some((branch) => isTupleSchema(branch, source, seen));
}

function isTupleMethodWrapper(
  node: ESTree.CallExpression,
  source: SourceCode,
  seen: ReadonlySet<Node>,
): boolean {
  const callee = dotAccess(node.callee);
  const method = callee === null ? null : getPropertyName(callee);
  if (callee === null || method === null) return false;
  if (method === "pipe") {
    const [target] = node.arguments;
    return target !== undefined && target.type !== "SpreadElement" && isTupleSchema(target, source, seen);
  }
  if (method === "or") {
    const [other] = node.arguments;
    return isTupleSchema(callee.object, source, seen) ||
      other !== undefined && other.type !== "SpreadElement" && isTupleSchema(other, source, seen);
  }
  return UNION_WRAPPER_METHODS.has(method) && isTupleSchema(callee.object, source, seen);
}

function isUnionSchema(input: Node, source: SourceCode, seen: ReadonlySet<Node>): boolean {
  const node = unwrapConst(input, source, seen);
  if (node === null || node.type !== "CallExpression" || seen.has(node)) return false;
  const nextSeen = new Set([...seen, node]);
  const factory = zodFactory(node.callee, source);
  if (factory === "union" || factory === "xor") return true;
  if (factory !== null && STANDALONE_UNION_WRAPPERS.has(factory)) {
    const [inner] = node.arguments;
    return inner !== undefined && isUnionSchema(inner, source, nextSeen);
  }
  const callee = dotAccess(node.callee);
  const method = callee === null ? null : getPropertyName(callee);
  if (callee === null || method === null) return false;
  if (method === "or") return true;
  if (method === "pipe") {
    const [target] = node.arguments;
    return target !== undefined && target.type !== "SpreadElement" && isUnionSchema(target, source, nextSeen);
  }
  return UNION_WRAPPER_METHODS.has(method) && isUnionSchema(callee.object, source, nextSeen);
}

function unwrapConst(input: Node, source: SourceCode, seen: ReadonlySet<Node>): Node | null {
  let current = input;
  const visited = new Set(seen);
  while (current.type === "Identifier") {
    if (visited.has(current)) return null;
    visited.add(current);
    const local = stableConstInitializer(source, current);
    if (local === null) return null;
    current = local.value;
  }
  return current;
}

function hasMembers(node: Node): boolean {
  return node.type === "ObjectExpression" && node.properties.length > 0 || node.type === "ArrayExpression" && node.elements.length > 0 ||
    forEachOwnAstChild(node, hasMembers);
}

function removableStatement({ declaration }: StableConstInitializer): ESTree.VariableDeclaration | null {
  const statement = parentOf(declaration);
  return statement?.type === "VariableDeclaration" && statement.declarations.length === 1 &&
    declaration.id.type === "Identifier" && declaration.id.typeAnnotation == null ? statement : null;
}

function isReadFurther(node: Node): boolean {
  const parent = parentOf(node);
  if (parent === null) return false;
  if (isUnsafeOptionalChainParent(node, parent)) return true;
  return isShortCircuitWrapper(node, parent) && isReadFurther(parent);
}

function isShortCircuitWrapper(node: Node, parent: Node): boolean {
  if (isErasedExpression(parent)) return true;
  switch (parent.type) {
    case "LogicalExpression":
      return parent.right === node || parent.operator === "&&" && parent.left === node;
    case "ConditionalExpression":
      return parent.consequent === node || parent.alternate === node;
    case "SequenceExpression":
      return parent.expressions.at(-1) === node;
    case "AwaitExpression":
      return parent.argument === node;
    default:
      return false;
  }
}

function isUnsafeOptionalChainParent(node: Node, parent: Node): boolean {
  switch (parent.type) {
    case "TaggedTemplateExpression":
    case "TSNonNullExpression":
      return true;
    case "CallExpression":
    case "NewExpression":
      return parent.callee === node;
    case "MemberExpression":
      return parent.object === node;
    case "SpreadElement":
      return parent.argument === node && parentOf(parent)?.type !== "ObjectExpression";
    case "ForOfStatement":
      return parent.right === node;
    case "VariableDeclarator":
      return parent.init === node && isDestructuringPattern(parent.id);
    case "AssignmentExpression":
      return parent.right === node && (isDestructuringPattern(parent.left) || ARITHMETIC_ASSIGN_OPS.has(parent.operator));
    case "AssignmentPattern":
      return parent.right === node && isDestructuringPattern(parent.left);
    case "BinaryExpression":
      return parent.right === node && (parent.operator === "in" || parent.operator === "instanceof") ||
        ARITHMETIC_BINARY_OPS.has(parent.operator);
    case "UnaryExpression":
      return parent.argument === node && ARITHMETIC_UNARY_OPS.has(parent.operator);
    case "ClassDeclaration":
    case "ClassExpression":
      return parent.superClass === node;
    default:
      return false;
  }
}

function isDestructuringPattern(node: Node): boolean {
  return node.type === "ObjectPattern" || node.type === "ArrayPattern";
}

function statementStartingWith(node: ESTree.ConditionalExpression): Node | null {
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent?.type === "ReturnStatement") return parent;
  if (parent?.type !== "VariableDeclarator") return null;
  const statement = parentOf(parent);
  if (statement?.type !== "VariableDeclaration" || statement.declarations[0] !== parent) return null;
  const exported = parentOf(statement);
  return exported?.type === "ExportNamedDeclaration" ? exported : statement;
}

function formatFieldPath(reads: readonly ESTree.MemberExpression[], source: SourceCode): string {
  return reads.map(({ computed, optional, property }) => {
    const name = source.getText(property);
    if (computed) return optional ? `?.[${name}]` : `[${name}]`;
    return optional ? `?.${name}` : `.${name}`;
  }).join("").replace(/^\./u, "");
}

function isMonetaryChoice(choice: Choice): boolean {
  if (choice.fallback === null || !isZeroLiteral(choice.fallback)) return false;
  const namedSegments = choice.reads.flatMap((read) => {
    const name = getPropertyName(read);
    return name === null ? [] : [name];
  });
  return isMonetaryAccess([choice.result.name, "data", ...namedSegments]);
}

function isFixableFallback(
  verdict: Verdict,
  fallback: Value,
  flags: { readonly undefinedFallback: boolean; readonly tupleField: boolean },
): boolean {
  if (verdict === "checkFallback" || verdict === "checkNull") return false;
  if (fallback === null) return true;
  if (hasMembers(fallback) || flags.tupleField && hasArrayFallback(fallback)) return false;
  return flags.undefinedFallback || !hasUnboundCall(fallback);
}

function hasUnboundCall(node: Node): boolean {
  const expr = node.type === "ChainExpression" ? node.expression : node;
  if (expr.type === "CallExpression" || expr.type === "NewExpression" ||
    expr.type === "TaggedTemplateExpression" || expr.type === "AwaitExpression") return true;
  if (expr.type === "SequenceExpression") {
    const last = expr.expressions.at(-1);
    return last !== undefined && hasUnboundCall(last);
  }
  if (expr.type === "ConditionalExpression") return hasUnboundCall(expr.consequent) || hasUnboundCall(expr.alternate);
  if (expr.type === "LogicalExpression") return hasUnboundCall(expr.left) || hasUnboundCall(expr.right);
  return isErasedExpression(expr) && hasUnboundCall(expr.expression);
}

function hasArrayFallback(node: Node): boolean {
  if (node.type === "ArrayExpression") return true;
  if (node.type === "SequenceExpression") {
    const last = node.expressions.at(-1);
    return last !== undefined && hasArrayFallback(last);
  }
  if (node.type === "ConditionalExpression") return hasArrayFallback(node.consequent) || hasArrayFallback(node.alternate);
  if (node.type === "LogicalExpression") return hasArrayFallback(node.left) || hasArrayFallback(node.right);
  return isErasedExpression(node) && hasArrayFallback(node.expression);
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: "Read `data` of a Zod `safeParse` result directly instead of choosing it by `success`.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      readData: "`data` is already undefined when the parse fails. Read `parsed.data` without checking `success`.",
      useFallback: "`data` is undefined when the parse fails. Write `parsed.data ?? fallback` instead of checking `success`.",
      checkFallback: "`data` is undefined when the parse fails. Unless this imported schema accepts null or undefined, write `parsed.data ?? fallback` instead of checking `success`.",
      checkNull: "`data` is undefined when the parse fails. Unless this imported schema accepts undefined, write `parsed.data ?? null` instead of checking `success`.",
      readField: "`data` is undefined when the parse fails. Read `parsed.data?.{{field}}` without checking `success`.",
      useFieldFallback: "This field is present when the parse succeeds. Write `parsed.data?.{{field}} ?? fallback` instead of checking `success`.",
      reuseFieldFallback: "`data` is undefined when the parse fails, so `parsed.data?.{{field}} ?? fallback` already handles both a failed parse and a missing field.",
    },
  },
  createOnce(context) {
    function check(choice: Choice, node: Node, end: Node, start: Node | null): void {
      const source = context.sourceCode;
      if (isMonetaryChoice(choice)) return;
      const { result, reads, fallback, reusedFallback } = choice;
      const readsField = reads.length > 0;
      const parsed = stableConstInitializer(source, result);
      if (parsed === null || parentOf(parentOf(parsed.declaration) ?? node)?.type === "ExportNamedDeclaration" ||
        parsed.variable.references.filter((reference) => !reference.isWrite()).length !== 2) return;
      const undefinedFallback = isUndefined(fallback, source);
      const schema = parsedSchema(parsed.value, source, readsField && !undefinedFallback && !reusedFallback);
      const statement = removableStatement(parsed);
      if (schema === null || readsField && statement === null) return;
      const verdict = readsField ? fieldVerdictOf(schema, choice, source) : verdictOf(schema, fallback, source);
      if (verdict === null) return;

      const field = formatFieldPath(reads, source);
      const comments = source.getAllComments();
      const losesComment = (first: Node, last: Node): boolean => comments.some(({ range }) =>
        range[0] >= first.range[0] && range[1] <= last.range[1] &&
        ![parsed.value, fallback].some((kept) => kept !== null && range[0] >= kept.range[0] && range[1] <= kept.range[1]));
      const value = (read: string): string => {
        const access = readsField ? `${read}.data?.${field}` : `${read}.data`;
        if (fallback === null || undefinedFallback) return access;
        const text = source.getText(fallback);
        return `${access} ?? ${bindsLooser(fallback) ? `(${text})` : text}`;
      };
      const inline = !readsField && statement !== null && start !== null &&
        nextStatement(statement) === start && !losesComment(statement, end);
      const read = inline ? source.getText(parsed.value) : result.name;
      const replacement = node.type === "IfStatement" ? `return ${value(read)};` : value(read);

      const tupleField = !undefinedFallback && fallback !== null && hasArrayFallback(fallback) && isVisibleTupleTarget(schema, reads, source);
      const fixable = parsed.value.type !== "AwaitExpression" &&
        isFixableFallback(verdict, fallback, { tupleField, undefinedFallback }) &&
        !(undefinedFallback && (isReadFurther(node) || verdict === "readField" && isWideningFieldRead(schema, reads, source))) &&
        !losesComment(node, end);

      context.report({
        node,
        messageId: verdict,
        data: readsField ? { field } : {},
        fix: (fixer) => !fixable ? null : [
          ...(inline ? [fixer.removeRange([statement.range[0], start.range[0]])] : []),
          fixer.replaceTextRange([node.range[0], end.range[1]], replacement),
        ],
      });
    }

    return {
      before() {
        return context.sourceCode.text.includes(".success") && !isGeneratedFile(context, context.sourceCode.text);
      },
      ConditionalExpression(node) {
        const choice = choiceOf(node.test, node.consequent, node.alternate, context.sourceCode);
        if (choice !== null) check(choice, node, node, statementStartingWith(node));
      },
      IfStatement(node) {
        const whenTrue = returnIn(node.consequent);
        const next = node.alternate ?? nextStatement(node);
        const whenFalse = node.alternate === null ? next?.type === "ReturnStatement" ? next : null : returnIn(next);
        if (whenTrue === null || whenFalse === null || next == null) return;
        const choice = choiceOf(node.test, whenTrue.argument, whenFalse.argument, context.sourceCode);
        if (choice === null || choice.fallback !== null && hasSideEffect(choice.fallback, context.sourceCode)) return;
        check(choice, node, next, node);
      },
    };
  },
});
