/**
 * @fileoverview no-server-env-in-client-component — client bundles cannot import or re-export server-only settings.
 *
 * Port of the 18.x `no-server-env-in-client-component` rule; the
 * client-module flag is set per file in `Program`.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/no-server-env-in-client-component.test.ts
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, staticString } from "../utils/static-string.js";

const SERVER_ENV_MODULE_RE = /(?:^|\/)(?:server-env|server-settings)(?:\.[cm]?[jt]sx?)?$/;

function isClientModule(program: ESTree.Program): boolean {
  for (const statement of program.body) {
    if (statement.type !== "ExpressionStatement" || statement.directive == null) {
      return false;
    }
    if (statement.directive === "use client") {
      return true;
    }
  }
  return false;
}

function isTypeOnlyImport(node: ESTree.ImportDeclaration): boolean {
  return (
    node.importKind === "type" ||
    (node.specifiers.length > 0 &&
      node.specifiers.every(
        (specifier) => specifier.type === "ImportSpecifier" && specifier.importKind === "type",
      ))
  );
}

type ModuleDependency =
  | ESTree.ImportDeclaration
  | ESTree.ExportNamedDeclaration
  | ESTree.ExportAllDeclaration;

function isTypeOnlyExport(
  node: ESTree.ExportNamedDeclaration | ESTree.ExportAllDeclaration,
): boolean {
  return (
    node.exportKind === "type" ||
    (node.type === "ExportNamedDeclaration" &&
      node.specifiers.length > 0 &&
      node.specifiers.every((specifier) => specifier.exportKind === "type"))
  );
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "server-only environment settings imported or re-exported by a client module",
      url: docsUrl("no-server-env-in-client-component"),
    },
    schema: [],
    messages: {
      noServerEnvInClientComponent:
        "Do not import or re-export server-only settings from a 'use client' module; use validated client settings.",
    },
  },
  createOnce(context) {
    let clientModule = false;

    function checkDependency(node: ModuleDependency): void {
      if (!clientModule || node.source === null) return;
      const typeOnly =
        node.type === "ImportDeclaration" ? isTypeOnlyImport(node) : isTypeOnlyExport(node);
      if (!typeOnly && SERVER_ENV_MODULE_RE.test(node.source.value)) {
        context.report({ node, messageId: "noServerEnvInClientComponent" });
      }
    }

    function checkStaticModuleSource(node: ESTree.Node, source: ESTree.Node | undefined): void {
      if (!clientModule || source === undefined) return;
      const resolved = resolveModuleSource(source);
      const specifier = staticString(resolved);
      if (specifier !== null && SERVER_ENV_MODULE_RE.test(specifier)) {
        context.report({ node, messageId: "noServerEnvInClientComponent" });
      }
    }

    function resolveModuleSource(node: Node): Node {
      const expr = unwrapExpression(node);
      if (expr.type !== "Identifier") return expr;
      return stableConstInitializer(context.sourceCode, expr)?.value ?? expr;
    }

    return {
      before(): boolean | void {
        const text = context.sourceCode.text;
        if ((!text.includes("use client") && !text.includes("\\u")) ||
          (!text.includes("server-env") && !text.includes("server-settings") && !text.includes("\\u"))) {
          return false;
        }
      },
      Program(node: ESTree.Program): void {
        clientModule = isClientModule(node);
      },
      ImportDeclaration: checkDependency,
      ExportNamedDeclaration: checkDependency,
      ExportAllDeclaration: checkDependency,
      ImportExpression(node: ESTree.ImportExpression): void {
        checkStaticModuleSource(node, node.source);
      },
      CallExpression(node: ESTree.CallExpression): void {
        if (!clientModule || node.arguments.length === 0) return;
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "Identifier" || callee.name !== "require") return;
        const variable = findVariable(context.sourceCode.getScope(callee), "require");
        if (variable !== null && variable.defs.length > 0) return;
        checkStaticModuleSource(node, node.arguments[0]);
      },
    };
  },
});
