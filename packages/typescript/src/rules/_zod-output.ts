/** @fileoverview _zod-output — whether a value that a Zod schema returns can be null or undefined. */

import type { ESTree, Identifier, Node, SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { isConstDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";
import { typeBinding } from "../utils/type-binding.js";
import { isZodModule } from "../utils/zod.js";
import { zodFactory } from "./_zod-schema.js";

export interface ZodOutput {
  readonly null: boolean;
  readonly undefined: boolean;
  /** An imported schema decides this output, so neither fact is proven. */
  readonly assumed: boolean;
}

const PRESENT: ZodOutput = { null: false, undefined: false, assumed: false };
const OPAQUE: ZodOutput = { null: true, undefined: true, assumed: false };
const IMPORTED: ZodOutput = { ...PRESENT, assumed: true };
const SCHEMA_NAME = /(?:[sS]chema|SCHEMA)$|^Z[A-Z]/u;

const PRESENT_FACTORIES: ReadonlySet<string> = new Set([
  "array", "base64", "base64url", "bigint", "boolean", "cidrv4", "cidrv6", "cuid", "cuid2", "date", "e164", "email",
  "emoji", "enum", "file", "float32", "float64", "guid", "hash", "hex", "hostname", "httpUrl", "instanceof", "int", "int32",
  "int64", "ipv4", "ipv6", "jwt", "ksuid", "looseObject", "looseRecord", "mac", "map", "nan", "nanoid", "nativeEnum",
  "number", "object", "partialRecord", "record", "set", "strictObject", "string", "stringFormat", "stringbool", "symbol",
  "templateLiteral", "tuple", "uint32", "uint64", "ulid", "url", "uuid", "uuidv4", "uuidv6", "uuidv7", "xid",
  "coerce.bigint", "coerce.boolean", "coerce.date", "coerce.number", "coerce.string",
  "iso.date", "iso.datetime", "iso.duration", "iso.time",
]);
/** Methods after which the output is not the receiver's and cannot be read off the call. */
const OPAQUE_METHODS: ReadonlySet<string> = new Set([
  "and", "apply", "catch", "clone", "default", "innerType", "or", "overwrite", "prefault", "removeDefault",
  "sourceType", "unwrap",
]);

/** What a schema's output can be, or null when nothing shows that the expression is a Zod schema. */
export function zodOutput(input: Node, source: SourceCode, seen: ReadonlySet<Node> = new Set()): ZodOutput | null {
  const node = unwrapExpression(input);
  if (seen.has(node)) return OPAQUE;
  const visited = new Set([...seen, node]);
  if (node.type === "Identifier") return bindingOutput(node, source, visited);
  if (node.type === "MemberExpression") {
    return zodOutput(node.object, source, visited) === null ? null : OPAQUE;
  }
  if (node.type !== "CallExpression") return null;
  const factory = zodFactory(node.callee, source);
  if (factory !== null) return factoryOutput(factory, node, source, visited);
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return null;
  const receiver = zodOutput(callee.object, source, visited);
  return receiver === null ? null : methodOutput(getPropertyName(callee), receiver, node, source, visited);
}

function bindingOutput(identifier: Identifier, source: SourceCode, seen: ReadonlySet<Node>): ZodOutput | null {
  const declared = findVariable(source.getScope(identifier), identifier.name)?.defs[0];
  const definition = declared?.node;
  if (definition?.type === "ImportSpecifier") return SCHEMA_NAME.test(identifier.name) ? IMPORTED : null;
  const annotation = declared?.name.type === "Identifier" ? declared.name.typeAnnotation?.typeAnnotation : null;
  const typed = annotation != null && isZodType(annotation, source) ? OPAQUE : null;
  if (definition?.type !== "VariableDeclarator" || definition.init === null ||
    definition.id.type !== "Identifier" || !isConstDeclaration(parentOf(definition))) return typed;
  return zodOutput(definition.init, source, seen) ?? typed;
}

/** `z.ZodType<T>`, `ZodType`, or a type parameter that extends one of them. */
function isZodType(type: Node, source: SourceCode): boolean {
  if (type.type !== "TSTypeReference") return false;
  let root: Node = type.typeName;
  while (root.type === "TSQualifiedName") root = root.left;
  const definition = root.type === "Identifier" ? typeBinding(source, root)?.defs[0]?.node : undefined;
  if (definition?.type === "TSTypeParameter") return definition.constraint !== null && isZodType(definition.constraint, source);
  const declaration = definition === undefined ? null : parentOf(definition);
  return declaration?.type === "ImportDeclaration" && isZodModule(declaration.source.value);
}

function factoryOutput(factory: string, call: ESTree.CallExpression, source: SourceCode, seen: ReadonlySet<Node>): ZodOutput {
  const [first, second] = call.arguments;
  const inner = (): ZodOutput => (first === undefined ? null : zodOutput(first, source, seen)) ?? OPAQUE;
  if (PRESENT_FACTORIES.has(factory)) return PRESENT;
  switch (factory) {
    case "null":
    case "json":
      return { ...PRESENT, null: true };
    case "literal":
      return literalOutput(first);
    case "readonly":
      return inner();
    case "nullable":
      return { ...inner(), null: true };
    case "optional":
      return { ...inner(), undefined: true };
    case "union":
    case "xor":
      return unionOutput(first, source, seen);
    case "discriminatedUnion":
      return unionOutput(second, source, seen);
    default:
      return OPAQUE;
  }
}

function literalOutput(argument: Node | undefined): ZodOutput {
  const literal = staticValue(argument);
  if (literal === null) return OPAQUE;
  const values: readonly unknown[] = Array.isArray(literal.value) ? literal.value : [literal.value];
  return { ...PRESENT, null: values.includes(null), undefined: values.includes(undefined) };
}

function unionOutput(options: Node | undefined, source: SourceCode, seen: ReadonlySet<Node>): ZodOutput {
  if (options?.type !== "ArrayExpression" || options.elements.length === 0) return OPAQUE;
  const outputs = options.elements.map((option) => (option === null ? null : zodOutput(option, source, seen)) ?? OPAQUE);
  return { null: outputs.some((output) => output.null), undefined: outputs.some((output) => output.undefined), assumed: outputs.some((output) => output.assumed) };
}

function methodOutput(method: string | null, receiver: ZodOutput, call: ESTree.CallExpression, source: SourceCode, seen: ReadonlySet<Node>): ZodOutput {
  if (method === null || OPAQUE_METHODS.has(method)) return OPAQUE;
  const [first] = call.arguments;
  switch (method) {
    case "array":
      return PRESENT;
    case "transform":
      return returnsLiteral(first) ? PRESENT : OPAQUE;
    case "pipe":
      return (first === undefined ? null : zodOutput(first, source, seen)) ?? OPAQUE;
    case "nullable":
      return { ...receiver, null: true };
    case "optional":
    case "exactOptional":
      return { ...receiver, undefined: true };
    case "nullish":
      return OPAQUE;
    default:
      return receiver;
  }
}

/** `(row) => ({ … })` gives a value whatever the row is. */
function returnsLiteral(callback: Node | undefined): boolean {
  if (callback?.type !== "ArrowFunctionExpression") return false;
  return ["ArrayExpression", "ObjectExpression", "TemplateLiteral"].includes(unwrapExpression(callback.body).type);
}
