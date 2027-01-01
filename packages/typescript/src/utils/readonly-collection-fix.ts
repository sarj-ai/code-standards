/** @fileoverview readonly-collection-fix — give a private module collection a readonly type when every use accepts one. */

import type { FixFn } from "@oxlint/plugins";
import type * as TsrsAst from "tsrs/ast";
import type { Type, TypeReference } from "tsrs/sync";

import type { Context, ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { parentOf } from "./ast.js";
import { type NativeTypes, nativeTypes, unionMembers } from "./checked-native-source.js";
import { writtenMember } from "./stable-value-binding.js";
import { findTypeBinding } from "./type-binding.js";
import { tsrsServices } from "./tsrs-services.js";
import { hasIdentifierNamed } from "./unused-private-binding.js";

type CollectionName = "Array" | "Map" | "Set";

/** Methods that the readonly interface declares with the same result type. */
const READ_METHODS: Readonly<Record<CollectionName, ReadonlySet<string>>> = {
  Array: new Set([
    "at", "concat", "entries", "every", "filter", "find", "findIndex", "findLast", "findLastIndex", "flat", "flatMap", "forEach", "includes",
    "indexOf", "join", "keys", "lastIndexOf", "map", "reduce", "reduceRight", "slice", "some", "toReversed", "toSorted", "toSpliced", "values", "with",
  ]),
  Map: new Set(["entries", "forEach", "get", "has", "keys", "values"]),
  Set: new Set([
    "difference", "entries", "forEach", "has", "intersection", "isDisjointFrom", "isSubsetOf", "isSupersetOf", "keys", "symmetricDifference", "union", "values",
  ]),
};
/** Where a callback of these methods receives the collection itself. */
const COLLECTION_PARAMETER: ReadonlyMap<string, number> = new Map([
  ...["every", "filter", "find", "findIndex", "findLast", "findLastIndex", "flatMap", "forEach", "map", "some"].map((name) => [name, 2] as const),
  ["reduce", 3],
  ["reduceRight", 3],
]);
const MUTABLE_COLLECTIONS: ReadonlySet<string> = new Set(["Array", "Map", "Set"]);
const READONLY_SURFACES: ReadonlySet<string> = new Set(["ArrayLike", "ConcatArray", "Iterable", "ReadonlyArray", "ReadonlyMap", "ReadonlySet", "ReadonlySetLike"]);
const MODULE_SYNTAX: ReadonlySet<string> = new Set(["ExportAllDeclaration", "ExportDefaultDeclaration", "ExportNamedDeclaration", "ImportDeclaration"]);
/** Element types whose `readonly …[]` form needs no parentheses. */
const POSTFIX_SAFE_TYPE = /^(?:TSArrayType|TSTypeLiteral|TSTypeReference|TS[A-Z][a-z]+Keyword)$/u;

/** What only types can prove about one use. */
type TypeQuestion =
  | { readonly kind: "argument"; readonly node: Node; readonly call: ESTree.CallExpression | ESTree.NewExpression | ESTree.JSXOpeningElement }
  | { readonly kind: "index"; readonly node: Node };
type Use = "reads" | "escapes" | TsVariable | TypeQuestion;

interface ReadonlySurface {
  readonly collection: CollectionName;
  /** Null when the written code has no type and the checker must name it. */
  readonly fix: FixFn | null;
}

export function readonlyCollectionFix(context: Context, declarator: ESTree.VariableDeclarator): FixFn | null {
  const source = context.sourceCode;
  const { id, init } = declarator;
  const variable = source.getDeclaredVariables(declarator)[0] as TsVariable | undefined;
  // Another script can use a script's constant.
  if (id.type !== "Identifier" || init === null || variable === undefined || hasIdentifierNamed(source, "eval") ||
    !source.ast.body.some((node) => MODULE_SYNTAX.has(node.type))) return null;
  const surface = readonlySurface(id, init, source);
  if (surface === null) return null;
  const questions = openQuestions(variable, surface.collection, source);
  if (questions === null) return null;
  if (questions.length === 0 && surface.fix !== null) return surface.fix;
  return tsrsServices(context)?.run((file) => {
    const native = nativeTypes(file);
    if (!questions.every((question) => holds(question, native))) return null;
    return surface.fix ?? inferredFix(id, surface.collection, native);
  }) ?? null;
}

function readonlySurface(id: ESTree.BindingIdentifier, init: ESTree.Expression, source: SourceCode): ReadonlySurface | null {
  const isGlobalType = (name: string): boolean => (findTypeBinding(source.getScope(id), name)?.defs.length ?? 0) === 0;
  const annotation = id.typeAnnotation?.typeAnnotation;
  if (annotation !== undefined) return annotatedSurface(annotation, source, isGlobalType);
  if (init.type === "ArrayExpression") return { collection: "Array", fix: null };
  if (init.type !== "NewExpression" || init.callee.type !== "Identifier") return null;
  const collection = init.callee.name;
  if ((collection !== "Set" && collection !== "Map") || !isGlobalType(`Readonly${collection}`)) return null;
  const arguments_ = init.typeArguments;
  const redundant = collection === "Set" && arguments_ != null && (init.arguments.length === 0 ||
    (init.arguments.length === 1 && init.arguments[0]?.type === "ArrayExpression" &&
      init.arguments[0].elements.every((element) => element?.type === "Literal")));
  return {
    collection,
    fix: arguments_ == null ? null : (fixer) => [
      fixer.insertTextAfter(id, `: Readonly${collection}${source.getText(arguments_)}`),
      ...(redundant ? [fixer.remove(arguments_)] : []),
    ],
  };
}

function annotatedSurface(annotation: ESTree.TSType, source: SourceCode, isGlobalType: (name: string) => boolean): ReadonlySurface | null {
  if (annotation.type === "TSArrayType") return { collection: "Array", fix: (fixer) => fixer.insertTextBefore(annotation, "readonly ") };
  if (annotation.type !== "TSTypeReference" || annotation.typeName.type !== "Identifier") return null;
  const { typeName } = annotation;
  if (!isGlobalType(typeName.name)) return null;
  if (typeName.name === "Set" || typeName.name === "Map") {
    const name = `Readonly${typeName.name}`;
    return isGlobalType(name) ? { collection: typeName.name, fix: (fixer) => fixer.replaceText(typeName, name) } : null;
  }
  const element = annotation.typeArguments?.params[0];
  if (typeName.name !== "Array" || element === undefined || source.getCommentsInside(annotation).length > 0) return null;
  const text = source.getText(element);
  return { collection: "Array", fix: (fixer) => fixer.replaceText(annotation, `readonly ${POSTFIX_SAFE_TYPE.test(element.type) ? text : `(${text})`}[]`) };
}

// The uses that need types, or null when one of them needs a mutable collection or gives its type to other code.
function openQuestions(root: TsVariable, collection: CollectionName, source: SourceCode): readonly TypeQuestion[] | null {
  const questions: TypeQuestion[] = [];
  const pending = [root];
  const seen = new Set<TsVariable>();
  for (let variable = pending.pop(); variable !== undefined; variable = pending.pop()) {
    if (seen.has(variable)) continue;
    seen.add(variable);
    for (const reference of variable.references) {
      if (reference.init === true) continue;
      const use = collectionUse(reference.identifier, collection, source);
      if (use === "escapes") return null;
      if (use === "reads") continue;
      if ("kind" in use) questions.push(use);
      else pending.push(use);
    }
  }
  return questions;
}

function collectionUse(identifier: Node, collection: CollectionName, source: SourceCode): Use {
  let value = identifier;
  let parent = parentOf(value);
  while (parent?.type === "TSNonNullExpression" || parent?.type === "LogicalExpression" || parent?.type === "ConditionalExpression") {
    value = parent;
    parent = parentOf(value);
  }
  switch (parent?.type) {
    case "MemberExpression": return memberUse(parent, collection);
    case "ForOfStatement": return "reads";
    case "SpreadElement": return parentOf(parent)?.type === "ObjectExpression" ? "escapes" : "reads";
    case "VariableDeclarator": return parent.id.typeAnnotation == null ? aliasUse(parent, source) : "escapes";
    case "CallExpression":
    case "NewExpression": return { kind: "argument", node: value, call: parent };
    case "JSXExpressionContainer": {
      const element = parentOf(parent)?.parent;
      return element?.type === "JSXOpeningElement" ? { kind: "argument", node: value, call: element } : "escapes";
    }
    default: return "escapes";
  }
}

function aliasUse(declarator: ESTree.VariableDeclarator, source: SourceCode): Use {
  if (declarator.id.type === "ArrayPattern") return declarator.id.elements.some((element) => element?.type === "RestElement") ? "escapes" : "reads";
  if (declarator.id.type !== "Identifier" || declarator.parent.parent?.type === "ExportNamedDeclaration") return "escapes";
  return source.getDeclaredVariables(declarator)[0] as TsVariable;
}

function memberUse(member: ESTree.MemberExpression, collection: CollectionName): Use {
  if (writtenMember(member)) return "escapes";
  const { property } = member;
  if (member.computed) return { kind: "index", node: property };
  if (property.type !== "Identifier") return "escapes";
  if (property.name === (collection === "Array" ? "length" : "size")) return "reads";
  const call = parentOf(member);
  if (call?.type !== "CallExpression" || call.callee !== member || !READ_METHODS[collection].has(property.name)) return "escapes";
  const position = COLLECTION_PARAMETER.get(property.name);
  return position === undefined || takesAtMost(call.arguments[0], position) ? "reads" : "escapes";
}

// Whether an inline callback leaves out the collection, which it would get as its next parameter.
function takesAtMost(callback: Node | undefined, count: number): boolean {
  return (callback?.type === "ArrowFunctionExpression" || callback?.type === "FunctionExpression") &&
    callback.params.length <= count && !callback.params.some((parameter) => parameter.type === "RestElement");
}

function holds(question: TypeQuestion, native: NativeTypes): boolean {
  const { checker, sync } = native;
  const node = native.node(question.node);
  if (node === undefined) return false;
  if (question.kind === "index") return (checker.getTypeAtLocation(node).flags & sync.TypeFlags.NumberLike) !== 0;
  const contextual = checker.getContextualType(node as TsrsAst.Expression);
  return contextual !== undefined && isReadonlySurface(contextual, native) && !infersCollection(question.call, native);
}

function isReadonlySurface(type: Type, { file, sync }: NativeTypes): boolean {
  const [member, extra] = unionMembers(type).filter(({ flags }) => (flags & (sync.TypeFlags.Undefined | sync.TypeFlags.Null)) === 0);
  const symbol = extra === undefined ? member?.getSymbol() : undefined;
  return symbol !== undefined && READONLY_SURFACES.has(symbol.name) && file.isDefaultLibrarySymbol(symbol);
}

// Whether a generic call may infer a mutable collection, which would become readonly or lose its methods.
function infersCollection(node: Extract<TypeQuestion, { kind: "argument" }>["call"], native: NativeTypes): boolean {
  const call = native.node(node);
  if (call === undefined) return true;
  const inferred = native.checker.getResolvedSignature(call)?.getTypeArguments() ?? [];
  return inferred.some((type) => unionMembers(type).some((member) => MUTABLE_COLLECTIONS.has(member.getSymbol()?.name ?? "")));
}

function inferredFix(id: ESTree.BindingIdentifier, collection: CollectionName, native: NativeTypes): FixFn | null {
  const { checker, sync } = native;
  const node = native.node(id);
  if (node === undefined) return null;
  const type = checker.getTypeAtLocation(node);
  const symbol = type.getSymbol();
  if (symbol?.name !== collection) return null;
  const arguments_ = checker.getTypeArguments(type as TypeReference);
  if (!arguments_.every(({ flags }) => (flags & (sync.TypeFlags.String | sync.TypeFlags.Number | sync.TypeFlags.Boolean)) !== 0)) return null;
  const names = arguments_.map((argument) => checker.typeToString(argument)).join(", ");
  return (fixer) => fixer.insertTextAfter(id, collection === "Array" ? `: readonly ${names}[]` : `: Readonly${collection}<${names}>`);
}
