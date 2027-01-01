/** @fileoverview _live-kit-export — resolve a callee to the `livekit-client` export it names. */

import type { Node, SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { importBinding } from "./_import-binding.js";

const LIVEKIT = "livekit-client";

/** The `livekit-client` export a callee names, through a static import or a binding of `await import("livekit-client")`. */
export function liveKitExport(source: SourceCode, input: Node): string | null {
  const callee = unwrapExpression(input);
  const root = callee.type === "MemberExpression" ? unwrapExpression(callee.object) : callee;
  if (root.type !== "Identifier") return null;
  const binding = importBinding(source, root);
  if (binding?.source === LIVEKIT) return binding.imported === "*" ? getPropertyName(callee) : binding.imported;
  const declaration = findVariable(source.getScope(root), root.name)?.defs[0]?.node;
  if (declaration?.type !== "VariableDeclarator" || declaration.init?.type !== "AwaitExpression") return null;
  const loaded = declaration.init.argument;
  if (loaded.type !== "ImportExpression" || loaded.source.type !== "Literal" || loaded.source.value !== LIVEKIT) return null;
  if (declaration.id.type !== "ObjectPattern") return getPropertyName(callee);
  const property = declaration.id.properties.find((entry) => entry.type === "Property" && entry.value.type === "Identifier" && entry.value.name === root.name);
  return property === undefined ? null : getPropertyName(property);
}
