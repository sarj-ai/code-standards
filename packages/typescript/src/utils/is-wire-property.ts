/** @fileoverview Recognize property contracts visible in the file without a TypeScript program. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { isErasedExpression, isFunction, parentOf } from "./ast.js";
import { importSpecifierName } from "./import-specifier-name.js";
import { nativeFetchReference } from "./native-fetch-reference.js";
import { isGeneratedFile } from "./paths.js";
import { reactHook } from "./react-prop-bindings.js";
import { hookTupleElement } from "./react-transition.js";
import { enclosingFunction, localValue, stableConstInitializer } from "./stable-value-binding.js";
import { findVariable, getPropertyName } from "./static-string.js";
import { typeBinding } from "./type-binding.js";

const BARE_PACKAGE = /^(?:@[a-z\d][\w.-]*\/[a-z\d][\w.-]*(?:\/[a-z\d][\w.-]*)*|[a-z\d][\w.-]*)$/u;
const FIRST_PARTY_PACKAGE = /^(?:@sarj(?:-ai)?\/|sarj$|sarj-ai-marketing$|dashboard-fe$)/u;
const MAX_PROVENANCE_DEPTH = 8;

export function isWireProperty(source: SourceCode, key: Node): boolean {
  const member = parentOf(key);
  if (member?.type === "MemberExpression") return contractValue(source, member.object);
  if (member?.type !== "Property") return false;
  const container = parentOf(member);
  if (container?.type === "ObjectExpression") return contractObject(source, container);
  if (container?.type !== "ObjectPattern") return false;
  if (contractType(source, annotation(container))) return true;
  const binding = parentOf(container);
  if (binding?.type === "VariableDeclarator" && binding.init !== null) return contractValue(source, binding.init);
  return binding?.type === "AssignmentExpression" && binding.left === container && contractValue(source, binding.right);
}

/** Whether a written type or a native API already names the keys of a literal. */
function contractObject(source: SourceCode, object: ESTree.ObjectExpression): boolean {
  let value: Node = object;
  let owner = parentOf(value);
  for (; owner !== null && passesValue(owner, value); owner = parentOf(value)) {
    if (namesKeys(source, annotation(owner))) return true;
    value = owner;
  }
  if (namesKeys(source, writtenType(source, owner, value))) return true;
  switch (owner?.type) {
    case "NewExpression":
      return owner.arguments[0] === value && unshadowed(source, owner.callee, "URLSearchParams");
    case "JSXExpressionContainer":
      return dayPickerClassNames(source, owner);
    case "CallExpression":
      return inFetchBody(source, owner, value);
    default:
      return false;
  }
}

/** The type that this file writes for the position of `value` in `owner`. */
function writtenType(source: SourceCode, owner: Node | null, value: Node): Node | null | undefined {
  switch (owner?.type) {
    case "VariableDeclarator":
      return annotation(owner.id);
    case "AccessorProperty":
    case "PropertyDefinition":
      return annotation(owner);
    case "AssignmentPattern":
      return annotation(owner.left);
    case "AssignmentExpression":
      return declaredType(source, owner.left);
    case "ArrowFunctionExpression":
    case "ReturnStatement":
    case "YieldExpression":
      return resultType(source, owner);
    case "CallExpression":
      return argumentType(source, owner, value);
    default:
      return undefined;
  }
}

function argumentType(source: SourceCode, call: ESTree.CallExpression, value: Node): Node | null | undefined {
  const index = call.arguments.findIndex((argument) => argument === value);
  if (call.arguments.slice(0, index + 1).some((argument) => argument.type === "SpreadElement")) return undefined;
  const { callee } = call;
  if (callee.type === "MemberExpression" && ["push", "unshift"].includes(getPropertyName(callee) ?? "")) {
    return arrayType(declaredType(source, callee.object));
  }
  const fn = callee.type === "Identifier" ? localValue(source, callee) : null;
  if (fn === null || !isFunction(fn)) return stateType(source, call);
  // `save<T extends Row>(row: T)` also accepts names that `Row` doesn't have.
  if (fn.typeParameters) return undefined;
  const params = fn.params.filter((param) => param.type !== "Identifier" || param.name !== "this");
  const last = params.at(-1);
  const param = params[index] ?? (last?.type === "RestElement" ? last : undefined);
  return param && annotation(param.type === "AssignmentPattern" ? param.left : param);
}

/** The `Row` of `useState<Row>(...)`, which also types the calls of its setter. */
function stateType(source: SourceCode, call: ESTree.CallExpression): Node | undefined {
  if (reactHook(source, call.callee, "useState")) return call.typeArguments?.params[0];
  const setter = call.callee.type === "Identifier" ? findVariable(source.getScope(call), call.callee.name) : null;
  if (setter === null || !hookTupleElement(source, setter, "useState", 1)) return undefined;
  const declarator = setter.defs[0]?.node;
  const hook = declarator?.type === "VariableDeclarator" ? declarator.init : null;
  return hook?.type === "CallExpression" ? hook.typeArguments?.params[0] : undefined;
}

