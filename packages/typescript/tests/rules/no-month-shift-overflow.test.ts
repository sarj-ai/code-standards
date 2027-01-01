import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-month-shift-overflow.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const local = [{ messageId: "overflow", data: { getDay: "getDate", setDay: "setDate" } }];
const utc = [{ messageId: "overflow", data: { getDay: "getUTCDate", setDay: "setUTCDate" } }];

ruleTester({ lang: "ts" }).run("no-month-shift-overflow", rule, withDefaults({ filename: "src/statement.ts" }, {
  valid: [
    { name: "the day is repaired afterwards", code: "const day = at.getDate(); at.setMonth(at.getMonth() - months); if (at.getDate() !== day) at.setDate(0);" },
    { name: "the day is chosen first", code: "const day = at.getUTCDate(); at.setUTCDate(1); at.setUTCMonth(at.getUTCMonth() + 1); at.setUTCDate(Math.min(day, lastDay(at)));" },
    { name: "a day argument", code: "at.setMonth(at.getMonth() + delta, 1); at.setUTCMonth(at.getUTCMonth() + 1, 0);" },
    { name: "an earlier day argument", code: "at.setFullYear(at.getFullYear(), at.getMonth(), 1); at.setMonth(at.getMonth() + 1);" },
    { name: "the first of a month", code: "const at = new Date(year, month, 1); at.setMonth(at.getMonth() + 1); const next = new Date(Date.UTC(year, month)); next.setUTCMonth(next.getUTCMonth() + 1);" },
    { name: "text of the first of a month", code: "const at = new Date(`${period}-01T00:00:00Z`); at.setUTCMonth(at.getUTCMonth() + 1); const other = utc(`${period}-01`); other.setUTCMonth(other.getUTCMonth() + 1);" },
    { name: "a copy of the first of a month", code: "const first = new Date(year, month, 1); const at = new Date(first.getTime()); at.setMonth(at.getMonth() + 1);" },
    { name: "a helper that returns the first of a month", code: "const at = startOfMonth(now); at.setMonth(at.getMonth() + 1); const other = dates.firstDayOfMonth(now); other.setMonth(other.getMonth() + 1);" },
    { name: "a date named after a month", code: "function next(viewMonth: Date) { const at = new Date(viewMonth); at.setMonth(at.getMonth() + 1); return at; }" },
    { name: "a month field or a default", code: "const at = new Date(props.month); at.setMonth(at.getMonth() + 1); const other = new Date(value ?? startOfMonth(now)); other.setMonth(other.getMonth() + 1);" },
    { name: "state that starts on the first of a month", code: "const [view, setView] = useState(() => new Date(year, index, 1)); const next = new Date(view); next.setMonth(next.getMonth() + 1);" },
    { name: "parts with a fixed day", code: "const dates = [new Date(at.getFullYear(), at.getMonth() + 1, 0), new Date(at.getFullYear(), at.getMonth() - 1, 1), new Date(at.getFullYear(), at.getMonth() + 1, Math.min(at.getDate(), last))];" },
    { name: "the same month", code: "const day = new Date(at.getFullYear(), at.getMonth(), at.getDate()); at.setMonth(at.getMonth()); at.setMonth(at.getMonth() + 1 - 1);" },
    { name: "whole years", code: "const YEAR = 12; at.setMonth(at.getMonth() + 12); at.setMonth(at.getMonth() - YEAR);" },
    { name: "a month from elsewhere", code: "const date = new Date(Date.UTC(clock.year, clock.month - 1, clock.day)); const copy = new Date(clock.year, clock.month - 1, at.getDate()); at.setMonth(index);" },
    { name: "only the month is read", code: "const label = names[(at.getMonth() + 1) % 12];" },
    { name: "another class called Date", code: "import { Date } from './calendar'; const at = new Date(now.getFullYear(), now.getMonth() - 1, now.getDate());" },
    { name: "parts repaired afterwards", code: "const next = new Date(at.getFullYear(), at.getMonth() + 1, at.getDate()); if (next.getDate() !== at.getDate()) next.setDate(0); const until = new Date(Date.UTC(at.getUTCFullYear(), at.getUTCMonth() + 1, at.getUTCDate())); if (until.getUTCDate() !== at.getUTCDate()) until.setUTCDate(0);" },
    { name: "a date in a property", code: "this.cursor.setDate(1); this.cursor.setMonth(this.cursor.getMonth() + 1); const day = row.at!.getDate(); row.at!.setMonth(row.at!.getMonth() + 1); if (row.at!.getDate() !== day) row.at!.setDate(0);" },
    { name: "a setter that is not a date's", code: "const today = new Date(); store.setMonth(today.getMonth() + 1);" },
    { name: "a product with whole years", code: "const YEAR = 12; at.setMonth(at.getMonth() + years * 12); at.setMonth(at.getMonth() - 2 * YEAR);" },
    { name: "an updater of state that starts on the first of a month", code: "const [view, setView] = useState(() => new Date(year, index, 1)); setView((shown) => { const next = new Date(shown); next.setMonth(next.getMonth() + 1); return next; });" },
    { name: "the first of a month assigned later", code: "let at: Date; at = new Date(year, month, 1); at.setMonth(at.getMonth() + 1);" },
    { name: "a day chosen inside the constructor", code: "const at = new Date(new Date().setDate(1)); at.setMonth(at.getMonth() + 1);" },
    { name: "test file", filename: "src/statement.test.ts", code: "at.setMonth(at.getMonth() - 1);" },
  ],
  invalid: [
    { name: "a window that starts months ago", code: "const from = new Date(now); from.setMonth(from.getMonth() - months);", errors: local },
    { name: "UTC", code: "const from = new Date(to); from.setUTCMonth(from.getUTCMonth() - PERIOD_MONTHS[period]);", errors: utc },
    { name: "a parameter", code: "function next(at: Date) { at.setMonth(1 + at.getMonth()); return at; }", errors: local },
    { name: "today under the name of a month", code: "const lastMonth = new Date(); lastMonth.setMonth(lastMonth.getMonth() - 1);", errors: local },
    { name: "parts of a date", code: "const from = new Date(to.getFullYear(), to.getMonth() - months, to.getDate());", errors: local },
    { name: "parts in constants", code: "const month = to.getUTCMonth() + 3; const day = to.getUTCDate(); const until = new Date(Date.UTC(to.getUTCFullYear(), month, day));", errors: utc },
    { name: "the same day as an argument", code: "at.setMonth(at.getMonth() + 1, at.getDate());", errors: local },
    { name: "moving the day does not choose it", code: "const end = new Date(start); end.setMonth(end.getMonth() + 1); end.setDate(end.getDate() - 1);", errors: local },
    { name: "the last day of a month", code: "const end = new Date(year, month, 0); end.setMonth(end.getMonth() + 1);", errors: local },
    { name: "text of a late day", code: "const end = new Date('2026-01-31'); end.setMonth(end.getMonth() + 1);", errors: local },
    { name: "day 1 set too late", code: "const next = new Date(); next.setMonth(next.getMonth() + 1); next.setDate(1);", errors: local },
    { name: "the last day of a month by name", code: "const at = endOfMonth(now); at.setMonth(at.getMonth() + 1); const lastMonth = clone(now); lastMonth.setMonth(lastMonth.getMonth() - 1);", errors: [...local, ...local] },
    { name: "the day before the same day", code: "const end = new Date(start.getFullYear(), start.getMonth() + 1, start.getDate() - 1);", errors: local },
    { name: "a month read from another date", code: "const from = new Date(to); from.setMonth(to.getMonth() - 1);", errors: local },
    { name: "assigned from itself", code: "let at = new Date(now); at = new Date(at); at = next(at); at.setMonth(at.getMonth() + 1);", errors: local },
    { name: "a wrapped date", code: "(at as Date).setMonth((at as Date).getMonth() + 1);", errors: local },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-month-shift-overflow"])).resolves.toBeGreaterThan(0);
});
