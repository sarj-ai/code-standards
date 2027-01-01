/** @fileoverview no-check-then-update — the documentation and executable examples of `@sarj/no-check-then-update`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_CHECK_THEN_UPDATE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Put the state that a check requires into the WHERE of the UPDATE that follows it",
  rationale:
    "Between reading a row and updating it, another request can change it. When `status` is checked in code and the UPDATE only names the id, two callers both read `open`, both pass the check and both act: two people take one task, a one-time code works twice, or a cancelled booking becomes confirmed. The database decides a condition in the WHERE for one caller at a time.",
  remediation:
    "Repeat the condition in the WHERE, turned around if the check rejects a value: `status = 'open'` for `if (status !== \"open\") return`, `status <> 'cancelled'` for `if (status === \"cancelled\") return`, `attempts < 5` for a limit. Go on only if a row changed (`meta.changes`, `rowCount` or `RETURNING`), before any other step that must happen once. The other statements of a batch still run when no row changed, so put them before this UPDATE, each with the same condition, or claim the row first and batch the rest. A statement after the UPDATE already sees the new state. Count an attempt this way before you compare the guess. On Postgres, a transaction that reads the row with `SELECT ... FOR UPDATE` works too; SQLite and D1 have no row locks.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Only SQL text is read: a string, a template, or a constant of the same file that holds one. Query builders, upserts, an UPDATE inside a `WITH`, and conditions assembled from fragments are not.",
    "The checked value must come from an `await` whose query on the same table is visible in the file, in the call itself or in a function it calls. With a JOIN, the query must name the column as the table's own. A row from an imported function is not followed, because it could just as well come from another service.",
    "A check counts when it alone can stop the UPDATE: an earlier `if` that exits, or an enclosing `if`. It compares the column with a constant, also by size, looks it up in a list or table, or tests whether it is empty. Asking only that a value exists counts when the UPDATE clears it. A `switch` on the column, a `filter` before a loop, a check inside a helper and a read that already filters by the state are not followed. Only the first UPDATE behind a check is reported.",
    "An UPDATE without `id` in its WHERE is taken for other rows when the row was read by `id`. Another row of the same table that is also updated by `id` is not told apart and is reported.",
    "Accepted in the WHERE: a column whose name contains `version`, `revision`, `etag`, `claim` or `lease`, a lock's holder, token or end, an `attempt`, `content_hash`, `updated_at` or `modified_at` compared with `=`, `IN`, `IS` or `IS NOT DISTINCT FROM`, and the old value of any column that the UPDATE sets. A key such as `claim_id` is therefore accepted too.",
    "Accepted in the function: a lock, a mutex, an immediate transaction or a strict isolation level, recognized by name, an earlier UPDATE of the same table with such a WHERE, or an insert that ignores duplicates and whose result is used. Constants and functions of the same file are followed.",
    "Also accepted, if nothing else is done after the check: an UPDATE that sets one column to the constant that the check rejects, or clears one, when every caller gets the same answer and the answer shows neither the checked column nor the whole row. A column that must be 0 and is set to 1 is still reported, because it may have a third value.",
    "Filling an empty column as the last step of a function that returns nothing is accepted too, although two callers may fill it with different values: the last one wins. An awaited value may be stored in a variable before it, so a call that also acts, such as `const receipt = await charge()`, is missed there.",
    "Other ways to let one caller through are not seen: a Redis key, a unique insert that throws, a `DELETE ... RETURNING`, an idempotency key at the other service, or one running call per key in memory.",
  ],
  examples: [
    {
      id: "state-in-where",
      title: "Let the UPDATE check the state",
      outcome: "no-match",
      files: [{
        path: "src/handover-store.ts",
        source: `export async function takeHandover(db: D1Database, id: string): Promise<boolean> {
  const taken = await db.prepare("UPDATE handovers SET status = 'taken' WHERE id = ? AND status = 'open'").bind(id).run();
  return taken.meta.changes === 1;
}
`,
      }],
      focusPath: "src/handover-store.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "state-checked-in-code",
      title: "Do not check the state in code and update by id",
      outcome: "match",
      files: [{
        path: "src/handover-store.ts",
        source: `export async function takeHandover(db: D1Database, id: string): Promise<boolean> {
  const row = await db.prepare("SELECT status FROM handovers WHERE id = ?").bind(id).first<{ status: string }>();
  if (row?.status !== "open") return false;
  await db.prepare("UPDATE handovers SET status = 'taken' WHERE id = ?").bind(id).run();
  return true;
}
`,
      }],
      focusPath: "src/handover-store.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
