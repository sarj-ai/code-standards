import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-server-local-time.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const format = [{ messageId: "format" }];
const clock = [{ messageId: "clock" }];

ruleTester({ lang: "ts" }).run("no-server-local-time", rule, withDefaults({ filename: "src/app/api/report/route.ts" }, {
  valid: [
    { name: "named zone", code: "const text = new Date().toLocaleString('en-US', { timeZone: 'Asia/Riyadh' });" },
    { name: "named zone in a constant", code: "const OPTIONS = { timeZone: 'UTC', day: 'numeric' } as const; const text = at.toLocaleDateString('en-US', OPTIONS);" },
    { name: "options from elsewhere", code: "const text = [at.toLocaleDateString('en-US', options), at.toLocaleTimeString('en-US', { ...options, hour: 'numeric' })];" },
    { name: "zone in shorthand", code: "const text = new Intl.DateTimeFormat('en-US', { timeZone, hour: 'numeric' });" },
    { name: "a number", code: "const text = [total.toLocaleString(), total.toLocaleString('en-US', { maximumFractionDigits: 2 })];" },
    { name: "a formatter that only reports the zone", code: "const zone = new Intl.DateTimeFormat().resolvedOptions().timeZone;" },
    { name: "a formatter that only checks a zone", code: "new Intl.DateTimeFormat('en-US', undefined);" },
    { name: "a date built from local parts", code: "const text = new Date(2026, 11, 31).toLocaleDateString('en-GB'); const day = new Date(year, month, 1).getDay();" },
    { name: "a date read from local text", code: "const at = new Date(`${day}T12:00:00`); const text = at.toLocaleDateString('en-GB');" },
    { name: "a stored date", code: "const day = new Date(row.startDate).getDay(); const hour = at.getHours();" },
    { name: "UTC clock", code: "const hour = new Date().getUTCHours();" },
    { name: "a zone added by hand", code: "const hour = new Date(Date.now() + RIYADH_OFFSET_MS).getHours();" },
    { name: "moving a date", code: "const since = new Date(); since.setDate(since.getDate() - 7); since.setHours(since.getHours() - 1);" },
    { name: "a zone added to the options later", code: "const options: Intl.DateTimeFormatOptions = { day: 'numeric' }; options.timeZone = zone; const text = at.toLocaleDateString('en-US', options);" },
    { name: "formatting a zone added by hand", code: "const text = new Date(Date.now() + RIYADH_OFFSET_MS).toLocaleDateString('en-US');" },
    { name: "local text with a time from a variable", code: "const text = [new Date(`${day}T${time}`).toLocaleTimeString('en-US'), new Date(`${day}T${time}:00`).toLocaleTimeString('en-US'), new Date('2026-12-31 12:00:00').toLocaleDateString('en-US')];" },
    { name: "a changed or copied local date", code: "let first = new Date(2026, 0, 1); const copy = new Date(first); const text = [first.toLocaleDateString('en-US'), copy.toLocaleDateString('en-US')];" },
    { name: "month names", code: "const MONTH = new Intl.DateTimeFormat('en', { month: 'long' }); const names = [MONTH.format(new Date(2026, index, 1)), new Intl.DateTimeFormat('en', { month: 'long' }).format(new Date(2026, index, 1))];" },
    { name: "spread arguments", code: "const text = at.toLocaleDateString(...args);" },
    { name: "moving a date through a constant", code: "const since = new Date(); const day = since.getDate(); since.setDate(day - 7);" },
    { name: "inline type import", filename: "src/lib/format.ts", code: "import { type NextRequest } from 'next/server';\nconst hour = new Date().getHours();" },
    { name: "client component in a server folder", filename: "src/server/clock.tsx", code: "'use client';\nconst hour = new Date().getHours();" },
    { name: "another class called Date", code: "import { Date } from './calendar'; const hour = new Date().getHours();" },
    { name: "client component", filename: "src/clock.tsx", code: "'use client';\nconst text = new Date().toLocaleTimeString('en-US');" },
    { name: "shared helper", filename: "src/lib/format.ts", code: "export const text = new Date().toLocaleTimeString('en-US');" },
    { name: "only a type from a server module", filename: "src/lib/format.ts", code: "import type { NextRequest } from 'next/server';\nconst hour = new Date().getHours();" },
    { name: "test file", filename: "src/app/api/report/route.test.ts", code: "import 'server-only';\nconst hour = new Date().getHours();" },
  ],
  invalid: [
    { name: "current moment", code: "const text = new Date().toLocaleString('en-US');", errors: format },
    { name: "date options", code: "const text = at.toLocaleString('en-US', { hour: '2-digit', minute: '2-digit' });", errors: format },
    { name: "a stored moment", code: "const text = [new Date(row.createdAt).toLocaleDateString('ar-SA'), at.toLocaleTimeString('en-US', undefined)];", errors: [...format, ...format] },
    { name: "a formatter", code: "const DAY = new Intl.DateTimeFormat('en-GB', { dateStyle: 'medium' }); const text = DAY.format(at);", errors: format },
    { name: "options in a constant", code: "const OPTIONS = { day: 'numeric' } as const; const DAY = Intl.DateTimeFormat('en-GB', OPTIONS); const text = DAY.format(at);", errors: format },
    {
      name: "the hour",
      code: "const hour = new Date().getHours();",
      errors: [{ messageId: "clock", data: { name: "getHours", utcName: "getUTCHours" } }],
    },
    { name: "one report for one date", code: "const now = new Date(); const month = `${now.getFullYear()}-${now.getMonth() + 1}`;", errors: clock },
    { name: "two statements", code: "const now = new Date(); const year = now.getFullYear(); const day = now.getDay();", errors: [...clock, ...clock] },
    { name: "one report for a default of now", code: "export function parts(now = new Date()) { return now.getFullYear() + now.getMonth(); }", errors: clock },
    { name: "a part that does not move the same part", code: "const week = new Date(); week.setDate(week.getDate() - week.getDay()); counts.set(new Date().getDay(), 1);", errors: [...clock, ...clock] },
    { name: "a let and a condition", code: "let now = new Date(); const year = [now.getFullYear(), (at ? new Date(at) : new Date()).getFullYear()];", errors: [...clock, ...clock] },
    { name: "UTC text", code: "const text = new Date(`${day}T00:00:00Z`).toLocaleDateString('en-US');", errors: format },
    { name: "server folder", filename: "src/lib/server/greeting.ts", code: "const hour = new Date().getHours();", errors: clock },
    { name: "start of the day", code: "const start = new Date(Date.now() - 7 * DAY_MS); start.setHours(0, 0, 0, 0);", errors: clock },
    { name: "a fallback to now", code: "const now = new Date(); const year = (row.submittedAt ?? now).getFullYear();", errors: clock },
    { name: "a default of now", code: "export function isFriday(now = new Date()) { return now.getDay() === 5; }", errors: clock },
    { name: "server action file", filename: "src/app/actions.ts", code: "'use server';\nconst text = new Date().toLocaleString('en-US');", errors: format },
    { name: "server-only import", filename: "src/lib/report.ts", code: "import 'server-only';\nconst text = at.toLocaleDateString('en-US');", errors: format },
    { name: "Worker", filename: "src/index.ts", code: "import { Hono } from 'hono';\nconst hour = new Date().getHours();", errors: clock },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-server-local-time"])).resolves.toBeGreaterThan(0);
});
