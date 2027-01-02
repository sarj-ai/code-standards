/** @fileoverview require-csv-byte-order-mark — the documentation and executable examples of `@sarj/require-csv-byte-order-mark`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_CSV_BYTE_ORDER_MARK_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Start a downloaded CSV file with a byte order mark, so Excel reads Arabic correctly.",
  rationale:
    "Excel does not guess UTF-8. When somebody opens a CSV file without a byte order mark, Excel for Windows reads it in the code page of the computer and every Arabic name turns into garbage such as `Ø³Ø§Ø±Ø©`. The file looks right in an editor, in a test and in Google Sheets, so the author does not notice.",
  remediation:
    "Put `\\uFEFF` before the text: ``new Blob([`\\uFEFF${csv}`], { type: \"text/csv;charset=utf-8\" })``. Saying `charset=utf-8` is not enough, because the type is not saved with the file. If your own code reads the same file again, `TextDecoder`, `blob.text()` and `response.text()` remove the mark by default. There is no autofix because a program that reads the download may not expect the mark.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports `new Blob([...], { type: \"text/csv\" })` that is given to `URL.createObjectURL` in a file that sets `download` on a link, and `new Response(...)` or `new NextResponse(...)` with the type `text/csv` and an `attachment` disposition. `data:` addresses, `new File()`, `saveAs()`, Hono's `c.body()` and headers that are set later are not checked.",
    "Reported only when the text is visibly put together in the same file. A text that comes from an import, a parameter or an awaited call may already have the mark, so a helper without it is missed.",
    "Not reported when the file holds the mark anywhere, as a character, an escape, its bytes or a name such as `BOM`, when the type names another encoding, or when the whole text is visibly fixed plain ASCII, such as a template with English headers.",
    "Reported although it is harmless: data that never holds more than ASCII. The mark does no harm in Excel there.",
    "Reported although it is right: a mark that is added inside a row or a cell through an imported name that does not say so.",
    "Tests, stories and generated files are excluded.",
  ],
  references: [
    "https://support.microsoft.com/en-us/office/opening-csv-utf-8-files-correctly-in-excel-8a935af5-3416-4edd-ba7e-3dfd2bc4a032",
    "https://developer.mozilla.org/en-US/docs/Web/API/TextDecoder/ignoreBOM",
  ],
  examples: [
    {
      id: "download-link",
      title: "Excel shows the Arabic names in this file as garbage",
      outcome: "match",
      scenarioId: "download-link",
      files: [{
        path: "src/download-customers.ts",
        source: "export function downloadCustomers(customers: readonly { city: string; name: string }[]): void {\n  const rows = customers.map((customer) => `${customer.name},${customer.city}`);\n  const blob = new Blob([[\"name,city\", ...rows].join(\"\\n\")], { type: \"text/csv;charset=utf-8\" });\n  const link = document.createElement(\"a\");\n  link.href = URL.createObjectURL(blob);\n  link.download = \"customers.csv\";\n  link.click();\n}\n",
      }],
      focusPath: "src/download-customers.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "download-link-with-mark",
      title: "The mark tells Excel that the file is UTF-8",
      outcome: "no-match",
      scenarioId: "download-link",
      files: [{
        path: "src/download-customers.ts",
        source: "export function downloadCustomers(customers: readonly { city: string; name: string }[]): void {\n  const rows = customers.map((customer) => `${customer.name},${customer.city}`);\n  const blob = new Blob([\"\\uFEFF\", [\"name,city\", ...rows].join(\"\\n\")], { type: \"text/csv;charset=utf-8\" });\n  const link = document.createElement(\"a\");\n  link.href = URL.createObjectURL(blob);\n  link.download = \"customers.csv\";\n  link.click();\n}\n",
      }],
      focusPath: "src/download-customers.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
