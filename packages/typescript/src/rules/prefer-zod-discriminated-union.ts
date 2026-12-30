/** @fileoverview prefer-zod-discriminated-union — Use a shared discriminator in Zod object unions. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { importBinding } from "./_import-binding.js";
import { type RelativeModule, relativeModule, relativeModulePath } from "./_relative-module.js";
import { typeShapesZodImport } from "./_type-shapes-zod-import.js";
import { ZOD_PARSE_METHODS, ZOD_STANDALONE_PARSE_FUNCTIONS, zodFactory as zodSchemaFactory } from "./_zod-schema.js";

const NAME = "prefer-zod-discriminated-union";
const SUMMARY = "Declare shared literal discriminators on Zod object unions.";
const MAX_DEPTH = 8;
/** Zod 4 methods that keep an object's shape visible to `z.discriminatedUnion`. */
const SHAPE_PRESERVING: ReadonlySet<string> = new Set([
  "transform", "refine", "superRefine", "check", "describe", "meta", "readonly", "strict", "loose", "passthrough", "strip",
]);
const EXTENSION_METHODS: ReadonlySet<string> = new Set(["extend", "safeExtend"]);
const TAG_WRAPPERS: ReadonlySet<string> = new Set(["describe", "meta", "readonly"]);

type Tag = string | number | boolean;

/** Where a schema expression was written: Zod recognition and const resolution differ between the linted file and an imported module. */
interface Scope {
  readonly source?: SourceCode;
  readonly factoryOf: (callee: Node) => string | null;
  readonly resolve: (identifier: Identifier) => Located | undefined;
}

interface Located {
  readonly node: Node;
  readonly scope: Scope;
}

type Fields = ReadonlyMap<string, Located>;

interface Shape {
  readonly fields: Fields;
  readonly localConstructor: Node | undefined;
  readonly fromFactory: boolean;
}

/** Zod 3 effects do not expose the input object's discriminator. */
function supportsFactory(callee: Node, source: SourceCode): boolean {
  const value = unwrapExpression(callee);
  const entry = importBinding(source, value.type === "MemberExpression" ? value.object : value)?.source;
  return entry === "zod" || entry === "zod/v4";
}

function lintedFileScope(source: SourceCode, filename: string): Scope {
  const scope: Scope = {
    source,
    factoryOf: (callee) => zodSchemaFactory(callee, source),
    resolve: (identifier) => {
      const initializer = stableConstInitializer(source, identifier)?.value;
      if (initializer !== undefined) return { node: initializer, scope };
      const binding = importBinding(source, identifier);
      const path = binding === null ? null : relativeModulePath(filename, binding.source);
      return path === null || binding === null ? undefined : exportedValue(path, binding.imported, 0);
    },
  };
  return scope;
}

function localValue(module: RelativeModule, name: string, depth: number): Located | undefined {
  const initializer = module.constants.get(name);
  if (initializer !== undefined) return { node: initializer, scope: moduleScope(module, depth) };
  const imported = module.imports.get(name);
  return imported === undefined ? undefined : exportedValue(imported.path, imported.imported, depth + 1);
}

function moduleScope(module: RelativeModule, depth: number): Scope {
  const scope: Scope = {
    factoryOf: (callee) => {
      const value = unwrapExpression(callee);
      if (value.type !== "MemberExpression" || value.optional) return null;
      const receiver = unwrapExpression(value.object);
      return receiver.type === "Identifier" && module.zodNames.has(receiver.name) ? getPropertyName(value) : null;
    },
    resolve: (identifier) => localValue(module, identifier.name, depth),
  };
  return scope;
}

function exportedValue(path: string, name: string, depth: number): Located | undefined {
  const module = depth > MAX_DEPTH ? null : relativeModule(path);
  const local = module?.exports.get(name);
  if (module == null || local === undefined) return undefined;
  return typeof local === "string" ? localValue(module, local, depth) : exportedValue(local.path, local.imported, depth + 1);
}

/** The input shape of an object schema, including through refinements and `.transform(...)` pipes. */
function objectFields(node: Node, scope: Scope, depth = 0): Shape | undefined {
  const value = unwrapExpression(node);
  if (depth > MAX_DEPTH) return undefined;
  if (value.type === "Identifier") {
    const located = scope.resolve(value);
    return located === undefined ? undefined : objectFields(located.node, located.scope, depth + 1);
  }
  if (value.type !== "CallExpression" || value.optional) return undefined;
  const factory = scope.factoryOf(value.callee);
  if (factory === null) return wrappedObjectFields(value, scope, depth);
  if (!["object", "strictObject", "looseObject"].includes(factory)) return undefined;
  const fields = shapeFields(value.arguments[0], scope);
  if (fields === undefined) return undefined;
  const localConstructor = scope.source === undefined ? undefined : value.callee;
  return { fields, localConstructor, fromFactory: false };
}

