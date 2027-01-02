// vitest: shared-module-graph
import { NO_THROWING_ZOD_REFINEMENT_DOCUMENTATION as DOCS } from "../../src/docs/no-throwing-zod-refinement.js";
import rule from "../../src/rules/no-throwing-zod-refinement.js";
import { ruleTester } from "./_tester.js";

const [aborts, throwsOut] = DOCS.examples;

const ZOD = 'import { z } from "zod";\n';
const ORIGIN = "(value) => new URL(value).origin === value";

const silent = (name: string, code: string, filename = "src/settings.ts") => ({ name, code: ZOD + code, filename });
const bad = (name: string, code: string, builtin = "new URL") =>
  ({ name, code: ZOD + code, filename: "src/settings.ts", errors: [builtin === "new URL" ? { messageId: "url" } : { messageId: "value", data: { code: builtin } }] });

ruleTester().run("no-throwing-zod-refinement", rule, {
  valid: [
    { name: "documented fix", code: aborts.files[0].source, filename: aborts.files[0].path },
    silent("test file", `z.url().refine(${ORIGIN});`, "src/settings.test.ts"),
    silent("generated file", `z.url().refine(${ORIGIN});`, "src/generated/settings.ts"),
    silent("no Zod schema", `declare const query: { refine(check: (value: string) => boolean): void }; query.refine(${ORIGIN});`),
    silent("imported schema", `import { LinkSchema } from "./link"; export const A = LinkSchema.refine(${ORIGIN});`),
    silent("earlier check aborts", `z.string().regex(/^https/u, { abort: true }).refine(${ORIGIN});`),
    silent("named options abort", `const STOP = { abort: true }; z.url(STOP).refine(${ORIGIN});`),
    silent("refinement chooses when it runs", `z.url().refine(${ORIGIN}, { when: ({ issues }) => issues.length === 0 });`),
    silent("transform gives another value", `z.url().transform((value) => value.trim()).refine(${ORIGIN});`),
    silent("fallback replaces a broken value", `z.url().catch("https://a.test").refine(${ORIGIN});`),
    silent("second schema of a pipe", `z.url().pipe(z.string().refine(${ORIGIN}));`),
    silent("object in a pipe", `z.string().pipe(z.strictObject({ url: z.url().refine(${ORIGIN}) }));`),
    silent("transform is skipped after a failed check", "z.url().transform((value) => new URL(value));"),
    silent("base makes parsing safe enough", 'z.string().refine((value) => new URL(value, "https://a.test").pathname === value);'),
    silent("own constructor", `class URL { constructor(readonly origin: string) {} } z.url().refine(${ORIGIN});`),
    silent("other value", 'const HOME = "https://a.test"; z.url().refine((value) => new URL(HOME).origin === value);'),
    silent("numbers", "z.int().refine((value) => BigInt(value) > 1n);"),
    silent("parsed date", 'z.date().refine((value) => value.toISOString() > "2026");'),
    silent("try", "z.url().refine((value) => { try { return new URL(value).origin === value; } catch { return false; } });"),
    silent("earlier try", "z.url().refine((value) => { try { new URL(value); } catch { return false; } return new URL(value).port === ''; });"),
    silent("tested in a conjunction", "z.string().refine((value) => URL.canParse(value) && new URL(value).origin === value);"),
    silent("tested in a conditional", "z.string().refine((value) => (URL.canParse(value) ? new URL(value).port === '' : false));"),
    silent("tested before an early return", "z.string().refine((value) => { if (!URL.canParse(value)) return false; return new URL(value).port === ''; });"),
    silent("named test", "z.string().refine((value) => { const isUrl = URL.canParse(value); if (!isUrl) return false; return new URL(value).port === ''; });"),
    silent("earlier issues end the check", "z.string().superRefine((value, ctx) => { if (ctx.issues.length > 0) return; show(new URL(value)); });"),
    silent("valid day", "z.iso.date().refine((day) => !Number.isNaN(Date.parse(day)) && new Date(day).toISOString().startsWith(day));"),
    silent("field that aborts", "z.object({ url: z.url({ abort: true }) }).refine((value) => new URL(value.url).port === '');"),
    silent("field that is not text", "z.object({ count: z.int() }).refine((value) => BigInt(value.count) > 1n);"),
    silent("helper that catches", "function isOrigin(text: string) { try { return new URL(text).origin === text; } catch { return false; } } z.url().refine(isOrigin);"),
    silent("helper that parses without throwing", "const isLocal = (text: string) => URL.parse(text)?.hostname === 'localhost'; z.url().refine((value) => isLocal(value));"),
    silent("recursive helper", "function isNested(text: string): boolean { return text === '' || isNested(text); } z.url().refine(isNested);"),
    silent("fixed host", "z.string().refine((id) => new URL(`https://a.test/${id}`).pathname !== '/');"),
    silent("fatal issue", `z.string().superRefine((value, ctx) => { if (!URL.canParse(value)) ctx.addIssue({ code: "custom", fatal: true }); }).refine(${ORIGIN});`),
    silent("issue that ends the chain", `z.string().superRefine((value, ctx) => { if (!URL.canParse(value)) ctx.addIssue({ code: "custom", continue: false }); }).refine(${ORIGIN});`),
    silent("destructured test", "z.string().refine((value) => { const { success } = z.url().safeParse(value); if (!success) return false; return new URL(value).port === ''; });"),
    silent("test in a let", "z.string().refine((value) => { let isUrl = URL.canParse(value); if (!isUrl) return false; return new URL(value).port === ''; });"),
    silent("other branch leaves", "z.string().refine((value) => { if (URL.canParse(value)) { show(value); } else { return false; } return new URL(value).port === ''; });"),
    silent("switch on a test", "z.string().refine((value) => { switch (URL.canParse(value)) { case true: return new URL(value).port === ''; default: return false; } });"),
    silent("named second schema of a pipe", `const InnerSchema = z.string().refine(${ORIGIN}); export const S = z.url().pipe(InnerSchema);`),
    silent("shadowed field", "z.object({ url: z.url() }).refine(({ url }) => LINKS.some((url) => new URL(url).port === ''));"),
    silent("reassigned parameter", "z.string().refine((value) => { value = encodeURIComponent(value); return decodeURIComponent(value) !== ''; });"),
    silent("callback without a parameter", "z.url().refine(() => new URL(HOME).port === '');"),
  ],
  invalid: [
    { name: "documented defect", code: throwsOut.files[0].source, filename: throwsOut.files[0].path, errors: [{ messageId: "url" }] },
    bad("block body", "z.url().refine((value) => { const url = new URL(value); return url.port === ''; });"),
    bad("plain text", `z.string().refine(${ORIGIN});`),
    bad("string format method and later checks", `z.string().url().max(500).brand<"Link">().refine(${ORIGIN});`),
    bad("optional text with a weak test", "z.url().optional().refine((value) => value === undefined || new URL(value).port === '');"),
    bad("superRefine", "z.url().superRefine((value, ctx) => { if (new URL(value).port) ctx.addIssue('port'); });"),
    bad("earlier refinement that doesn't abort", `z.string().refine((value) => URL.canParse(value)).refine(${ORIGIN});`),
    bad("abort comes after the refinement", `z.url().refine(${ORIGIN}, { abort: true });`),
    bad("named schema", `const LinkSchema = z.url(); export const OriginSchema = LinkSchema.max(500).refine(${ORIGIN});`),
    bad("named callback", `const isOrigin = ${ORIGIN}; z.url().refine(isOrigin);`),
    bad("declared callback", "function isOrigin(text: string) { return new URL(text).origin === text; } z.url().refine(isOrigin, 'origin');"),
    bad("helper of the callback", "function portOf(text: string) { return new URL(text).port; } z.url().refine((value) => value !== '' && portOf(value) === '');"),
    bad("field of an object", "z.strictObject({ url: z.url(), kind: z.string() }).superRefine((request, ctx) => { const url = new URL(request.url); if (url.port) ctx.addIssue('port'); });"),
    bad("destructured field", "z.object({ url: z.url() }).refine(({ url }) => new URL(url).port === '');"),
    bad("trimmed constant", "z.url().refine((value) => { const text = value.trim(); return new URL(text).port === ''; });"),
    bad("template text", "z.string().refine((host) => new URL(`https://${host}`).hostname === host);"),
    bad("nested callback", "const PORTS = ['']; z.url().refine((value) => PORTS.some((port) => new URL(value).port === port));"),
    bad("catch that throws again", "z.url().refine((value) => { try { return new URL(value).port === ''; } catch (error) { throw new Error('bad', { cause: error }); } });"),
    bad("number in text", `z.string().regex(/^\\d+$/u).refine((value) => BigInt(value) < 10n);`, "BigInt"),
    bad("abort turned off", `z.url({ abort: false }).refine(${ORIGIN});`),
    bad("second schema of a pipe that is also used alone", `const InnerSchema = z.string().refine(${ORIGIN}); export const S = z.url().pipe(InnerSchema); InnerSchema.parse(text);`),
    bad("another field aborts", "z.object({ url: z.url(), id: z.uuid({ abort: true }) }).refine((value) => new URL(value.url).port === '');"),
    bad("JSON", "z.string().min(2).refine((value) => Array.isArray(JSON.parse(value)));", "JSON.parse"),
    bad("pattern", "z.string().refine((value) => new RegExp(value, 'u').test(''));", "new RegExp"),
    bad("encoded text", "z.string().refine((value) => decodeURIComponent(value) !== value);", "decodeURIComponent"),
    bad("day that passes the pattern but doesn't exist", "z.string().regex(/^\\d{4}-\\d{2}-\\d{2}$/u).refine((day) => new Date(day).toISOString().startsWith(day));", "toISOString"),
    bad("named date", "z.iso.datetime().refine((value) => { const date = new Date(value); return date.toISOString() === value; });", "toISOString"),
  ],
});
