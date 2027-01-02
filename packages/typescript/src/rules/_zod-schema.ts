/** @fileoverview _zod-schema — recognize local Zod constructors, schema chains and object fields. */

import type { ESTree, Identifier, Node, ObjectPropertyNode, SourceCode } from "../types.js";
import { parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { HONO_ZOD_OPENAPI } from "../utils/module-names.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";

export const ABSENCE_METHODS: ReadonlySet<string> = new Set(["default", "nullish", "optional", "prefault"]);
export const INTEGER_FACTORIES: ReadonlySet<string> = new Set(["int", "int32", "uint32"]);

export const OBJECT_FACTORIES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject"]);
const EXTENSION_METHODS: ReadonlySet<string> = new Set(["extend", "safeExtend"]);
const NAMESPACED_FACTORIES: ReadonlySet<string> = new Set(["coerce", "iso"]);
const SCHEMA_FACTORIES: ReadonlySet<string> = new Set([
  "any", "array", "base64", "base64url", "bigint", "boolean", "catch", "cidrv4", "cidrv6", "codec", "cuid",
  "cuid2", "custom", "date", "discriminatedUnion", "e164", "email", "emoji", "enum", "file", "float32",
  "float64", "guid", "hash", "hex", "hostname", "httpUrl", "int", "int32", "int64", "intersection", "ipv4",
  "ipv6", "json", "jwt", "ksuid", "lazy", "literal", "looseObject", "looseRecord", "mac", "map", "nan",
  "nanoid", "nativeEnum", "never", "nonoptional", "null", "nullable", "nullish", "number", "object",
  "optional", "partialRecord", "prefault", "preprocess", "promise", "readonly", "record", "set", "strictObject",
  "string", "stringFormat", "stringbool", "symbol", "templateLiteral", "tuple", "uint32", "uint64",
  "ulid", "undefined", "union", "unknown", "url", "uuid", "uuidv4", "uuidv6", "uuidv7", "void", "xid",
  "xor",
  "coerce.bigint", "coerce.boolean", "coerce.date", "coerce.number", "coerce.string",
  "iso.date", "iso.datetime", "iso.duration", "iso.time",
]);
const NUMERIC_FACTORIES: ReadonlySet<string> = new Set([
  "number",
  "coerce.number",
  "int",
  "int32",
  "uint32",
  "float32",
  "float64",
]);
const NUMERIC_REFINEMENTS: ReadonlySet<string> = new Set([
  "int",
  "min",
  "max",
  "gte",
  "gt",
  "lte",
  "lt",
  "positive",
  "nonnegative",
  "negative",
  "nonpositive",
  "finite",
  "safe",
  "multipleOf",
  "optional",
  "nullable",
  "nullish",
  "default",
  "prefault",
  "describe",
  "meta",
  "brand",
  "readonly",
]);
export const ZOD_PARSE_METHODS: ReadonlySet<string> = new Set([
  "parse", "parseAsync", "safeParse", "safeParseAsync", "spa",
]);
export const ZOD_STANDALONE_PARSE_FUNCTIONS: ReadonlySet<string> = new Set([
  "parse", "parseAsync", "safeParse", "safeParseAsync",
]);
const SAFE_PARSE: ReadonlySet<string | null> = new Set(["safeParse", "safeParseAsync"]);
export const NON_SCHEMA_METHODS: ReadonlySet<string> = new Set([
  "decode", "decodeAsync", "encode", "encodeAsync", "isNullable", "isOptional",
  "parse", "parseAsync", "safeDecode", "safeDecodeAsync", "safeEncode", "safeEncodeAsync",
  "safeParse", "safeParseAsync", "spa", "toJSONSchema",
]);

export function zodImportName(input: Node, source: Readonly<SourceCode>): string | null {
  const identifier = unwrapExpression(input);
  if (identifier.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(identifier), identifier.name);
  const definition = binding?.defs[0]?.node;
  if (binding?.defs.length !== 1 || definition === undefined || !stableValueBinding(binding)) return null;
  const declaration = parentOf(definition);
  if (declaration?.type !== "ImportDeclaration" || declaration.importKind === "type") return null;
  if (declaration.source.value === HONO_ZOD_OPENAPI) {
    const exported = definition.type === "ImportSpecifier" && definition.importKind !== "type" ? importSpecifierName(definition) : null;
    return exported === "z" ? exported : null;
  }
  if (!isZodModule(declaration.source.value)) return null;
  if (definition.type === "ImportDefaultSpecifier" || definition.type === "ImportNamespaceSpecifier") return "z";
  return definition.type === "ImportSpecifier" && definition.importKind !== "type" ? importSpecifierName(definition) : null;
}

/** The runtime export used as a factory, including the coerce and ISO namespaces. */
export function zodFactory(input: Node, source: Readonly<SourceCode>): string | null {
  const callee = unwrapExpression(input);
  if (callee.type === "Identifier") return zodImportName(callee, source);
  if (callee.type !== "MemberExpression" || callee.optional) return null;
  const method = getPropertyName(callee);
  if (method === null) return null;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "MemberExpression") {
    const imported = zodImportName(receiver, source);
    if (imported === "z") return method;
    return imported !== null && NAMESPACED_FACTORIES.has(imported) ? `${imported}.${method}` : null;
  }
  if (receiver.optional || zodImportName(receiver.object, source) !== "z") return null;
  const namespace = getPropertyName(receiver);
  return namespace !== null && NAMESPACED_FACTORIES.has(namespace) ? `${namespace}.${method}` : null;
}

