import { join } from "node:path";

import rule from "../../src/rules/no-utc-date-as-today.js";
import { FIXTURES, ruleTester } from "./_tester.js";

type Case = readonly [name: string, code: string];

const TODAY = "new Date().toISOString().slice(0, 10)";
const row = (day: string): string => `const row = { day: ${day} };`;
const shifted = (shift: string): string => row(`new Date(Date.now() ${shift}).toISOString().slice(0, 10)`);
const followed = (setup: string, day: string): string => `${setup} ${row(day)}`;

const aliases = (value: string, count: number): string =>
  [`const a1 = ${value};`, ...Array.from({ length: count - 1 }, (_, index) => `const a${String(index + 2)} = a${String(index + 1)};`)].join(" ");

const SOURCES: readonly Case[] = [
  ["slice", row(TODAY)],
  ["substring", row("new Date().toISOString().substring(0, 10)")],
  ["a named length", followed("const LENGTH = 10;", "new Date().toISOString().slice(0, LENGTH)")],
  ["the part before T", row('new Date().toISOString().split("T")[0]')],
  ["the part before T with a limit", row('new Date().toISOString().split("T", 1)[0]')],
  ["the part before T with a fallback", row('new Date().toISOString().split("T")[0] ?? ""')],
  ["constants on the way", followed('const now = new Date(); const iso = now.toISOString(); ', "iso.slice(0, 10)")],
  ["another part of the same ISO string", followed("const iso = new Date().toISOString(); const month = iso.slice(5, 7);", "iso.slice(0, 10)")],
  ["several constants on the way", followed(aliases("new Date()", 4), "a4.toISOString().slice(0, 10)")],
  ["assertions on the way", row('((new Date() as Date).toISOString()!.split("T") as string[])[0]!')],
  ["Date.now", row("new Date(Date.now()).toISOString().slice(0, 10)")],
  ["a copy", followed("const now = new Date();", "new Date(now).toISOString().slice(0, 10)")],
  ["getTime", followed("const now = new Date();", "new Date(now.getTime()).toISOString().slice(0, 10)")],
  ["other uses of the date", followed("const now = new Date(); send(now); const hour = now.getHours();", "now.toISOString().slice(0, 10)")],
  ["a default parameter", "const f = (now: Date = new Date()) => ({ day: now.toISOString().slice(0, 10) });"],
  ["a destructured default parameter", "const f = ({ now = new Date() }) => ({ day: now.toISOString().slice(0, 10) });"],
  ["a fallback date", row("(context.now ?? new Date()).toISOString().slice(0, 10)")],
  ["a default from a destructured option", "const { now = new Date() } = options; const row = { day: now.toISOString().slice(0, 10) };"],
];

