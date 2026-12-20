/**
 * @fileoverview no-static-heavy-client-import — require dynamic loading for heavy client libraries in Next.js App Router files.
 */

import { defineRule, type ESTree } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import {
  isGeneratedFile,
  isScriptFile,
  isStoryFile,
  isTestFile,
  scopedFilename,
} from "../utils/paths.js";
import { findVariable, staticString } from "../utils/static-string.js";

const NAME = "no-static-heavy-client-import";

const APP_ROUTER_FILE_RE = /(?:^|\/)app\//u;
const APP_ROUTER_ENTRYPOINT_RE =
  /(?:^|\/)app\/(?:.*\/)?(?:page|layout|template|loading|error|global-error|not-found|default)\.[cm]?[jt]sx?$/u;

const ALWAYS_LAZY_CLIENT_PACKAGES: readonly string[] = [
  "lexical",
  "papaparse",
  "react-diff-viewer-continued",
  "read-excel-file",
  "wavesurfer.js",
];

const CLIENT_ONLY_HEAVY_PACKAGES: readonly string[] = [
  "react-markdown",
  "rehype-raw",
  "rehype-sanitize",
  "remark-gfm",
  "uqr",
];

const ALWAYS_LAZY_SCOPE_PREFIXES: readonly string[] = ["@lexical/"];

const ENTRYPOINT_HEAVY_CLIENT_PACKAGES: readonly string[] = [
  "@livekit/components-react",
  "@livekit/components-styles",
  "framer-motion",
  "livekit-client",
  "motion",
  "recharts",
];

function matchHeavyClientPackage(
  source: string,
  scope: { readonly isClientModule: boolean; readonly isEntrypoint: boolean },
): string | null {
  const alwaysLazy = matchAlwaysLazyPackage(source);
  if (alwaysLazy !== null) return alwaysLazy;
  if (scope.isClientModule) {
    const clientOnly = matchPackageList(source, CLIENT_ONLY_HEAVY_PACKAGES);
    if (clientOnly !== null) return clientOnly;
  }
  if (!scope.isEntrypoint) return null;
  return matchPackageList(source, ENTRYPOINT_HEAVY_CLIENT_PACKAGES);
}

function matchAlwaysLazyPackage(source: string): string | null {
  const exactOrSubpath = matchPackageList(source, ALWAYS_LAZY_CLIENT_PACKAGES);
  if (exactOrSubpath !== null) return exactOrSubpath;
  return ALWAYS_LAZY_SCOPE_PREFIXES.find((prefix) => source.startsWith(prefix)) ?? null;
}

function matchPackageList(source: string, packages: readonly string[]): string | null {
  return packages.find((pkg) => source === pkg || source.startsWith(`${pkg}/`)) ?? null;
}

function hasServerBoundary(program: ESTree.Program): boolean {
  return program.body.some(
    (statement) =>
      (statement.type === "ExpressionStatement" && statement.directive === "use server") ||
      (statement.type === "ImportDeclaration" && statement.source.value === "server-only"),
  );
}

function hasClientBoundary(program: ESTree.Program): boolean {
  return program.body.some(
    (statement) => statement.type === "ExpressionStatement" && statement.directive === "use client",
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
        "Require dynamic loading for heavy client libraries in Next.js App Router files.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noStaticHeavyClientImport:
        "Avoid static top-level value import of heavy client library '{{pkg}}' ('{{source}}') in Next.js App Router files. Isolate it in a dedicated client component loaded via `next/dynamic(..., { ssr: false })` or `await import(...)`, and keep `import type` for types.",
    },
  },
  createOnce(context) {
    let isEntrypoint = false;
    let isClientModule = false;

    const checkSource = (node: ESTree.Node, source: string): void => {
      const pkg = matchHeavyClientPackage(source, { isClientModule, isEntrypoint });
      if (pkg === null) return;
      context.report({
        node,
        messageId: "noStaticHeavyClientImport",
        data: { pkg, source },
      });
    };

    return {
      before() {
        isEntrypoint = false;
        isClientModule = false;
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          context.filename.endsWith(".d.ts") ||
          isTestFile(file) ||
          isScriptFile(file) ||
          isStoryFile(file) ||
          isGeneratedFile(file, context.sourceCode.text) ||
          hasServerBoundary(context.sourceCode.ast)
        ) {
          return false;
        }
        const scoped = scopedFilename(file);
        if (!APP_ROUTER_FILE_RE.test(scoped)) return false;
        isEntrypoint = APP_ROUTER_ENTRYPOINT_RE.test(scoped);
        isClientModule = hasClientBoundary(context.sourceCode.ast);
        return true;
      },
      ImportDeclaration(node: ESTree.ImportDeclaration) {
        if (isTypeOnlyImport(node)) return;
        checkSource(node, node.source.value);
      },
      ExportNamedDeclaration(node: ESTree.ExportNamedDeclaration) {
        if (node.source === null || node.source === undefined || isTypeOnlyExportNamed(node)) return;
        checkSource(node, node.source.value);
      },
      ExportAllDeclaration(node: ESTree.ExportAllDeclaration) {
        if (node.exportKind === "type") return;
        checkSource(node, node.source.value);
      },
      CallExpression(node: ESTree.CallExpression) {
        if (node.arguments.length === 0) return;
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "Identifier" || callee.name !== "require") return;
        const variable = findVariable(context.sourceCode.getScope(callee), "require");
        if (variable !== null && variable.defs.length > 0) return;
        const specifier = staticString(node.arguments[0]);
        if (specifier !== null) checkSource(node, specifier);
      },
    };
  },
});
