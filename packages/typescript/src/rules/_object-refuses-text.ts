/** @fileoverview _object-refuses-text — find path parameters, headers and cookies whose Zod schema is known to refuse some request. */

import type { Node, SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { stableConstInitializer, stableFunction } from "../utils/stable-value-binding.js";
import { staticValue } from "../utils/static-string.js";
import { zodObjectFields, zodObjectShape, zodSchemaChain, type ZodMethod } from "./_zod-schema.js";

const OBJECT_METHODS: ReadonlySet<string> = new Set(["brand", "describe", "loose", "meta", "openapi", "passthrough", "readonly", "strict", "strip"]);
const ABSENCE_METHODS: ReadonlySet<string> = new Set(["default", "nullish", "optional", "prefault"]);
const HARMLESS_METHODS: ReadonlySet<string> = new Set([
  ...ABSENCE_METHODS, "brand", "describe", "meta", "normalize", "nullable", "openapi", "readonly", "toLowerCase", "toUpperCase", "trim",
]);
const LENGTH_METHODS: ReadonlySet<string> = new Set(["min", "nonempty"]);
const REFUSING_METHODS: ReadonlySet<string> = new Set([
  "cuid", "cuid2", "date", "datetime", "email", "endsWith", "includes", "ip", "length", "max", "nanoid", "regex", "startsWith", "ulid", "url", "uuid",
]);
/** Factories that refuse some text whatever their arguments are. */
const REFUSING_FACTORIES: ReadonlySet<string> = new Set([
  "coerce.date", "coerce.number", "cuid", "cuid2", "email", "enum", "guid", "iso.date", "iso.datetime", "literal", "nanoid", "ulid", "url",
  "uuid", "uuidv4", "uuidv6", "uuidv7",
]);
/** Checks on a number, which already refuses text that is no number. */
const NUMBER_METHODS: ReadonlySet<string> = new Set([
  "finite", "gt", "gte", "int", "lt", "lte", "max", "min", "multipleOf", "negative", "nonnegative", "nonpositive", "positive", "safe",
]);

/** Whether an object schema refuses some request. Unknown fields, methods and imported schemas count as accepting. */
export function objectRefusesText(input: Node, mayBeAbsent: boolean, source: SourceCode): boolean {
  const chain = zodSchemaChain(behindConstant(input, source), source);
  const shape = chain === null ? null : zodObjectShape(chain.base, source);
  return chain !== null && shape !== null && chain.methods.every(({ name }) => OBJECT_METHODS.has(name)) &&
    zodObjectFields(shape, { source }).some(({ property }) => fieldRefusesText(property.value, mayBeAbsent, source));
}

function fieldRefusesText(input: Node, mayBeAbsent: boolean, source: SourceCode): boolean {
  const value = behindConstant(input, source);
  const chain = zodSchemaChain(value, source) ?? zodSchemaChain(returnedExpression(value, source) ?? value, source);
  if (chain === null) return false;
  const { factory, methods } = chain;
  const names = methods.map(({ name }) => name);
  if (REFUSING_FACTORIES.has(factory)) return names.every((name) => HARMLESS_METHODS.has(name) || NUMBER_METHODS.has(name));
  if (factory !== "string" || !names.every((name) => HARMLESS_METHODS.has(name) || LENGTH_METHODS.has(name) || REFUSING_METHODS.has(name))) return false;
  return mayBeAbsent && !names.some((name) => ABSENCE_METHODS.has(name)) ||
    methods.some((method, index) => REFUSING_METHODS.has(method.name) || refusesShortText(method, names.slice(0, index).includes("trim")));
}

function refusesShortText({ name, call }: ZodMethod, trimmed: boolean): boolean {
  // A path parameter has at least one character, so a minimum of one refuses it only after a trim.
  const minimum = name === "nonempty" ? 1 : name === "min" ? staticValue(call.arguments[0])?.value : undefined;
  return typeof minimum === "number" && minimum > (trimmed ? 0 : 1);
}

function behindConstant(input: Node, source: SourceCode): Node {
  const value = unwrapExpression(input);
  return value.type === "Identifier" ? unwrapExpression(stableConstInitializer(source, value)?.value ?? value) : value;
}

function returnedExpression(value: Node, source: SourceCode): Node | null {
  const body = value.type === "CallExpression" ? stableFunction(source, value.callee)?.body : null;
  if (body?.type !== "BlockStatement") return body ?? null;
  const [statement, ...rest] = body.body;
  return statement?.type === "ReturnStatement" && rest.length === 0 ? statement.argument : null;
}
