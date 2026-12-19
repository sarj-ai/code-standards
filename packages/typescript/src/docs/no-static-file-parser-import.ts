/** @fileoverview no-static-file-parser-import — the documentation and executable examples of `@sarj/no-static-file-parser-import`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_STATIC_FILE_PARSER_IMPORT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Require dynamic import() for heavy on-demand client file parsers.",
  rationale:
    "Static top-level value imports of heavy browser file parsers (`papaparse`, `read-excel-file`, `xlsx`, `exceljs`, `jszip`, `pdfjs-dist`) pull tens to hundreds of kilobytes into initial route JavaScript bundles even when visitors never upload or parse a file.",
  remediation:
    "Load the parser lazily with `await import(\"papaparse\")` inside the async file-parsing handler and keep any type references as `import type`.",
  category: "performance",
  requiresTypeInformation: false,
  limitations: [
    "Applies to static value imports and value re-exports of `papaparse`, `read-excel-file`, `xlsx`, `exceljs`, `jszip`, and `pdfjs-dist` (including subpaths such as `read-excel-file/browser`).",
    "Allows `import type` declarations, dynamic `import()` calls, test files, scripts, `.d.ts` files, generated files, and server-only / `'use server'` modules.",
  ],
  examples: [
    {
      id: "dynamic-file-parser-import",
      title: "Load CSV parser dynamically inside the async handler",
      outcome: "no-match",
      files: [{
        path: "src/app/upload/parse-csv.ts",
        source: "import type { ParseError } from \"papaparse\";\n\nexport async function parseCsv(file: File): Promise<readonly ParseError[]> {\n  const { default: Papa } = await import(\"papaparse\");\n  const result = Papa.parse(await file.text(), { header: true });\n  return result.errors;\n}\n",
      }],
      focusPath: "src/app/upload/parse-csv.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "static-file-parser-import",
      title: "Statically import papaparse at module top level",
      outcome: "match",
      files: [{
        path: "src/app/upload/parse-csv.ts",
        source: "import Papa from \"papaparse\";\n\nexport async function parseCsv(file: File) {\n  return Papa.parse(await file.text(), { header: true });\n}\n",
      }],
      focusPath: "src/app/upload/parse-csv.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
