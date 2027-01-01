/** @fileoverview private-function — find the binding of a function that no other file can import by name. */

import type { ESTree, Node, SourceCode, TsVariable } from "../types.js";
import { tsVariable } from "../types.js";
import { parentOf } from "./ast.js";
import { isPresent } from "./is-present.js";
import { isConstDeclaration } from "./stable-value-binding.js";

export type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

/** The binding of a function declaration or a const function, or null when it is exported or has a second contract. */
export function privateFunctionBinding(node: FunctionNode, source: SourceCode): TsVariable | null {
  const parent = parentOf(node);
  let owner: Node = node;
  let name = node.type === "FunctionDeclaration" ? node.id : null;
  if (parent?.type === "VariableDeclarator") {
    const list = parentOf(parent);
    // An annotated variable or a named function expression has a second contract.
    if (!isConstDeclaration(list) || list === null || parent.id.type !== "Identifier" ||
      isPresent(parent.id.typeAnnotation) || isPresent(node.id)) return null;
    owner = list;
    name = parent.id;
  }
  const container = parentOf(owner)?.type;
  if (name === null || container === "ExportNamedDeclaration" || container === "ExportDefaultDeclaration") return null;
  const binding = declaredBinding(owner, name, source);
  return binding?.defs.length === 1 ? binding : null;
}

export function declaredBinding(owner: Node, name: Node, source: SourceCode): TsVariable | undefined {
  return source.getDeclaredVariables(owner).map(tsVariable).find((variable) => variable.identifiers.some((identifier) => identifier === name));
}
