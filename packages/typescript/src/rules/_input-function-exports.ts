/** @fileoverview _input-function-exports — locate local functions exported from a module. */

import type { ESTree, Node, SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable } from "../utils/static-string.js";

type InputFunction = ESTree.Function | ESTree.ArrowFunctionExpression;

function localInputFunction(node: Node, source: SourceCode): InputFunction | null {
  if (node.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(node), node.name);
  if (binding === null || binding.defs.length !== 1 || !stableValueBinding(binding)) return null;
  const definition = binding.defs[0]?.node;
  if (definition?.type === "FunctionDeclaration") return definition;
  if (definition?.type !== "VariableDeclarator" || definition.init === null) return null;
  return inputFunctionExpression(definition.init);
}

function inputFunctionExpression(node: Node): InputFunction | null {
  const expression = unwrapExpression(node);
  return expression.type === "FunctionExpression" || expression.type === "ArrowFunctionExpression" ? expression : null;
}

interface FunctionExport {
  readonly key: string;
  readonly fn: InputFunction;
}

export function inputFunctionExports(source: SourceCode): readonly FunctionExport[] {
  return source.ast.body.flatMap((statement) => {
    if (statement.type === "ExportDefaultDeclaration") {
      const { declaration } = statement;
      const fn = declaration.type === "FunctionDeclaration" ? declaration :
        inputFunctionExpression(declaration) ?? localInputFunction(declaration, source);
      return fn === null ? [] : [{ key: "default", fn }];
    }
    return statement.type === "ExportNamedDeclaration" ? namedFunctionExports(statement, source) : [];
  });
}

function namedFunctionExports(statement: ESTree.ExportNamedDeclaration, source: SourceCode): readonly FunctionExport[] {
  if (statement.exportKind === "type" || statement.source !== null) return [];
  const { declaration } = statement;
  if (declaration?.type === "FunctionDeclaration" && declaration.id !== null) {
    return [{ key: declaration.id.name, fn: declaration }];
  }
  if (declaration?.type === "VariableDeclaration") {
    return declaration.declarations.flatMap(({ id, init }) => {
      if (id.type !== "Identifier" || init === null) return [];
      const fn = inputFunctionExpression(init);
      return fn === null ? [] : [{ key: id.name, fn }];
    });
  }
  return statement.specifiers.flatMap((specifier) => {
    if (specifier.exportKind === "type") return [];
    const fn = localInputFunction(specifier.local, source);
    const key = specifier.exported.type === "Identifier" ? specifier.exported.name : specifier.exported.value;
    return fn === null ? [] : [{ key, fn }];
  });
}
