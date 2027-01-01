/** @fileoverview _is-global-navigator — whether an expression is the browser's own `navigator`, by scope and without types. */

import type { Node, SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { findVariable } from "../utils/static-string.js";

const GLOBAL_NAVIGATOR_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);

/** A parameter, an import or a local with the same name is another object. */
export function isGlobalNavigator(node: Node, source: SourceCode): boolean {
  const receiver = unwrapExpression(node);
  if (receiver.type === "Identifier") {
    return receiver.name === "navigator" && (findVariable(source.getScope(receiver), receiver.name)?.defs.length ?? 0) === 0;
  }
  if (
    receiver.type !== "MemberExpression" ||
    receiver.optional ||
    receiver.computed ||
    receiver.property.type !== "Identifier" ||
    receiver.property.name !== "navigator"
  ) {
    return false;
  }
  const root = unwrapExpression(receiver.object);
  return root.type === "Identifier" && GLOBAL_NAVIGATOR_RECEIVERS.has(root.name) &&
    (findVariable(source.getScope(root), root.name)?.defs.length ?? 0) === 0;
}
