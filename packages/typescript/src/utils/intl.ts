/**
 * @fileoverview intl — recognise the global `Intl` object and formatters that never produce text.
 */

import type { Node, SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "./ast.js";
import { hasLocalValueBinding } from "./has-local-value-binding.js";
import { getPropertyName } from "./static-string.js";

const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const INTL: ReadonlySet<string> = new Set(["Intl"]);

export function isGlobalName(source: SourceCode, node: Node, names: ReadonlySet<string>): boolean {
  return node.type === "Identifier" && names.has(node.name) && !hasLocalValueBinding(source, node);
}

export function isIntl(source: SourceCode, node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type !== "MemberExpression") return isGlobalName(source, value, INTL);
  return getPropertyName(value) === "Intl" && isGlobalName(source, unwrapExpression(value.object), GLOBAL_RECEIVERS);
}

/** Whether a formatter only reports its resolved time zone or validates its options, so its text never shows. */
export function neverFormats(source: SourceCode, formatter: Node): boolean {
  if (readsOptionsOnly(formatter)) return true;
  const owner = parentOf(outerExpression(formatter));
  if (owner?.type === "ExpressionStatement") return true;
  if (owner?.type !== "VariableDeclarator" || owner.id.type !== "Identifier" ||
    parentOf(owner)?.parent?.type === "ExportNamedDeclaration") return false;
  return source.getDeclaredVariables(owner).every((variable) =>
    variable.references.every((reference) => reference.init === true || readsOptionsOnly(reference.identifier)));
}

function readsOptionsOnly(node: Node): boolean {
  const value = outerExpression(node);
  const parent = parentOf(value);
  return parent?.type === "MemberExpression" && parent.object === value && getPropertyName(parent) === "resolvedOptions";
}
