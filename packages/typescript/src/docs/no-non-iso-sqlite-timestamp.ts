/** @fileoverview no-non-iso-sqlite-timestamp — the documentation and executable examples of `@sarj/no-non-iso-sqlite-timestamp`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_NON_ISO_SQLITE_TIMESTAMP_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use ISO-8601 UTC timestamps instead of SQLite `CURRENT_TIMESTAMP` or `datetime('now')`.",
  rationale:
    "In SQLite and Cloudflare D1, `CURRENT_TIMESTAMP`, `datetime('now', ...)`, and zero-arg `datetime()` return a space-separated naive timestamp (`YYYY-MM-DD HH:MM:SS`) without a `T` separator or `Z` UTC suffix. JavaScript `new Date(...)` parses space-separated strings without a timezone as local time instead of UTC, strict ISO-8601 validators such as `z.iso.datetime()` reject them, and lexicographical `ORDER BY` or range comparisons break when mixed with `new Date().toISOString()` because `'T'` sorts after `' '`.",
  remediation:
    "Use `strftime('%Y-%m-%dT%H:%M:%fZ', 'now')` in SQL expressions—parenthesized as `DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))` in `CREATE TABLE` column defaults (bare `DEFAULT strftime(...)` is a SQLite syntax error)—or bind `new Date().toISOString()` in DML inserts, updates, and range queries. Always include fractional seconds (`%fZ`) rather than `%SZ` when mixing with `new Date().toISOString()` (`.sssZ`), because ASCII `'Z'` sorts after `'.'` and breaks ordering within the same second. In SQLite `ALTER TABLE ... ADD COLUMN`, non-constant `DEFAULT` expressions are forbidden: add a nullable column and backfill existing rows instead. Changing an existing column's format requires migrating stored rows or normalizing readers, so no automatic fix is offered.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Inspects statically resolvable SQL strings, template literals, `+` concatenations, and `[...].join(...)` fragment arrays inside TypeScript and JavaScript files, plus Drizzle SQLite `default(sql`CURRENT_TIMESTAMP`)`, `default(sql`(datetime('now'))`)`, and `sql.raw(...)` when a Drizzle SQLite module is imported; standalone `.sql` files are not checked.",
    "Non-SQLite dialect gates apply only to bare `CURRENT_TIMESTAMP`, never to SQLite-specific `datetime('now', ...)` or zero-arg `datetime()`. Bare `CURRENT_TIMESTAMP` is reported only when the statement or file carries positive SQLite/D1 evidence (inline SQLite DDL/syntax, explicit SQLite/D1 package imports or `D1Database`/`D1PreparedStatement`/`D1Result`/`sqliteTable` references, or a `.prepare(...).bind/first/all/run/raw(...)` chain) and no PostgreSQL, MySQL, MariaDB, DuckDB, BigQuery, MSSQL, Oracle, or multi-dialect ORM markers. Bare `CURRENT_TIMESTAMP` inside local `sql` wrappers without file-level or inline SQLite evidence is intentionally not flagged to avoid false alarms on non-SQLite SQL.",
    "Allows ISO-8601 conversions (`strftime` with a timezone-qualified ISO format, `replace(..., ' ', 'T') || 'Z'` or `'+00:00'`), numeric or date/time-only conversions (`unixepoch`, `julianday`, `date`, `time`, and `substr`/`substring` prefix slices `1, 4`, `1, 7`, or `1, 10`), symmetric comparisons against `datetime(...)` (including `BETWEEN`, grouped `(datetime(...))`, and `COALESCE(datetime(...), ...)`), date-only or time-only functions (`date('now')`, `CURRENT_DATE`, `time('now')`, `CURRENT_TIME`), and parenthesized `CURRENT_TIMESTAMP(...)` calls.",
    "SQLite `ALTER TABLE ... ADD COLUMN` does not accept non-constant `DEFAULT (strftime(...))` expressions; add a nullable column and backfill rows instead.",
    "Tests, `fixture/` directories, and generated files are excluded.",
  ],
  references: [
    "https://www.sqlite.org/lang_datefunc.html",
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Date/parse#date_time_string_format",
  ],
  examples: [
    {
      id: "sqlite-non-iso-timestamp",
      title: "SQLite datetime('now') writes a naive space-separated timestamp",
      outcome: "match",
      scenarioId: "record-job-update",
      files: [{
        path: "src/jobs.ts",
        source:
          "export async function markJobRunning(db: D1Database, id: string): Promise<void> {\n" +
          "  await db\n" +
          "    .prepare(\"UPDATE jobs SET status = ?, updated_at = datetime('now') WHERE id = ?\")\n" +
          '    .bind("running", id)\n' +
          "    .run();\n" +
          "}\n",
      }],
      focusPath: "src/jobs.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "sqlite-iso-utc-timestamp",
      title: "Format UTC timestamps as ISO-8601 with strftime",
      outcome: "no-match",
      scenarioId: "record-job-update",
      files: [{
        path: "src/jobs.ts",
        source:
          "export async function markJobRunning(db: D1Database, id: string): Promise<void> {\n" +
          "  await db\n" +
          "    .prepare(\"UPDATE jobs SET status = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?\")\n" +
          '    .bind("running", id)\n' +
          "    .run();\n" +
          "}\n",
      }],
      focusPath: "src/jobs.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
