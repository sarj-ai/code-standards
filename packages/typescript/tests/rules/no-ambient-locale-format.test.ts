import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-ambient-locale-format.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const FORMAT = "value.toLocaleString();";

function error(name: string) {
  return { messageId: "noAmbientLocaleFormat", data: { name } };
}

ruleTester({ lang: "tsx" }).run("no-ambient-locale-format", rule, {
  valid: [
    { name: "explicit locale", code: 'value.toLocaleString("en-US");' },
    { name: "explicit locale with options", code: 'date.toLocaleTimeString("en-GB", { hour: "2-digit" });' },
    { name: "locale list", code: 'date.toLocaleDateString(["ar-SA", "en-US"]);' },
    { name: "locale variable", code: "date.toLocaleDateString(locale, options);" },
    { name: "locale from a call", code: "date.toLocaleDateString(useLocale());" },
    { name: "spread arguments", code: "date.toLocaleDateString(...args);" },
    { name: "library preset in the first argument", code: "dateTime.toLocaleString(DateTime.DATE_MED);" },
    { name: "shadowed undefined", code: "function show(undefined: string) { return date.toLocaleString(undefined); }" },
    { name: "method reference", code: "const format = value.toLocaleString;" },
    { name: "other locale method", code: "name.toLocaleLowerCase();" },
    { name: "Intl formatter with a locale", code: 'new Intl.NumberFormat("en-US").format(value);' },
    { name: "Intl formatter with a locale variable", code: "new Intl.DateTimeFormat(locale, options).format(date);" },
    { name: "time zone read", code: "const zone = new Intl.DateTimeFormat().resolvedOptions().timeZone;" },
    { name: "time zone read without new", code: "const { timeZone } = Intl.DateTimeFormat().resolvedOptions();" },
    { name: "time zone read through a variable", code: "const formatter = new Intl.DateTimeFormat(undefined); use(formatter.resolvedOptions().timeZone);" },
    { name: "time zone validation", code: "try { new Intl.DateTimeFormat(undefined, { timeZone }); } catch { reject(); }" },
    { name: "collator produces no text", code: "names.sort(new Intl.Collator().compare);" },
    { name: "supported locales", code: 'Intl.DateTimeFormat.supportedLocalesOf(["ar"]);' },
    { name: "shadowed Intl", code: 'import { Intl } from "./intl"; new Intl.DateTimeFormat().format(date);' },
    { name: "Intl of another object", code: "polyfill.Intl.DateTimeFormat().format(date);" },
    { name: "class with its own method", code: "class Money { toLocaleString() { return this.text; } } export const label = new Money().toLocaleString();" },
    { name: "object with its own method", code: "const money = { toLocaleString: () => text }; money.toLocaleString();" },
    { name: "test file", filename: "src/view.test.tsx", code: FORMAT },
    { name: "story file", filename: "src/view.stories.tsx", code: FORMAT },
    { name: "script", filename: "scripts/report.tsx", code: FORMAT },
    { name: "generated file", filename: "src/view.tsx", code: `// @generated\n${FORMAT}` },
    { name: "module without a frontend framework", filename: "src/report.ts", code: FORMAT, languageOptions: { parserOptions: { lang: "ts" } } },
  ],
  invalid: [
    { name: "date and time", code: "new Date(at).toLocaleString();", errors: [error("toLocaleString")] },
    { name: "date", code: "at.toLocaleDateString();", errors: [error("toLocaleDateString")] },
    { name: "time", code: "at.toLocaleTimeString();", errors: [error("toLocaleTimeString")] },
    { name: "number in JSX", code: "const view = <b>{Math.round(count).toLocaleString()}</b>;", errors: [error("toLocaleString")] },
    { name: "BigInt and array", code: "12345n.toLocaleString(); [1234, at].toLocaleString();", errors: [error("toLocaleString"), error("toLocaleString")] },
    { name: "optional call", code: 'count?.toLocaleString() ?? "none";', errors: [error("toLocaleString")] },
    { name: "computed name", code: 'at["toLocaleDateString"]();', errors: [error("toLocaleDateString")] },
    { name: "undefined with options", code: 'at.toLocaleDateString(undefined, { timeZone: "UTC" });', errors: [error("toLocaleDateString")] },
    { name: "empty locale list", code: 'at.toLocaleTimeString([], { hour: "numeric" });', errors: [error("toLocaleTimeString")] },
    { name: "default is no locale", code: 'at.toLocaleString("default", { month: "short" });', errors: [error("toLocaleString")] },
    { name: "own method of another name", code: "const labels = { toLocaleString: format }; at.toLocaleDateString();", errors: [error("toLocaleDateString")] },
    { name: "destructured name is not an own method", code: "const { toLocaleString } = Number.prototype; at.toLocaleString();", errors: [error("toLocaleString")] },
    { name: "Intl formatter used at once", code: "new Intl.DateTimeFormat(undefined, options).format(at);", errors: [error("Intl.DateTimeFormat")] },
    { name: "Intl formatter without new", code: "Intl.NumberFormat().format(count);", errors: [error("Intl.NumberFormat")] },
    { name: "Intl formatter on the global object", code: "new window.Intl.ListFormat().format(names);", errors: [error("Intl.ListFormat")] },
    { name: "stored formatter that formats", code: "const time = new Intl.DateTimeFormat(undefined, options); time.resolvedOptions(); time.format(at);", errors: [error("Intl.DateTimeFormat")] },
    { name: "exported formatter", code: "export const TIME = new Intl.DateTimeFormat(undefined, options);", errors: [error("Intl.DateTimeFormat")] },
    { name: "formatter handed on", code: "cache.set(key, new Intl.DateTimeFormat());", errors: [error("Intl.DateTimeFormat")] },
    { name: "frontend module without JSX", filename: "src/format.ts", code: `import { cache } from "react"; ${FORMAT}`, languageOptions: { parserOptions: { lang: "ts" } }, errors: [error("toLocaleString")] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-ambient-locale-format"])).resolves.toBeGreaterThan(0);
});