const OTHER_SOURCES: readonly Case[] = [
  ["a named zone", row('new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Riyadh" }).format(new Date())')],
  ["today moved as a UTC date", followed('const today = DAY.format(new Date());', "new Date(Date.parse(today) - 86_400_000).toISOString().slice(0, 10)")],
  ["the whole timestamp", row("new Date().toISOString()")],
  ["the day in JSON", followed("log(at.toISOString());", "new Date().toJSON().slice(0, 10)")],
  ["another date text", followed("log(at.toISOString());", "new Date().toString().slice(0, 10)")],
  ["the first match of T", row('new Date().toISOString().match("T")[0]')],
  ["the month", row("new Date().toISOString().slice(0, 7)")],
  ["the time", row("new Date().toISOString().slice(11, 16)")],
  ["everything from the start", row("new Date().toISOString().slice(0)")],
  ["another start", row("new Date().toISOString().slice(2, 10)")],
  ["another string method", row("new Date().toISOString().padEnd(0, 10)")],
  ["the time after T", row('new Date().toISOString().split("T")[1]')],
  ["the first by a name", row('new Date().toISOString().split("T").first')],
  ["another separator", row('new Date().toISOString().split("-")[0]')],
  ["the first of another list", "const [first] = rows; const row = { first, second: rows[0] };"],
  ["a given date", "const f = (at: Date) => ({ day: at.toISOString().slice(0, 10) });"],
  ["a given date with a default from data", "const f = (at = other) => ({ day: at.toISOString().slice(0, 10) });"],
  ["a default parameter that changes", "const f = (now = new Date()) => { now = riyadh(now); return { day: now.toISOString().slice(0, 10) }; };"],
  ["a default parameter with a shift", "const f = (now = new Date()) => ({ day: new Date(now.getTime() + 10_800_000).toISOString().slice(0, 10) });"],
  ["a default ISO string", "const f = (now = new Date().toISOString()) => ({ day: now.slice(0, 10) });"],
  ["a default parameter that is a day back", "const f = (at = new Date(Date.now() - 86_400_000)) => ({ day: at.toISOString().slice(0, 10) });"],
  ["the time of the same ISO string", followed("const iso = new Date().toISOString(); const time = iso.slice(11, 16);", "iso.slice(0, 10)")],
  ["the time by substring", followed("const iso = new Date().toISOString(); const time = iso.substring(11, 19);", "iso.slice(0, 10)")],
  ["a fallback to another date", row("(context.now ?? other).toISOString().slice(0, 10)")],
  ["a date from data", row("new Date(item.createdAt).toISOString().slice(0, 10)")],
  ["a parsed date", row('new Date(Date.parse("2026-01-01")).toISOString().slice(0, 10)')],
  ["a date in parts", row("new Date(Date.UTC(2026, 0, 1)).toISOString().slice(0, 10)")],
  ["a date with several arguments", row("new Date(Date.now(), 0).toISOString().slice(0, 10)")],
  ["a date that can change", followed("let now = new Date(); now = riyadh(now);", "now.toISOString().slice(0, 10)")],
  ["another Date", `import { Date } from "./clock"; ${row(TODAY)}`],
  ["another now", row("new Date(clock.now()).toISOString().slice(0, 10)")],
  ["another class", row("new Moment().toISOString().slice(0, 10)")],
  ["an imported offset", `import { OFFSET } from "./zone"; ${shifted("+ OFFSET")}`],
  ["three hours", shifted("+ 3 * 60 * 60 * 1000")],
  ["three hours in a constant", `const HOUR = 3_600_000; ${shifted("+ 3 * HOUR")}`],
  ["three hours on the left", row("new Date(10_800_000 + Date.now()).toISOString().slice(0, 10)")],
  ["three hours and a day", shifted("+ 10_800_000 - 86_400_000")],
  ["a part of a day", shifted("+ 0.125 * 86_400_000")],
  ["an unknown number of days", `const f = (days: number) => { ${shifted("+ days * 86_400_000")} return row; };`],
  ["a counter of days", `for (let i = 6; i >= 0; i--) { ${shifted("- i * 86_400_000")} }`],
  ["two days back", shifted("- 2 * 86_400_000")],
  ["seven days ahead", shifted("+ 7 * 86_400_000")],
  ["eight days ahead", shifted("+ 8 * 86_400_000")],
  ["now under a day", row("new Date(86_400_000 - Date.now()).toISOString().slice(0, 10)")],
  ["now times a day", row("new Date(Date.now() * 1).toISOString().slice(0, 10)")],
  ["now times the length of a day", row("new Date(Date.now() * 86_400_000).toISOString().slice(0, 10)")],
  ["the month as a timestamp", row("new Date(new Date().getMonth()).toISOString().slice(0, 10)")],
  ["a day by division", `const DAY = 86_400_000; ${shifted("- DAY / 1")}`],
  ["a date behind too many constants", followed(aliases("new Date()", 9), "a9.toISOString().slice(0, 10)")],
  ["a date inside too many dates", row(`${"new Date(".repeat(10)}Date.now()${")".repeat(10)}.toISOString().slice(0, 10)`)],
  ["a day of too many factors", followed("const ONE = 1;", `new Date(Date.now() - 86_400_000 * ONE${" * ONE".repeat(9)}).toISOString().slice(0, 10)`)],
  ["now with a minus sign", followed("const now = new Date();", "new Date(-now).toISOString().slice(0, 10)")],
  ["the offset of the zone", followed("const now = new Date();", "new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 10)")],
  ["setHours", followed("const d = new Date(); d.setHours(d.getHours() + 3);", "d.toISOString().slice(0, 10)")],
  ["setUTCDate", followed("const d = new Date(); d.setUTCDate(d.getUTCDate() - 7);", "d.toISOString().slice(0, 10)")],
  ["setHours on the copied date", followed("const a = new Date(); a.setHours(a.getHours() + 3); const b = new Date(a);", "b.toISOString().slice(0, 10)")],
  ["setHours before getTime", followed("const a = new Date(); a.setHours(a.getHours() + 3);", "new Date(a.getTime()).toISOString().slice(0, 10)")],
];

