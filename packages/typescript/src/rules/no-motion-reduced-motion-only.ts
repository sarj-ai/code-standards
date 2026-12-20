/**
 * @fileoverview no-motion-reduced-motion-only — avoid pulling the motion runtime just to read prefers-reduced-motion.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isScriptFile, isTestFile } from "../utils/paths.js";

const NAME = "no-motion-reduced-motion-only";

const MOTION_PACKAGES: ReadonlySet<string> = new Set([
  "framer-motion",
  "motion",
  "motion/react",
  "motion/react-client",
  "motion/react-m",
  "motion/react-mini",
]);

function isMotionExport(node: ESTree.ExportNamedDeclaration): boolean {
  return node.exportKind !== "type" && node.source !== null && MOTION_PACKAGES.has(node.source.value);
}

function isReducedMotionExportSpecifier(
  specifier: ESTree.ExportNamedDeclaration["specifiers"][number],
): boolean {
  if (specifier.exportKind === "type") return false;
  return (
    (specifier.local.type === "Identifier" && specifier.local.name === "useReducedMotion") ||
    (specifier.local.type === "Literal" && specifier.local.value === "useReducedMotion")
  );
}

function isOtherMotionExportSpecifier(
  specifier: ESTree.ExportNamedDeclaration["specifiers"][number],
): boolean {
  if (specifier.exportKind === "type") return false;
  return !isReducedMotionExportSpecifier(specifier);
}

function isMotionImport(node: ESTree.ImportDeclaration): boolean {
  return node.importKind !== "type" && MOTION_PACKAGES.has(node.source.value);
}

function isReducedMotionSpecifier(specifier: ESTree.ImportDeclaration["specifiers"][number]): boolean {
  if (specifier.type !== "ImportSpecifier" || specifier.importKind === "type") return false;
  return (
    (specifier.imported.type === "Identifier" && specifier.imported.name === "useReducedMotion") ||
    (specifier.imported.type === "Literal" && specifier.imported.value === "useReducedMotion")
  );
}

function isOtherMotionValueSpecifier(specifier: ESTree.ImportDeclaration["specifiers"][number]): boolean {
  if (specifier.type === "ImportSpecifier" && specifier.importKind === "type") return false;
  return !isReducedMotionSpecifier(specifier);
}

function hasOtherMotionValueUsage(imports: readonly ESTree.ImportDeclaration[]): boolean {
  return imports.some(
    (decl) => decl.specifiers.length === 0 || decl.specifiers.some(isOtherMotionValueSpecifier),
  );
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Do not import from motion/react or framer-motion solely for useReducedMotion.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noMotionReducedMotionOnly:
        "Importing `useReducedMotion` alone from '{{source}}' pulls the motion animation runtime into this route bundle. Read `prefers-reduced-motion: reduce` with a lightweight `matchMedia` / `useSyncExternalStore` hook instead.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !(
          context.filename.endsWith(".d.ts") ||
          isTestFile(file) ||
          isScriptFile(file) ||
          isGeneratedFile(file, context.sourceCode.text)
        );
      },
      Program(program: ESTree.Program) {
        const motionImports: ESTree.ImportDeclaration[] = [];
        const motionExports: ESTree.ExportNamedDeclaration[] = [];
        for (const statement of program.body) {
          if (statement.type === "ImportDeclaration" && isMotionImport(statement)) {
            motionImports.push(statement);
          } else if (statement.type === "ExportNamedDeclaration" && isMotionExport(statement)) {
            motionExports.push(statement);
          }
        }
        const hasOtherExportUsage = motionExports.some(
          (decl) => decl.specifiers.length === 0 || decl.specifiers.some(isOtherMotionExportSpecifier),
        );
        if (
          (motionImports.length === 0 && motionExports.length === 0) ||
          hasOtherMotionValueUsage(motionImports) ||
          hasOtherExportUsage
        ) {
          return;
        }

        for (const decl of motionImports) {
          if (decl.specifiers.some(isReducedMotionSpecifier)) {
            context.report({
              node: decl,
              messageId: "noMotionReducedMotionOnly",
              data: { source: decl.source.value },
            });
          }
        }
        for (const decl of motionExports) {
          if (decl.source !== null && decl.specifiers.some(isReducedMotionExportSpecifier)) {
            context.report({
              node: decl,
              messageId: "noMotionReducedMotionOnly",
              data: { source: decl.source.value },
            });
          }
        }
      },
    };
  },
});
