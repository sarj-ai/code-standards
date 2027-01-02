/** @fileoverview private-inputs — what each use of a private function or component passes to it. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { parentOf } from "./ast.js";
import type { FunctionNode } from "./private-function.js";
import { typeBinding } from "./type-binding.js";

export function annotationOf(parameter: Node): ESTree.TSType | null {
  return parameter.type === "ObjectPattern" || parameter.type === "Identifier" ? parameter.typeAnnotation?.typeAnnotation ?? null : null;
}

/** Members written in the signature, or in a private type that only this signature uses. */
export function propMembers(type: ESTree.TSType | null, source: SourceCode): readonly Node[] {
  if (type?.type === "TSTypeLiteral") return type.members;
  if (type?.type !== "TSTypeReference" || type.typeName.type !== "Identifier") return [];
  const binding = typeBinding(source, type.typeName);
  const [argument] = type.typeArguments?.params ?? [];
  if (binding === null || binding.defs.length === 0) return type.typeName.name === "Readonly" ? propMembers(argument ?? null, source) : [];
  const declaration = binding.defs[0]?.node;
  if (binding.defs.length !== 1 || binding.references.length !== 1 || declaration === undefined ||
    parentOf(declaration)?.type !== "Program") return [];
  if (declaration.type === "TSInterfaceDeclaration") return declaration.body.body;
  return declaration.type === "TSTypeAliasDeclaration" && declaration.typeAnnotation.type === "TSTypeLiteral" ? declaration.typeAnnotation.members : [];
}

/** The elements that render a component, or none when it is used any other way or a spread hides its props. */
export function jsxElements(binding: TsVariable): readonly ESTree.JSXOpeningElement[] {
  const elements: ESTree.JSXOpeningElement[] = [];
  for (const reference of binding.references) {
    const element = reference.init === true ? null : parentOf(reference.identifier);
    if (reference.init === true || element?.type === "JSXClosingElement") continue;
    if (element?.type !== "JSXOpeningElement" || element.attributes.some(({ type }) => type === "JSXSpreadAttribute")) return [];
    elements.push(element);
  }
  return elements;
}

export function findAttribute(element: ESTree.JSXOpeningElement, name: string): ESTree.JSXAttribute | undefined {
  return element.attributes.filter((attribute) => attribute.type === "JSXAttribute")
    .find((attribute) => attribute.name.type === "JSXIdentifier" && attribute.name.name === name);
}

/** A `this` parameter shifts the positions, and `arguments` sees what was left out. */
export function readsWholeCall(node: FunctionNode, source: SourceCode): boolean {
  if (node.type === "ArrowFunctionExpression") return false;
  return node.params.some((parameter) => parameter.type === "Identifier" && parameter.name === "this") ||
    (source.scopeManager.acquire(node)?.set.get("arguments")?.references.length ?? 0) > 0;
}
