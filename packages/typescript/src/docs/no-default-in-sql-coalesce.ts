/** @fileoverview no-default-in-sql-coalesce — the documentation and executable examples of `@sarj/no-default-in-sql-coalesce`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DEFAULT_IN_SQL_COALESCE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not bind a non-null default into a SQL COALESCE that should keep the stored column",
  rationale:
    "Writing `SET col = COALESCE(excluded.col, t.col)` or `SET col = COALESCE(?, col)` declares that SQL `NULL` means \"absent, keep the existing stored value\". When the bound JavaScript expression applies a non-null fallback such as `x ?? \"inbound\"`, `x ?? 0`, `x || new Date().toISOString()`, or `JSON.stringify(list ?? [])`, it can never bind `NULL`. The keep branch becomes dead code and a later, thinner event or partial update silently overwrites real stored data with the default.",
  remediation:
    "Bind `null` when the incoming value is absent so `COALESCE` preserves the stored column, and rely on a schema column `DEFAULT` or apply the fallback at read time. If the column is `NOT NULL` and must carry an empty sentinel such as `'[]'`, guard the sentinel explicitly with `CASE WHEN excluded.col = '[]' ...` or `COALESCE(NULLIF(excluded.col, '[]'), t.col)`. If always overwriting the column is intentional, remove `COALESCE`.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Only statically visible SQL strings, template literals, `+` concatenations, `.join(...)` fragment arrays, and tagged SQL templates within the same file are inspected (including `UPDATE` and `INSERT ... ON CONFLICT DO UPDATE` inside writable `WITH` CTEs). Query builders, row-value `SET (a, b) = (...)` assignments, dynamically assembled `VALUES` lists, and cross-file store wrappers where defaults are built in another module are not followed.",
    "Only syntax-provable non-null expressions are flagged: non-null literals, template literals, array/object/`new` expressions, `??`/`||` with a non-null fallback (or truthy left operand), ternaries where both branches are non-null, known non-null built-in calls (`String`, `Number`, `Boolean`, `Math.*`, `Date.now`, `crypto.randomUUID`), standard string/number/Date instance methods (`toISOString`, `trim`, `substring`, etc. unless the receiver is explicitly typed as a non-built-in type), receiver-checked methods (`slice`, `join`, `replace`, `split`, `normalize`, etc. when the receiver is provably a built-in, including TypeScript-annotated `string`/`Array`/`Date` parameters), and `JSON.stringify(x)` (with no replacer or an explicit `null`/`undefined` replacer) when `x` is provably not `undefined` (assuming built-in values without a custom `toJSON()` returning `undefined`). Plain parameters, member accesses (including object-property wrappers), and unknown helper calls are assumed nullable.",
    "Single-assigned `const`/`let` bindings and local `let` variables whose initializer and every same-function assignment are provably non-null are followed; `var` declarations, destructuring defaults (which still allow `null`), dynamic argument spreads (`...args`), and arrays passed to external helpers abstain.",
    "First-write-wins clauses (`COALESCE(col, ?)`, `COALESCE(t.col, excluded.col)`), fallbacks to a different column (`COALESCE(?, other_col)`), `NULLIF` wrappers (`COALESCE(NULLIF(?, ''), col)`), Simple or Searched `CASE` branches whose subject/`WHEN` already guards the incoming value (including positional `?` bound to the same expression and MySQL `VALUES(col)`), and shared SQL statements where another bind site passes a nullable value for the same column are accepted.",
    "Direct calls to unknown helper functions that pass a literal `UPDATE ... SET col = COALESCE(?, col)` string alongside at least as many arguments as placeholders are treated like SQL runners; common logging and assertion callees (`console.*`, `logger.*`, `fatal`, `trace`, etc.) and trailing callback/options arguments are ignored.",
    "Binding a constant literal (for example a fixed module name) into `module = COALESCE(?, module)` at the only bind site of a statement is still reported because the `COALESCE` keep branch is dead.",
  ],
  examples: [
    {
      id: "bind-null-when-absent",
      title: "Bind null when the incoming value is missing",
      outcome: "no-match",
      files: [{
        path: "src/webhook-store.ts",
        source: `export async function saveCall(
  db: D1Database,
  id: string,
  direction?: string | null,
  endedAt?: string | null,
): Promise<void> {
  await db
    .prepare(
      \`UPDATE calls SET
         direction = COALESCE(?, direction),
         ended_at = COALESCE(?, ended_at)
       WHERE id = ?\`,
    )
    .bind(direction ?? null, endedAt ?? null, id)
    .run();
}
`,
      }],
      focusPath: "src/webhook-store.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "first-write-wins-coalesce",
      title: "First-write-wins COALESCE keeps the stored column first",
      outcome: "no-match",
      files: [{
        path: "src/call-log-store.ts",
        source: `export async function closeCall(db: D1Database, callId: string): Promise<void> {
  await db
    .prepare("UPDATE call_logs SET ended_at = COALESCE(ended_at, ?) WHERE call_id = ?")
    .bind(new Date().toISOString(), callId)
    .run();
}
`,
      }],
      focusPath: "src/call-log-store.ts",
      expectedCount: 0,
      public: false,
    },
    {
      id: "non-null-default-defeats-coalesce",
      title: "Do not bind a non-null default into COALESCE(incoming, col)",
      outcome: "match",
      files: [{
        path: "src/webhook-store.ts",
        source: `export async function upsertCall(
  db: D1Database,
  id: string,
  rawDirection?: string | null,
): Promise<void> {
  const direction = rawDirection ?? "inbound";
  await db
    .prepare(
      \`INSERT INTO calls (id, direction) VALUES (?, ?)
       ON CONFLICT(id) DO UPDATE SET
         direction = COALESCE(excluded.direction, calls.direction)\`,
    )
    .bind(id, direction)
    .run();
}
`,
      }],
      focusPath: "src/webhook-store.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