const DATE_USES: readonly Case[] = [
  ["a sentence that names an offset", `const text = \`Today is \${${TODAY}}. The caller is in Riyadh (UTC+3).\`;`],
  ["a field beside an offset", `const row = { day: ${TODAY}, timeZone: "Asia/Riyadh (UTC +3)" };`],
  ["a line under a comment about an offset", `// Riyadh is UTC+3.\nconst row = { day: ${TODAY} };`],
  ["a sentence", `const prompt = \`Today is \${${TODAY}}.\`;`],
  ["a sentence through a constant", `const today = ${TODAY}; const prompt = \`Today's date: \${today}\`;`],
  ["a sentence in Arabic", `const prompt = \`تاريخ اليوم: \${${TODAY}}. استخدمه\`;`],
  ["a sentence that names a file later", `const prompt = \`Today is \${${TODAY}}, see notes.md\`;`],
  ["a sentence with a lower case where", `const prompt = \`where we are on \${${TODAY}}\`;`],
  ["a period with a default parameter", `const period = (from: string, today: string = ${TODAY}) => \`\${from} to \${today}\`;`],
  ["a sentence through a function", `const f = () => write("Omar", ${TODAY}); function write(name: string, today: string) { return \`\${name}, today is \${today}\`; }`],
  ["a sentence with a full stop", `const prompt = \`Today is \${${TODAY}}. Use it.\`;`],
  ["a field beside another zone", `const row = { day: ${TODAY}, zone: "Riyadh" };`],
  ["a day compared with a fallback", `const late = (item.due ?? "") < ${TODAY};`],
  ["a field named like data", `const row = { dataDay: ${TODAY} };`],
  ["a field in short form", `const today = ${TODAY}; const row = { today };`],
  ["a field and the length of the day", `const day = ${TODAY}; const row = { day, size: day.length };`],
  ["a field and a midnight in Riyadh", `const day = ${TODAY}; const row = { day, start: \`\${day}T00:00:00+03:00\` };`],
  ["a field among many uses", `const day = ${TODAY}; ${"log(day); ".repeat(12)}const row = { day };`],
  ["a field with a choice", `const today = ${TODAY}; const row = { date: late ? other : today };`],
  ["a field that holds a list", `const row = { dates: [${TODAY}] };`],
  ["a field with a fallback", `const row = { date: wanted ?? ${TODAY} };`],
  ["a field through a variable that never changes", `let day = ${TODAY}; const row = { day };`],
  ["a state default", `const [day, setDay] = useState(${TODAY});`],
  ["a state default from a function", `const [day, setDay] = useState(() => ${TODAY});`],
  ["a state that is only set", `const [, setDay] = useState(${TODAY});`],
  ["a state default with a fallback", `const [day, setDay] = useState(initial?.day ?? ${TODAY});`],
  ["a state that is not destructured", `const state = useState(${TODAY});`],
  ["an earlier day", `const late = item.due < ${TODAY};`],
  ["an earlier or equal day", `const due = item.start <= ${TODAY};`],
  ["a later day", `const today = ${TODAY}; const open = item.end > today;`],
  ["a later or equal day", `const today = ${TODAY}; const open = today >= item.start;`],
  ["a file and a field", `const day = ${TODAY}; const name = \`calls-\${day}.csv\`; const row = { day };`],
  ["letters of utc in the field", `const row = { outcome: ${TODAY} };`],
  ["letters of UTC in the constant", `const OUTCOME = { day: ${TODAY} };`],
  ["utc in a sibling field", `const row = { utcOffset: 0, day: ${TODAY} };`],
  ["a field that only ends like a key", `const row = { paid: ${TODAY} };`],
  ["a comment about something else", `// The day of the report.\n${row(TODAY)}`],
  ["a utc comment two lines above", `// Stored in UTC.\n\n${row(TODAY)}`],
  ["a utc comment below", `${row(TODAY)}\n// Stored in UTC.`],
  ["the word date in the same call", `const [day, setDay] = useState(${TODAY}, z.date());`],
];

