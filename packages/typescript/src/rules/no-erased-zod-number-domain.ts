/**
 * @fileoverview no-erased-zod-number-domain — keep the numeric domain a generated API schema declares.
 *
 * Generated Zod clients (for example `@hey-api/openapi-ts` `zod.gen.ts`) carry the producer's numeric
 * contract: `z.int().gte(0)`. A hand-written object schema whose keys all belong to one generated object
 * of its package or an installed dependency, and that re-declares such a field as a plain `z.number()`,
 * drops the integer or bound the API guarantees.
 */

import { readFileSync, statSync } from "node:fs";
import { relative } from "node:path";

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { parseModuleSource } from "./_shadcn-project.js";
import { packageGeneratedFiles } from "./no-copied-generated-enum.js";
import { zodObjectFields, zodObjectShape, zodSchemaChain } from "./_zod-schema.js";

const NAME = "no-erased-zod-number-domain";
const ZOD_IMPORT = /\bfrom\s*["']zod(?:\/[\w-]+)?["']/u;
const MAX_FILE_BYTES = 8_388_608;
const MIN_KEYS = 3;
const OBJECT_FACTORIES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject"]);
const NUMBER_FACTORIES: ReadonlySet<string> = new Set(["number", "int", "int32", "uint32", "coerce.number"]);
const INTEGER_FACTORIES: ReadonlySet<string> = new Set(["int", "int32", "uint32"]);
const LOWER: ReadonlySet<string> = new Set(["gte", "gt", "min", "positive", "nonnegative"]);
const UPPER: ReadonlySet<string> = new Set(["lte", "lt", "max", "negative", "nonpositive"]);
const PASS_THROUGH: ReadonlySet<string> = new Set([
  "brand", "catch", "default", "describe", "finite", "meta", "multipleOf", "nullable", "nullish", "optional",
  "prefault", "readonly", "safe", "step",
]);

interface Domain {
  readonly integer: boolean;
  readonly lower: boolean;
  readonly upper: boolean;
}

interface GeneratedObject {
  readonly name: string;
  readonly fields: ReadonlyMap<string, Domain | null>;
}

interface GeneratedIndex {
  readonly objectsByKey: ReadonlyMap<string, readonly GeneratedObject[]>;
}

const indexes = new Map<string, GeneratedIndex>();

/** Numeric domain of a schema chain, or null when the chain is not a plain numeric schema. */
function chainDomain(factory: string, methods: readonly string[]): Domain | null {
  if (!NUMBER_FACTORIES.has(factory)) return null;
  const hasImplicitBounds = factory === "int32" || factory === "uint32";
  let integer = INTEGER_FACTORIES.has(factory);
  let lower = hasImplicitBounds;
  let upper = hasImplicitBounds;
  for (const method of methods) {
    if (method === "int") integer = true;
    else if (LOWER.has(method)) lower = true;
    else if (UPPER.has(method)) upper = true;
    else if (!PASS_THROUGH.has(method)) return null;
  }
  return { integer, lower, upper };
}

/** Generated-module reading: `z.<factory>(...)` chains and references to other top-level schemas. */
class GeneratedModule {
  readonly #zod: string;
  readonly #declarations = new Map<string, Node>();
  readonly #domains = new Map<string, Domain | null>();

  constructor(program: ESTree.Program, zod: string) {
    this.#zod = zod;
    for (const statement of program.body) {
      const declaration = statement.type === "ExportNamedDeclaration" ? statement.declaration : statement;
      if (declaration?.type !== "VariableDeclaration") continue;
      for (const item of declaration.declarations) {
        if (item.id.type === "Identifier" && item.init !== null) this.#declarations.set(item.id.name, item.init);
      }
    }
  }

  objects(): GeneratedObject[] {
    const found: GeneratedObject[] = [];
    for (const [name, init] of this.#declarations) {
      const object = this.#object(name, init);
      if (object !== null) found.push(object);
    }
    return found;
  }

  /** `z.object({...})`, `z.lazy(() => z.object({...}))` or a codec call with an object schema and a key-rename map. */
  #object(name: string, init: Node): GeneratedObject | null {
    const node = unwrapExpression(init);
    if (node.type !== "CallExpression") return null;
    const shape = this.#objectShape(node);
    if (shape !== null) return { name, fields: this.#fields(shape, new Map()) };
    let inner: ESTree.ObjectExpression | null = null;
    let renames = new Map<string, string>();
    for (const argument of node.arguments) {
      const value = unwrapExpression(argument);
      if (value.type === "ArrowFunctionExpression" && value.expression) {
        const body = unwrapExpression(value.body);
        inner = body.type === "CallExpression" ? this.#objectShape(body) : null;
      } else if (value.type === "ObjectExpression") {
        renames = renameMap(value) ?? renames;
      }
    }
    return inner === null ? null : { name, fields: this.#fields(inner, renames) };
  }

  #objectShape(call: ESTree.CallExpression): ESTree.ObjectExpression | null {
    const factory = this.#factory(call.callee);
    if (factory === "lazy") {
      const [argument] = call.arguments;
      const value = argument === undefined ? null : unwrapExpression(argument);
      if (value?.type !== "ArrowFunctionExpression" || !value.expression) return null;
      const body = unwrapExpression(value.body);
      return body.type === "CallExpression" ? this.#objectShape(body) : null;
    }
    if (factory === null || !OBJECT_FACTORIES.has(factory)) return null;
    const [argument] = call.arguments;
    const shape = argument === undefined ? null : unwrapExpression(argument);
    return shape?.type === "ObjectExpression" ? shape : null;
  }

  #fields(shape: ESTree.ObjectExpression, renames: ReadonlyMap<string, string>): Map<string, Domain | null> {
    const fields = new Map<string, Domain | null>();
    for (const property of shape.properties) {
      if (property.type !== "Property" || property.computed) continue;
      const key = getPropertyName(property);
      if (key !== null) fields.set(renames.get(key) ?? key, this.#domain(property.value, new Set()));
    }
    return fields;
  }

  #domain(value: Node, seen: Set<string>): Domain | null {
    const methods: string[] = [];
    let node = unwrapExpression(value);
    while (node.type === "CallExpression") {
      const factory = this.#factory(node.callee);
      if (factory !== null) return chainDomain(factory, methods.reverse());
      const callee = unwrapExpression(node.callee);
      if (callee.type !== "MemberExpression") return null;
      const method = getPropertyName(callee);
      if (method === null) return null;
      methods.push(method);
      node = unwrapExpression(callee.object);
    }
    if (node.type !== "Identifier" || seen.has(node.name)) return null;
    const base = this.#referenced(node.name, seen);
    if (base === null) return null;
    const rest = chainDomain("number", methods.reverse());
    return rest === null ? null : { integer: base.integer || rest.integer, lower: base.lower || rest.lower, upper: base.upper || rest.upper };
  }

  #referenced(name: string, seen: Set<string>): Domain | null {
    const cached = this.#domains.get(name);
    if (cached !== undefined) return cached;
    const init = this.#declarations.get(name);
    const domain = init === undefined ? null : this.#domain(init, new Set([...seen, name]));
    this.#domains.set(name, domain);
    return domain;
  }

  /** `z.<name>` or `z.<namespace>.<name>` on the module's Zod import. */
  #factory(callee: Node): string | null {
    const node = unwrapExpression(callee);
    if (node.type !== "MemberExpression" || node.computed) return null;
    const method = getPropertyName(node);
    const receiver = unwrapExpression(node.object);
    if (method === null) return null;
    if (receiver.type === "Identifier") return receiver.name === this.#zod ? method : null;
    if (receiver.type !== "MemberExpression" || receiver.computed) return null;
    const root = unwrapExpression(receiver.object);
    const namespace = getPropertyName(receiver);
    return root.type === "Identifier" && root.name === this.#zod && namespace !== null ? `${namespace}.${method}` : null;
  }
}

