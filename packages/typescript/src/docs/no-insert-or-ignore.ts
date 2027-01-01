/** @fileoverview no-insert-or-ignore — the documentation and executable examples of `@sarj/no-insert-or-ignore`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_INSERT_OR_IGNORE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Skip duplicates with `ON CONFLICT DO NOTHING`, not with `INSERT OR IGNORE`.",
  rationale:
    "In SQLite, `INSERT OR IGNORE` skips a row that breaks a UNIQUE, NOT NULL or CHECK constraint, and reports no error for any of them. Code that reads the number of changes then treats a broken row as one that was already stored, and the row is lost. SQLite stores `NaN` as NULL, so a wrong number ends this way too. `ON CONFLICT DO NOTHING` skips duplicates only and fails for the other two.",
  remediation:
    "Write `INSERT INTO … VALUES (…) ON CONFLICT DO NOTHING`, before any `RETURNING`. Name the columns, as in `ON CONFLICT (id) DO NOTHING`, when only that duplicate is expected. When the rows come from `SELECT … FROM …` with no `WHERE`, add `WHERE true`, because SQLite otherwise reads `ON` as part of a join. A broken row now fails the statement and the batch around it, even when it is also a duplicate, so check the input first where one bad row must not stop the others.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "The table is not looked up. A table without NOT NULL and CHECK constraints is reported too, and both forms do the same there.",
    "Reads SQL written in strings and templates of TypeScript and JavaScript, not `.sql` files.",
    "`INSERT OR REPLACE`, `UPDATE OR IGNORE`, `INSERT OR IGNORE INTO … DEFAULT VALUES` and the MySQL form `INSERT IGNORE` are not reported. Neither is a statement whose `OR IGNORE` comes from a variable.",
    "SQLite has no `ON CONFLICT` for views and virtual tables such as FTS5. `OR IGNORE` also covers the statements in the triggers of the table, and `ON CONFLICT DO NOTHING` does not. Keep the old form with a suppression there.",
    "Tests and generated files are excluded.",
  ],
  references: [
    "https://www.sqlite.org/lang_conflict.html",
    "https://www.sqlite.org/lang_upsert.html",
  ],
  examples: [
    {
      id: "insert-or-ignore",
      title: "A missing `kind` is counted as a duplicate",
      outcome: "match",
      files: [{
        path: "src/events.ts",
        source: 'export async function saveEvent(db: D1Database, id: string, kind: string) {\n  const saved = await db\n    .prepare("INSERT OR IGNORE INTO events (id, kind) VALUES (?, ?)")\n    .bind(id, kind)\n    .run();\n  return saved.meta.changes === 0 ? "duplicate" : "saved";\n}\n',
      }],
      focusPath: "src/events.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "on-conflict-do-nothing",
      title: "Only a stored `id` is a duplicate",
      outcome: "no-match",
      files: [{
        path: "src/events.ts",
        source: 'export async function saveEvent(db: D1Database, id: string, kind: string) {\n  const saved = await db\n    .prepare("INSERT INTO events (id, kind) VALUES (?, ?) ON CONFLICT (id) DO NOTHING")\n    .bind(id, kind)\n    .run();\n  return saved.meta.changes === 0 ? "duplicate" : "saved";\n}\n',
      }],
      focusPath: "src/events.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
