/** @fileoverview _type-shapes-zod-import — Resolve a Zod namespace from its lexical value import. */

import type { Node, SourceCode, TsVariable } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { findVariable } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";

export function typeShapesZodImport(node: Node, source: SourceCode): TsVariable | undefined {
  if (node.type !== "Identifier") return undefined;
  const binding = findVariable(source.getScope(node), node.name);
  const definition = binding?.defs[0]?.node;
  const declaration = definition === undefined ? null : parentOf(definition);
  if (binding?.defs.length !== 1 || declaration?.type !== "ImportDeclaration" ||
    declaration.importKind === "type" || !isZodModule(declaration.source.value)) return undefined;
  if (definition?.type === "ImportNamespaceSpecifier" || definition?.type === "ImportDefaultSpecifier") return binding;
  return definition?.type === "ImportSpecifier" && definition.importKind !== "type" &&
    importSpecifierName(definition) === "z" ? binding : undefined;
}