const JSX_DATE_USES: readonly Case[] = [
  ["an attribute", `const x = <input min={${TODAY}} type="date" />;`],
  ["an attribute through a constant", `const today = ${TODAY}; const x = <Calendar today={today} />;`],
];

const OTHER_USES: readonly Case[] = [
  ["an unused constant", `const day = ${TODAY};`],
  ["a returned day", `const f = () => { return ${TODAY}; };`],
  ["a returned day in short form", `const f = () => ${TODAY};`],
  ["an argument", `track(${TODAY});`],
  ["a list as an argument", `query(sql, [${TODAY}]);`],
  ["an argument through a constant", `const day = ${TODAY}; claim("rejected", day);`],
  ["an argument of a function that ignores it", `track("x", ${TODAY}); function track(name: string, day: string) { return { name }; }`],
  ["an argument of a function that looks it up", `const day = ${TODAY}; const row = { day, n: count(day) }; function count(on: string) { return items.filter((item) => item.day === on); }`],
  ["an argument after the parameters", `track(${TODAY}, 1); function track() { return {}; }`],
  ["a function that calls itself", `walk(${TODAY}); function walk(day: string): void { ${"walk(day); ".repeat(12)} }`],
  ["a value bound to SQL", `db.prepare("SELECT 1 FROM t WHERE due < ?").bind(${TODAY});`],
  ["a selected day", `const sql = \`SELECT \${${TODAY}} AS day\`;`],
  ["a deletion", `const sql = \`DELETE FROM t RETURNING \${${TODAY}} \`;`],
  ["a condition in SQL", `const sql = \` WHERE due < \${${TODAY}} \`;`],
  ["an insertion", `const sql = \` INSERT INTO t \${${TODAY}} \`;`],
  ["an update", `const sql = \` UPDATE t SET day = \${${TODAY}} \`;`],
  ["inserted values", `const sql = \` VALUES (\${${TODAY}}) \`;`],
  ["a day behind too many constants", `${aliases(TODAY, 9)} const row = { day: a9 };`],
  ["tagged SQL", `const q = sql\`delete from t where due < \${${TODAY}} \`;`],
  ["an assigned field", `row.day = ${TODAY};`],
  ["a variable that changes", `let day = ${TODAY}; day = other; const row = { day };`],
  ["a list in a constant", `const parts = ["report", ${TODAY}]; const name = parts.join("-");`],
  ["a returned fallback", `const f = (wanted?: string) => { return wanted ?? ${TODAY}; };`],
  ["a condition", `const row = { on: ${TODAY} ? 1 : 2 };`],
  ["a negation", `const row = { off: !${TODAY} };`],
  ["a state of another library", `const [day] = useStore(${TODAY});`],
  ["another operator", `const x = ${TODAY} - other;`],
  ["a stamp without dashes", `const stamp = ${TODAY}.replaceAll("-", ""); const row = { stamp };`],
  ["a file name", `const row = { file: \`calls-\${${TODAY}}.csv\` };`],
  ["a file name with words", `const row = { file: \`Calls of \${${TODAY}}.csv\` };`],
  ["a file name with words and a number", `const row = { file: \`Calls of \${${TODAY}}-\${id}.xlsx\` };`],
  ["a file name in a header", `const day = ${TODAY}; const h = { "Content-Disposition": \`attachment; filename="calls-\${day}.csv"\` };`],
  ["a key", `const row = { usage: \`usage:\${${TODAY}}\` };`],
  ["a path", `const row = { target: \`logs/\${${TODAY}}/all\` };`],
  ["an id inside a sentence", `const text = \`The run run-\${${TODAY}} failed\`;`],
  ["an id that goes on in a sentence", `const text = \`The run \${${TODAY}}-\${id} failed\`;`],
  ["spaces without words", `const text = \`\${from} - \${${TODAY}}\`;`],
  ["one letter", `const text = \`\${from} x \${${TODAY}}\`;`],
  ["words without spaces", `const text = \`Today:\${${TODAY}}\`;`],
  ["a field for a key", `const row = { dayKey: ${TODAY} };`],
  ["a field for an id", `const row = { id: ${TODAY} };`],
  ["a field named key", `const row = { key: ${TODAY} };`],
  ["a field for a key in snake case", `const row = { day_key: ${TODAY} };`],
  ["the field for the last change of a page in Next.js", `const entry = { lastModified: ${TODAY} };`],
  ["a field for the last change of a page", `const lastmod = ${TODAY}; const entry = { lastmod };`],
  ["a computed field", `const day = ${TODAY}; const row = { [day]: 1 };`],
  ["a default in a pattern", `const { day = other, [${TODAY}]: x } = row;`],
  ["the same day", `const today = ${TODAY}; const row = { today, isToday: item.day === today };`],
  ["another day", `const today = ${TODAY}; const row = { today, isPast: item.day !== today };`],
  ["the same day by loose equality", `const today = ${TODAY}; const row = { today, isToday: item.day == today };`],
  ["another day by loose equality", `const today = ${TODAY}; const row = { today, isPast: item.day != today };`],
  ["the start of a timestamp", `const today = ${TODAY}; const row = { today, on: item.at.startsWith(today) };`],
  ["the place in a list", `const today = ${TODAY}; const row = { today, column: days.indexOf(today) };`],
  ["a removed key", `const today = ${TODAY}; const row = { today, gone: sent.delete(today) };`],
  ["a day cut by an optional chain", `const today = ${TODAY}; const row = { today, on: item.at?.slice(0, 10) <= today };`],
  ["a day cut by an optional chain with a fallback", `const today = ${TODAY}; const row = { today, on: (item.at?.slice(0, 10) ?? "") <= today };`],
  ["a day cut by an optional chain in a constant", `const today = ${TODAY}; const day = item.at?.slice(0, 10); const row = { today, on: day <= today };`],
  ["the same day in a state", `const [today] = useState(() => ${TODAY}); const row = { today, on: items.filter((item) => item.day === today) };`],
  ["a day cut from data", `const today = ${TODAY}; const row = { today, on: item.at.slice(0, 10) <= today };`],
  ["a day split from data", `const today = ${TODAY}; const row = { today, on: today > item.at.split("T")[0] };`],
  ["a day cut from data in a constant", `const today = ${TODAY}; const day = item.at.slice(0, 10); const on = day < today;`],
  ["a lookup", `const day = ${TODAY}; const row = { day, count: counts.get(day) ?? 0 };`],
  ["a lookup by index", `const day = ${TODAY}; const row = { day, count: counts[day] };`],
  ["a member of a set", `const day = ${TODAY}; const row = { day, sent: sent.has(day) };`],
  ["a member of a list", `const day = ${TODAY}; const row = { day, sent: sent.includes(day) };`],
  ["a UTC midnight", `const day = ${TODAY}; const row = { day, start: \`\${day}T00:00:00Z\` };`],
  ["the length of the day", `const day = ${TODAY}; const size = day.length;`],
  ["utc in the constant", `const utcToday = ${TODAY}; const row = { day: utcToday };`],
  ["utc in the sentence", `const prompt = \`Today is \${${TODAY}} (UTC).\`;`],
  ["utc before the day in the sentence", `const prompt = \`Today in UTC is \${${TODAY}}.\`;`],
  ["utc in the field beside it", `const row = { from: ${TODAY}, timezone: "UTC" };`],
  ["utc at the end of the constant", `const TODAY_UTC = ${TODAY}; const row = { day: TODAY_UTC };`],
  ["utc in the field", `const row = { utcDay: ${TODAY} };`],
  ["utc in the field through a constant", `const day = ${TODAY}; const row = { day, dayUTC: day };`],
  ["utc in the function", `function utcRow() { return { day: ${TODAY} }; }`],
  ["utc in the arrow function", `const rowUtc = () => ({ day: ${TODAY} });`],
  ["utc in the method", `class Clock { utcRow() { return { day: ${TODAY} }; } }`],
  ["utc in the constant for now", "const utcNow = new Date(); const row = { day: utcNow.toISOString().slice(0, 10) };"],
  ["a utc comment above", `// The provider counts days in UTC.\n${row(TODAY)}`],
  ["a utc comment on the line", `${row(TODAY)} // utc on purpose`],
  ["a constant that refers to itself", `const day = on ? day : ${TODAY};`],
];

