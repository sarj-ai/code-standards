import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-ambient-locale-format.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const FORMAT = "value.toLocaleString();";

function error(name: string) {
  return { messageId: "noAmbientLocaleFormat", data: { name } };
}

function calendarError(name: string) {
  return { messageId: "ambientCalendar", data: { name } };
}

function caseError(name: "toLocaleLowerCase" | "toLocaleUpperCase") {
  return {
    messageId: "ambientLocaleCase",
    data: { name, replacement: name === "toLocaleLowerCase" ? "toLowerCase" : "toUpperCase" },
  };
}

ruleTester({ lang: "tsx" }).run("no-ambient-locale-format", rule, {
  valid: [
    { name: "explicit locale", code: 'value.toLocaleString("en-US");' },
    { name: "explicit locale with options", code: 'date.toLocaleTimeString("en-GB", { hour: "2-digit" });' },
    { name: "locale list", code: 'date.toLocaleDateString(["en-US", "ar-SA"]);' },
    { name: "Saudi date with a calendar in the locale", code: 'at.toLocaleDateString("ar-SA-u-nu-latn-ca-gregory"); at.toLocaleDateString("ar-SA-u-ca-islamic-umalqura");' },
    { name: "Saudi date with a calendar option", code: 'at.toLocaleDateString("ar-SA", { calendar: "gregory", dateStyle: "medium" });' },
    { name: "Arabic of another country or none", code: 'at.toLocaleDateString("ar-EG"); at.toLocaleDateString("ar"); new Intl.DateTimeFormat("en-SA").format(at);' },
    { name: "Saudi number", code: 'count.toLocaleString("ar-SA"); price.toLocaleString("ar-SA", { maximumFractionDigits: 0 }); new Intl.NumberFormat("ar-SA").format(count);' },
    { name: "Saudi clock time", code: 'at.toLocaleTimeString("ar-SA"); new Date(at).toLocaleString("ar-SA", { timeStyle: "short" }); new Intl.DateTimeFormat("ar-SA", { hour: "2-digit", minute: "2-digit", timeZone }).format(at);' },
    { name: "Saudi weekday", code: 'at.toLocaleDateString("ar-SA", { weekday: "long" });' },
    { name: "options out of sight", code: 'at.toLocaleDateString("ar-SA", options); new Intl.DateTimeFormat("ar-SA", { day: "numeric", ...options }).format(at);' },
    { name: "Saudi date whose options are changed later", code: 'const options = { day: "numeric" }; options.calendar = "gregory"; at.toLocaleDateString("ar-SA", options); const more = { day: "numeric" }; Object.assign(more, shared); at.toLocaleDateString("ar-SA", more);' },
    { name: "Saudi locale only read for its zone", code: 'const zone = new Intl.DateTimeFormat("ar-SA").resolvedOptions().timeZone;' },
    { name: "Saudi date of a class with its own method", code: 'const hijri = { toLocaleDateString: () => text }; hijri.toLocaleDateString("ar-SA");' },
    { name: "Saudi locale table with calendar in tag", code: 'const LOCALE = { ar: "ar-SA-u-ca-gregory-nu-latn", en: "en-GB" } as const; new Intl.DateTimeFormat(LOCALE[lang], { day: "2-digit", month: "short" }).format(at);' },
    { name: "Saudi locale table English entry", code: 'const LOCALE = { ar: "ar-SA-u-nu-latn", en: "en-GB" } as const; new Intl.DateTimeFormat(LOCALE.en, { day: "2-digit", month: "short" }).format(at);' },
    { name: "Saudi locale table clock time only", code: 'const LOCALE = { ar: "ar-SA-u-nu-latn", en: "en-GB" } as const; new Intl.DateTimeFormat(LOCALE[lang], { hour: "2-digit", minute: "2-digit" }).format(at);' },
    { name: "Saudi locale table overridden by later key", code: 'const BASE = { ar: "ar-SA" } as const; const LOCALE = { ...BASE, ar: "ar-SA-u-ca-gregory", en: "en-GB" } as const; new Intl.DateTimeFormat(LOCALE[lang], { month: "short" }).format(at);' },
    { name: "Saudi locale table overridden by later spread", code: 'const OLD = { ar: "ar-SA" } as const; const OVERRIDE = { ar: "ar-SA-u-ca-gregory" } as const; const LOCALE = { ...OLD, ...OVERRIDE } as const; new Intl.DateTimeFormat(LOCALE.ar, { month: "short" }).format(at);' },
    { name: "Saudi locale table with trailing unknown spread", code: 'function show(at: Date, lang: string, overrides: Record<string, string>) { const LOCALE = { ar: "ar-SA", ...overrides }; return new Intl.DateTimeFormat(LOCALE[lang], { month: "short" }).format(at); }' },
    { name: "Saudi locale table with nested unknown spread or trailing computed key", code: 'function a(at: Date, lang: string, overrides: Record<string, string>) { const PATCH = { ...overrides, en: "en-GB" }; const LOCALE = { ar: "ar-SA", ...PATCH }; return new Intl.DateTimeFormat(LOCALE[lang], { month: "short" }).format(at); } function b(at: Date, overrideKey: string) { const LOCALE = { ar: "ar-SA", [overrideKey]: "ar-SA-u-ca-gregory" }; return at.toLocaleDateString(LOCALE.ar); }' },
    { name: "two-hop constant key and narrowed let binding", code: 'const EN = "en"; const key = EN; const LOCALE = { ar: "ar-SA", en: "en-GB" } as const; at.toLocaleDateString(LOCALE[key]); function show(at: Date, locale: "ar-SA" | "en-GB") { let loc = locale; if (loc === "ar-SA") return ""; return at.toLocaleDateString(loc); }' },
    { name: "numeric object key and string array index selecting safe entry", code: 'const OBJ = { 0: "ar-SA", 1: "en-GB" } as const; const ARR = ["ar-SA", "en-GB"] as const; at.toLocaleDateString(OBJ[1]); at.toLocaleDateString(ARR["1"]);' },
    { name: "narrowed lookup key in table and array", code: 'const LOCALE = { ar: "ar-SA", en: "en-GB" } as const; function show(at: Date, lang: "ar" | "en") { if (lang === "ar") return at.toLocaleDateString(LOCALE[lang], { calendar: "gregory" }); return at.toLocaleDateString(LOCALE[lang]); }' },
    { name: "mutated locale table", code: 'const LOCALE: Record<string, string> = { ar: "ar-SA", en: "en-GB" }; LOCALE.ar = "ar-SA-u-ca-gregory"; new Intl.DateTimeFormat(LOCALE[lang], { month: "short" }).format(at);' },
    { name: "mutated locale array", code: 'const LOCALES = ["ar-SA", "en-GB"]; LOCALES.splice(0, 1, "ar-SA-u-ca-gregory"); new Intl.DateTimeFormat(LOCALES[index], { month: "short" }).format(at);' },
    { name: "narrowed union locale parameter in else branch", code: 'function show(at: Date, locale: "ar-SA" | "en-GB") { if (locale === "ar-SA") return at.toLocaleDateString(locale, { calendar: "gregory", month: "short" }); return at.toLocaleDateString(locale, { month: "short" }); }' },
    { name: "narrowed union locale parameter in branch", code: 'function show(at: Date, locale: "ar-SA" | "en-GB") { if (locale === "en-GB") return at.toLocaleDateString(locale, { month: "short" }); return ""; }' },
    { name: "narrowed union locale in callback, loop continue, switch and alias", code: 'function show(dates: Date[], locale: "ar-SA" | "en-GB") { if (locale === "ar-SA") return dates.map((at) => at.toLocaleDateString(locale, { calendar: "gregory" })); return dates.map((at) => at.toLocaleDateString(locale)); } function loop(at: Date, locales: readonly ("ar-SA" | "en-GB")[]) { for (const loc of locales) { if (loc === "ar-SA") continue; at.toLocaleDateString(loc); } } function aliased(at: Date, locale: "ar-SA" | "en-GB") { const loc = locale; if (loc === "ar-SA") return ""; return at.toLocaleDateString(loc); }' },
    { name: "safe let and forward const with union annotation", code: 'let locale: "ar-SA" | "en-GB" = "en-GB"; at.toLocaleDateString(locale); function later(at: Date) { return at.toLocaleDateString(DEFAULT_LOCALE); } const DEFAULT_LOCALE: "ar-SA" | "en-GB" = "en-GB";' },
    { name: "shadowed generic type parameter", code: 'type Locale = "ar-SA" | "en-GB"; function show<Locale extends "en-GB" | "fr-FR">(at: Date, locale: Locale) { return at.toLocaleDateString(locale); }' },
    { name: "union locale parameter with calendar", code: 'function show(at: Date, locale: "ar-SA-u-ca-gregory" | "en-GB") { return at.toLocaleDateString(locale, { month: "short" }); }' },
    { name: "constant option spread providing calendar", code: 'const BASE = { calendar: "gregory", timeZone: "Asia/Riyadh" } as const; new Intl.DateTimeFormat("ar-SA", { ...BASE, year: "numeric", month: "long" }).format(at);' },
    { name: "optional option spread with explicit calendar", code: 'function show(at: Date, opts?: Intl.DateTimeFormatOptions) { return new Intl.DateTimeFormat("ar-SA", { calendar: "gregory", year: "numeric", month: "long", ...opts }).format(at); }' },
    { name: "mutated optional option spread", code: 'function show(at: Date, opts: Intl.DateTimeFormatOptions = {}) { opts.calendar = "gregory"; return new Intl.DateTimeFormat("ar-SA", { year: "numeric", ...opts }).format(at); }' },
    { name: "required option spread", code: 'function show(at: Date, opts: Intl.DateTimeFormatOptions) { return new Intl.DateTimeFormat("ar-SA", { year: "numeric", month: "long", ...opts }).format(at); }' },
    { name: "optional option spread guarded before use", code: 'function show(at: Date, opts?: Intl.DateTimeFormatOptions) { if (!opts?.calendar) return ""; return new Intl.DateTimeFormat("ar-SA", { year: "numeric", ...opts }).format(at); }' },
    { name: "optional option spread guarded after aliasing options", code: 'function show(at: Date, opts?: Intl.DateTimeFormatOptions) { const options = { year: "numeric", ...opts }; if (!opts?.calendar) return ""; return new Intl.DateTimeFormat("ar-SA", options).format(at); }' },
    { name: "optional option spread with clock parts only", code: 'function show(at: Date, opts?: Intl.DateTimeFormatOptions) { return new Intl.DateTimeFormat("ar-SA", { hour: "2-digit", minute: "2-digit", ...opts }).format(at); }' },
    { name: "locale variable", code: "date.toLocaleDateString(locale, options);" },
    { name: "locale from a call", code: "date.toLocaleDateString(useLocale());" },
    { name: "spread arguments", code: "date.toLocaleDateString(...args);" },
    { name: "library preset in the first argument", code: "dateTime.toLocaleString(DateTime.DATE_MED);" },
    { name: "shadowed undefined", code: "function show(undefined: string) { return date.toLocaleString(undefined); }" },
    { name: "method reference", code: "const format = value.toLocaleString;" },
    { name: "other locale method", code: "name.localeCompare(other);" },
    { name: "locale-independent case conversion", code: "name.toLowerCase(); name.toUpperCase();" },
    { name: "case conversion with explicit locale", code: 'name.toLocaleLowerCase("en"); name.toLocaleUpperCase(lang); name.toLocaleLowerCase(["tr-TR"]); name.toLocaleLowerCase(...args);' },
    { name: "own toLocaleLowerCase method", code: "const text = { toLocaleLowerCase: () => raw }; text.toLocaleLowerCase();" },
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
    { name: "ambient lowercase and uppercase", code: "query.toLocaleLowerCase(); code.toLocaleUpperCase();", errors: [caseError("toLocaleLowerCase"), caseError("toLocaleUpperCase")] },
    { name: "ambient case with undefined, empty list or default", code: 'a.toLocaleLowerCase(undefined); b.toLocaleUpperCase([]); c.toLocaleLowerCase("default");', errors: [caseError("toLocaleLowerCase"), caseError("toLocaleUpperCase"), caseError("toLocaleLowerCase")] },
    { name: "optional and computed ambient case", code: 'label?.toLocaleLowerCase(); label["toLocaleUpperCase"]();', errors: [caseError("toLocaleLowerCase"), caseError("toLocaleUpperCase")] },
    { name: "Intl formatter used at once", code: "new Intl.DateTimeFormat(undefined, options).format(at);", errors: [error("Intl.DateTimeFormat")] },
    { name: "Intl formatter without new", code: "Intl.NumberFormat().format(count);", errors: [error("Intl.NumberFormat")] },
    { name: "Intl formatter on the global object", code: "new window.Intl.ListFormat().format(names);", errors: [error("Intl.ListFormat")] },
    { name: "stored formatter that formats", code: "const time = new Intl.DateTimeFormat(undefined, options); time.resolvedOptions(); time.format(at);", errors: [error("Intl.DateTimeFormat")] },
    { name: "exported formatter", code: "export const TIME = new Intl.DateTimeFormat(undefined, options);", errors: [error("Intl.DateTimeFormat")] },
    { name: "formatter handed on", code: "cache.set(key, new Intl.DateTimeFormat());", errors: [error("Intl.DateTimeFormat")] },
    { name: "frontend module without JSX", filename: "src/format.ts", code: `import { cache } from "react"; ${FORMAT}`, languageOptions: { parserOptions: { lang: "ts" } }, errors: [error("toLocaleString")] },
    { name: "Saudi date", code: 'at.toLocaleDateString("ar-SA");', errors: [calendarError("toLocaleDateString")] },
    { name: "Saudi date with Latin digits", code: 'at.toLocaleDateString("ar-SA-u-nu-latn", { day: "numeric", month: "short" });', errors: [calendarError("toLocaleDateString")] },
    { name: "Saudi date first in a list", code: 'at.toLocaleDateString(["ar-SA", "en-US"]);', errors: [calendarError("toLocaleDateString")] },
    { name: "Saudi date beside a time", code: 'at.toLocaleString("ar-SA", { dateStyle: "medium", timeStyle: "short" });', errors: [calendarError("toLocaleString")] },
    { name: "Saudi date that the method adds", code: 'at.toLocaleDateString("ar-SA", { hour: "numeric" }); new Date().toLocaleString("ar-SA", { timeZone });', errors: [calendarError("toLocaleDateString"), calendarError("toLocaleString")] },
    { name: "Saudi day beside a time", code: 'at.toLocaleTimeString("ar-SA", { day: "numeric" });', errors: [calendarError("toLocaleTimeString")] },
    { name: "Saudi branch", code: 'at.toLocaleDateString(lang === "en" ? "en-GB" : lang === "ur" ? "ur-PK" : "ar-SA", undefined);', errors: [calendarError("toLocaleDateString")] },
    { name: "Saudi locale and options in constants", code: 'const locale = isArabic ? "ar-SA" : "en-GB"; const options = { month: "long" } as const; new Intl.DateTimeFormat(locale, options).format(at);', errors: [calendarError("Intl.DateTimeFormat")] },
    { name: "Saudi fallback", code: 'at.toLocaleDateString(locale ?? "ar-SA");', errors: [calendarError("toLocaleDateString")] },
    { name: "Saudi locale lookup table", code: 'const LOCALE: Readonly<Record<string, string>> = { ar: "ar-SA-u-nu-latn", en: "en-GB" }; new Intl.DateTimeFormat(LOCALE[lang], { day: "2-digit", month: "short", year: "numeric" }).format(at);', errors: [calendarError("Intl.DateTimeFormat")] },
    { name: "Saudi locale table named entry and array index", code: 'const LOCALE = { ar: "ar-SA", en: "en-GB" } as const; const LIST = ["ar-SA", "en-GB"] as const; at.toLocaleDateString(LOCALE.ar); at.toLocaleDateString(LIST[index]);', errors: [calendarError("toLocaleDateString"), calendarError("toLocaleDateString")] },
    { name: "Saudi union locale parameter", code: 'function dueText(at: Date, locale: "ar-SA" | "en-GB") { return at.toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" }); }', errors: [calendarError("toLocaleString")] },
    { name: "Saudi locale type alias and default parameter", code: 'type Locale = "ar-SA" | "en-GB"; function a(at: Date, locale: Locale) { const tag = locale === "ar-SA" ? "أ" : "a"; return `${tag} ${at.toLocaleDateString(locale)}`; } function b(at: Date, locale = "ar-SA") { return at.toLocaleDateString(locale); }', errors: [calendarError("toLocaleDateString"), calendarError("toLocaleDateString")] },
    { name: "Saudi date with optional parameter spread options", code: 'function formatArabic(at: Date, opts?: Intl.DateTimeFormatOptions) { return new Intl.DateTimeFormat("ar-SA", { timeZone: "Asia/Riyadh", year: "numeric", month: "long", day: "numeric", ...opts }).format(at); }', errors: [calendarError("Intl.DateTimeFormat")] },
    { name: "Saudi date with default empty spread options and constant spread", code: 'const BASE = { timeZone: "Asia/Riyadh" } as const; function show(at: Date, opts: Intl.DateTimeFormatOptions = {}) { return new Intl.DateTimeFormat("ar-SA", { ...BASE, year: "numeric", ...opts }).format(at); }', errors: [calendarError("Intl.DateTimeFormat")] },
    { name: "Saudi date with diamond constant spreads and frozen locale table", code: 'const BASE = { timeZone: "Asia/Riyadh" } as const; const A = { ...BASE, year: "numeric" } as const; const B = { ...BASE, month: "long" } as const; const LOCALE = Object.freeze({ ar: "ar-SA", en: "en-GB" }); const keys = Object.keys(LOCALE); new Intl.DateTimeFormat(LOCALE[lang], { ...A, ...B }).format(at);', errors: [calendarError("Intl.DateTimeFormat")] },
    { name: "Saudi diamond type alias stays always Saudi", code: 'type Saudi = "ar-SA"; type A = Saudi; type B = Saudi; type Both = A | B; function show(at: Date, locale: Both) { if (locale === "ar-SA") return at.toLocaleDateString(locale); return ""; }', errors: [calendarError("toLocaleDateString")] },
    { name: "options that only a date has", code: 'at.toLocaleString("ar-SA", { timeZone: "Asia/Riyadh" });', errors: [calendarError("toLocaleString")] },
    { name: "Saudi formatter without date parts", code: 'new Intl.DateTimeFormat("ar-SA", { numberingSystem: "latn" }).format(at);', errors: [calendarError("Intl.DateTimeFormat")] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-ambient-locale-format"])).resolves.toBeGreaterThan(0);
});
