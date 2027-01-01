/** @fileoverview no-lost-error-cause — the documentation and executable examples of `@sarj/no-lost-error-cause`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_LOST_ERROR_CAUSE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Keep the caught error or refused schema error as the `cause` of its replacement when callers may safely receive it.",
  rationale:
    "A catch that throws `new ReportStoreError(\"unavailable\")` turns a refused connection, an expired token and a bug in the code above into the same error. Whoever reads the log can't tell them apart. `cause` keeps the original with its stack and code, and callers still see your own error. The same happens when `safeParse` refuses what another system answered and the code throws `new Error(\"Unexpected reply\")`: the reason in `parsed.error` is gone. Keep `parsed.error` as the cause, so that whoever logs or debugs the error can see which field was wrong.",
  remediation:
    "Check who can read the error, including loggers that follow its cause. When safe, pass `{ cause: error }`. For a class you own, add `options?: ErrorOptions` and forward it to `super(message, options)`. If the original may expose private data, keep it out of the replacement and logs. A stack can include the message. If you need a diagnostic, report it once where you handle the failure, using only a fixed code or a value from an explicit allowlist. This also works for classes that cannot take a cause. If privacy requires dropping the cause, document the reason with the suppression and test that `cause === undefined`. For a refused answer, pass `{ cause: parsed.error }`. That alone puts nothing in a log: a caller that shows or logs only `error.message` doesn't show the cause, so log the error itself where you handle it. After `.json().catch(() => null)` the schema only sees `null`, so its error says \"received null\" and not that the body was no JSON: keep the JSON error too, for example in a `try` of its own. Issues of Zod 4 name the path, the expected type or allowed values and the type received, not the value. Exceptions that hold received data: unknown keys (`strictObject`, and `record` with listed keys), the key of a `record` or `map` entry in `path`, a custom message or `params` built from the value, and every value when `reportInput` is on. Zod 3 also repeats the value for enums and literals. Where such data is private, log only the issue codes.",
  category: "correctness",
  limitations: [
    "Reported when the `try` can fail for reasons that the catch does not name: it awaits something other than reading a body, calls a function such as `readFileSync`, or throws its own error. `parseAsync`, `existsSync` and unpacking with `node:zlib` are pure checks. Reading a body counts too when the catch copies the message of the caught error, because a message without its stack and code is not the original. The rule does not assess the privacy of messages from pure checks.",
    "Not reported behind a condition that names the failure, such as `if (isConflict(error))`, `if (error.code === \"ENOENT\")` or a check for an abort, a timeout, or work that was cancelled, closed, stopped, disposed or superseded. `error instanceof Error` and a setting such as `timeoutMs > 0` name nothing.",
    "A custom error constructor may take a failure code such as `error.code === 'ENOENT' ? 'ENOENT' : 'unavailable'`. The rule recognizes two different literal codes chosen by a strict comparison of the caught error's name or code. The comparison and the selected code can each be written inline or stored in one local `const` inside the catch. Only the first code may name the tested failure, as in `body_timeout` for `TimeoutError`. Use a bare class name. Copying the error message still triggers a warning. A check for `signal.aborted` may accompany a test for `TimeoutError` or `AbortError` when the signal is an explicitly typed `AbortSignal` parameter or a constant from `AbortSignal.timeout()`. The rule cannot check how the constructor uses the codes.",
    "Passing the error to a function, storing it or rethrowing it can satisfy the rule. A predicate such as `isConflict(error)` alone does not preserve the error. The rule cannot verify that a recipient handles the error safely.",
    "An error counts as new when it is thrown, or when its class is called `...Error` or `...Exception`. `.catch()` callbacks and errors created in event handlers are not read. A built-in error that is thrown directly belongs to `eslint-js/preserve-caught-error`.",
    "A refused answer is reported when the result of `safeParse` or `safeParseAsync` is read only for `success` and `data`, and the throw runs only when the parse failed. The value must come from `.json()` of a `Response` parameter or of something a call was awaited for, directly or through up to two local variables. A stored object from `await bucket.get(key)` looks the same and counts too. Not followed: variables named like `request` or `req`, text that `JSON.parse` reads, files and settings. The rule assumes `.safeParse()` returns a Zod-shaped result with `.error`, and does not follow custom bounded-body helper functions such as `readJson(response)`. An awaited incoming request under another name is reported too, because types are not read. Any other read of the result counts as keeping the reason; a log of the whole body does not.",
    "A refused answer is not reported when a `catch` of the same function takes the throw, when the throw stands in a `catch`, or when a failed status leaves nothing to parse (`response.ok ? await response.json() : null`): the cause would blame a field for the status, so throw for the status first. Also not reported: a condition that covers another failure (`!response.ok || !parsed.success`), where the cause can be undefined; a destructured result; `parsed.data === undefined`; and a throw of a redirect or of a helper such as `badGateway()`. `HTTPException` of Hono takes a `cause`, so it is reported.",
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
    {
      id: "keeps-the-issues",
      scenarioId: "refused-answer",
      title: "Keep the reason why the schema refused an answer",
      outcome: "no-match",
      files: [{
        path: "src/read-rate.ts",
        source: `import { z } from "zod";

const RateSchema = z.object({ rate: z.number() });

export async function readRate(url: string): Promise<number> {
  const response = await fetch(url, { signal: AbortSignal.timeout(5000) });
  const parsed = RateSchema.safeParse(await response.json());
  if (!parsed.success) {
    throw new Error("The rate service sent an unexpected reply", { cause: parsed.error });
  }
  return parsed.data.rate;
}
`,
      }],
      focusPath: "src/read-rate.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "drops-the-issues",
      scenarioId: "refused-answer",
      title: "Nobody sees which field of the answer was wrong",
      outcome: "match",
      files: [{
        path: "src/read-rate.ts",
        source: `import { z } from "zod";

const RateSchema = z.object({ rate: z.number() });

export async function readRate(url: string): Promise<number> {
  const response = await fetch(url, { signal: AbortSignal.timeout(5000) });
  const parsed = RateSchema.safeParse(await response.json());
  if (!parsed.success) {
    throw new Error("The rate service sent an unexpected reply");
  }
  return parsed.data.rate;
}
`,
      }],
      focusPath: "src/read-rate.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
