/** @fileoverview prefer-await-using — the documentation and executable examples of `@sarj/prefer-await-using`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_AWAIT_USING_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Declare a disposable resource with `await using` or `using` instead of closing it in `finally`.",
  rationale: "An error thrown in `finally` replaces the one from the `try`, so when the work and the close both fail, the log shows only the failed close. The declaration throws a `SuppressedError` that holds both. It also closes the resource when a statement between opening it and the `try` throws.",
  remediation: "Write `await using resource = await open();` and unwrap the `try` block; rename a variable that now clashes. Check that the disposer does the same as the call you remove. Use `using` when the close is not awaited. If both fail, the `SuppressedError` has a generic message: log its `error` and `suppressed`, not only `message`.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports a `const` whose type has `Symbol.asyncDispose` (awaited close) or `Symbol.dispose` (close without await), closed by a `finally` that does nothing else. Needs type information; without it the rule reports nothing.",
    "A `try` with a `catch`, one that is followed by other statements, a `finally` with more than one statement, a type without a disposer, and an awaited call that returns no promise are not reported.",
    "Files of packages that depend on a frontend framework are skipped, because browsers we support lack the syntax. Elsewhere it needs Node 24 or a compiler that lowers it, which the rule does not check.",
    "Nothing is reported when a statement between opening the resource and the `try` can return, break or continue, because the resource may then belong to someone else.",
  ],
  examples: [
    {
      id: "closed-in-finally",
      title: "A failed close hides why the import failed",
      outcome: "match",
      files: [{
        path: "src/import.ts",
        source: `interface Database extends AsyncDisposable {
  close(): Promise<void>;
}

declare function connect(): Promise<Database>;
declare function importRows(database: Database, path: string): Promise<void>;

export async function importFile(path: string): Promise<void> {
  const database = await connect();
  try {
    await importRows(database, path);
  } finally {
    await database.close();
  }
}`,
      }],
      focusPath: "src/import.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "await-using",
      title: "The declaration closes the database and keeps both errors",
      outcome: "no-match",
      files: [{
        path: "src/import.ts",
        source: `interface Database extends AsyncDisposable {
  close(): Promise<void>;
}

declare function connect(): Promise<Database>;
declare function importRows(database: Database, path: string): Promise<void>;

export async function importFile(path: string): Promise<void> {
  await using database = await connect();
  await importRows(database, path);
}`,
      }],
      focusPath: "src/import.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
