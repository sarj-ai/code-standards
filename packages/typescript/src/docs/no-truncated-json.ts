/** @fileoverview no-truncated-json — the documentation and executable examples of `@sarj/no-truncated-json`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_TRUNCATED_JSON_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not cut `JSON.stringify` text to a length before you store it.",
  rationale:
    "`JSON.stringify(result).slice(0, 4000)` cuts every longer value in the middle, and the rest is not JSON. A text column accepts it, so the write succeeds. Later the reader throws in `JSON.parse`, or catches the error and shows an empty record. Only long values are hit, so tests with small ones pass.",
  remediation:
    "Shorten the long fields before you serialize, for example the list or the message that can grow. Or store valid JSON that says it was cut: `json.length > MAX ? JSON.stringify({ truncated: true, preview: json.slice(0, MAX) }) : json`. The reader can then show the preview. Serializing the preview escapes its quotes again, so it takes more room than `MAX`; leave space for that when the column has a hard limit.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Reports a cut from 0 with `slice`, `substring` or `substr` whose result is a parameter of an SQL write: an argument of a prepared statement, of a call that also gets the SQL text, or of a tagged SQL template. Cuts for logs, messages and prompts are not reported.",
    "The column is not looked up. Text that only people read is reported too; suppress it there. A `json` or `jsonb` column rejects the cut text, so there the write fails instead.",
    "Follows constants, lists, `?:`, `??`, `||`, `&&` and functions of the same file. A choice counts when every branch is JSON text or a fixed value, and a function when it has one result that is not fixed. An error message with JSON as its fallback is not reported. Values assigned later, methods, imported functions and functions that cut a text they are given are not followed.",
    "Silent when text is added to the cut, as in `${json.slice(0, 200)}…`, and for query builders that take an object.",
    "Silent when the prepared statement itself comes from a parameter or class field, when the SQL of a non-prepared write call is imported, and for read-chained prepared calls such as `.bind(…).all()` with unknown SQL.",
    "Tests and generated files are excluded.",
  ],
  references: [
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/JSON/parse",
    "https://www.sqlite.org/json1.html",
  ],
  examples: [
    {
      id: "cut-json",
      title: "A long result is stored as broken JSON",
      outcome: "match",
      scenarioId: "stored-result",
      files: [{
        path: "src/tool-log.ts",
        source: 'const MAX = 4000;\n\nexport async function logTool(db: D1Database, room: string, result: unknown) {\n  await db\n    .prepare("INSERT INTO tool_log (room, result) VALUES (?, ?)")\n    .bind(room, JSON.stringify(result).slice(0, MAX))\n    .run();\n}\n',
      }],
      focusPath: "src/tool-log.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "marked-preview",
      title: "A long result is stored as a marked preview",
      outcome: "no-match",
      scenarioId: "stored-result",
      files: [{
        path: "src/tool-log.ts",
        source: 'const MAX = 4000;\n\nexport async function logTool(db: D1Database, room: string, result: unknown) {\n  const json = JSON.stringify(result);\n  const stored = json.length > MAX ? JSON.stringify({ truncated: true, preview: json.slice(0, MAX) }) : json;\n  await db\n    .prepare("INSERT INTO tool_log (room, result) VALUES (?, ?)")\n    .bind(room, stored)\n    .run();\n}\n',
      }],
      focusPath: "src/tool-log.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