/** The annotation at the declaration of a variable or parameter. */
function declaredType(source: SourceCode, node: Node): Node | null | undefined {
  const name = node.type === "Identifier" ? findVariable(source.getScope(node), node.name)?.defs[0]?.name : undefined;
  return name && annotation(name);
}

function arrayType(type: Node | null | undefined): Node | undefined {
  if (type?.type === "TSTypeAnnotation") return arrayType(type.typeAnnotation);
  return type?.type === "TSArrayType" || type?.type === "TSTypeReference" && type.typeName.type === "Identifier" &&
    type.typeName.name === "Array" ? type : undefined;
}

/** Whether a literal in this position of `parent` becomes part of the value of `parent`. */
function passesValue(parent: Node, node: Node): boolean {
  if (parent.type === "ConditionalExpression") return parent.test !== node;
  return parent.type === "ArrayExpression" || parent.type === "LogicalExpression" || parent.type === "ObjectExpression" ||
    parent.type === "Property" || parent.type === "SpreadElement" || isErasedExpression(parent);
}

function resultType(source: SourceCode, exit: ESTree.ArrowFunctionExpression | ESTree.ReturnStatement | ESTree.YieldExpression): Node | null | undefined {
  const fn = exit.type === "ArrowFunctionExpression" ? exit : enclosingFunction(exit);
  const caller = fn && parentOf(fn);
  // `setRow((row) => ({ ...row }))` returns the state.
  const type = fn?.returnType?.typeAnnotation ?? (caller?.type === "CallExpression" ? stateType(source, caller) : undefined);
  // `Generator<Yielded, Returned>`; the other iterator types say nothing about the returned value.
  return fn?.generator && exit.type === "ReturnStatement" && type?.type === "TSTypeReference" && type.typeArguments
    ? type.typeArguments.params[1] : type;
}

/** Whether a type says more about its keys than `any`, `unknown`, `object`, `{}` or `Record<string, unknown>`. */
function namesKeys(source: SourceCode, type: Node | null | undefined, depth = MAX_PROVENANCE_DEPTH): boolean {
  if (depth === 0 || type == null) return false;
  switch (type.type) {
    case "TSAnyKeyword":
    case "TSNullKeyword":
    case "TSObjectKeyword":
    case "TSUndefinedKeyword":
    case "TSUnknownKeyword":
      return false;
    case "TSTypeLiteral":
      return type.members.length > 0 && !takesAnyKey(type.members);
    case "TSIntersectionType":
      return type.types.every((member) => namesKeys(source, member, depth - 1));
    case "TSTypeAnnotation":
    case "TSTypeOperator":
      return namesKeys(source, type.typeAnnotation, depth - 1);
    case "TSArrayType":
      return namesKeys(source, type.elementType, depth - 1);
    case "TSUnionType":
      return type.types.every((member) => member.type === "TSNullKeyword" || member.type === "TSUndefinedKeyword" ||
        namesKeys(source, member, depth - 1));
    case "TSTypeReference":
      return referenceNamesKeys(source, type, depth);
    default:
      return true;
  }
}

/** An index signature such as `[key: string]: unknown` accepts every name, so the type decides none. */
function takesAnyKey(members: readonly ESTree.TSSignature[]): boolean {
  return members.some((member) => member.type === "TSIndexSignature" && isUntyped(member.typeAnnotation.typeAnnotation));
}

function isUntyped(type: Node | undefined): boolean {
  return type?.type === "TSAnyKeyword" || type?.type === "TSUnknownKeyword";
}

function referenceNamesKeys(source: SourceCode, { typeArguments, typeName }: ESTree.TSTypeReference, depth: number): boolean {
  if (typeName.type !== "Identifier") return true;
  const [definition] = typeBinding(source, typeName)?.defs ?? [];
  if (definition === undefined) {
    if (typeName.name === "const") return false;
    // `Promise`, `Array`, `Partial` and the like say as much as their first argument.
    const [first, second] = typeArguments?.params ?? [];
    if (typeName.name === "Record" && first?.type === "TSStringKeyword") return !isUntyped(second);
    return first === undefined || namesKeys(source, first, depth - 1);
  }
  const declared = definition.node;
  if (declared.type === "TSInterfaceDeclaration") return !takesAnyKey(declared.body.body);
  return declared.type !== "TSTypeAliasDeclaration" || namesKeys(source, declared.typeAnnotation, depth - 1);
}

