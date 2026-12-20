/**
 * @fileoverview no-static-file-parser-import — require dynamic import() for heavy on-demand client file parsers.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isTestFile } from "../utils/paths.js";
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
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          context.filename.endsWith(".d.ts") ||
          isTestFile(file) ||
          isScriptFile(file) ||
          isGeneratedFile(file, context.sourceCode.text) ||
          hasServerBoundary(context.sourceCode.ast)
        ) {
          return false;
        }
        return true;
      },
      ImportDeclaration(node: ESTree.ImportDeclaration) {
        if (isTypeOnlyImport(node)) return;
        const source = node.source.value;
        const pkg = matchHeavyParser(source);
        if (pkg === null) return;
        context.report({
          node,
          messageId: "noStaticFileParserImport",
          data: { pkg, source },
        });
      },
      ExportNamedDeclaration(node: ESTree.ExportNamedDeclaration) {
        if (node.source === null || node.source === undefined || isTypeOnlyExportNamed(node)) return;
        const source = node.source.value;
        const pkg = matchHeavyParser(source);
        if (pkg === null) return;
        context.report({
          node,
          messageId: "noStaticFileParserImport",
          data: { pkg, source },
        });
      },
      ExportAllDeclaration(node: ESTree.ExportAllDeclaration) {
        if (node.exportKind === "type") return;
        const source = node.source.value;
        const pkg = matchHeavyParser(source);
        if (pkg === null) return;
        context.report({
          node,
          messageId: "noStaticFileParserImport",
          data: { pkg, source },
        });
      },
      CallExpression(node: ESTree.CallExpression) {
        if (
          node.callee.type !== "Identifier" ||
          node.callee.name !== "require" ||
          node.arguments.length === 0
        ) {
          return;
        }
        const requireVar = findVariable(context.sourceCode.getScope(node.callee), "require");
        if (requireVar !== null && requireVar.defs.length > 0) return;
        const firstArg = node.arguments[0];
        const source = firstArg === undefined ? null : staticString(firstArg);
        if (source === null) return;
        const pkg = matchHeavyParser(source);
        if (pkg === null) return;
        context.report({
          node,
          messageId: "noStaticFileParserImport",
          data: { pkg, source },
        });
      },
    };
  },
});