/** A wrapper can expose a shape through a local factory's return or a schema method's receiver. */
function wrappedObjectFields(value: ESTree.CallExpression, scope: Scope, depth: number): Shape | undefined {
  const callee = unwrapExpression(value.callee);
  if (callee.type === "Identifier" && scope.source !== undefined) {
    const returned = factoryReturn(callee, scope.source, depth);
    const shape = returned === undefined ? undefined : objectFields(returned, scope, depth + 1);
    if (shape?.localConstructor === undefined || !supportsFactory(shape.localConstructor, scope.source)) return undefined;
    return { ...shape, fromFactory: true };
  }
  if (callee.type === "MemberExpression" && !callee.optional) {
    const method = getPropertyName(callee);
    if (method !== null && SHAPE_PRESERVING.has(method)) return objectFields(callee.object, scope, depth + 1);
    if (method !== null && EXTENSION_METHODS.has(method)) return extendedObjectFields(callee.object, value.arguments[0], scope, depth + 1);
  }
  return undefined;
}

/** Inspect the declaration in its own scope. Never substitute arguments into candidate tags. */
function factoryReturn(identifier: Identifier, source: SourceCode, depth: number): Node | undefined {
  if (depth > MAX_DEPTH) return undefined;
  const initializer = stableConstInitializer(source, identifier);
  const fn = initializer === null ? stableFunctionDeclaration(source, identifier) : unwrapExpression(initializer.value);
  if (fn?.type === "Identifier") return factoryReturn(fn, source, depth + 1);
  if (
    (fn?.type !== "ArrowFunctionExpression" && fn?.type !== "FunctionExpression" && fn?.type !== "FunctionDeclaration") ||
    fn.async || fn.generator || fn.body == null
  ) return undefined;
  if (fn.body.type !== "BlockStatement") return fn.body;
  const [statement] = fn.body.body;
  return fn.body.body.length === 1 && statement?.type === "ReturnStatement" ? statement.argument ?? undefined : undefined;
}

function extendedObjectFields(
  receiver: Node,
  extensionArg: Node | undefined,
  scope: Scope,
  depth: number,
): Shape | undefined {
  const base = objectFields(receiver, scope, depth);
  const extraFields = shapeFields(extensionArg, scope);
  if (base === undefined || extraFields === undefined) return undefined;
  return { ...base, fields: new Map([...base.fields, ...extraFields]) };
}

function shapeFields(argument: Node | undefined, scope: Scope): Fields | undefined {
  const shape = argument === undefined ? null : unwrapExpression(argument);
  if (shape?.type !== "ObjectExpression" || shape.properties.length === 0) return undefined;
  const fields = new Map<string, Located>();
  for (const property of shape.properties) {
    if (property.type !== "Property" || property.kind !== "init" || property.method) return undefined;
    const name = getPropertyName(property);
    if (name === null || fields.has(name)) return undefined;
    fields.set(name, { node: property.value, scope });
  }
  return fields;
}

function tagValues(field: Located | undefined): readonly Tag[] | undefined {
  const node = field === undefined ? undefined : unwrapTagWrappers(field.node, field.scope);
  if (node?.type !== "CallExpression" || node.optional || node.arguments.length !== 1 || field === undefined) return undefined;
  const factory = field.scope.factoryOf(node.callee);
  const input = node.arguments[0];
  if ((factory !== "literal" && factory !== "enum") || input === undefined) return undefined;
  const value = unwrapExpression(input);
  if (factory === "enum" && value.type !== "ArrayExpression") return undefined;
  const elements = value.type === "ArrayExpression" ? value.elements : [value];
  const tags: Tag[] = [];
  for (const element of elements) {
    const tag = element === null ? undefined : staticTag(element);
    if (tag === undefined) return undefined;
    tags.push(tag);
  }
  return tags.length > 0 ? tags : undefined;
}

function unwrapTagWrappers(node: Node, scope: Scope): Node {
  let current = unwrapExpression(node);
  while (current.type === "CallExpression" && !current.optional) {
    if (scope.factoryOf(current.callee) !== null) break;
    const callee = unwrapExpression(current.callee);
    if (callee.type !== "MemberExpression" || callee.optional) break;
    const method = getPropertyName(callee);
    if (method === null || !TAG_WRAPPERS.has(method)) break;
    current = unwrapExpression(callee.object);
  }
  return current;
}

