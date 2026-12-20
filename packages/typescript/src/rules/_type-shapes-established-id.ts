/** @fileoverview _type-shapes-established-id — Match raw ID roles to scope-resolved nominal types. */

import type { Context, ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { forEachOwnAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { isPresent } from "../utils/is-present.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { findTypeBinding, typeBinding } from "../utils/type-binding.js";
import { identifierRole, type Carrier } from "./_nominal-id-roles.js";
import { typeShapesZodImport } from "./_type-shapes-zod-import.js";
import { zodIntegerCheck } from "./_zod-schema.js";

type Scalar = "string" | "number";
const STRING_SCHEMAS: ReadonlySet<string> = new Set(["string", "uuid", "uuidv4", "uuidv7", "ulid", "cuid", "cuid2"]);
const STRING_REFINEMENTS: ReadonlySet<string> = new Set(["min", "max", "length", "nonempty", "regex", "trim", "toLowerCase", "describe", "meta", "refine"]);
const NUMBER_REFINEMENTS: ReadonlySet<string> = new Set(["min", "max", "int", "nonnegative", "positive", "describe", "meta", "refine"]);

export function establishedIdBrand(node: Node, name: string, carrier: Carrier, context: Context): string | undefined {
  const stem = /^(.*?)(?:Ids?|_ids)$/u.exec(name)?.[1];
  if (stem === undefined || stem.length === 0) return undefined;
  const role = stem.replace(/(^|_)([A-Za-z])/gu, (_match, _separator, letter: string) => letter.toUpperCase());
  const brand = role + "Id";
  const source = context.sourceCode;
  const binding = findTypeBinding(source.getScope(node), brand);
  const declaration = binding?.defs[0]?.node;
  if (binding?.defs.length !== 1 || declaration?.type !== "TSTypeAliasDeclaration" || isPresent(declaration.typeParameters))
    return undefined;
  const primitive = intersectionBrand(declaration.typeAnnotation) ?? zodBrand(declaration.typeAnnotation, source);
  return primitive !== undefined && (carrier === primitive || carrier === primitive + "[]") ? brand : undefined;
}

/** Preserve raw provider and factory inputs unless the same record already uses the nominal role. */
export function contractUsesEstablishedId(node: Node, name: string, brand: string, source: SourceCode): boolean {
  const binding = findTypeBinding(source.getScope(node), brand);
  const role = identifierRole(name);

  function matches(candidate: Node): boolean {
    const identifier = candidate.type === "TSPropertySignature" ? candidate.key : candidate;
    const annotation = candidate.type === "TSPropertySignature" || candidate.type === "Identifier"
      ? candidate.typeAnnotation?.typeAnnotation : undefined;
    if (identifier.type === "Identifier" && identifierRole(identifier.name) === role &&
      annotation?.type === "TSTypeReference" && annotation.typeName.type === "Identifier" &&
      typeBinding(source, annotation.typeName) === binding) return true;
    return forEachOwnAstChild(candidate, matches);
  }

  for (let owner = parentOf(node); owner?.type.startsWith("TS") === true; owner = parentOf(owner)) {
    if (owner.type === "TSInterfaceBody" || owner.type === "TSTypeLiteral") return forEachOwnAstChild(owner, matches);
  }
  return false;
}

function intersectionBrand(type: ESTree.TSType): Scalar | undefined {
  if (type.type !== "TSIntersectionType" || type.types.length !== 2) return undefined;
  const base = type.types.find(part => part.type === "TSStringKeyword" || part.type === "TSNumberKeyword");
  const marker = type.types.find(part => part.type === "TSTypeLiteral");
  if (marker?.members.length !== 1 || !marker.members.some(uniqueSymbol)) return undefined;
  if (base?.type === "TSStringKeyword") return "string";
  return base?.type === "TSNumberKeyword" ? "number" : undefined;
}

function uniqueSymbol(member: ESTree.TSSignature): boolean {
  if (member.type !== "TSPropertySignature" || !member.readonly || member.optional) return false;
  const type = member.typeAnnotation?.typeAnnotation;
  return type?.type === "TSTypeOperator" && type.operator === "unique" && type.typeAnnotation.type === "TSSymbolKeyword";
}

function zodBrand(type: ESTree.TSType, source: SourceCode): Scalar | undefined {
  if (type.type !== "TSTypeReference" || type.typeName.type !== "TSQualifiedName" || type.typeName.left.type !== "Identifier" ||
    !["infer", "output"].includes(type.typeName.right.name) || type.typeArguments?.params.length !== 1) return undefined;
  const query = type.typeArguments.params[0];
  if (query?.type !== "TSTypeQuery" || query.exprName.type !== "Identifier") return undefined;
  const provider = typeShapesZodImport(type.typeName.left, source);
  const schema = stableConstInitializer(source, query.exprName);
  return provider === undefined || schema === null ? undefined : brandedSchema(schema.value, provider, source);
}

function brandedSchema(node: Node, provider: TsVariable, source: SourceCode): Scalar | undefined {
  let current = unwrapExpression(node);
  const refinements = new Set<string>();
  let branded = false;
  for (let depth = 0; depth < 12 && current.type === "CallExpression"; depth += 1) {
    const callee = unwrapExpression(current.callee);
    if (callee.type !== "MemberExpression" || callee.optional || current.optional) return undefined;
    const method = getPropertyName(callee);
    if (method === null) return undefined;
    const receiver = unwrapExpression(callee.object);
    if (typeShapesZodImport(receiver, source) === provider && branded)
      return brandedCarrier(method, refinements);
    if (method === "brand") branded = isPresent(current.typeArguments);
    else refinements.add(method === "check" && zodIntegerCheck(current, source) ? "int" : method);
    current = receiver;
  }
  return undefined;
}

function brandedCarrier(method: string, refinements: ReadonlySet<string>): Scalar | undefined {
  if (STRING_SCHEMAS.has(method) && [...refinements].every(refinement => STRING_REFINEMENTS.has(refinement))) return "string";
  if ((method === "number" || method === "int") && [...refinements].every(refinement => NUMBER_REFINEMENTS.has(refinement))) return "number";
  return undefined;
}
