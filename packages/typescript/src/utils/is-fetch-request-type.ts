/** @fileoverview is-fetch-request-type — recognize a type name that denotes an incoming Fetch request. */

import type { Identifier, SourceCode } from "../types.js";
import { findVariable } from "./static-string.js";

/** `Request` (the global) or `NextRequest` imported from `next/server`. */
export function isFetchRequestType(type: Identifier, source: SourceCode): boolean {
  const definition = findVariable(source.getScope(type), type.name)?.defs[0];
  if (definition === undefined) return type.name === "Request";
  return definition.type === "ImportBinding" && definition.parent?.type === "ImportDeclaration" && definition.parent.source.value === "next/server" &&
    definition.node.type === "ImportSpecifier" && definition.node.imported.type === "Identifier" && definition.node.imported.name === "NextRequest";
}
