/** @fileoverview no-check-then-update — the documentation and executable examples of `@sarj/no-check-then-update`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_CHECK_THEN_UPDATE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Put the state that a check requires into the WHERE of the UPDATE that follows it",
  rationale:
    "Between reading a row and updating it, another request can change it. When `status` is checked in code and the UPDATE only names the id, two callers both read `open`, both pass the check and both act: two people take one task, a one-time code works twice, or a cancelled booking becomes confirmed. The database decides a condition in the WHERE for one caller at a time.",
  remediation:
    "Add the checked value to the WHERE, as in `WHERE id = ? AND status = 'open'`, and look at how many rows changed (`meta.changes`, `rowCount` or `RETURNING`). Go on only if one did. Do this before any other step that must happen once. If several statements depend on the row, lock it with `SELECT ... FOR UPDATE` in one transaction instead.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Only SQL text is read: a string, a template, or a constant of the same file that holds one. Query builders, upserts, an UPDATE inside a `WITH`, and conditions assembled from fragments are not.",
    "The checked value must come from an `await` whose query on the same table is visible in the file, in the call itself or in a function it calls. With a JOIN, the query must name the column as the table's own. A row from an imported function is not followed, because it could just as well come from another service.",
    "A check counts when it alone can stop the UPDATE: an earlier `if` that exits, or an enclosing `if`. It compares the column with a constant, also by size, looks it up in a list or table, or tests whether it is empty. Asking only that a value exists counts when the UPDATE clears it. A `switch` on the column, a `filter` before a loop, a check inside a helper and a read that already filters by the state are not followed.",
    "Accepted in the WHERE: a column whose name contains `version`, `etag`, `claim` or `lease`, an `updated_at` or `modified_at` compared with `=`, and the old value of any column that the UPDATE sets. A key such as `claim_id` is therefore accepted too.",
    "Accepted in the function: a lock, a mutex or a strict isolation level, recognized by name, and an earlier UPDATE of the same table with such a WHERE, or an insert that ignores duplicates and whose result is used. Constants and functions of the same file are followed.",
    "Also accepted: a last step that a second caller would only repeat. The UPDATE sets one column to the constant that the check rejects, clears one, or fills an empty one, its result is dropped, and nothing follows it or is done between the check and the UPDATE. Before an empty column is filled, an awaited value may be stored in a variable, so a call that also acts, such as `const receipt = await charge()`, is missed there.",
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
