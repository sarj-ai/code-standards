/** @fileoverview _contextual-mock-type — derive contextual signatures for Vitest mocks. */

import type { Type } from "tsrs/sync";
import type { Node, SourceCode } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, type TsNode } from "../utils/checked-native-source.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import type { TsrsFile } from "../utils/tsrs-services.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const TEST_MODULE = /^(?:vitest|jest|@jest\/[^/]+|@testing-library\/[^/]+|(?:node:)?assert)(?:\/|$)/u;
const GLOBAL_METHODS: ReadonlySet<string> = new Set([
  "window.open", "window.history.pushState", "window.history.replaceState",
  "window.location.assign", "window.location.replace", "window.location.reload",
  "sessionStorage.clear", "sessionStorage.getItem", "sessionStorage.key", "sessionStorage.removeItem", "sessionStorage.setItem",
  "localStorage.clear", "localStorage.getItem", "localStorage.key", "localStorage.removeItem", "localStorage.setItem",
]);

/** Derive a contract from a direct use or actual reads of a stable binding. */
export function contextualMockType(source: SourceCode, chain: Node): string | null {
  if ((findVariable(source.getScope(chain), "Parameters")?.defs.length ?? 0) > 0 ||
      (findVariable(source.getScope(chain), "NonNullable")?.defs.length ?? 0) > 0) return null;
  const direct = argumentContract(source, chain, chain);
  if (direct !== null) return `NonNullable<${direct}>`;
  const declarator = parentOf(outerExpression(chain));
  if (declarator?.type !== "VariableDeclarator" || declarator.id.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(declarator.id), declarator.id.name);
  if (binding?.defs.length !== 1 || binding.defs[0]?.node !== declarator ||
      binding.references.some((reference) => reference.isWrite() && reference.init !== true)) return null;
  const candidates = new Set<string>();
  for (const reference of binding.references) {
    if (!reference.isRead()) continue;
    const expression = reference.identifier;
    const type = contractFromUse(source, chain, expression);
    if (type !== null) candidates.add(type);
  }
  if (candidates.size !== 1) return null;
  const [type] = candidates;
  return `NonNullable<${type}>`;
}

function contractFromUse(source: SourceCode, anchor: Node, expression: Node): string | null {
  return jsxContract(source, anchor, expression)?.type ?? argumentContract(source, anchor, expression);
}

/** Use the same callable binding at the use and at the proposed annotation. */
function visibleCallable(source: SourceCode, anchor: Node, name: string, use: Node, localOnly: boolean): boolean {
  const binding = findVariable(source.getScope(use), name);
  if (binding?.defs.length !== 1 || binding !== findVariable(source.getScope(anchor), name) ||
    binding.references.some((reference) => reference.isWrite() && reference.init !== true)) return false;
  const definition = binding.defs[0];
  if (definition === undefined) return false;
  if (definition.type === "FunctionName") return !localOnly ||
    (definition.node.type === "FunctionDeclaration" && definition.node.typeParameters == null);
  if (localOnly || (use.type !== "Identifier" && use.type !== "JSXIdentifier")) return false;
  // JSXIdentifier is a distinct ESTree node but resolves through the same scope.
  const imported = definition.type === "ImportBinding" ? parentOf(definition.node) : null;
  return imported?.type === "ImportDeclaration" && imported.importKind !== "type" &&
    !(definition.node.type === "ImportSpecifier" && definition.node.importKind === "type") &&
    definition.node.type !== "ImportNamespaceSpecifier" && !TEST_MODULE.test(imported.source.value);
}

export interface DirectJsxMockContract {
  readonly type: string;
  readonly opening: Extract<Node, { type: "JSXOpeningElement" }>;
  readonly name: string;
}

/** Direct JSX suggestions require a separate semantic proof of this candidate. */
export function directJsxMockContract(source: SourceCode, chain: Node): DirectJsxMockContract | null {
  if ((findVariable(source.getScope(chain), "NonNullable")?.defs.length ?? 0) > 0) return null;
  return jsxContract(source, chain, chain);
}

/** The declared component prop and JSX contextual prop must be the same single callable contract. */
export function provenDirectJsxContract(file: TsrsFile, candidate: DirectJsxMockContract): boolean {
  const native = nativeTypes(file);
  const { ast, checker, sync } = native;
  const element = native.node(candidate.opening);
  if (!element || (!ast.isJsxOpeningElement(element) && !ast.isJsxSelfClosingElement(element))) return false;
  const receiver = checker.getTypeAtLocation(element.tagName);
  const signatures = checker.getSignaturesOfType(receiver, sync.SignatureKind.Call);
  const [signature] = signatures;
  const parameter = signature?.getParameters()[0];
  if (receiver.isUnionType() || signatures.length !== 1 || signature?.typeParameters?.length || !parameter) return false;
  const declared = checker.getTypeOfSymbolAtLocation(parameter, element.tagName);
  const contextual = checker.getContextualType(element.attributes);
  if (contextual === undefined || includesUnion(declared) || includesUnion(contextual)) return false;
  const contract = callableProperty(native, declared, candidate.name, element.tagName);
  const expected = callableProperty(native, contextual, candidate.name, element.tagName);
  return contract !== null && expected !== null && contract.id === expected.id;
}