/** `{ wire_name: 'wireName', ... }` — every value a string literal. */
function renameMap(object: ESTree.ObjectExpression): Map<string, string> | null {
  const renames = new Map<string, string>();
  for (const property of object.properties) {
    if (property.type !== "Property" || property.computed) return null;
    const key = getPropertyName(property);
    const value = unwrapExpression(property.value);
    if (key === null || value.type !== "Literal" || typeof value.value !== "string") return null;
    renames.set(key, value.value);
  }
  return renames.size === 0 ? null : renames;
}

const OBJECTS = new Map<string, readonly GeneratedObject[]>();

/** Object schemas of one generated Zod module, parsed once per process. */
function generatedObjects(path: string): readonly GeneratedObject[] {
  const cached = OBJECTS.get(path);
  if (cached !== undefined) return cached;
  const text = readSmallFile(path);
  const hasObjectFactory = text !== null && (text.includes("object") || text.includes("strictObject") || text.includes("looseObject"));
  const program = !hasObjectFactory || !ZOD_IMPORT.test(text) ? null : parseModuleSource({ path, source: text });
  const zod = program === null ? null : zodLocalName(program);
  const objects = program === null || zod === null ? [] : new GeneratedModule(program, zod).objects();
  OBJECTS.set(path, objects);
  return objects;
}

