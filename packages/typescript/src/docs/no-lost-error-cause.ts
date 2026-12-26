/** @fileoverview no-lost-error-cause — the documentation and executable examples of `@sarj/no-lost-error-cause`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_LOST_ERROR_CAUSE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Keep the caught error as the `cause` of the error that replaces it.",
  rationale:
    "A catch that throws `new ReportStoreError(\"unavailable\")` turns a refused connection, an expired token and a bug in the code above into the same error. Whoever reads the log can't tell them apart. `cause` keeps the original with its stack and code, and callers still see your own error.",
  remediation:
    "Pass `{ cause: error }`. If the class takes no options, add `options?: ErrorOptions` to its constructor and hand it to `super`. If the class is not yours, log the error first. A `cause` stays on the server unless you send it. If the original text is private, write a log serializer that prints the type, code and stack of each cause without its message. Suppress the finding with that reason only when even the error object must not travel. A test that asserts `cause === undefined` marks such a deliberate drop.",
  category: "correctness",
  limitations: [
    "Reported when the `try` can fail for reasons that the catch does not name: it awaits something other than reading a body, calls a function such as `readFileSync`, or throws its own error. `parseAsync`, `existsSync` and unpacking with `node:zlib` are pure checks. Reading a body counts too when the catch copies the message of the caught error, because a message without its stack and code is not the original. A pure check may quote its message, as in `Invalid port: ${error.message}`.",
    "Not reported behind a condition that names the failure, such as `if (isConflict(error))`, `if (error.code === \"ENOENT\")` or a check for an abort, a timeout, or work that was cancelled, closed, stopped, disposed or superseded. `error instanceof Error` and a setting such as `timeoutMs > 0` name nothing.",
    "Not reported when the original goes elsewhere first: into a call such as `log.error({ error })` or `span.recordException(error)`, or into a variable, and when the catch throws it afterwards. An answer such as `isConflict(error)` is not the original. A call whose result is stored counts too, as in `const eventId = captureException(error)`. The rule does not check what the called function does with it.",
    "An error counts as new when it is thrown, or when its class is called `...Error` or `...Exception`. `.catch()` callbacks and errors created in event handlers are not read. A built-in error that is thrown directly belongs to `eslint-js/preserve-caught-error`.",
    "Test, story and generated files are not read.",
  ],
  examples: [
    {
      id: "keeps-the-cause",
      title: "The original error stays on the new one",
      outcome: "no-match",
      files: [{
        path: "src/read-report.ts",
        source: `export class ReportStoreError extends Error {
  override name = "ReportStoreError";

  constructor(options?: ErrorOptions) {
    super("The report store did not answer", options);
  }
}

export async function readReport(load: () => Promise<string>): Promise<string> {
  try {
    return await load();
  } catch (error) {
    throw new ReportStoreError({ cause: error });
  }
}
`,
      }],
      focusPath: "src/read-report.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "drops-the-cause",
      title: "Every failure becomes the same error",
      outcome: "match",
      files: [{
        path: "src/read-report.ts",
        source: `export class ReportStoreError extends Error {
  override name = "ReportStoreError";

  constructor() {
    super("The report store did not answer");
  }
}

export async function readReport(load: () => Promise<string>): Promise<string> {
  try {
    return await load();
  } catch {
    throw new ReportStoreError();
  }
}
`,
      }],
      focusPath: "src/read-report.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
