/** @fileoverview _type-shapes-declared-union — Recognize owned record alternatives with no declared discriminator. */

import type { ESTree, SourceCode } from "../types.js";
import { isPresent } from "../utils/is-present.js";
import { typeBinding } from "../utils/type-binding.js";
import { objectContract } from "./_discriminated-union-returns.js";

type RecordFields = ReadonlyMap<string, ESTree.TSPropertySignature>;
type Tag = string | number | boolean;

/** A known set of separately shaped data variants needs a shared required tag. */
export function typeShapesDeclaredUnion(node: ESTree.TSTypeAliasDeclaration, source: SourceCode): boolean {
  if (node.declare || isPresent(node.typeParameters) || node.typeAnnotation.type !== "TSUnionType") return false;
  const variants: RecordFields[] = [];
  for (const branch of node.typeAnnotation.types) {
    const fields = variantFields(branch, source);
    if (fields === undefined || fields.size === 0 ||
      [...fields.values()].some(field => field.typeAnnotation?.typeAnnotation.type === "TSFunctionType")) return false;
    variants.push(fields);
  }
  const [first] = variants;
  return first !== undefined && variants.every(variant => hasPayload(variant, variants)) &&
    ![...first.keys()].some(key => disjointTag(variants, key));
}

function variantFields(type: ESTree.TSType, source: SourceCode): RecordFields | undefined {
  if (type.type === "TSTypeLiteral") return objectContract(type.members)?.members;
  if (type.type !== "TSTypeReference" || type.typeName.type !== "Identifier" || isPresent(type.typeArguments))
    return undefined;
  const binding = typeBinding(source, type.typeName);
  const definition = binding?.defs[0]?.node;
  if (binding?.defs.length !== 1) return undefined;
  if (definition?.type === "TSInterfaceDeclaration" && definition.extends.length === 0 && !isPresent(definition.typeParameters))
    return objectContract(definition.body.body)?.members;
  if (definition?.type === "TSTypeAliasDeclaration" && !isPresent(definition.typeParameters) && definition.typeAnnotation.type === "TSTypeLiteral")
    return objectContract(definition.typeAnnotation.members)?.members;
  return undefined;
}

function hasPayload(variant: RecordFields, variants: readonly RecordFields[]): boolean {
  return [...variant].some(([name, field]) =>
    !field.optional && field.typeAnnotation?.typeAnnotation.type !== "TSNeverKeyword" &&
    variants.every(other => other === variant || !other.has(name))
  );
}

function disjointTag(variants: readonly RecordFields[], key: string): boolean {
  const fields = variants.map(variant => variant.get(key));
  if (fields.some(field => field === undefined || field.optional)) return false;
  const types = fields.map(field => field?.typeAnnotation?.typeAnnotation);
  if (types.some(isUnresolvedTag)) return true;
  const seen = new Set<Tag>();
  for (const type of types) {
    const domain = literalTags(type);
    if (domain === undefined || [...domain].some(value => seen.has(value))) return false;
    for (const value of domain) seen.add(value);
  }
  return true;
}

function literalTags(type: ESTree.TSType | undefined): ReadonlySet<Tag> | undefined {
  if (type?.type === "TSBooleanKeyword") return new Set([true, false]);
  const members = type?.type === "TSUnionType" ? type.types : [type];
  const tags = new Set<Tag>();
  for (const member of members) {
    if (member?.type !== "TSLiteralType" || member.literal.type !== "Literal") return undefined;
    const { value } = member.literal;
    if (typeof value !== "string" && typeof value !== "number" && typeof value !== "boolean") return undefined;
    tags.add(value);
  }
  return tags;
}

function isUnresolvedTag(type: ESTree.TSType | undefined): boolean {
  if (type?.type === "TSUnionType") return type.types.some(isUnresolvedTag);
  return type?.type === "TSTypeReference" || type?.type === "TSIndexedAccessType" ||
    type?.type === "TSConditionalType" || type?.type === "TSTypeQuery";
}