function contractValue(source: SourceCode, input: Node, depth = MAX_PROVENANCE_DEPTH): boolean {
  if (depth === 0) return false;
  if (input.type === "TSAsExpression" || input.type === "TSTypeAssertion") return contractType(source, input.typeAnnotation);
  if (input.type === "TSSatisfiesExpression") {
    return contractType(source, input.typeAnnotation) || contractValue(source, input.expression, depth - 1);
  }
  if (input.type === "TSNonNullExpression" || input.type === "ChainExpression") return contractValue(source, input.expression, depth - 1);
  if (input.type === "CallExpression") return dayPickerImport(source, input.callee, "getDefaultClassNames");
  if (input.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(input), input.name);
  const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  if (definition?.type === "Parameter") return contractType(source, annotation(definition.name));
  const declaration = definition?.node;
  if (declaration?.type === "VariableDeclarator" && declaration.id.type === "Identifier" && declaration.id.typeAnnotation) {
    return contractType(source, declaration.id.typeAnnotation);
  }
  const initializer = stableConstInitializer(source, input);
  return initializer !== null && contractValue(source, initializer.value, depth - 1);
}

function inFetchBody(source: SourceCode, stringify: ESTree.CallExpression, payload: Node): boolean {
  if (stringify.arguments[0] !== payload || stringify.callee.type !== "MemberExpression" ||
    getPropertyName(stringify.callee) !== "stringify" || !unshadowed(source, stringify.callee.object, "JSON")) return false;
  const body = parentOf(stringify);
  if (body?.type !== "Property" || body.value !== stringify || getPropertyName(body) !== "body") return false;
  const options = parentOf(body);
  const request = options?.type === "ObjectExpression" ? parentOf(options) : null;
  return request?.type === "CallExpression" && request.arguments[1] === options && nativeFetchReference(request.callee, source);
}

function dayPickerClassNames(source: SourceCode, container: ESTree.JSXExpressionContainer): boolean {
  const attribute = parentOf(container);
  if (attribute?.type !== "JSXAttribute" || attribute.name.type !== "JSXIdentifier" || attribute.name.name !== "classNames") return false;
  const opening = parentOf(attribute);
  return opening?.type === "JSXOpeningElement" && opening.name.type === "JSXIdentifier" &&
    dayPickerImport(source, opening.name, "DayPicker");
}

function dayPickerImport(source: SourceCode, node: Node, name: string): boolean {
  if (node.type !== "Identifier" && node.type !== "JSXIdentifier") return false;
  const binding = findVariable(source.getScope(node), node.name);
  const origin = importOrigin(binding);
  const declaration = binding?.defs[0]?.node;
  return origin?.source.value === "react-day-picker" && origin.importKind !== "type" &&
    declaration?.type === "ImportSpecifier" && declaration.importKind !== "type" && importSpecifierName(declaration) === name;
}

function unshadowed(source: SourceCode, node: Node, name: string): boolean {
  return node.type === "Identifier" && node.name === name && !findVariable(source.getScope(node), name)?.defs.length;
}

function annotation(node: Node): Node | null | undefined {
  return "typeAnnotation" in node ? node.typeAnnotation : undefined;
}

function contractType(source: SourceCode, type: Node | null | undefined, depth = MAX_PROVENANCE_DEPTH): boolean {
  if (depth === 0 || type == null) return false;
  if (type.type === "TSTypeAnnotation") return contractType(source, type.typeAnnotation, depth - 1);
  if (type.type === "TSIndexedAccessType") return contractType(source, type.objectType, depth - 1);
  // A generic SDK wrapper can project application-owned keys from its arguments.
  if (type.type !== "TSTypeReference" || type.typeArguments) return false;
  let name = type.typeName;
  while (name.type === "TSQualifiedName") name = name.left;
  if (name.type !== "Identifier") return false;
  const binding = typeBinding(source, name);
  const origin = importOrigin(binding);
  if (origin !== null) return contractModule(origin.source.value);
  const declared = binding?.defs.length === 1 ? binding.defs[0]?.node : undefined;
  return declared?.type === "TSTypeAliasDeclaration" && !declared.typeParameters &&
    contractType(source, declared.typeAnnotation, depth - 1);
}

function contractModule(specifier: string): boolean {
  return isGeneratedFile({ filename: specifier, cwd: "." }) || isGeneratedFile({ filename: `${specifier}.ts`, cwd: "." }) ||
    BARE_PACKAGE.test(specifier) && !FIRST_PARTY_PACKAGE.test(specifier);
}

function importOrigin(binding: TsVariable | null): ESTree.ImportDeclaration | null {
  const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  return definition?.type === "ImportBinding" && definition.parent?.type === "ImportDeclaration" ? definition.parent : null;
}
