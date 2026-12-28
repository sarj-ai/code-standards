/** @fileoverview no-lost-error-cause — the documentation and executable examples of `@sarj/no-lost-error-cause`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_LOST_ERROR_CAUSE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Keep the caught error as the `cause` of its replacement when callers may safely receive it.",
  rationale:
    "A catch that throws `new ReportStoreError(\"unavailable\")` turns a refused connection, an expired token and a bug in the code above into the same error. Whoever reads the log can't tell them apart. `cause` keeps the original with its stack and code, and callers still see your own error.",
  remediation:
    "Check who can read the error, including loggers that follow its cause. When safe, pass `{ cause: error }`. For a class you own, add `options?: ErrorOptions` and forward it to `super(message, options)`. If the original may expose private data, keep it out of the replacement and logs. A stack can include the message. If you need a diagnostic, report it once where you handle the failure, using only a fixed code or a value from an explicit allowlist. This also works for classes that cannot take a cause. If privacy requires dropping the cause, document the reason with the suppression and test that `cause === undefined`.",
  category: "correctness",
  limitations: [
    "Reported when the `try` can fail for reasons that the catch does not name: it awaits something other than reading a body, calls a function such as `readFileSync`, or throws its own error. `parseAsync`, `existsSync` and unpacking with `node:zlib` are pure checks. Reading a body counts too when the catch copies the message of the caught error, because a message without its stack and code is not the original. The rule does not assess the privacy of messages from pure checks.",
    "Not reported behind a condition that names the failure, such as `if (isConflict(error))`, `if (error.code === \"ENOENT\")` or a check for an abort, a timeout, or work that was cancelled, closed, stopped, disposed or superseded. `error instanceof Error` and a setting such as `timeoutMs > 0` name nothing.",
    "A custom error constructor may take a failure code such as `error.code === 'ENOENT' ? 'ENOENT' : 'unavailable'`. The rule recognizes two different literal codes chosen by a strict comparison of the caught error's name or code. The comparison and the selected code can each be written inline or stored in one local `const` inside the catch. Only the first code may name the tested failure, as in `body_timeout` for `TimeoutError`. Use a bare class name. Copying the error message still triggers a warning. A check for `signal.aborted` may accompany a test for `TimeoutError` or `AbortError` when the signal is an explicitly typed `AbortSignal` parameter or a constant from `AbortSignal.timeout()`. The rule cannot check how the constructor uses the codes.",
    "Passing the error to a function, storing it or rethrowing it can satisfy the rule. A predicate such as `isConflict(error)` alone does not preserve the error. The rule cannot verify that a recipient handles the error safely.",
    "An error counts as new when it is thrown, or when its class is called `...Error` or `...Exception`. `.catch()` callbacks and errors created in event handlers are not read. A built-in error that is thrown directly belongs to `eslint-js/preserve-caught-error`.",
    "Test, story and generated files are not read.",
  ],
  examples: [
    {
      id: "keeps-the-cause",
      title: "Keep the cause inside a trusted service",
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
      id: "private-failure",
      scenarioId: "private-failure",
      title: "Expose only approved codes for private failures",
      outcome: "no-match",
      files: [{
        path: "src/read-report.ts",
        source: `export class ReportError extends Error {
  override name = "ReportError";
  readonly code: "timeout" | "unavailable";

  constructor(code: "timeout" | "unavailable") {
    super("Report unavailable");
    this.code = code;
  }
}

export async function readReport(load: () => Promise<string>): Promise<string> {
  try {
    return await load();
  } catch (error) {
    const timedOut = error instanceof Error && error.name === "TimeoutError";
    throw new ReportError(timedOut ? "timeout" : "unavailable");
  }
}
`,
      }],
      focusPath: "src/read-report.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unclassified-failure",
      scenarioId: "private-failure",
      title: "A constant code hides timeouts",
      outcome: "match",
      files: [{
        path: "src/read-report.ts",
        source: `export class ReportError extends Error {
  override name = "ReportError";
  readonly code: "timeout" | "unavailable";

  constructor(code: "timeout" | "unavailable") {
    super("Report unavailable");
    this.code = code;
  }
}

export async function readReport(load: () => Promise<string>): Promise<string> {
  try {
    return await load();
  } catch {
    throw new ReportError("unavailable");
  }
}
`,
      }],
      focusPath: "src/read-report.ts",
      expectedCount: 1,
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
