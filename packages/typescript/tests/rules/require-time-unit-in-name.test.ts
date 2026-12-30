import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-time-unit-in-name.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const zod = (fields: string): string => `import { z } from "zod";\nexport const Settings = z.object({ ${fields} });`;
const hidden = (name: string, example: string) => ({ messageId: "nameUnit" as const, data: { name, example } });
const TIMEOUT = [hidden("timeout", "timeoutMs")];
const DEFAULT = [{ ...hidden("timeout", "timeoutMs"), messageId: "nameDefaultUnit" as const }];
const KEY = [{ ...hidden("timeout", "timeoutMs"), messageId: "nameKeyUnit" as const }];

ruleTester().run("require-time-unit-in-name", rule, {
  valid: [
    { name: "unit in a constant", code: "const PRINT_TIMEOUT_MS = 9000; const fadeDurationSeconds = 2; const cache_ttl_days = 3;" },
    { name: "unit before the time word", code: "const msDelay = 40;" },
    { name: "time word that does not end the name", code: "const timeoutId = 7; const delayFactor = 2; const DURATION_LABEL = 5; const retryLimit = 5;" },
    { name: "counting word", code: "const retriesBackoff = 3; const framesDelay = 12; const TTL_HOPS = 64; const hopsTtl = 64;" },
    { name: "exit code or status", code: "const EXIT_TIMEOUT = 124; const ERR_TIMEOUT = 7; const REQUEST_TIMEOUT = 408; const GATEWAY_TIMEOUT = 504;" },
    { name: "interval that may be no time", code: "const interval = 5; const gridInterval = 4;" },
    { name: "factors show the unit", code: "const SESSION_TTL = 24 * 60 * 60;" },
    { name: "zero is zero in every unit", code: "const delay = 0; const offsetDelay = -1; function wait(timeout = 0) {}" },
    { name: "not a number", code: 'const delay = "5m"; const TIMEOUT = 5n; const duration = load(); let timeout; const { backoff } = options;' },
    { name: "type says the unit", code: "const TIMEOUT: Milliseconds = 500; function wait(delay: Seconds = 5) {}" },
    { name: "no value to misread", code: "function wait(delay: number) {} interface Options { timeout: number }" },
    { name: "object literal for a library", code: "animate(box, { duration: 0.4, delay: 2 });" },
    { name: "local name says what the property means", code: "function open({ delay: delayMs = 300 }) {}" },
    { name: "property named by a library", code: 'import type { TooltipProps } from "tooltips"; function Tip({ delay = 300 }: TooltipProps) {}' },
    { name: "asserted type says the unit", code: "const TIMEOUT = 300 as Seconds; const DELAY = 5 satisfies Seconds; const TTL = <Seconds>5; const GRACE = 5 as Seconds as number;" },
    { name: "short unit names", code: "const TIMEOUT_NANOS = 9000; const microsDelay = 5; const nanosDelay = 5;" },
    { name: "library props by assertion", code: 'import type { TipOptions } from "tooltips"; const { delay = 300 } = options as TipOptions;' },
    { name: "comment on the line", code: "const TIMEOUT = 900; // milliseconds" },
    { name: "comment inside a declaration of several lines", code: "const TIMEOUT =\n  // milliseconds\n  900;" },
    { name: "comment above", code: "// How long to wait, in seconds.\n// Agreed with support.\nconst TIMEOUT = 30;" },
    { name: "comment above a group of constants", code: "// Both in milliseconds.\nexport const OPEN_DELAY = 200;\nexport const CLOSE_DELAY = 400;" },
    { name: "comment that calls the number a multiplier", code: "/** Largest multiplier after failures. */\nconst MAX_BACKOFF = 8;" },
    { name: "comment that calls the number a factor", code: "const MAX_BACKOFF = 8; // factor" },
    { name: "comment on a readonly member of the props type", code: "interface Props {\n  // seconds\n  readonly closeDelay: number;\n}\nfunction Tip({ closeDelay = 2 }: Props) {}" },
    { name: "comment on the property of the props type", code: "interface Props {\n  /** In ms. */\n  closeDelay?: number;\n}\nfunction Tip({ closeDelay = 200 }: Props) {}" },
    { name: "trailing comment on the property of the props type", code: "interface Props {\n  closeDelay?: number; // ms\n}\nfunction Tip({ closeDelay = 200 }: Props) {}" },
    { name: "parameter documentation", code: "/**\n * @param delay seconds to wait\n */\nfunction wait(tries: number, delay = 5) {}" },
    { name: "parameter documentation above a long signature", code: "/**\n * @param delay seconds to wait\n */\nfunction wait(\n  tries: number,\n  delay = 5,\n) {}" },
    { name: "exports a framework looks up", code: "export const maxDuration = 60; export const streamTimeout = 5000;" },
    { name: "test file", filename: "src/wait.test.ts", code: "const TIMEOUT = 5000;" },
    { name: "fixture file", filename: "/repo/fixture/wait.ts", code: "const TIMEOUT = 5000;" },
    { name: "generated file", filename: "src/generated/wait.ts", code: "const TIMEOUT = 5000;" },
    { name: "Zod key with its unit", code: zod("timeoutMs: z.number(), durationSeconds: z.number()") },
    { name: "Zod key that is no number", code: zod("timeout: z.string(), delay: z.iso.duration(), duration: z.bigint(), ttl: z.boolean()") },
    { name: "computed Zod key", code: zod("[timeout]: z.number()") },
    { name: "quoted Zod key", code: zod('"timeout": z.number()') },
    { name: "Zod description with the unit", code: zod('timeout: z.number().describe("Limit in seconds")') },
    { name: "Zod template description with the unit", code: zod("timeout: z.number().describe(`Limit in seconds, at most ${LIMIT}`)") },
    { name: "comment after a Zod chain", code: 'import { z } from "zod";\nz.object({\n  timeout: z\n    .number()\n    .default(60), // seconds\n});' },
    { name: "Zod payload with keys in snake_case", code: zod("job_id: z.string(), duration: z.number()") },
    { name: "loose Zod object", code: 'import { z } from "zod"; z.looseObject({ duration: z.number() });' },
    { name: "contract of another service", code: 'import { z } from "zod"; const JobFromApiSchema = z.object({ duration: z.number() });' },
    { name: "schema of another library", code: 'import { z } from "other"; z.object({ timeout: z.number() });' },
  ],
  invalid: [
    { name: "constant", code: "export const PRINT_TIMEOUT = 9000;", errors: [hidden("PRINT_TIMEOUT", "PRINT_TIMEOUT_MS")] },
    { name: "camelCase and fraction", code: "const fadeDuration = 0.4;", errors: [hidden("fadeDuration", "fadeDurationMs")] },
    { name: "number asserted as a number", code: "const timeout = <number>9000;", errors: TIMEOUT },
    { name: "library props behind a wrapper, a documented limit", code: 'import type { TipOptions } from "tooltips"; function Tip({ timeout = 300 }: Partial<TipOptions>) {}', errors: DEFAULT },
    { name: "own props of a generic library type", code: 'import type { Extend } from "tooltips"; function Tip({ timeout = 300 }: Extend<{ timeout: number }>["props"]) {}', errors: DEFAULT },
    { name: "own props beside a library type of another variable", code: 'import type { TipOptions } from "tooltips"; function Tip(props: Props, options: TipOptions) { const { timeout = 300 } = props; }', errors: DEFAULT },
    { name: "renamed variable that still hides its unit", code: "const { limit: timeout = 9000 } = options;", errors: TIMEOUT },
    { name: "comment that a blank line separates", code: "// Both in milliseconds.\nconst OPEN_DELAY_MS = 200;\n\nconst TIMEOUT = 400;", errors: 1 },
    { name: "second variable of a file whose first has a comment", code: "const DELAY = 5; // seconds\nconst timeout = 9000;", errors: TIMEOUT },
    { name: "environment variable of a loose object", code: 'import { z } from "zod"; z.looseObject({ RETRY_DELAY: z.number() });', errors: 1 },
    { name: "snake_case", code: "const poll_interval = 40;", errors: [hidden("poll_interval", "poll_interval_ms")] },
    { name: "let", code: "let timeout = 9000;", errors: TIMEOUT },
    { name: "annotated and asserted number", code: "const timeout: number = 9000 as const;", errors: TIMEOUT },
    {
      name: "every time word",
      code: "const backoff = 1, cooldown = 1, deadline = 1, debounce = 1, delay = 1, duration = 1, grace = 1, throttle = 1, ttl = 1, retryInterval = 1;",
      errors: 10,
    },
    { name: "parameter default", code: "function wait(timeout: number = 9000) {}", errors: TIMEOUT },
    { name: "arrow parameter default", code: "const wait = (timeout = 9000) => timeout;", errors: TIMEOUT },
    { name: "destructured parameter default", code: "function Tip({ closeDelay = 200 }: Props) {}", errors: [{ ...hidden("closeDelay", "closeDelayMs"), messageId: "nameDefaultUnit" }] },
    { name: "destructured constant default", code: "const { timeout = 9000 } = options;", errors: DEFAULT },
    { name: "real span behind a gateway", code: "const GATEWAY_TIMEOUT = 5000;", errors: 1 },
    { name: "name that a framework looks up, but not exported", code: "const maxDuration = 60;", errors: 1 },
    { name: "comment without a unit", code: "// Agreed with support.\nconst TIMEOUT = 30;", errors: 1 },
    { name: "minimum is no minute", code: "const MIN_DELAY = 30;", errors: 1 },
    { name: "unit of another constant on the line above", code: "const LEASE = 5; // seconds\nconst TIMEOUT = 30;", errors: 1 },
    { name: "comment above other code", code: "// Runs for 5 minutes.\nstart();\nconst TIMEOUT = 30;", errors: 1 },
    { name: "interval of a repeated action", code: "const checkInterval = 1, debounceInterval = 1, dedupeInterval = 1, dedupingInterval = 1, heartbeatInterval = 1, pingInterval = 1, pollInterval = 1, pollingInterval = 1, refetchInterval = 1, refreshInterval = 1, sampleInterval = 1;", errors: 11 },
    { name: "comment on another default of the same name", code: "function first({ timeout = 7000 }) {}\nfunction second(options) {\n  // Longer than the 90 seconds of the server.\n  const { timeout = 95_000 } = options;\n}", errors: DEFAULT },
    { name: "comment on a use of the name", code: "const timeout = 7000;\nstart();\n// Up to 90 seconds.\nrun(timeout);\nrun(timeout); // 90 seconds", errors: TIMEOUT },
    { name: "comment on an option of the same name for a library", code: "start({\n  timeout: 5, // seconds\n});\nconst timeout = 7000;", errors: TIMEOUT },
    { name: "comment that mentions the name elsewhere", code: "// The library reads its timeout in seconds.\nstart();\nconst timeout = 7000;", errors: TIMEOUT },
    { name: "comment on a member with a longer name", code: "interface Props {\n  uploadtimeout: number; // seconds\n}\nfunction Tip({ timeout = 2 }: Props) {}", errors: DEFAULT },
    { name: "documentation of another parameter", code: "/**\n * @param timeoutAfter seconds to wait\n * @param uploadtimeout seconds to wait\n */\nfunction wait(\n  timeoutAfter: number,\n  timeout = 5,\n) {}", errors: TIMEOUT },
    { name: "parameter documentation of another function", code: "/**\n * @param timeout seconds to wait\n */\nfunction first(timeout: number) {}\nfunction second(timeout = 5000) {}", errors: TIMEOUT },
    { name: "documentation of what a function does", code: "/** Runs for 5 minutes; the timeout is for one try. */\nfunction wait(\n  timeout = 5000,\n) {}", errors: TIMEOUT },
    { name: "comment below", code: "const TIMEOUT = 30;\nstart();\n// Runs for 5 minutes.", errors: 1 },
    { name: "environment variable beside one that others named", code: zod("no_proxy: z.string(), DATABASE_TIMEOUT: z.coerce.number()"), errors: 1 },
    { name: "Zod key", code: zod("timeout: z.int().min(1).max(120)"), errors: KEY },
    { name: "optional coerced Zod key", code: zod("RETRY_DELAY: z.coerce.number().default(60).optional()"), errors: [{ ...hidden("RETRY_DELAY", "RETRY_DELAY_MS"), messageId: "nameKeyUnit" as const }] },
    { name: "observed duration in our own payload", code: zod("text: z.string(), duration: z.number().nullable()"), errors: 1 },
    { name: "extended Zod object", code: 'import { z } from "zod"; Base.extend({ timeout: z.number() });', errors: KEY },
    { name: "Zod description without a unit", code: zod('timeout: z.number().describe("Limit for one request")'), errors: KEY },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-time-unit-in-name"])).resolves.toBeGreaterThan(0);
});