function staticTag(node: Node): Tag | undefined {
  const value = unwrapExpression(node);
  if (value.type === "Literal" && (typeof value.value === "boolean" || typeof value.value === "number")) return value.value;
  return staticString(value) ?? undefined;
}

function commonTags(variants: readonly Shape[]): readonly string[] {
  const [first] = variants;
  if (first === undefined) return [];
  const tagsFound: string[] = [];
  for (const key of first.fields.keys()) {
    const seen = new Set<Tag>();
    const disjoint = variants.every(variant => {
      const tags = tagValues(variant.fields.get(key));
      if (tags === undefined || tags.some(tag => seen.has(tag))) return false;
      for (const tag of tags) seen.add(tag);
      return true;
    });
    if (disjoint) tagsFound.push(key);
  }
  return tagsFound;
}

function hasExplicitTypeAnnotation(node: Node): boolean {
  let current: Node = outerExpression(node);
  for (;;) {
    const parent = parentOf(current);
    if (parent?.type === "MemberExpression" && parent.object === current) {
      const call = parentOf(outerExpression(parent));
      if (call?.type === "CallExpression" && call.callee === outerExpression(parent)) {
        current = outerExpression(call);
        continue;
      }
    }
    return parent?.type === "VariableDeclarator" && parent.init === current && parent.id.typeAnnotation !== null;
  }
}

/** A caller may inspect the alternatives or rely on each branch's validation issues. */
function consumesUnion(node: Node, source: SourceCode): boolean {
  const union = outerExpression(node);
  const parent = parentOf(union);
  if (parent?.type === "MemberExpression" && parent.object === union) {
    const member = getPropertyName(parent);
    return member === "options" || ZOD_PARSE_METHODS.has(member ?? "");
  }
  return parent?.type === "CallExpression" && parent.arguments[0] === union &&
    ZOD_STANDALONE_PARSE_FUNCTIONS.has(zodSchemaFactory(parent.callee, source) ?? "");
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    hasSuggestions: true,
    schema: [],
    messages: {
      reuseTag: "Use z.discriminatedUnion with the shared literal {{tag}} field.",
      factoryTag: "On Zod 4, use z.discriminatedUnion on the {{tag}} input field unless callers need per-branch issues for invalid inputs. Keep the factory's concrete schema return type (type the transform output if needed).",
    },
  },
  createOnce(context) {
    return {
      before() {
        return !isTestFile(context) && !isGeneratedFile(context, context.sourceCode.text);
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const callee = unwrapExpression(node.callee);
        const [input] = node.arguments;
        const alternatives = input === undefined ? null : unwrapExpression(input);
        if (
          node.optional ||
          node.arguments.length !== 1 ||
          zodSchemaFactory(callee, source) !== "union" ||
          alternatives?.type !== "ArrayExpression" ||
          alternatives.elements.length < 2
        ) {
          return;
        }
        const scope = lintedFileScope(source, context.filename);
        const variants: Shape[] = [];
        for (const element of alternatives.elements) {
          const shape = element === null ? undefined : objectFields(element, scope);
          if (shape === undefined) return;
          variants.push(shape);
        }
        const tags = commonTags(variants);
        const [tag] = tags;
        if (tag === undefined) return;
        if (variants.some(variant => variant.fromFactory)) {
          if (consumesUnion(node, source)) return;
          if (supportsFactory(callee, source)) context.report({ node, messageId: "factoryTag", data: { tag } });
          return;
        }
        const canSuggest =
          tags.length === 1 &&
          callee.type === "MemberExpression" &&
          !callee.optional &&
          !callee.computed &&
          typeShapesZodImport(unwrapExpression(callee.object), source) !== undefined &&
          (node.typeArguments === null || node.typeArguments === undefined) &&
          input !== undefined &&
          !hasExplicitTypeAnnotation(node);
        if (canSuggest) {
          context.report({
            node,
            messageId: "reuseTag",
            data: { tag },
            // Issues and the JSON schema change with the union, so callers decide.
            suggest: [{
              messageId: "reuseTag",
              data: { tag },
              fix: (fixer) => [
                fixer.replaceText(callee.property, "discriminatedUnion"),
                fixer.insertTextBefore(input, `${JSON.stringify(tag)}, `),
              ],
            }],
          });
          return;
        }
        context.report({ node, messageId: "reuseTag", data: { tag } });
      },
    };
  },
});