function zodLocalName(program: ESTree.Program): string | null {
  for (const statement of program.body) {
    if (statement.type !== "ImportDeclaration" || statement.importKind === "type" || !isZodModule(statement.source.value)) continue;
    for (const specifier of statement.specifiers) {
      if (specifier.type !== "ImportSpecifier" || importSpecifierName(specifier) === "z") return specifier.local.name;
    }
  }
  return null;
}

/** Generated object schemas of the module's package and its installed dependencies, indexed by field name. */
function generatedIndex(filename: string): GeneratedIndex {
  const files = packageGeneratedFiles(filename);
  const key = files.join("\u0000");
  const cached = indexes.get(key);
  if (cached !== undefined) return cached;
  const objectsByKey = new Map<string, GeneratedObject[]>();
  for (const object of files.flatMap(generatedObjects)) {
    for (const field of object.fields.keys()) {
      let bucket = objectsByKey.get(field);
      if (bucket === undefined) {
        bucket = [];
        objectsByKey.set(field, bucket);
      }
      bucket.push(object);
    }
  }
  const index = { objectsByKey };
  indexes.set(key, index);
  return index;
}

function readSmallFile(path: string): string | null {
  try {
    return statSync(path).size > MAX_FILE_BYTES ? null : readFileSync(path, "utf8");
  } catch {
    return null;
  }
}

/** Generated objects that declare every key; the hand-written schema is a view of each of them. */
function matchingObjects(index: GeneratedIndex, keys: readonly string[]): readonly GeneratedObject[] {
  const [first, ...rest] = keys;
  if (first === undefined) return [];
  return (index.objectsByKey.get(first) ?? []).filter((object) => rest.every((key) => object.fields.has(key)));
}

/** What every matching generated object declares for `key`. */
function agreedDomain(objects: readonly GeneratedObject[], key: string): Domain | null {
  let integer = true;
  let lower = true;
  let upper = true;
  for (const object of objects) {
    const domain = object.fields.get(key);
    if (domain === null || domain === undefined) return null;
    integer &&= domain.integer;
    lower &&= domain.lower;
    upper &&= domain.upper;
  }
  return { integer, lower, upper };
}

function missing(own: Domain, declared: Domain): string | null {
  const parts = [
    declared.integer && !own.integer ? "integer" : null,
    declared.lower && !own.lower ? "lower bound" : null,
    declared.upper && !own.upper ? "upper bound" : null,
  ].filter((part) => part !== null);
  return parts.length === 0 ? null : parts.join(" and ");
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Keep the integer and bounds a generated API schema declares when a hand-written Zod schema re-declares the field.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      erasedDomain:
        "`{{field}}` drops the {{missing}} that generated schema `{{schema}}` declares for this field. Restate it on this schema, or reuse the generated schema.",
    },
  },
  createOnce(context) {
    let index: GeneratedIndex | null = null;
    return {
      before() {
        index = null;
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        if ((!text.includes("number") && !text.includes("int")) ||
          relative(context.cwd, context.filename).startsWith("..") || isTestFile(file) ||
          isGeneratedFile(file, text) || !ZOD_IMPORT.test(text)) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const shape = zodObjectShape(node, context.sourceCode);
        if (shape === null) return;
        const fields = zodObjectFields(shape);
        if (fields.length < MIN_KEYS || fields.length !== shape.properties.length) return;
        const numericFields: { readonly name: string; readonly property: ESTree.ObjectProperty; readonly own: Domain }[] = [];
        for (const { name, property } of fields) {
          const chain = zodSchemaChain(property.value, context.sourceCode);
          const own = chain === null ? null : chainDomain(chain.factory, chain.methods.map((method) => method.name));
          if (own !== null && (!own.integer || !own.lower || !own.upper)) {
            numericFields.push({ name, property, own });
          }
        }
        if (numericFields.length === 0) return;
        index ??= generatedIndex(context.filename);
        if (index.objectsByKey.size === 0) return;
        const objects = matchingObjects(index, fields.map((field) => field.name));
        if (objects.length === 0) return;
        const schema = objects.map((object) => object.name).sort()[0] ?? "";
        for (const { name, property, own } of numericFields) {
          const declared = agreedDomain(objects, name);
          const lost = declared === null ? null : missing(own, declared);
          if (lost !== null) context.report({ node: property, messageId: "erasedDomain", data: { field: name, missing: lost, schema } });
        }
      },
    };
  },
});