export interface ZodMethod {
  readonly name: string;
  readonly call: ESTree.CallExpression;
}

/** The method's name, or `int` for `.check(z.int())`, which enforces the same domain. */
export function zodMethodName({ name, call }: ZodMethod, source: Readonly<SourceCode>): string {
  const [argument, ...rest] = call.arguments;
  if (name !== "check" || argument === undefined || rest.length > 0) return name;
  const check = unwrapExpression(argument);
  return check.type === "CallExpression" && zodFactory(check.callee, source) === "int" ? "int" : name;
}

export interface ZodSchemaChain {
  readonly factory: string;
  readonly base: ESTree.CallExpression;
  readonly methods: readonly ZodMethod[];
}

export function zodSchemaChain(input: Node, source: Readonly<SourceCode>): ZodSchemaChain | null {
  let node = unwrapExpression(input);
  const methods: ZodMethod[] = [];
  while (node.type === "CallExpression" && !node.optional) {
    const factory = zodFactory(node.callee, source);
    if (factory !== null) {
      return SCHEMA_FACTORIES.has(factory) ? { factory, base: node, methods: methods.reverse() } : null;
    }
    const callee = unwrapExpression(node.callee);
    if (callee.type !== "MemberExpression" || callee.optional) return null;
    const name = getPropertyName(callee);
    if (name === null || NON_SCHEMA_METHODS.has(name)) return null;
    methods.push({ name, call: node });
    node = unwrapExpression(callee.object);
  }
  return null;
}

export function zodObjectShape(call: ESTree.CallExpression, source: Readonly<SourceCode>): ESTree.ObjectExpression | null {
  if (call.optional || !OBJECT_FACTORIES.has(zodFactory(call.callee, source) ?? "")) return null;
  const [argument] = call.arguments;
  if (argument === undefined || argument.type === "SpreadElement") return null;
  const shape = unwrapExpression(argument);
  return shape.type === "ObjectExpression" ? shape : null;
}

/** The shape object literal of a `.extend({...})` or `.safeExtend({...})` call. */
export function zodExtensionShape(call: ESTree.CallExpression): ESTree.ObjectExpression | null {
  if (call.optional) return null;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return null;
  const method = getPropertyName(callee);
  if (method === null || !EXTENSION_METHODS.has(method)) return null;
  const [argument] = call.arguments;
  if (argument === undefined || argument.type === "SpreadElement") return null;
  const shape = unwrapExpression(argument);
  return shape.type === "ObjectExpression" ? shape : null;
}

export interface ZodObjectField {
  readonly name: string;
  readonly property: ObjectPropertyNode;
}

