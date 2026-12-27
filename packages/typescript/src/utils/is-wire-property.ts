/** @fileoverview Recognize property contracts visible in the file without a TypeScript program. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { isErasedExpression, outerExpression, parentOf } from "./ast.js";
import { importSpecifierName } from "./import-specifier-name.js";
import { nativeFetchReference } from "./native-fetch-reference.js";
import { isGeneratedFile } from "./paths.js";
import { enclosingFunction, stableConstInitializer } from "./stable-value-binding.js";
import { findVariable, getPropertyName } from "./static-string.js";
import { typeBinding } from "./type-binding.js";

const BARE_PACKAGE = /^(?:@[a-z\d][\w.-]*\/[a-z\d][\w.-]*(?:\/[a-z\d][\w.-]*)*|[a-z\d][\w.-]*)$/u;
const FIRST_PARTY_PACKAGE = /^(?:@sarj(?:-ai)?\/|sarj$|sarj-ai-marketing$|dashboard-fe$)/u;
const MAX_PROVENANCE_DEPTH = 8;
/** Types that keep the property names of their first argument. */
const TRANSPARENT_TYPES: ReadonlySet<string> = new Set([
  "ComponentProps", "ComponentPropsWithRef", "ComponentPropsWithoutRef", "Omit", "Partial", "Pick", "PropsWithChildren",
  "Readonly", "Required",
]);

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

/** Whether a destructured property comes from a type of an imported library, also behind `Omit`, `ComponentProps` or `&`. */
export function isLibraryProperty(source: SourceCode, key: Node): boolean {
  const property = parentOf(key);
  const pattern = property === null ? null : parentOf(property);
  if (property?.type !== "Property" || pattern?.type !== "ObjectPattern") return false;
  return isWireProperty(source, key) || libraryType(source, patternType(source, pattern), getPropertyName(property));
}

/** The annotation of a destructuring pattern, or of the variable or parameter it takes apart. */
function patternType(source: SourceCode, pattern: Node): Node | null | undefined {
  const declared = annotation(pattern);
  const declarator = parentOf(pattern);
  if (declared != null || declarator?.type !== "VariableDeclarator" || declarator.init?.type !== "Identifier") return declared;
  const definition = findVariable(source.getScope(declarator.init), declarator.init.name)?.defs[0]?.name;
  return definition === undefined ? null : annotation(definition);
}

function libraryType(source: SourceCode, type: Node | null | undefined, property: string | null, depth = MAX_PROVENANCE_DEPTH): boolean {
  if (depth === 0 || type == null) return false;
  if (type.type === "TSTypeAnnotation") return libraryType(source, type.typeAnnotation, property, depth - 1);
  if (type.type === "TSIntersectionType") {
    return !type.types.some((part) => declaresProperty(part, property)) &&
      type.types.some((part) => libraryType(source, part, property, depth - 1));
  }
  if (type.type === "TSTypeQuery") return type.exprName.type !== "TSImportType" && importsLibrary(source, type.exprName);
  if (type.type !== "TSTypeReference") return false;
  const [argument, keys] = type.typeArguments?.params ?? [];
  const wrapper = type.typeName.type === "TSQualifiedName" ? type.typeName.right : type.typeName;
  if (argument !== undefined && wrapper.type === "Identifier" && TRANSPARENT_TYPES.has(wrapper.name)) {
    if (wrapper.name === "Omit" && namesProperty(keys, property) || wrapper.name === "Pick" && !namesProperty(keys, property)) return false;
    return libraryType(source, argument, property, depth - 1);
  }
  const alias = type.typeName.type === "Identifier" ? typeBinding(source, type.typeName)?.defs[0]?.node : undefined;
  return alias?.type === "TSTypeAliasDeclaration"
    ? libraryType(source, alias.typeAnnotation, property, depth - 1)
    : importsLibrary(source, type.typeName);
}

function declaresProperty(type: Node, property: string | null): boolean {
  return type.type === "TSTypeLiteral" && type.members.some((member) =>
    member.type === "TSPropertySignature" && member.key.type === "Identifier" && member.key.name === property);
}

/** Whether a key type such as `"id" | "delay"` names the property. */
function namesProperty(keys: Node | undefined, property: string | null): boolean {
  const names = keys?.type === "TSUnionType" ? keys.types : [keys];
  return names.some((name) => name?.type === "TSLiteralType" && name.literal.type === "Literal" && name.literal.value === property);
}

function importsLibrary(source: SourceCode, name: Node): boolean {
  let root = name;
  while (root.type === "TSQualifiedName") root = root.left;
  const origin = root.type === "Identifier" ? importOrigin(findVariable(source.getScope(root), root.name)) : null;
  return origin !== null && contractModule(origin.source.value);
}

function contractObject(source: SourceCode, object: ESTree.ObjectExpression): boolean {
  const outer = outerExpression(object);
  for (let node: Node = object; node !== outer;) {
    const parent = parentOf(node);
    if (parent === null || !isErasedExpression(parent)) break;
    if (contractType(source, annotation(parent))) return true;
    node = parent;
  }
  const parent = parentOf(outer);
  if (parent?.type === "VariableDeclarator" && parent.init === outer) return contractType(source, annotation(parent.id));
  if (parent?.type === "NewExpression" && parent.arguments[0] === outer && unshadowed(source, parent.callee, "URLSearchParams") ||
    parent?.type === "JSXExpressionContainer" && dayPickerClassNames(source, parent)) return true;
  return typedReturn(source, outer) || inFetchBody(source, object);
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

function typedReturn(source: SourceCode, literal: Node): boolean {
  const parent = parentOf(literal);
  const array = parent?.type === "ArrayExpression" ? outerExpression(parent) : null;
  const returned = array ?? literal;
  const owner = parentOf(returned);
  const fn = owner?.type === "ReturnStatement" && owner.argument === returned ? enclosingFunction(owner) :
    owner?.type === "ArrowFunctionExpression" && owner.body === returned ? owner : null;
  const type = fn?.returnType?.typeAnnotation;
  return contractType(source, array === null ? type : type?.type === "TSArrayType" ? type.elementType : null);
}

function inFetchBody(source: SourceCode, object: ESTree.ObjectExpression): boolean {
  let payload: Node = outerExpression(object);
  for (let container = parentOf(payload); container !== null; container = parentOf(payload)) {
    const record = container.type === "Property" && container.value === payload ? parentOf(container) : null;
    if (record?.type === "ObjectExpression") payload = outerExpression(record);
    else if (container.type === "ArrayExpression") payload = outerExpression(container);
    else break;
  }
  const stringify = parentOf(payload);
  if (stringify?.type !== "CallExpression" || stringify.arguments[0] !== payload || stringify.callee.type !== "MemberExpression" ||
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
