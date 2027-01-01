/** @fileoverview no-server-local-time — the documentation and executable examples of `@sarj/no-server-local-time`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SERVER_LOCAL_TIME_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Name the time zone when server code formats a date or reads the clock.",
  rationale:
    "A server runs in its own time zone, usually UTC. A server action that names a copy with `toLocaleString(\"en-US\")` stamps it three hours early for a reader in Riyadh, and from 00:00 to 03:00 there `getDay()`, `getMonth()` and `setHours(0, 0, 0, 0)` work on yesterday. It looks right on a laptop set to Riyadh time.",
  remediation:
    "Pass the reader's zone: `date.toLocaleString(\"en-US\", { timeZone: \"Asia/Riyadh\" })`. For one part of the clock, read it from `new Intl.DateTimeFormat(\"en-US\", { timeZone: \"Asia/Riyadh\", hour: \"numeric\", hourCycle: \"h23\" })`. If you mean UTC, write `timeZone: \"UTC\"` or call `getUTCHours()`. There is no autofix because only you know which zone the reader is in.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Checks only files that run on a server for certain: `route.ts` files under `app`, files in a `server` folder, files that start with \"use server\", and files that import `server-only`, `next/headers`, `next/server`, `hono`, `express`, `fastify` or a `cloudflare:` module. Pages, layouts, shared helpers and functions with their own \"use server\" are not checked.",
    "Reports `toLocaleDateString`, `toLocaleTimeString`, `toLocaleString` on a visible `new Date(...)` or with a date option such as `hour`, and `Intl.DateTimeFormat`, when the options have no `timeZone`. Options that come from a parameter, an import or a spread are trusted, and so is an options object that is changed later.",
    "Reports `getHours`, `getDay`, `getDate`, `getMonth`, `getFullYear` and `setHours` only on the current moment, or a date counted from it, and once per date in a statement. A stored date is not reported, because `new Date(\"2026-12-31\").getDay()` may be a calendar date.",
    "Not reported: dates built from local parts or local text, such as `new Date(2026, 11, 31)` or `new Date(\"2026-12-31T12:00\")`, dates moved by a constant named after an offset or zone, and `date.setDate(date.getDate() - 7)`.",
    "Reported even though it is right: `toLocaleString` with a date option on a `Temporal.PlainDate`, and a clock part read after `setTime` has replaced the current moment.",
    "The rule does not read the `TZ` variable. A server that sets it to the reader's zone is right, but the same code is wrong on the next host.",
    "Tests, stories, scripts and generated files are excluded.",
  ],
  references: [
    "https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Intl/DateTimeFormat/DateTimeFormat#timezone",
  ],
  examples: [
    {
      id: "server-zone",
      title: "The copy is named with the server's time",
      outcome: "match",
      files: [{
        path: "src/actions.ts",
        source: "\"use server\";\n\nexport async function copyName(name: string): Promise<string> {\n  return `${name} ${new Date().toLocaleString(\"en-US\")}`;\n}\n",
      }],
      focusPath: "src/actions.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "named-zone",
      title: "The copy is named with the reader's time",
      outcome: "no-match",
      files: [{
        path: "src/actions.ts",
        source: "\"use server\";\n\nexport async function copyName(name: string): Promise<string> {\n  return `${name} ${new Date().toLocaleString(\"en-US\", { timeZone: \"Asia/Riyadh\" })}`;\n}\n",
      }],
      focusPath: "src/actions.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
