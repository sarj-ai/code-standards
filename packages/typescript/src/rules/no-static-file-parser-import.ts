/**
 * @fileoverview no-static-file-parser-import — require dynamic import() for heavy on-demand client file parsers.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { declaresPackage, FRONTEND_PACKAGES } from "../utils/is-frontend-source.js";
import { isGeneratedFile, isScriptFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { findVariable, staticString } from "../utils/static-string.js";

const NAME = "no-static-file-parser-import";

const HEAVY_FILE_PARSERS: readonly string[] = [
  "exceljs",
  "jszip",
  "mammoth",
  "papaparse",
  "pdf-lib",
  "pdfjs-dist",
  "read-excel-file",
  "xlsx",
];

function matchHeavyParser(source: string): string | null {
  return (
    HEAVY_FILE_PARSERS.find((pkg) => source === pkg || source.startsWith(`${pkg}/`)) ?? null
  );
}

/** A package that ships the parser without any frontend framework has no route bundle to protect. */
function isServerPackage(filename: string, parser: string): boolean {
  return declaresPackage(filename, new Set([parser])) && !declaresPackage(filename, FRONTEND_PACKAGES);
}

function hasServerBoundary(program: ESTree.Program): boolean {
  return program.body.some(
    (statement) =>
      (statement.type === "ExpressionStatement" && statement.directive === "use server") ||
      (statement.type === "ImportDeclaration" && statement.source.value === "server-only"),
  );
}

function isTypeOnlyImport(node: ESTree.ImportDeclaration): boolean {
  if (node.importKind === "type") return true;
  if (node.specifiers.length === 0) return false;
  return node.specifiers.every(
    (specifier) => specifier.type === "ImportSpecifier" && specifier.importKind === "type",
  );
}

function isTypeOnlyExportNamed(node: ESTree.ExportNamedDeclaration): boolean {
  if (node.exportKind === "type") return true;
  if (node.specifiers.length === 0) return false;
  return node.specifiers.every((specifier) => specifier.exportKind === "type");
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Require dynamic import() for heavy on-demand client file parsers.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noStaticFileParserImport:
        "Load heavy file parser '{{pkg}}' dynamically with `await import('{{source}}')` inside the async parse handler instead of a static top-level value import. Keep `import type` for types.",
    },
  },
  createOnce(context) {
    function check(node: Node, source: string): void {
      const pkg = matchHeavyParser(source);
      if (pkg === null || isServerPackage(context.filename, pkg)) return;
      context.report({ node, messageId: "noStaticFileParserImport", data: { pkg, source } });
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          context.filename.endsWith(".d.ts") ||
          isTestFile(file) ||
          isScriptFile(file) ||
          scopedFilename(file).includes("/server/") ||
          isGeneratedFile(file, context.sourceCode.text) ||
          hasServerBoundary(context.sourceCode.ast)
        ) {
          return false;
        }
        return true;
      },
      ImportDeclaration(node: ESTree.ImportDeclaration) {
        if (isTypeOnlyImport(node)) return;
        check(node, node.source.value);
      },
      ExportNamedDeclaration(node: ESTree.ExportNamedDeclaration) {
        if (node.source === null || node.source === undefined || isTypeOnlyExportNamed(node)) return;
        check(node, node.source.value);
      },
      ExportAllDeclaration(node: ESTree.ExportAllDeclaration) {
        if (node.exportKind === "type") return;
        check(node, node.source.value);
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "Identifier" || callee.name !== "require") return;
        const requireVar = findVariable(context.sourceCode.getScope(callee), "require");
        if (requireVar !== null && requireVar.defs.length > 0) return;
        const source = staticString(node.arguments[0]);
        if (source !== null) check(node, source);
      },
    };
  },
});
