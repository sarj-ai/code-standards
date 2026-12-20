/** @fileoverview _contextual-mock-type — derive contextual signatures for stored Vitest mocks. */

import type { Node, SourceCode } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const TEST_MODULE = /^(?:vitest|jest|@jest\/[^/]+|@testing-library\/[^/]+|(?:node:)?assert)(?:\/|$)/u;

/** Derive a unique contract from actual reads of a stable binding. */
export function contextualMockType(source: SourceCode, chain: Node): string | null {
  const declarator = parentOf(outerExpression(chain));
  if (declarator?.type !== "VariableDeclarator" || declarator.id.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(declarator.id), declarator.id.name);
  if ((findVariable(source.getScope(chain), "Parameters")?.defs.length ?? 0) > 0 ||
      (findVariable(source.getScope(chain), "NonNullable")?.defs.length ?? 0) > 0 ||
      binding?.defs.length !== 1 || binding.defs[0]?.node !== declarator ||
      binding.references.some((reference) => reference.isWrite() && reference.init !== true)) return null;
  const candidates = new Set<string>();
  for (const reference of binding.references) {
    if (!reference.isRead()) continue;
    const expression = reference.identifier;
    const type = jsxContract(source, chain, expression) ?? argumentContract(source, chain, expression);
    if (type !== null) candidates.add(type);
  }
  if (candidates.size !== 1) return null;
  const [type] = candidates;
  return `NonNullable<${type}>`;
}

/** Use the same callable binding at the use and at the proposed annotation. */
function visibleCallable(source: SourceCode, anchor: Node, name: string, use: Node): boolean {
  const binding = findVariable(source.getScope(use), name);
  if (binding?.defs.length !== 1 || binding !== findVariable(source.getScope(anchor), name) ||
    binding.references.some((reference) => reference.isWrite() && reference.init !== true)) return false;
  const definition = binding.defs[0];
  if (definition === undefined) return false;
  if (definition.type === "FunctionName") return true;
  if (use.type !== "Identifier" && use.type !== "JSXIdentifier") return false;
  // JSXIdentifier is a distinct ESTree node but resolves through the same scope.
  const imported = definition.type === "ImportBinding" ? parentOf(definition.node) : null;
  return imported?.type === "ImportDeclaration" && imported.importKind !== "type" &&
    !(definition.node.type === "ImportSpecifier" && definition.node.importKind === "type") &&
    definition.node.type !== "ImportNamespaceSpecifier" && !TEST_MODULE.test(imported.source.value);
}

function jsxContract(source: SourceCode, anchor: Node, expression: Node): string | null {
  const container = parentOf(expression);
  const attr = container?.type === "JSXExpressionContainer" ? parentOf(container) : null;
  const opening = attr?.type === "JSXAttribute" ? parentOf(attr) : null;
  if (attr?.type !== "JSXAttribute" || attr.name.type !== "JSXIdentifier" ||
      opening?.type !== "JSXOpeningElement" || opening.name.type !== "JSXIdentifier" ||
      opening.typeArguments != null || !/^[A-Z]/u.test(opening.name.name) || !visibleCallable(source, anchor, opening.name.name, opening.name)) return null;
  const name = attr.name.name;
  const later = opening.attributes.slice(opening.attributes.indexOf(attr) + 1);
  if (later.some((item) => item.type === "JSXSpreadAttribute" ||
    (item.name.type === "JSXIdentifier" && item.name.name === name))) return null;
  return `import("react").ComponentProps<typeof ${opening.name.name}>[${JSON.stringify(name)}]`;
}

function argumentContract(source: SourceCode, anchor: Node, expression: Node): string | null {
  let current = expression;
  let suffix = "";
  const property = parentOf(current);
  const object = property?.type === "Property" ? parentOf(property) : null;
  if (property?.type === "Property" && property.value === current && !property.computed &&
      object?.type === "ObjectExpression") {
    const name = getPropertyName(property);
    if (name === null || object.properties.slice(object.properties.findIndex((item) => item === property) + 1)
      .some((item) => item.type === "SpreadElement" || item.computed || getPropertyName(item) === name)) return null;
    suffix = `[${JSON.stringify(name)}]`;
    current = object;
  }
  const call = parentOf(current);
  if (call?.type !== "CallExpression" || call.callee.type !== "Identifier" ||
      call.typeArguments != null || call.arguments.some((argument) => argument.type === "SpreadElement") ||
      !visibleCallable(source, anchor, call.callee.name, call.callee)) return null;
  const index = call.arguments.findIndex((argument) => argument === current);
  if (index < 0) return null;
  const parameter = `Parameters<typeof ${call.callee.name}>[${index}]`;
  return suffix === "" ? parameter : `NonNullable<${parameter}>${suffix}`;
}