const JSX_OTHER_USES: readonly Case[] = [
  ["text of an element", `const x = <li>{${TODAY}}</li>;`],
  ["a key of an element", `const x = <li key={${TODAY}} />;`],
  ["a test id", `const x = <li data-testid={${TODAY}} />;`],
];

const FORMAT = 'new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Riyadh", year: "numeric", month: "2-digit", day: "2-digit" })';
const todayMessage = (now: string): string =>
  `This is today's date in UTC: from 00:00 to 03:00 in Riyadh it is still yesterday's date. Name the zone: \`${FORMAT}.format(${now})\`. ` +
  'If you mean UTC, write `timeZone: "UTC"`.';
const movedMessage = (shift: string, now = "new Date()"): string =>
  "This date is counted from today in UTC: from 00:00 to 03:00 in Riyadh it is a day behind. " +
  `Get today's date first: \`const today = ${FORMAT}.format(${now})\`. ` +
  `Then move it: \`new Date(Date.parse(today) ${shift}).toISOString().slice(0, 10)\`. ` +
  'If you mean UTC, write `timeZone: "UTC"`.';

const MOVED: readonly (readonly [name: string, code: string, shift: string, now?: string])[] = [
  ["a day back", shifted("- 86_400_000"), "- 86_400_000"],
  ["a day ahead", shifted("+ 86_400_000"), "+ 86_400_000"],
  ["a product of numbers", shifted("- 24 * 60 * 60 * 1000"), "- 86_400_000"],
  ["constants for the day", `const HOUR = 3_600_000; const DAY_MS = 24 * HOUR; ${shifted("- DAY_MS")}`, "- 86_400_000"],
  ["a date minus a day", followed("const now = new Date();", "new Date(now - 86_400_000).toISOString().slice(0, 10)"), "- 86_400_000", "now"],
  ["a day before a default parameter", "const f = (now: Date = new Date()) => ({ day: new Date(now.getTime() - 86_400_000).toISOString().slice(0, 10) });", "- 86_400_000", "now"],
  ["a day before a fallback date", row("new Date((context.now ?? new Date()).getTime() - 86_400_000).toISOString().slice(0, 10)"), "- 86_400_000", "context.now ?? new Date()"],
  ["a day before in constants", followed("const now = new Date(); const before = now.getTime() - 86_400_000; const yesterday = new Date(before);", "yesterday.toISOString().slice(0, 10)"), "- 86_400_000", "now"],
];

