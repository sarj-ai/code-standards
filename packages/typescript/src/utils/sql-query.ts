/** @fileoverview sql-query — follow a query call back to the database that runs it and to its SQL text. */

import type { Node, SourceCode } from "../types.js";
import { unwrapChain } from "./ast.js";
import { variableOf } from "./sql-transaction.js";
import { sqlTextOf } from "./sql.js";

/** The text of the SQL, also from constants and with `?` for each part that is not known. */
export function queryText(node: Node, source: SourceCode, seen: Set<Node> = new Set()): string {
  const value = initializerOf(node, source);
  if (seen.has(value)) return "?";
  seen.add(value);
  return value.type === "BinaryExpression"
    ? queryText(value.left, source, seen) + queryText(value.right, source, seen) : sqlTextOf(value) ?? "?";
}

/** The value of a constant, or the node itself. */
export function initializerOf(node: Node, source: SourceCode): Node {
  const definition = variableOf(node, source)?.defs[0];
  return definition?.type === "Variable" && definition.node.type === "VariableDeclarator" && definition.node.init !== null &&
    definition.parent?.type === "VariableDeclaration" && definition.parent.kind === "const"
    ? unwrapChain(definition.node.init) : unwrapChain(node);
}

export function receiverOf(call: Node): Node | null {
  const callee = call.type === "CallExpression" ? unwrapChain(call.callee) : null;
  return callee?.type === "MemberExpression" ? unwrapChain(callee.object) : null;
}