function includesUnion(type: Type): boolean {
  return type.isUnionType() || (type.isIntersectionType() && (type.getTypes() ?? []).some(includesUnion));
}

function callableProperty(native: NativeTypes, props: Type, name: string, location: TsNode): Type | null {
  const { checker, sync } = native;
  const property = checker.getPropertyOfType(props, name);
  if (property === undefined) return null;
  const type = checker.getNonNullableType(checker.getTypeOfSymbolAtLocation(property, location));
  const signatures = checker.getSignaturesOfType(type, sync.SignatureKind.Call);
  return !includesUnion(type) && signatures.length === 1 && !signatures[0]?.typeParameters?.length ? type : null;
}

function jsxContract(source: SourceCode, anchor: Node, expression: Node): DirectJsxMockContract | null {
  const container = parentOf(expression);
  const attr = container?.type === "JSXExpressionContainer" ? parentOf(container) : null;
  const opening = attr?.type === "JSXAttribute" ? parentOf(attr) : null;
  if (attr?.type !== "JSXAttribute" || attr.name.type !== "JSXIdentifier" ||
      opening?.type !== "JSXOpeningElement" || opening.name.type !== "JSXIdentifier" ||
      opening.typeArguments != null || !/^[A-Z]/u.test(opening.name.name) ||
      !visibleCallable(source, anchor, opening.name.name, opening.name, expression === anchor)) return null;
  const name = attr.name.name;
  const later = opening.attributes.slice(opening.attributes.indexOf(attr) + 1);
  if (later.some((item) => item.type === "JSXSpreadAttribute" ||
    (item.name.type === "JSXIdentifier" && item.name.name === name))) return null;
  return { type: `import("react").ComponentProps<typeof ${opening.name.name}>[${JSON.stringify(name)}]`, opening, name };
}

function argumentContract(source: SourceCode, anchor: Node, expression: Node): string | null {
  let current = expression;
  const names: string[] = [];
  for (let property = parentOf(current); property?.type === "Property"; property = parentOf(current)) {
    const object = parentOf(property);
    if (property.value !== current || property.computed || property.kind !== "init" ||
        object?.type !== "ObjectExpression") return null;
    const name = getPropertyName(property);
    if (name === null || name === "__proto__" || object.properties.slice(object.properties.findIndex((item) => item === property) + 1)
      .some((item) => item.type === "SpreadElement" || item.computed || getPropertyName(item) === name)) return null;
    names.unshift(name);
    current = object;
  }
  const global = globalReplacementContract(source, anchor, current, names);
  if (global !== null) return global;
  if (expression === anchor || names.length > 1) return null;
  const call = parentOf(current);
  if (call?.type !== "CallExpression" || call.callee.type !== "Identifier" ||
      call.typeArguments != null || call.arguments.some((argument) => argument.type === "SpreadElement") ||
      !visibleCallable(source, anchor, call.callee.name, call.callee, false)) return null;
  const index = call.arguments.findIndex((argument) => argument === current);
  if (index < 0) return null;
  const parameter = `Parameters<typeof ${call.callee.name}>[${index}]`;
  const [name] = names;
  return name === undefined ? parameter : `NonNullable<${parameter}>[${JSON.stringify(name)}]`;
}

function globalReplacementContract(source: SourceCode, anchor: Node, expression: Node, names: readonly string[]): string | null {
  const call = parentOf(expression);
  if (call?.type !== "CallExpression" || call.arguments.length !== 2 || call.arguments[1] !== expression ||
      testVitestMockMethod(source, call) !== "stubGlobal") return null;
  const [name] = call.arguments;
  if (name?.type !== "Literal" || typeof name.value !== "string" ||
      (findVariable(source.getScope(anchor), "globalThis")?.defs.length ?? 0) > 0) return null;
  if (names.length === 0) return name.value === "fetch" ? "typeof globalThis.fetch" : null;
  if (name.value.includes(".") || names.some((key) => key.includes("."))) return null;
  const member = [name.value, ...names].join(".");
  return GLOBAL_METHODS.has(member) ? `typeof globalThis.${member}` : null;
}