/** Inspect only properties whose effective value cannot be replaced by a later opaque key. Passing `source` also resolves `const` keys. */
export function zodObjectFields(
  shape: ESTree.ObjectExpression,
  { staticComputedKeys = false, source }: { staticComputedKeys?: boolean; source?: Readonly<SourceCode> } = {},
): readonly ZodObjectField[] {
  const seen = new Set<string>();
  const fields: ZodObjectField[] = [];
  for (const property of [...shape.properties].reverse()) {
    if (property.type !== "Property" || (property.computed && !staticComputedKeys && source === undefined)) break;
    const name = source === undefined ? getPropertyName(property) : staticPropertyName(property, source);
    if (name === null) break;
    if (seen.has(name) || name === "__proto__") continue;
    seen.add(name);
    if (property.kind === "init" && !property.method) fields.push({ name, property });
  }
  return fields.reverse();
}

export const ZOD_FIELD_WRAPPERS: ReadonlySet<string> = new Set([
  "brand", "catch", "default", "describe", "meta", "nonoptional", "nullable", "nullish", "optional", "prefault", "readonly",
]);

const STANDALONE_FIELD_WRAPPERS: ReadonlySet<string> = new Set([
  "catch", "nonoptional", "nullable", "nullish", "optional", "prefault", "readonly",
]);

/** Unwrap standalone Zod v4 wrapper calls (`z.optional`, `z.nullable`, `z.nullish`, `z.nonoptional`, `z.readonly`, `z.prefault`, `z.catch`). */
export function unwrapZodFieldWrappers(input: Node, source: Readonly<SourceCode>): Node {
  let current = unwrapExpression(input);
  for (;;) {
    const chain = zodSchemaChain(current, source);
    if (
      chain === null ||
      !STANDALONE_FIELD_WRAPPERS.has(chain.factory) ||
      !chain.methods.every(({ name }) => name !== "brand" && ZOD_FIELD_WRAPPERS.has(name))
    ) return current;
    const [inner] = chain.base.arguments;
    if (inner === undefined || inner.type === "SpreadElement") return current;
    current = unwrapExpression(inner);
  }
}

const FROM_API = /FromApi(?![a-z])/u;

/** The unquoted keys that we name and that hold a number in a `z.object({...})` or `.extend({...})` call. */
export function* zodNumberKeys(call: ESTree.CallExpression, source: SourceCode): Generator<Identifier> {
  const shape = zodObjectShape(call, source) ?? zodExtensionShape(call);
  if (shape === null || readsFromApi(call)) return;
  for (const member of shape.properties) {
    if (member.type === "Property" && !member.computed && member.key.type === "Identifier" && isNumericSchema(member.value, source)) {
      yield member.key;
    }
  }
}

/** Whether the schema is part of a constant such as `SettingsFromApiSchema`: the API it reads named the keys. */
function readsFromApi(call: ESTree.CallExpression): boolean {
  let node = parentOf(call);
  while (node !== null && node.type !== "VariableDeclarator") node = parentOf(node);
  return node?.id.type === "Identifier" && FROM_API.test(node.id.name);
}

function isNumericSchema(input: Node, sourceCode: SourceCode): boolean {
  const node = unwrapZodFieldWrappers(input, sourceCode);
  if (node.type !== "CallExpression") return false;
  const factory = zodFactory(node.callee, sourceCode);
  if (factory !== null && NUMERIC_FACTORIES.has(factory)) return true;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return false;
  const method = getPropertyName(callee);
  return method !== null && NUMERIC_REFINEMENTS.has(zodMethodName({ name: method, call: node }, sourceCode)) &&
    isNumericSchema(callee.object, sourceCode);
}

/** What `schema.safeParse(value)` or `z.safeParse(schema, value)` checks, also in the asynchronous form. */
export function safeParseInput(call: ESTree.CallExpression, source: SourceCode): Node | null {
  if (SAFE_PARSE.has(zodFactory(call.callee, source))) return call.arguments[1] ?? null;
  const callee = unwrapChain(call.callee);
  return callee.type === "MemberExpression" && SAFE_PARSE.has(getPropertyName(callee)) ? call.arguments[0] ?? null : null;
}
