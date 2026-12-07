/** @fileoverview prefer-zod-discriminated-union — Use a shared discriminator in Zod object unions. */

import { defineRule, type Node, type SourceCode, type TsVariable } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { typeShapesZodImport } from "./_type-shapes-zod-import.js";

const NAME = "prefer-zod-discriminated-union";
const SUMMARY = "Declare shared literal discriminators on Zod object unions.";

type Tag = string | number | boolean;
type Fields = ReadonlyMap<string, Node>;

function factory(node: Node, source: SourceCode, owner: TsVariable): string | null {
  const value = unwrapExpression(node);
  if (value.type !== "CallExpression" || value.optional) return null;
  const callee = unwrapExpression(value.callee);
  return callee.type === "MemberExpression" && !callee.optional &&
    typeShapesZodImport(unwrapExpression(callee.object), source) === owner ? getPropertyName(callee) : null;
}

function objectFields(node: Node, source: SourceCode, owner: TsVariable): Fields | undefined {
  const value = unwrapExpression(node);
  const call = value.type === "Identifier" ? stableConstInitializer(source, value)?.value : value;
  if (call?.type !== "CallExpression" || call.arguments.length !== 1 ||
    !["object", "strictObject", "looseObject"].includes(factory(call, source, owner) ?? "")) return undefined;
  const argument = call.arguments[0];
  const shape = argument === undefined ? null : unwrapExpression(argument);
  if (shape?.type !== "ObjectExpression" || shape.properties.length === 0) return undefined;
  const fields = new Map<string, Node>();
  for (const property of shape.properties) {
    if (property.type !== "Property" || property.kind !== "init" || property.method) return undefined;
    const name = getPropertyName(property);
    if (name === null || fields.has(name)) return undefined;
    fields.set(name, property.value);
  }
  return fields;
}

function tagValues(node: Node | undefined, source: SourceCode, owner: TsVariable): readonly Tag[] | undefined {
  if (node?.type !== "CallExpression" || node.arguments.length !== 1 || factory(node, source, owner) !== "literal")
    return undefined;
  const input = node.arguments[0];
  if (input === undefined) return undefined;
  const value = unwrapExpression(input);
  const elements = value.type === "ArrayExpression" ? value.elements : [value];
  const tags: Tag[] = [];
  for (const element of elements) {
    const tag = element === null ? undefined : staticTag(element);
    if (tag === undefined) return undefined;
    tags.push(tag);
  }
  return tags.length > 0 ? tags : undefined;
}

function staticTag(node: Node): Tag | undefined {
  const value = unwrapExpression(node);
  if (value.type === "Literal" && (typeof value.value === "boolean" || typeof value.value === "number")) return value.value;
  return staticString(value) ?? undefined;
}

function commonTag(variants: readonly Fields[], source: SourceCode, owner: TsVariable): string | undefined {
  const [first] = variants;
  if (first === undefined) return undefined;
  for (const key of first.keys()) {
    const seen = new Set<Tag>();
    const disjoint = variants.every(variant => {
      const tags = tagValues(variant.get(key), source, owner);
      if (tags === undefined || tags.some(tag => seen.has(tag))) return false;
      for (const tag of tags) seen.add(tag);
      return true;
    });
    if (disjoint) return key;
  }
  return undefined;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      reuseTag: "Use z.discriminatedUnion with the shared literal {{tag}} field.",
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
        if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "union" || node.arguments.length !== 1) return;
        const owner = typeShapesZodImport(unwrapExpression(callee.object), source);
        const [input] = node.arguments;
        const alternatives = input === undefined ? null : unwrapExpression(input);
        if (owner === undefined || alternatives?.type !== "ArrayExpression" || alternatives.elements.length < 2 || node.optional || callee.optional)
          return;
        const variants: Fields[] = [];
        for (const element of alternatives.elements) {
          const fields = element === null ? undefined : objectFields(element, source, owner);
          if (fields === undefined) return;
          variants.push(fields);
        }
        const tag = commonTag(variants, source, owner);
        if (tag !== undefined) context.report({ node, messageId: "reuseTag", data: { tag } });
      },
    };
  },
});
