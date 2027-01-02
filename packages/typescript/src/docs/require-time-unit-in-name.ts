/** @fileoverview require-time-unit-in-name — the documentation and executable examples of `@sarj/require-time-unit-in-name`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_TIME_UNIT_IN_NAME_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Put the unit in the name of a numeric time span.",
  rationale: "Timers and `fetch` count milliseconds; cookies, animations and many APIs count seconds. Under a name such as `timeout`, a value of 300 is five minutes or a third of a second, and only the code that uses it tells which.",
  remediation: "Rename it so that the name ends in its unit: `REQUEST_TIMEOUT_MS`, `fadeDurationSeconds`. Look up the unit first: the `Ms` in the message is only an example. If callers or a library choose the property name, rename the local variable: `{ delay: delayMs = 300 }`. In your own Zod schema, count a control such as a timeout in milliseconds, because `prefer-millisecond-control-duration-schema` reports `timeoutSeconds`. If other programs already use the key, keep it and state the unit in the schema: `.describe(\"How long to wait, in seconds\")`.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Reports a variable, a default value and an unquoted number key in a Zod object whose name ends in backoff, cooldown, deadline, debounce, delay, duration, grace, throttle, timeout, ttl, or an interval of polling, retry, refresh, refetch, heartbeat, ping, check, debounce, dedupe or sample. Another interval may count something else. A variable or default must be a bare positive number. A product such as `5 * 60` is silent, because its factors show the unit.",
    "Silent when the unit stands in a string of the declaration, such as `.describe(\"in seconds\")`, or in a comment on its line, above it, above its group of constants (which ends at a blank line), on a type member of the same name, or in the `@param` documentation of its function; a comment on a whole props type does not count. The rule does not check what the comment measures, so `the export takes 5 seconds` above a constant silences it too. A comment that speaks of a factor or multiplier also silences it. A type other than `number`, also in `300 as Seconds`, is taken to say the unit.",
    "Names with a counting word (steps, retries, share) or a word for a code (exit, error, status), and the values 408 and 504, are skipped. A probability, a number of hops or an exit code under another name is still reported.",
    "Skipped because others choose the name: quoted keys, `z.looseObject`, a schema with a snake_case key (unless the reported key is in capitals) or in a constant whose name contains FromApi, properties of a type imported from a library, and the exports `maxDuration` and `streamTimeout`. Library props behind a wrapper such as `Omit<TooltipProps, \"id\">` or `ComponentProps<typeof Tooltip>`, a type argument or an interface are still reported. A foreign payload in camelCase in a plain `z.object` is still reported. So is a key whose unit stands in another file, as in `.meta(docs.searchLimit)`.",
    "Also reports a number that the code receives and hands directly to `setTimeout`, `setInterval` or `AbortSignal.timeout`, whatever its name is, such as `wait` or `speed`. It can be a parameter or a property taken out of an object. The type must be `number` in this file, or the default a number. Names of one or two letters, property names in snake_case, properties of a nested pattern or of a type from another file, computed variables, reads such as `options.wait`, reassigned variables, conversions, timer aliases and your own sleep helpers are skipped for this check. Each variable is reported once. The rule skips `setTimeout` or `setInterval` when the current file writes directly to its binding or to its statically resolved property on an unshadowed `globalThis`, `global`, `window` or `self`.",
    "Also reports a variable or a default that holds milliseconds divided by 1000, whatever its name is, such as `now = Math.floor(Date.now() / 1000)`: it holds seconds, while `now = Date.now()` holds milliseconds. The milliseconds must come from `Date.now()`, `Date.parse()`, `performance.now()`, `getTime()` or a name that ends in `Ms`, and the divisor must be 1000 or a constant such as `MS_PER_SECOND`. A number or a constant in capitals may be added afterwards, as in `+ 3600`; any other sum is skipped. A default that a timer then reads as milliseconds gets both warnings. Names with `iat`, `exp`, `nbf` or `unix` mean seconds by definition and are skipped. So are names of one or two letters, plain assignments to an existing variable, properties, return values and injected clocks such as `clock.now()`. A variable that is named after an option of a library, such as `expiration`, is still reported: write `{ expiration: expirationSeconds }`.",
    "Other parameters or properties without a default, `config.timeout ?? 5000`, class fields, object literals, enum members, `z.bigint()`, a union such as `z.string().or(z.number())` and schemas that pass through `.transform()`, `.refine()` or an alias are not checked. Tests and generated files are skipped.",
  ],
  examples: [
    {
      id: "constant-hides-its-unit",
      scenarioId: "constant",
      title: "Both are durations, in different units",
      outcome: "match",
      files: [{
        path: "src/banner.ts",
        source: `export const FADE_DURATION = 2;
export const DISMISS_DELAY = 4000;`,
      }],
      focusPath: "src/banner.ts",
      expectedCount: 2,
      public: true,
    },
    {
      id: "constant-names-its-unit",
      scenarioId: "constant",
      title: "The name says how to read the number",
      outcome: "no-match",
      files: [{
        path: "src/banner.ts",
        source: `export const FADE_DURATION_SECONDS = 2;
export const DISMISS_DELAY_MS = 4000;`,
      }],
      focusPath: "src/banner.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "timer-interval-hides-its-unit",
      scenarioId: "timer-parameter",
      title: "The timer reads the interval in milliseconds",
      outcome: "match",
      files: [{
        path: "src/banner.ts",
        source: `function scheduleRefresh(refresh: () => void, interval: number) {
  return setInterval(refresh, interval);
}`,
      }],
      focusPath: "src/banner.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "timer-interval-names-its-unit",
      scenarioId: "timer-parameter",
      title: "The parameter carries the timer's unit",
      outcome: "no-match",
      files: [{
        path: "src/banner.ts",
        source: `function scheduleRefresh(refresh: () => void, intervalMs: number) {
  return setInterval(refresh, intervalMs);
}`,
      }],
      focusPath: "src/banner.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "timer-delay-has-another-word",
      scenarioId: "timer-delay-word",
      title: "A higher speed makes the text slower",
      outcome: "match",
      files: [{
        path: "src/typewriter.ts",
        source: `export function typeText(showNext: () => void, speed = 28) {
  return setInterval(showNext, speed);
}`,
      }],
      focusPath: "src/typewriter.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "timer-delay-says-milliseconds",
      scenarioId: "timer-delay-word",
      title: "The name says what the number does",
      outcome: "no-match",
      files: [{
        path: "src/typewriter.ts",
        source: `export function typeText(showNext: () => void, letterDelayMs = 28) {
  return setInterval(showNext, letterDelayMs);
}`,
      }],
      focusPath: "src/typewriter.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "clock-in-seconds-hides-its-unit",
      scenarioId: "clock-seconds",
      title: "Everywhere else, `now` is in milliseconds",
      outcome: "match",
      files: [{
        path: "src/session.ts",
        source: `export function isExpired(expiresAtSeconds: number): boolean {
  const now = Math.floor(Date.now() / 1000);
  return expiresAtSeconds <= now;
}`,
      }],
      focusPath: "src/session.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "clock-in-seconds-names-its-unit",
      scenarioId: "clock-seconds",
      title: "Both sides of the comparison show their unit",
      outcome: "no-match",
      files: [{
        path: "src/session.ts",
        source: `export function isExpired(expiresAtSeconds: number): boolean {
  const nowSeconds = Math.floor(Date.now() / 1000);
  return expiresAtSeconds <= nowSeconds;
}`,
      }],
      focusPath: "src/session.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "schema-hides-its-unit",
      scenarioId: "schema",
      title: "The person who fills in this setting has to guess",
      outcome: "match",
      files: [{
        path: "src/settings.ts",
        source: `import { z } from "zod";

export const WebhookSettingsSchema = z.object({
  attempts: z.int().min(1).max(5),
  timeout: z.int().min(1).max(120),
});`,
      }],
      focusPath: "src/settings.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "schema-names-its-unit",
      scenarioId: "schema",
      title: "The key carries the unit",
      outcome: "no-match",
      files: [{
        path: "src/settings.ts",
        source: `import { z } from "zod";

export const WebhookSettingsSchema = z.object({
  attempts: z.int().min(1).max(5),
  timeoutMs: z.int().min(1_000).max(120_000),
});`,
      }],
      focusPath: "src/settings.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
