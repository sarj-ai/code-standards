/**
 * @fileoverview _import-binding — resolve identifiers to their import declaration and read module directives.
 */

import type { ESTree, Node, SourceCode } from "../types.js";
import { unwrapExpression, parentOf } from "../utils/ast.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { findVariable, staticPropertyName } from "../utils/static-string.js";

/** An import binding: its module and the exported name (`*` for a namespace, `default` for a default import). */
export interface ImportBinding {
  readonly source: string;
  readonly imported: string;
  /** Distinguishes a namespace import from a named export spelled `*`. */
  readonly namespace?: true;
}

/** Resolve an identifier to the value import that declares it, or null for any other binding. */
export function importBinding(sourceCode: SourceCode, identifier: Node): ImportBinding | null {
  const target = unwrapExpression(identifier);
  if (target.type !== "Identifier") return null;
  const variable = findVariable(sourceCode.getScope(target), target.name);
  const definition = variable?.defs[0];
  if (definition === undefined || definition.type !== "ImportBinding") return null;
  const specifier = definition.node as ESTree.ImportDeclarationSpecifier;
  const declaration = parentOf(specifier);
  if (declaration?.type !== "ImportDeclaration" || declaration.importKind === "type") return null;
  if (specifier.type === "ImportDefaultSpecifier") return { source: declaration.source.value, imported: "default" };
  if (specifier.type === "ImportNamespaceSpecifier") return { source: declaration.source.value, imported: "*", namespace: true };
  if (specifier.importKind === "type") return null;
  return { source: declaration.source.value, imported: importSpecifierName(specifier) };
}

/** Whether the module's leading directive prologue contains `name`. */
export function hasDirective(program: ESTree.Program, name: string): boolean {
  for (const statement of program.body) {
    // Oxlint gives non-directive expression statements `directive: null`, TS-ESTree leaves it undefined.
    if (statement.type !== "ExpressionStatement" || statement.directive == null) return false;
    if (statement.directive === name) return true;
  }
  return false;
}

/** The first argument or callee name of a call that is a hook or function imported from one of `modules`. */
export function isImportedCall(sourceCode: SourceCode, call: ESTree.CallExpression, names: ReadonlySet<string>, modules: ReadonlySet<string>): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") {
    const binding = importBinding(sourceCode, callee);
    return binding !== null && modules.has(binding.source) && names.has(binding.imported);
  }
  if (callee.type !== "MemberExpression") return false;
  const propertyName = staticPropertyName(callee, sourceCode);
  if (propertyName === null) return false;
  const binding = importBinding(sourceCode, callee.object);
  return binding !== null && modules.has(binding.source) && (binding.imported === "*" || binding.imported === "default") &&
    names.has(propertyName);
}

export function hasServerBoundary(program: ESTree.Program): boolean {
  return program.body.some(
    (statement) =>
      (statement.type === "ExpressionStatement" && statement.directive === "use server") ||
      (statement.type === "ImportDeclaration" && statement.source.value === "server-only"),
  );
}

export function isTypeOnlyImport(node: ESTree.ImportDeclaration): boolean {
  if (node.importKind === "type") return true;
  if (node.specifiers.length === 0) return false;
  return node.specifiers.every(
    (specifier) => specifier.type === "ImportSpecifier" && specifier.importKind === "type",
  );
}

export function isTypeOnlyExportNamed(node: ESTree.ExportNamedDeclaration): boolean {
  if (node.exportKind === "type") return true;
  if (node.specifiers.length === 0) return false;
  return node.specifiers.every((specifier) => specifier.exportKind === "type");
}
