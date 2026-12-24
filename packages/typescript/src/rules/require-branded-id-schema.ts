/** @fileoverview require-branded-id-schema — preserve identifier roles at Zod parse boundaries. */

import { defineRule, type Context, type ESTree, type Identifier, type Node, type ObjectPropertyNode, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { identifierRole } from "./_nominal-id-roles.js";
import { zodExtensionShape, zodFactory, zodObjectShape, zodSchemaChain } from "./_zod-schema.js";

const NAME = "require-branded-id-schema";
const DESCRIPTION = "Brand Zod identifier schemas so validated identifiers retain their domain.";
const SCHEMA_SUFFIX = "Schema";
const NULLISH_WRAPPERS: ReadonlySet<string> = new Set(["nullable", "nullish", "optional"]);
const NUMBER_FACTORIES: ReadonlySet<string> = new Set([
  "number", "coerce.number", "int", "int32", "uint32", "int64", "uint64",
]);
const STRING_FACTORIES: ReadonlySet<string> = new Set([
  "string", "coerce.string", "uuid", "guid", "uuidv4", "uuidv6", "uuidv7",
  "nanoid", "cuid", "cuid2", "ulid", "xid", "ksuid",
]);
const WRAPPER_FACTORIES: ReadonlySet<string> = new Set([
  "_default", "catch", "default", "nonoptional", "nullable", "nullish", "optional", "prefault", "readonly",
]);
const SCALAR_METHODS: ReadonlySet<string> = new Set([
  ...STRING_FACTORIES,
  "min", "max", "length", "nonempty", "regex", "includes", "startsWith", "endsWith",
  "lowercase", "uppercase", "trim", "normalize", "toLowerCase", "toUpperCase",
  "int", "gt", "gte", "lt", "lte", "positive", "nonnegative", "negative",
  "nonpositive", "multipleOf", "step", "finite", "safe",
  "optional", "nonoptional", "nullable", "nullish", "default", "prefault", "catch", "readonly",
  "refine", "superRefine", "check", "describe", "meta",
]);

type Carrier = "string" | "number";
type ScalarSchema = Carrier | "branded";

interface RawField {
  readonly carrier: Carrier;
  readonly key: Node;
  readonly role: string;
}

function schemaRole(name: string): string | undefined {
  return name.endsWith(SCHEMA_SUFFIX) ? identifierRole(name.slice(0, -SCHEMA_SUFFIX.length)) : undefined;
}

function scalarSchema(input: Node, source: SourceCode, followAlias = true): ScalarSchema | undefined {
  let node = unwrapExpression(input);
  let branded = false;
  while (node.type === "CallExpression" && !node.optional) {
    const callee = unwrapExpression(node.callee);
    const factory = zodFactory(callee, source);
    if (factory !== null) {
      const scalar = classifyScalarFactory(factory, branded);
      if (scalar !== undefined) return scalar;
      const unwrapped = unwrapWrapperArgument(node, factory);
      if (unwrapped === undefined) return undefined;
      node = unwrapped;
      continue;
    }
    if (callee.type !== "MemberExpression" || callee.optional) return undefined;
    const method = getPropertyName(callee);
    if (method === "brand") branded = true;
    else if (method === null || !SCALAR_METHODS.has(method)) return undefined;
    node = unwrapExpression(callee.object);
  }
  return node.type === "Identifier"
    ? classifyScalarReference(node, source, { branded, followAlias })
    : undefined;
}

function classifyScalarReference(
  node: Identifier,
  source: SourceCode,
  { branded, followAlias }: { readonly branded: boolean; readonly followAlias: boolean },
): ScalarSchema | undefined {
  const alias = followAlias ? inferredNullishSchema(node, source) : undefined;
  const scalar = alias === undefined ? undefined : scalarSchema(alias, source, false);
  if (scalar !== undefined) return branded ? "branded" : scalar;
  return schemaRole(node.name) !== undefined ? "branded" : undefined;
}

function inferredNullishSchema(node: Identifier, source: SourceCode): Node | undefined {
  const alias = stableConstInitializer(source, node);
  if (alias === null || alias.declaration.id.type !== "Identifier" || alias.declaration.id.typeAnnotation != null) {
    return undefined;
  }
  const chain = zodSchemaChain(alias.value, source);
  if (chain === null) return undefined;
  return NULLISH_WRAPPERS.has(chain.factory) || chain.methods.some(({ name }) => NULLISH_WRAPPERS.has(name))
    ? alias.value
    : undefined;
}

function classifyScalarFactory(factory: string, branded: boolean): ScalarSchema | undefined {
  if (NUMBER_FACTORIES.has(factory)) return branded ? "branded" : "number";
  if (STRING_FACTORIES.has(factory)) return branded ? "branded" : "string";
  return undefined;
}

function unwrapWrapperArgument(call: ESTree.CallExpression, factory: string): Node | undefined {
  if (!WRAPPER_FACTORIES.has(factory)) return undefined;
  const [inner] = call.arguments;
  return inner === undefined || inner.type === "SpreadElement" ? undefined : unwrapExpression(inner);
}

function moduleConst(node: ESTree.VariableDeclarator): boolean {
  const declaration = parentOf(node);
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return false;
  const owner = parentOf(declaration);
  return (owner?.type === "ExportNamedDeclaration" ? parentOf(owner) : owner)?.type === "Program";
}

function primitive(node: Node): boolean {
  return node.type === "TSStringKeyword" || node.type === "TSNumberKeyword";
}

function checkAlias(node: ESTree.TSTypeAliasDeclaration, context: Context): void {
  if (!/(?:Id|_id)$/u.test(node.id.name) || identifierRole(node.id.name) === undefined) return;
  const type = node.typeAnnotation;
  if (primitive(type) || (type.type === "TSUnionType" && type.types.every(primitive))) {
    context.report({ node: node.id, messageId: "unbrandedIdSchema" });
  }
}

function checkShape(shape: ESTree.ObjectExpression, context: Context): void {
  const raw: RawField[] = [];
  const branded = new Set<string>();
  for (const [name, property] of directFields(shape)) {
    const role = identifierRole(name);
    if (role === undefined) continue;
    const { key, value } = property;
    const schema = scalarSchema(value, context.sourceCode);
    if (schema === "branded") {
      branded.add(role);
    } else if (schema !== undefined) {
      raw.push({ key, role, carrier: schema });
    }
  }

  const mixed = raw.find(({ role }) => branded.size > 1 || (branded.size === 1 && !branded.has(role)));
  if (mixed !== undefined) {
    context.report({ node: mixed.key, messageId: "mixedBrandedIds" });
    return;
  }
  const firstRoles = new Map<Carrier, string>();
  for (const { key, role, carrier } of raw) {
    const previous = firstRoles.get(carrier);
    if (previous !== undefined && previous !== role) {
      context.report({ node: key, messageId: "interchangeableIdSchemas" });
      return;
    }
    firstRoles.set(carrier, role);
  }
}

/** A spread or unknown computed key can replace fields declared before it. */
function directFields(shape: ESTree.ObjectExpression): Iterable<readonly [string, ObjectPropertyNode]> {
  const fields = new Map<string, ObjectPropertyNode>();
  for (const property of shape.properties) {
    const key = property.type === "Property" ? getPropertyName(property) : null;
    if (property.type !== "Property" || key === null) {
      fields.clear();
      continue;
    }
    fields.delete(key);
    if (!property.computed && property.kind === "init" && !property.method && identifierRole(key) !== undefined) {
      fields.set(key, property);
    }
  }
  return fields;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [],
    messages: {
      unbrandedIdSchema: "Use a branded Zod schema to preserve this identifier domain after parsing.",
      mixedBrandedIds: "This object has branded and unbranded identifier fields. Use a branded Zod schema for the unbranded role.",
      interchangeableIdSchemas: "Distinct identifier roles share a primitive output type. Use distinct branded Zod schemas.",
    },
  },
  createOnce(context) {
    return {
      before() {
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
        return undefined;
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        if (node.id.type !== "Identifier" || node.init === null || schemaRole(node.id.name) === undefined || !moduleConst(node)) return;
        const schema = scalarSchema(node.init, context.sourceCode);
        if (schema === "string" || schema === "number") {
          context.report({ node: node.id, messageId: "unbrandedIdSchema" });
        }
      },
      TSTypeAliasDeclaration(node: ESTree.TSTypeAliasDeclaration) {
        checkAlias(node, context);
      },
      CallExpression(node: ESTree.CallExpression) {
        const shape = zodObjectShape(node, context.sourceCode) ?? zodExtensionShape(node);
        if (shape !== null) checkShape(shape, context);
      },
    };
  },
});