const EXCLUDED: readonly Case[] = [
  ["a test", "src/clock.test.ts"],
  ["a story", "src/clock.stories.tsx"],
  ["a script", "scripts/clock.ts"],
  ["a generated file", "src/generated/clock.ts"],
  ["a folder of seeds", "src/seed/clock.ts"],
  ["a seed file", "src/seed-claims.ts"],
  ["a mock file", "src/mockCalls.ts"],
  ["a fixture file", "src/claims.fixtures.ts"],
];

const valid = ([name, code]: Case) => ({ name, code });
const invalid = ([name, code]: Case) => ({ name, code, errors: [{ messageId: "today" }] });

ruleTester({ cwd: FIXTURES }).run("no-utc-date-as-today", rule, {
  valid: [
    ...[...OTHER_SOURCES, ...OTHER_USES].map(valid),
    ...EXCLUDED.map(([name, path]) => ({ name, code: row(TODAY), filename: join(FIXTURES, path) })),
  ],
  invalid: [
    ...[...SOURCES, ...DATE_USES].map(invalid),
    ...MOVED.map(([name, code, shift, now]) => ({ name, code, errors: [{ message: movedMessage(shift, now) }] })),
    { name: "a file with seed at the end of a word", code: row(TODAY), filename: join(FIXTURES, "src/linseed.ts"), errors: [{ message: todayMessage("new Date()") }] },
    { name: "the date in the message", code: followed("const now = new Date();", "now.toISOString().slice(0, 10)"), errors: [{ message: todayMessage("now") }] },
    {
      name: "today and yesterday",
      code: `const today = ${TODAY}; const yesterday = new Date(Date.now() - 86_400_000).toISOString().slice(0, 10); const row = { date: late ? yesterday : today };`,
      errors: [{ messageId: "today", column: 15 }, { messageId: "moved" }],
    },
  ],
});

ruleTester({ lang: "tsx", cwd: FIXTURES }).run("no-utc-date-as-today in JSX", rule, {
  valid: JSX_OTHER_USES.map(valid),
  invalid: JSX_DATE_USES.map(invalid),
});
